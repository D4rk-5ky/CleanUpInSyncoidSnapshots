"""Tests for the datasets_file ``: -r`` / ``: --recursive`` option (added in 0.0.24).

The application runs through its real ``main()`` with real TOML/input files; ``zfs`` is
``tests/fake_zfs.py`` started as a real child process from ``PATH`` (OpenZFS 2.x
``zfs list``/``zfs destroy`` semantics, state kept in a JSON file). Only the root
check and the log directory are patched. Nothing touches real ZFS, mail or MQTT.

Every test in ``RecursiveDatasetTests`` and ``DuplicateDatasetTests`` fails on 0.0.23
(where ``tank/a : -r`` was sent to ZFS as a dataset name and duplicates ran twice) and
passes on 0.0.24, except those marked "guard test", which protect unchanged behaviour.
"""

import contextlib
import datetime
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import CleanUpInSyncoidSnapshots as app  # noqa: E402
from modules import mqtt_reporting  # noqa: E402

FAKE_ZFS = ROOT / "tests" / "fake_zfs.py"
HOST = "example-host"


def snap(dataset: str, day: int, host: str = HOST) -> str:
    return f"{dataset}@syncoid_{host}_2020-01-{day:02d}:00:00:00-GMT00:00"


class FakeZfsCase(unittest.TestCase):
    """Temporary folder (with spaces), real input files and a real ``zfs`` stand-in."""

    TREE = ["tank", "tank/a", "tank/a/b", "tank/a/b/c", "tank/a/example data with spaces", "tank/other"]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="3 - example folder "))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin dir"
        self.bin.mkdir()
        zfs = self.bin / "zfs"
        zfs.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{FAKE_ZFS}" "$@"\n')
        zfs.chmod(zfs.stat().st_mode | stat.S_IXUSR)
        self.state = self.tmp / "zfs state.json"
        snapshots = []
        for ds in self.TREE:
            if ds != "tank":
                snapshots += [snap(ds, 1), snap(ds, 2), snap(ds, 3, host="other-host")]
        self.write_state(self.TREE, snapshots)
        self.logs = self.tmp / "logs"

    def write_state(self, datasets, snapshots, **extra):
        self.state.write_text(json.dumps({"datasets": datasets, "snapshots": snapshots, **extra}))

    def remaining(self):
        return set(json.loads(self.state.read_text())["snapshots"])

    def calls(self):
        path = Path(str(self.state) + ".calls")
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def run_app(self, datasets_text, *, command="dry-run", retain=1, extra_cleanup="", raw=None):
        """Run the real main(); return (exit code, main log text, err log text)."""
        data = self.tmp / "datasets file"
        if raw is not None:
            data.write_bytes(raw)
        else:
            data.write_text(datasets_text, encoding="utf-8")
        (self.tmp / "hosts").write_text(f"{HOST}\n", encoding="utf-8")
        cfg = self.tmp / "config.toml"
        cfg.write_text(
            "[cleanup]\n"
            f'command = "{command}"\n'
            'datasets_file = "datasets file"\n'
            'syncoid_hosts_file = "hosts"\n'
            'older_than = ""\n'
            f"retain_count = {retain}\n"
            f"{extra_cleanup}"
            '[logging]\nprefix = "recursive"\n',
            encoding="utf-8",
        )
        env = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "FAKE_ZFS_STATE": str(self.state)}
        code = 0
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(app.os, "geteuid", return_value=0), \
                mock.patch.object(app, "get_script_log_folder",
                                  side_effect=lambda: (self.logs.mkdir(exist_ok=True), str(self.logs))[1]), \
                mock.patch.object(sys, "argv", ["CleanUpInSyncoidSnapshots.py", "-c", str(cfg)]), \
                contextlib.redirect_stderr(io.StringIO()):
            try:
                app.main()
            except SystemExit as exc:
                code = exc.code
            except Exception as exc:  # input-file errors propagate, as for a missing file
                self.raised = exc
                code = 1
        logs = sorted(self.logs.glob("recursive-Date-*.log"))
        errs = sorted(self.logs.glob("recursive-Date-*.err"))
        log_text = logs[-1].read_text() if logs else ""
        err_text = errs[-1].read_text() if errs else ""
        self.assertNotIn("Traceback", log_text + err_text)
        return code, log_text, err_text


