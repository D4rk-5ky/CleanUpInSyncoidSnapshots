"""Regression tests for bugs reproduced during the 0.0.23 review.

Each test in ``BugRegressionTests`` fails on 0.0.22 and passes on 0.0.23. Tests in
``GuardTests`` pass on both versions and protect project-wide invariants (privacy,
version consistency and code-map completeness). Real files and real child processes
are used; nothing here touches ZFS, a mail server or an MQTT broker.
"""

import ast
import contextlib
import datetime
import io
import json
import logging
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import CleanUpInSyncoidSnapshots as app  # noqa: E402
from modules import config_loader, mqtt_reporting  # noqa: E402
from modules.mqtt_reporting import LiveConfig, LivePreview  # noqa: E402


def quiet_logger(name="regression"):
    logger = logging.getLogger(name)
    logger.handlers[:] = [logging.NullHandler()]
    logger.propagate = False
    return logger


def write_executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class BugRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="3 - example folder "))
        self.addCleanup(shutil.rmtree, self.tmp)

    # A: log retention matched other jobs whose prefix merely contained this prefix.
    def test_log_retention_never_touches_another_jobs_logs(self):
        for prefix in ("Cleanup", "OffsiteCleanup", "Cleanup-weekly"):
            for day in (1, 2, 3):
                for ext in ("log", "err"):
                    (self.tmp / f"{prefix}-Date-2020-01-0{day}_01_00_00.{ext}").touch()
        log = quiet_logger()
        result = app.delete_old_files(log, log, str(self.tmp), "Cleanup", datetime.timedelta(days=1), 1, False)
        names = sorted(os.listdir(self.tmp))
        self.assertEqual(sum(n.startswith("OffsiteCleanup-") for n in names), 6)
        self.assertEqual(sum(n.startswith("Cleanup-weekly-") for n in names), 6)
        own = [n for n in names if n.startswith("Cleanup-Date-")]
        self.assertEqual(own, ["Cleanup-Date-2020-01-03_01_00_00.err", "Cleanup-Date-2020-01-03_01_00_00.log"])
        self.assertEqual(result["groups_matched"], 3)

    # B: mail attached the newest files of any job whose name started with the prefix.
    def test_mail_attachment_lookup_ignores_other_jobs(self):
        own = [self.tmp / f"job-Date-2026-01-01_03_00_00.{ext}" for ext in ("log", "err")]
        for path in own:
            path.write_text("own\n")
        time.sleep(0.05)
        for ext in ("log", "err"):
            (self.tmp / f"job-weekly-Date-2026-01-01_03_00_00.{ext}").write_text("OTHER JOB\n")
        self.assertEqual(app.get_newest_files(str(self.tmp), "job"), tuple(str(p) for p in own))

    # C: a UTF-8 byte-order mark became part of the first hostname, silently disabling it.
    def test_bom_and_crlf_input_files_match_first_host_and_dataset(self):
        hosts = self.tmp / "hostnames"
        hosts.write_bytes(b"\xef\xbb\xbfhostA\r\n# comment\r\nhostB\r\n")
        self.assertEqual(app.read_hostnames(str(hosts)), ["hostA", "hostB"])

        bindir = self.tmp / "bin"
        bindir.mkdir()
        listed = self.tmp / "listed-datasets"
        write_executable(bindir / "zfs", textwrap.dedent(f"""\
            #!/bin/sh
            printf '%s\\n' "$7" >> '{listed}'
            printf '%s@syncoid_hostA_2020-01-01:00:00:00-GMT00:00\\n' "$7"
            """))
        log = quiet_logger()
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}):
            report = app.delete_syncoid_snapshots(log, log, "pool/ds", app.read_hostnames(str(hosts)), None, 0, True)
        self.assertEqual(report["matched"], 1)

    def test_bom_toml_configuration_is_accepted(self):
        (self.tmp / "datasets").write_bytes(b"\xef\xbb\xbfpool/ds\r\n")
        (self.tmp / "hosts").write_text("hostA\n")
        cfg = self.tmp / "config.toml"
        cfg.write_bytes(b"\xef\xbb\xbf[cleanup]\r\ncommand = \"dry-run\"\r\n"
                        b"datasets_file = \"datasets\"\r\nsyncoid_hosts_file = \"hosts\"\r\n")
        loaded = config_loader.load_config(str(cfg), "CleanUpInSyncoidSnapshots")
        self.assertEqual(loaded.command, "dry-run")

    # D: invalid UTF-8 from a child process raised UnicodeDecodeError instead of a result.
    def test_command_runner_survives_non_utf8_child_output(self):
        child = [sys.executable, "-c",
                 "import sys; sys.stderr.buffer.write(b'caf\\xe9 warning\\n'); sys.stdout.buffer.write(b'ok\\xff\\n')"]
        proc = app.run_cmd(child)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("caf�", proc.stderr)

    def test_mail_failure_with_non_utf8_stderr_and_err_file_is_reported(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        write_executable(bindir / "mail", "#!/bin/sh\ncat >/dev/null\nprintf 'mail: \\351chec\\n' >&2\nexit 1\n")
        log_file = self.tmp / "job-Date-2026-01-01_03_00_00.log"
        err_file = self.tmp / "job-Date-2026-01-01_03_00_00.err"
        log_file.write_text("log line\n")
        err_file.write_bytes(b"latin-1 error: \xe9\n")
        log, err = quiet_logger("mail-log"), quiet_logger("mail-err")
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}), \
                mock.patch.object(err, "error") as error:
            app.MailTo(log, err, "user@example.com", str(self.tmp), "job",
                       log_file=str(log_file), err_file=str(err_file))
        messages = [str(call.args[0]) for call in error.call_args_list]
        self.assertIn("There was an error sending the mail", messages)
        self.assertIn("mail: �chec", messages)

    # E: record_item rescanned every outcome list (quadratic; 20k snapshots took ~18 s).
    def test_live_item_recording_scales_with_large_snapshot_counts(self):
        live = LivePreview(LiveConfig(), job="job")
        started = time.perf_counter()
        for index in range(20000):
            live.record_item("skipped", name=f"tank/ds@syncoid_host_{index}", reason="retained")
        elapsed = time.perf_counter() - started
        live.record_item("success", name="tank/ds@syncoid_host_5", reason="replaced")
        snap = live.snapshot()
        self.assertEqual(snap["skipped_item_count"], 19999)
        self.assertEqual(snap["successful_item_count"], 1)
        self.assertLess(elapsed, 5.0, f"20000 outcomes took {elapsed:.1f}s")

    # M: two runs in the same second shared one .log/.err pair.
    @unittest.skipIf(os.geteuid() == 0, "uses the non-root guard path to avoid any ZFS command")
    def test_runs_started_in_the_same_second_get_separate_log_files(self):
        project = self.tmp / "app copy"
        shutil.copytree(ROOT, project, ignore=shutil.ignore_patterns("logs", "dist", "tests", ".git", ".venv*", "venv", "build", "*.pyc", "__pycache__"))
        (project / "configs" / "datasets").write_text("pool/ds\n")
        (project / "configs" / "hosts").write_text("hostA\n")
        cfg = project / "configs" / "run.toml"
        cfg.write_text('[cleanup]\ncommand = "dry-run"\ndatasets_file = "datasets"\nsyncoid_hosts_file = "hosts"\n'
                       '[logging]\nprefix = "job"\n')
        start = int(time.time()) + 2
        launcher = ("import runpy, sys, time; time.sleep(max(0, float(sys.argv[1]) - time.time())); "
                    "sys.argv = sys.argv[2:]; runpy.run_path(sys.argv[0], run_name='__main__')")
        procs = [subprocess.Popen([sys.executable, "-B", "-c", launcher, str(start + 0.2),
                                   str(project / "CleanUpInSyncoidSnapshots.py"), "-c", str(cfg)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(2)]
        for proc in procs:
            self.assertEqual(proc.wait(timeout=60), 1)  # non-root guard
        errs = sorted(p.name for p in (project / "logs").glob("job-Date-*.err"))
        self.assertEqual(len(errs), 2, errs)
        for name in errs:
            text = (project / "logs" / name).read_text()
            self.assertEqual(text.count("must be run as root"), 1, name)

    # T: a recipient starting with '-' was passed to mail(1) as an option.
    def test_mail_recipient_cannot_be_a_mail_option(self):
        (self.tmp / "d").write_text("pool/ds\n")
        (self.tmp / "h").write_text("hostA\n")
        for recipient in ("-V", " --exec=x", "user@example.com\nBcc: other@example.com"):
            cfg = self.tmp / "c.toml"
            cfg.write_text('[cleanup]\ncommand = "dry-run"\ndatasets_file = "d"\nsyncoid_hosts_file = "h"\n'
                           f'[mail]\nenabled = true\nrecipient = {json.dumps(recipient)}\n')
            with self.subTest(recipient=recipient), self.assertRaisesRegex(ValueError, "mail.recipient"):
                config_loader.load_config(str(cfg), "job")
        cfg.write_text('[cleanup]\ncommand = "dry-run"\ndatasets_file = "d"\nsyncoid_hosts_file = "h"\n'
                       '[mail]\nenabled = true\nrecipient = "user@example.com"\n')
        self.assertEqual(config_loader.load_config(str(cfg), "job").send_mail, "user@example.com")

    # N (sandbox): mailutils exits 0 for a malformed recipient and sends nothing;
    # the app logged "Mail was sent successfully".
    def test_mail_exit_zero_with_error_output_is_not_reported_as_sent(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        # Exact GNU mailutils 3.20 message for an unparsable recipient (exit status 0).
        write_executable(bindir / "mail", "#!/bin/sh\ncat >/dev/null\n"
                         "echo \"mail: Cannot parse address \\`user@@example.com': Malformed email address\" >&2\nexit 0\n")
        log, err = quiet_logger("n-log"), quiet_logger("n-err")
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}), \
                mock.patch.object(err, "error") as error, mock.patch.object(log, "info") as info:
            code, stderr = app.send_mail("subject", "body", "user@example.com")
            app.WasMailSent(log, err, code, stderr)
        self.assertEqual(code, 0)
        infos = [str(call.args[0]) for call in info.call_args_list]
        errors = " ".join(str(call.args[0]) for call in error.call_args_list)
        self.assertNotIn("Mail was sent successfully", infos)
        self.assertIn("may NOT have been sent", errors)
        self.assertIn("check mail.recipient", errors)

    # O (sandbox): the empty .err file was deleted before MQTT completion reporting,
    # so "MQTT notification failed" was written into a deleted file and lost.
    def test_mqtt_delivery_failure_is_kept_in_the_err_file(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        write_executable(bindir / "zfs", "#!/bin/sh\nexit 0\n")  # lists no snapshots
        (self.tmp / "datasets").write_text("pool/ds\n")
        (self.tmp / "hosts").write_text("hostA\n")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]
        cfg = self.tmp / "config.toml"
        cfg.write_text('[cleanup]\ncommand = "dry-run"\ndatasets_file = "datasets"\nsyncoid_hosts_file = "hosts"\n'
                       '[logging]\nprefix = "job"\n'
                       f'[mqtt]\nMQTT_JSON_Status = true\nSendMQTTOnSuccess = true\nbroker_address = "127.0.0.1"\n'
                       f'broker_port = {closed_port}\nmqtt_json_topic = "example/backup/status"\nMQTTTimeoutSeconds = 10\n')
        logs = self.tmp / "logs"
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}), \
                mock.patch.object(app.os, "geteuid", return_value=0), \
                mock.patch.object(app, "get_script_log_folder", side_effect=lambda: (logs.mkdir(exist_ok=True), str(logs))[1]), \
                mock.patch.object(sys, "argv", ["CleanUpInSyncoidSnapshots.py", "-c", str(cfg)]):
            app.main()
        errs = list(logs.glob("job-Date-*.err"))
        self.assertEqual(len(errs), 1, "the .err file holding the MQTT failure must remain")
        self.assertIn("MQTT notification failed", errs[0].read_text())

    def _run_main_with_live(self, mqtt_lines, extra_env=None):
        """Run the real main() as a dry-run with live preview on; return this run's .log text."""
        bindir = self.tmp / "bin"
        bindir.mkdir(exist_ok=True)
        write_executable(bindir / "zfs", "#!/bin/sh\nexit 0\n")  # lists no snapshots
        (self.tmp / "datasets").write_text("pool/ds\n")
        (self.tmp / "hosts").write_text("hostA\n")
        cfg = self.tmp / "live.toml"
        cfg.write_text('[cleanup]\ncommand = "dry-run"\ndatasets_file = "datasets"\nsyncoid_hosts_file = "hosts"\n'
                       '[logging]\nprefix = "live"\n[mqtt]\nbroker_address = "127.0.0.1"\n'
                       'LiveMQTTEnabled = true\nLiveMQTTOnDryRun = true\nLiveMQTTDiscovery = false\n'
                       + mqtt_lines)
        logs = self.tmp / "logs"
        env = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", **(extra_env or {})}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(app.os, "geteuid", return_value=0), \
                mock.patch.object(app, "get_script_log_folder", side_effect=lambda: (logs.mkdir(exist_ok=True), str(logs))[1]), \
                mock.patch.object(sys, "argv", ["CleanUpInSyncoidSnapshots.py", "-c", str(cfg)]), \
                contextlib.redirect_stderr(io.StringIO()):
            app.main()
        found = list(logs.glob("live-Date-*.log"))
        self.assertEqual(len(found), 1)
        return found[0].read_text()

    # P (sandbox): the final live update was cut off by LiveFinalWaitSeconds (built executable
    # on a busy host lost it 8/8 times at the 1 s default) and nothing was logged.
    def test_cancelled_final_live_update_is_logged_as_warning(self):
        fake = self.tmp / "fakepaho"
        (fake / "paho" / "mqtt").mkdir(parents=True)
        (fake / "paho" / "__init__.py").write_text("")
        (fake / "paho" / "mqtt" / "__init__.py").write_text("")
        # A real worker child whose publish outlasts the final wait, like a slow broker/host.
        (fake / "paho" / "mqtt" / "publish.py").write_text("import time\ndef multiple(*a, **k):\n    time.sleep(4)\n")
        log = self._run_main_with_live("broker_port = 1883\nLiveFinalWaitSeconds = 0.3\n",
                                       {"PYTHONPATH": str(fake)})
        self.assertIn("WARNING - Live MQTT: the final live update was still being published", log)
        self.assertIn("LiveFinalWaitSeconds (0.3 s)", log)

    # P (sandbox): a final live update that the broker never received was also silent.
    def test_failed_final_live_update_is_logged_as_warning(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]
        log = self._run_main_with_live(f"broker_port = {closed_port}\nLiveFinalWaitSeconds = 20\n")
        self.assertIn("WARNING - Live MQTT: the final live update could not be delivered", log)

    # H: the live-reporting module announced a stale software version in HA discovery.
    def test_reporting_module_version_matches_application(self):
        self.assertEqual(mqtt_reporting.__version__, app.__version__)


