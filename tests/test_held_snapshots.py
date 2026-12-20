"""Tests for held snapshots (added in 0.0.25).

``zfs destroy`` refuses a snapshot that has a user hold (for example Syncoid's
``--use-hold`` on the newest sync snapshot) with OpenZFS's "it's being held" message.
Before 0.0.25 that stopped all further pruning in the dataset and failed the run;
now the held snapshot is skipped with a WARNING and the rest is still pruned.

Uses the same real-``main()`` harness and ``tests/fake_zfs.py`` stand-in as
``tests/test_recursive.py``. Each test in ``HeldSnapshotTests`` fails on 0.0.24 and
passes on 0.0.25 unless it is marked as a guard test.
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

import CleanUpInSyncoidSnapshots as app  # noqa: E402
from test_recursive import FakeZfsCase, snap  # noqa: E402

VM = "tank/a/example-vm.block"


class HeldSnapshotTests(FakeZfsCase):
    TREE = ["tank", "tank/a", VM, "tank/a/example-vm", "tank/other"]

    def setUp(self):
        super().setUp()
        self.snaps = {ds: [snap(ds, d) for d in (1, 2, 3)] for ds in self.TREE[1:]}
        everything = [s for names in self.snaps.values() for s in names]
        # Like Syncoid --use-hold: the newest sync snapshot of the volume is held.
        self.write_state(self.TREE, everything, held=[self.snaps[VM][2]])

    def test_held_newest_is_skipped_and_older_snapshots_are_still_destroyed(self):
        code, log, err = self.run_app("tank/a : -r\n", command="delete", retain=0)
        self.assertEqual(code, 0, log[-3000:])
        left = self.remaining()
        self.assertEqual({s for s in left if s.startswith(VM + "@")}, {self.snaps[VM][2]})
        for ds in ("tank/a", "tank/a/example-vm"):
            self.assertFalse([s for s in left if s.startswith(ds + "@")], ds)
        self.assertIn(f"WARNING - [{VM}] Skipped held snapshot (ZFS refused to destroy it: it's being held): "
                      f"{self.snaps[VM][2]}", log)
        self.assertIn(f"zfs holds -r '{self.snaps[VM][2]}'", log)
        self.assertIn(f"[{VM}] Syncoid pruning done. Deleted total: 2 (selected 3, skipped because held: 1)", log)
        self.assertIn("WARNING - 1 held snapshot(s) were skipped and not destroyed.", log)
        self.assertEqual(err, "", "a held snapshot must not be written to the .err file as a failure")
        self.assertNotIn("dataset failures", log)

    def test_held_snapshot_does_not_hide_a_real_failure(self):
        # Guard test (passes on 0.0.24 too): any other destroy failure still fails the run.
        state = json.loads(self.state.read_text())
        state["destroy_fails"] = [self.snaps["tank/other"][0]]
        self.state.write_text(json.dumps(state))
        code, log, err = self.run_app("tank/other\n", command="delete", retain=0)
        self.assertEqual(code, 1)
        self.assertIn("permission denied", err)
        self.assertIn("Other ZFS failure(s): tank/other", err)

    def test_held_and_real_failure_in_one_run(self):
        state = json.loads(self.state.read_text())
        state["destroy_fails"] = [self.snaps["tank/other"][0]]
        self.state.write_text(json.dumps(state))
        code, log, err = self.run_app(f"{VM}\ntank/other\n", command="delete", retain=0)
        self.assertEqual(code, 1)
        # The held volume still lost its two older snapshots; only tank/other failed.
        self.assertEqual({s for s in self.remaining() if s.startswith(VM + "@")}, {self.snaps[VM][2]})
        self.assertNotIn(VM, err)

    def test_dry_run_is_unchanged(self):
        # Guard test (passes on 0.0.24 too): dry-run never calls destroy, so holds are not seen.
        code, log, _ = self.run_app(f"{VM}\n", retain=0)
        self.assertEqual(code, 0, log[-2000:])
        self.assertIn(f"[{VM}] report: matched=3 would_delete=3", log)
        self.assertEqual([c for c in self.calls() if c[0] == "destroy"], [])


class HeldErrorClassificationTests(unittest.TestCase):
    def error(self, cmd, stderr):
        return app.CommandError(cmd, 1, "", stderr)

    def test_only_destroy_with_the_hold_message_is_classified_as_held(self):
        name = "tank/x@syncoid_example-host_2020-01-01:00:00:00-GMT00:00"
        held = (f"cannot destroy snapshot {name}: it's being held. "
                f"Run 'zfs holds -r {name}' to see holders.")
        self.assertTrue(app.is_held_snapshot_error(self.error(["zfs", "destroy", name], held)))
        self.assertFalse(app.is_held_snapshot_error(self.error(["zfs", "list", name], held)))
        self.assertFalse(app.is_held_snapshot_error(
            self.error(["zfs", "destroy", name], f"cannot destroy snapshot {name}: dataset is busy")))
        self.assertFalse(app.is_held_snapshot_error(
            self.error(["zfs", "destroy", name], f"cannot destroy snapshot {name}: permission denied")))


if __name__ == "__main__":
    unittest.main()