class RecursiveDatasetTests(FakeZfsCase):
    def test_recursive_dry_run_covers_every_descendant_with_per_dataset_retention(self):
        code, log, _ = self.run_app("tank/a : -r\n", retain=1)
        self.assertEqual(code, 0, log[-2000:])
        # 4 datasets under tank/a, 2 matching snapshots each, newest one kept per dataset.
        # Retention across the whole tree would have selected 7 instead of 4.
        self.assertIn("Datasets to process (after ': -r' expansion and duplicate removal): 4", log)
        self.assertIn("Snapshots that WOULD be deleted: 4", log)
        for ds in ("tank/a", "tank/a/b", "tank/a/b/c", "tank/a/example data with spaces"):
            self.assertIn(f"[{ds}] report: matched=2 would_delete=1", log)
        self.assertNotIn("tank/other", log)

    def test_recursive_delete_destroys_only_selected_snapshots_one_at_a_time(self):
        before = self.remaining()
        code, log, _ = self.run_app("tank/a : --recursive\n", command="delete", retain=1)
        self.assertEqual(code, 0, log[-2000:])
        gone = before - self.remaining()
        expected = {snap(ds, 1) for ds in ("tank/a", "tank/a/b", "tank/a/b/c", "tank/a/example data with spaces")}
        self.assertEqual(gone, expected)
        destroys = [c for c in self.calls() if c[0] == "destroy"]
        self.assertEqual(sorted(c[1] for c in destroys), sorted(expected))
        for call in destroys:
            self.assertEqual(len(call), 2, f"destroy must name exactly one snapshot, no flags: {call}")
        # -r appears only on the read-only dataset expansion.
        self.assertEqual([c for c in self.calls() if "-r" in c],
                         [["list", "-H", "-o", "name", "-t", "filesystem,volume", "-r", "tank/a"]])

    def test_option_spellings_spacing_bom_and_crlf(self):
        raw = "﻿tank/a/b:-r\r\n\r\ntank/a/example data with spaces   :   --recursive\r\n".encode("utf-8")
        code, log, _ = self.run_app(None, raw=raw)
        self.assertEqual(code, 0, log[-2000:])
        self.assertIn("[tank/a/b] recursive: 2 dataset(s)", log)
        self.assertIn("[tank/a/example data with spaces] recursive: 1 dataset(s)", log)
        self.assertIn("Snapshots that WOULD be deleted: 3", log)

    def test_unknown_option_stops_before_any_zfs_command(self):
        code, log, err = self.run_app("tank/a\ntank/other : --recurse\n", command="delete")
        self.assertEqual(code, 1)
        self.assertIsInstance(self.raised, ValueError)
        self.assertEqual(self.calls(), [], "no ZFS command may run when the datasets file is invalid")
        self.assertIn("Unknown dataset option '--recurse' on line 2", err)

    def test_missing_recursive_dataset_continues_and_fails_the_run(self):
        code, log, err = self.run_app("tank/missing : -r\ntank/other\n")
        self.assertEqual(code, 1)
        self.assertIn("cannot open 'tank/missing': dataset does not exist", err)
        self.assertIn("[tank/other] report: matched=2 would_delete=1", log)

    def test_missing_recursive_dataset_stops_before_pruning_when_continuation_is_off(self):
        code, log, err = self.run_app("tank/other\ntank/missing : -r\n", command="delete",
                                      extra_cleanup="continue_on_missing_dataset = false\n")
        self.assertEqual(code, 1)
        self.assertIn("continue_on_missing_dataset=false; stopping cleanup", err)
        # Expansion happens before any pruning, so nothing was destroyed anywhere.
        self.assertEqual([c for c in self.calls() if c[0] == "destroy"], [])

    def test_non_recursive_entry_is_unchanged(self):
        # Guard test: a plain line still processes only that one dataset (passes on 0.0.23 too).
        code, log, _ = self.run_app("tank/a\n", command="delete", retain=1)
        self.assertEqual(code, 0, log[-2000:])
        self.assertEqual(self.calls(), [["list", "-H", "-t", "snapshot", "-o", "name", "tank/a"],
                                        ["destroy", snap("tank/a", 1)]])

    def test_listing_with_foreign_snapshots_never_mixes_retention(self):
        # Guard test for a synthetic case: real ZFS lists only the dataset's own snapshots
        # without -r. If a listing ever contained a child's snapshots, they must not share
        # retention. Fails on 0.0.23, which had no such check.
        bindir = self.tmp / "wrapped"
        bindir.mkdir()
        wrapper = bindir / "zfs"
        wrapper.write_text(
            '#!/bin/sh\nif [ "$1" = list ] && [ "$3" = "-t" ] && [ "$4" = snapshot ]; then\n'
            f'  exec "{sys.executable}" -B "{FAKE_ZFS}" list -H -t snapshot -o name -r "$7"\nfi\n'
            f'exec "{sys.executable}" -B "{FAKE_ZFS}" "$@"\n')
        wrapper.chmod(0o755)
        self.bin = bindir
        code, log, _ = self.run_app("tank/a/b\n", retain=1)
        self.assertEqual(code, 0, log[-2000:])
        self.assertIn("[tank/a/b] report: matched=2 would_delete=1", log)
        self.assertIn("Ignoring snapshot of another dataset in this listing: tank/a/b/c@", log)

    def test_parse_dataset_line(self):
        parse = app.parse_dataset_line
        self.assertEqual(parse("tank/a"), app.DatasetEntry("tank/a", False))
        self.assertEqual(parse("tank/a : -r"), app.DatasetEntry("tank/a", True))
        self.assertEqual(parse("tank/a:--recursive"), app.DatasetEntry("tank/a", True))
        self.assertEqual(parse("tank/a:b"), app.DatasetEntry("tank/a:b", False))  # ':' is valid in ZFS names
        self.assertEqual(parse("tank/a:b : -r"), app.DatasetEntry("tank/a:b", True))
        with self.assertRaisesRegex(ValueError, "Unknown dataset option '-R'"):
            parse("tank/a : -R")
        with self.assertRaisesRegex(ValueError, "no dataset name"):
            parse(": -r")