def _is_third_party(path: Path) -> bool:
    """Virtual environments are recognised by their pyvenv.cfg marker, whatever their name."""
    return any((parent / "pyvenv.cfg").is_file() for parent in path.parents)


def _project_files():
    skip_dirs = {".git", "__pycache__", "logs", "build", "dist"}
    for path in ROOT.rglob("*"):
        if path.is_file() and not skip_dirs.intersection(path.relative_to(ROOT).parts) and not _is_third_party(path):
            yield path


class GuardTests(unittest.TestCase):
    """Guard tests for project-wide invariants. The privacy and code-map guards also fail on
    0.0.22 (device-specific example topic; names added in 0.0.23); the others pass on both."""

    def test_distributed_text_uses_only_reserved_example_values(self):
        # Guard test (privacy): no private network ranges, home folders or mail domains.
        private_ip = re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")
        home = re.compile(r"/home/(?!example_user\b)[A-Za-z0-9_.-]+")
        lan_domain = re.compile(r"\.l[a]n\b")
        email = re.compile(r"\b[\w.+-]+@([\w-]+\.)+[A-Za-z]{2,}\b")
        reserved_mail = ("example.com", "example.net", "example.org", "invalid", "anthropic.com")
        for path in _project_files():
            if path.suffix not in {".py", ".md", ".toml", ".yaml", ".txt", ".sh", ".spec", ".json", ""}:
                continue
            text = path.read_text(errors="replace")
            # Failure messages name only the line number, never the matched text.
            for label, pattern in (("private IP", private_ip), ("home folder", home), ("LAN-only domain", lan_domain)):
                match = pattern.search(text)
                self.assertIsNone(match, f"{label} in {path.relative_to(ROOT)} line "
                                         f"{text.count(chr(10), 0, match.start()) + 1 if match else 0}")
            for match in email.finditer(text):
                domain = match.group(0).split("@", 1)[1].lower()
                line = text.count("\n", 0, match.start()) + 1
                self.assertTrue(any(domain == d or domain.endswith("." + d) for d in reserved_mail),
                                f"non-reserved mail domain in {path.relative_to(ROOT)} line {line}")

    def test_third_party_detection_uses_pyvenv_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = Path(tmp) / "any-name"
            (venv / "lib").mkdir(parents=True)
            (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
            self.assertTrue(_is_third_party(venv / "lib" / "x.py"))
            self.assertFalse(_is_third_party(Path(tmp) / "x.py"))

    def test_code_map_mentions_every_function_and_class(self):
        # Fails on 0.0.22 only for names introduced by 0.0.23; protects map completeness.
        code_map = (ROOT / "commented_code_map.md").read_text()
        missing = []
        for path in _project_files():
            if path.suffix == ".py":
                tree = ast.parse(path.read_text())
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        if f"`{node.name}`" not in code_map and f"{node.name}`" not in code_map and f".{node.name}" not in code_map:
                            missing.append(f"{path.relative_to(ROOT)}:{node.name}")
            elif path.suffix == ".sh":
                for name in re.findall(r"^\s*(?:function\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\(\)\s*\{", path.read_text(), re.M):
                    if name not in code_map:
                        missing.append(f"{path.relative_to(ROOT)}:{name}")
        self.assertEqual(missing, [])

    def test_application_versions_are_consistent(self):
        version = app.__version__
        for rel, needle in (("configs/config-example.toml", f"# CleanUpInSyncoidSnapshots {version} "),
                            ("README.md", f"**{version}**"), ("VERSIONING.md", f"## {version} "),
                            ("commented_code_map.md", f"CleanUpInSyncoidSnapshots {version}")):
            self.assertTrue(needle in (ROOT / rel).read_text(), f"{rel} does not name version {version}")


if __name__ == "__main__":
    unittest.main()