class DuplicateDatasetTests(FakeZfsCase):
    def test_dataset_listed_twice_is_processed_and_counted_once(self):
        code, log, _ = self.run_app("tank/a\ntank/a\n", retain=1)
        self.assertEqual(code, 0, log[-2000:])
        self.assertIn("Snapshots that WOULD be deleted: 1", log)
        self.assertEqual(log.count("[tank/a] report:"), 1)
        self.assertIn("[tank/a] already scheduled earlier in this run; skipping the duplicate entry", log)

    def test_explicit_child_and_recursive_parent_overlap_once(self):
        code, log, _ = self.run_app("tank/a/b\ntank/a : -r\n", command="delete", retain=1)
        self.assertEqual(code, 0, log[-2000:])
        listings = [c[-1] for c in self.calls() if c[:4] == ["list", "-H", "-t", "snapshot"]]
        self.assertEqual(listings, ["tank/a/b", "tank/a", "tank/a/b/c", "tank/a/example data with spaces"])


class RecursiveLiveProgressTests(unittest.TestCase):
    def test_live_total_follows_expanded_dataset_count(self):
        # Before 0.0.24 the live total stayed at the number of file lines, so a recursive
        # entry with children made "completed cannot exceed total" stop live progress.
        args = SimpleNamespace(live_config=mqtt_reporting.LiveConfig(), log_prefix="job",
                               reporting_name="job", command="dry-run")
        reporting = mqtt_reporting.RunReporting(args, app.__version__)
        reporting.update(datasets_configured=1)
        reporting.update(datasets_total=3)
        for _ in range(3):
            reporting.dataset_completed({})
        snapshot = reporting.live.snapshot()
        self.assertEqual((snapshot["completed"], snapshot["total"]), (3, 3))
        reporting.live.close()


if __name__ == "__main__":
    unittest.main()
