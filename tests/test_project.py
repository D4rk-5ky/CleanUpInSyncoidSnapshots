"""Safe regression checks: ZFS/mail are mocked; MQTT integration uses loopback only."""

import argparse
from contextlib import ExitStack
import importlib.util
import io
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import CleanUpInSyncoidSnapshots as app
from modules import config_loader as config
from modules import mqtt_notifications as mqtt


def arguments(**overrides):
    """Supply representative runtime values for MQTT report tests."""
    values = dict(
        backup_title="NAS cleanup",
        backup_comment="After replication",
        log_prefix="cleanup",
        command="delete",
    )
    return argparse.Namespace(**dict(values, **overrides))


def write_config(directory: Path, *, command="delete", mqtt_enabled=False, mqtt_on_success=False,
                 mail_enabled=False, mail_on_success=False,
                 continue_on_missing_dataset=True, continue_on_other_failures=True,
                 report_title="NAS cleanup", extra="") -> Path:
    """Create a complete harmless TOML config plus referenced input files for lifecycle tests."""
    datasets = directory / "datasets.txt"
    hosts = directory / "hosts.txt"
    datasets.write_text("tank/data\n", encoding="utf-8")
    hosts.write_text("host\n", encoding="utf-8")
    path = directory / "config.toml"
    text = f'''[cleanup]
command = "{command}"
datasets_file = "datasets.txt"
syncoid_hosts_file = "hosts.txt"
older_than = ""
retain_count = 1
continue_on_missing_dataset = {str(continue_on_missing_dataset).lower()}
continue_on_other_failures = {str(continue_on_other_failures).lower()}

[logging]
prefix = "cleanup"

[report]
title = {json.dumps(report_title)}
comment = "After replication"

[mail]
enabled = {str(mail_enabled).lower()}
recipient = "nobody@example.invalid"
on_success = {str(mail_on_success).lower()}

[mqtt]
enabled = {str(mqtt_enabled).lower()}
host = "localhost"
port = 1883
topic = "test/cleanup/status"
username = ""
password = ""
client_id = ""
qos = 1
timeout = 15
tls = false
ca_certs = ""
certfile = ""
keyfile = ""
on_success = {str(mqtt_on_success).lower()}
{extra}
'''
    path.write_text(text, encoding="utf-8")
    return path


class TomlConfigTests(unittest.TestCase):
    def test_example_contains_every_supported_setting(self):
        with (ROOT / "configs/config-example.toml").open("rb") as stream:
            document = config.tomllib.load(stream)
        self.assertEqual(set(document), config.TOP_LEVEL_SECTIONS)
        for section, keys in config.SECTION_KEYS.items():
            if section == "mqtt":
                # Legacy aliases and optional derived values are documented as comments.
                import re
                text = (ROOT / "configs/config-example.toml").read_text().split("[mqtt]", 1)[1]
                examples = set(re.findall(r"(?m)^\s*(?:#\s*)?([A-Za-z_][A-Za-z_0-9]*)\s*=", text))
                self.assertEqual(examples, keys)
            else:
                self.assertEqual(set(document[section]), keys)

    def test_example_loads_and_is_safe_by_default(self):
        loaded = config.load_config(ROOT / "configs/config-example.toml", "fallback")
        self.assertEqual(loaded.command, "dry-run")
        self.assertFalse(loaded.send_mail)
        self.assertIsNone(loaded.mqtt_config)
        self.assertTrue(Path(loaded.datasets_file).is_absolute())
        self.assertEqual(Path(loaded.datasets_file), ROOT / "configs/datasets-example")

    def test_defaults_and_negative_retain_compatibility(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "datasets").write_text("tank/data\n", encoding="utf-8")
            (folder / "hosts").write_text("host\n", encoding="utf-8")
            path = folder / "minimal.toml"
            path.write_text('''[cleanup]
command = "dry-run"
datasets_file = "datasets"
syncoid_hosts_file = "hosts"
retain_count = -5
''', encoding="utf-8")
            loaded = config.load_config(path, "fallback")
        self.assertIsNone(loaded.older_than)
        self.assertEqual(loaded.retain_count, 0)
        self.assertTrue(loaded.continue_on_missing_dataset)
        self.assertTrue(loaded.continue_on_other_failures)
        self.assertEqual(loaded.log_prefix, "fallback")
        self.assertIsNone(loaded.send_mail)
        self.assertIsNone(loaded.mqtt_config)

    def test_invalid_cleanup_and_unknown_keys_are_rejected(self):
        bad_documents = (
            '''[cleanup]\ncommand="erase"\ndatasets_file="d"\nsyncoid_hosts_file="h"\n''',
            '''[cleanup]\ncommand="delete"\ndatasets_file="d"\nsyncoid_hosts_file="h"\nretain_count="1"\n''',
            '''[cleanup]\ncommand="delete"\ndatasets_file="d"\nsyncoid_hosts_file="h"\nunknown=true\n''',
            '''[cleanup]\ncommand="delete"\ndatasets_file="d"\nsyncoid_hosts_file="h"\n[extra]\nvalue=1\n''',
        )
        for text in bad_documents:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "bad.toml"
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    config.load_config(path, "fallback")

    def test_continuation_options_require_real_booleans(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for key in ("continue_on_missing_dataset", "continue_on_other_failures"):
                path = write_config(folder)
                text = path.read_text(encoding="utf-8").replace(f"{key} = true", f"{key} = 1")
                path.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, rf"cleanup\.{key} must be true or false"):
                    config.load_config(path, "fallback")

    def test_mail_requires_recipient_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "bad.toml"
            path.write_text('''[cleanup]
command="delete"
datasets_file="d"
syncoid_hosts_file="h"
[mail]
enabled=true
recipient=""
''', encoding="utf-8")
            with self.assertRaises(ValueError):
                config.load_config(path, "fallback")

    def test_relative_paths_are_config_relative(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = write_config(folder)
            loaded = config.load_config(path, "fallback")
            self.assertEqual(Path(loaded.datasets_file), folder / "datasets.txt")
            self.assertEqual(Path(loaded.syncoid_hosts_file), folder / "hosts.txt")

    def test_cli_rejects_old_operational_options(self):
        stderr = io.StringIO()
        with patch.object(sys, "argv", ["cleanup", "--command", "dry-run"]), \
                patch.object(sys, "stderr", stderr), \
                patch.object(app, "run_cleanup") as cleanup, self.assertRaises(SystemExit) as caught:
            app.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("usage: cleanup -c CONFIG", stderr.getvalue())
        self.assertIn("unrecognized arguments: --command dry-run", stderr.getvalue())
        cleanup.assert_not_called()

    def test_cli_help_is_available_without_cleanup(self):
        stdout = io.StringIO()
        with patch.object(sys, "argv", ["cleanup", "--help"]), \
                patch.object(sys, "stdout", stdout), \
                patch.object(app, "load_config") as load, \
                patch.object(app, "run_cleanup") as cleanup, self.assertRaises(SystemExit) as caught:
            app.main()
        self.assertEqual(caught.exception.code, 0)
        load.assert_not_called()
        help_text = stdout.getvalue()
        self.assertIn("-h, --help", help_text)
        self.assertIn("--version", help_text)
        # Python versions format shared short/long metavars differently.
        self.assertIn("-c", help_text)
        self.assertIn("--config CONFIG", help_text)
        self.assertIn("Examples:", help_text)
        for guidance in ("dry-run", "delete", "Both modes require root", "retain_count=0", "on_success=true", "report.title"):
            self.assertIn(guidance, help_text)
        cleanup.assert_not_called()

    def test_cli_version_is_available_without_cleanup(self):
        stdout = io.StringIO()
        with patch.object(sys, "argv", ["cleanup", "--version"]), \
                patch.object(sys, "stdout", stdout), \
                patch.object(app, "run_cleanup") as cleanup, self.assertRaises(SystemExit) as caught:
            app.main()
        self.assertEqual(caught.exception.code, 0)
        self.assertEqual(stdout.getvalue().strip(), f"cleanup {app.__version__}")
        cleanup.assert_not_called()

    def test_gitignore_keeps_examples_and_excludes_release_artifacts(self):
        rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("!config-example.toml", rules)
        self.assertIn("!datasets-example", rules)
        self.assertIn("!hostnames-example", rules)
        for pattern in (
            "__pycache__/",
            "*.pyc",
            "*.pyo",
            ".pytest_cache/",
            ".cache/",
            ".venv/",
            "build/",
            "/dist/*",
            "!/dist/CleanUpInSyncoidSnapshots",
            ".venv-build/",
            "*.tmp",
            "*.temp",
        ):
            self.assertIn(pattern, rules)
        self.assertFalse(any(rule.startswith("! ") for rule in rules))

    def test_cli_long_config_alias_loads_same_toml(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_config(Path(directory), mqtt_enabled=False)
            with patch.object(sys, "argv", ["cleanup", "--config", str(path)]), \
                    patch.object(app, "run_cleanup") as cleanup:
                app.main()
        cleanup.assert_called_once()
        self.assertEqual(cleanup.call_args.args[0].config_file, str(path.resolve()))


class MqttConfigTests(unittest.TestCase):
    def validate(self, **overrides):
        supplied = dict(host="localhost", topic="cleanup/status", **overrides)
        return mqtt.validate_mqtt_config(supplied, Path.cwd())

    def test_defaults(self):
        loaded = self.validate()
        self.assertEqual(loaded["qos"], 1)
        self.assertFalse(loaded["on_success"])
        self.assertIsNone(loaded["username"])
        self.assertIsNone(loaded["password"])

    def test_plain_string_password_is_supported(self):
        loaded = self.validate(username="user", password="<String>")
        self.assertEqual(loaded["password"], "<String>")

    def test_invalid_options(self):
        for overrides in (
            {"port": 0},
            {"qos": True},
            {"timeout": 0},
            {"timeout": float("nan")},
            {"tls": "false"},
            {"password": "secret"},
            {"retain": True},
            {"certfile": "missing"},
            {"client_id": None},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.validate(**overrides)

    def test_invalid_topic_and_shape(self):
        for value in ([], {"host": "localhost", "topic": "cleanup/#"}, {"host": "localhost", "topic": ""}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                mqtt.validate_mqtt_config(value, Path.cwd())

    def test_removed_publish_dry_run_has_clear_migration_error(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = write_config(folder)
            text = path.read_text(encoding="utf-8")
            marker = "[mqtt]\n"
            before, mqtt_text = text.split(marker, 1)
            mqtt_text = mqtt_text.replace(
                "on_success = false", "publish_dry_run = true", 1
            )
            text = before + marker + mqtt_text
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"mqtt\.publish_dry_run was replaced by mqtt\.on_success"):
                config.load_config(path, "fallback")

    def test_relative_certificate_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            certificate = folder / "ca.pem"
            certificate.write_text("placeholder; parsing happens in TLS library", encoding="utf-8")
            loaded = mqtt.validate_mqtt_config(
                dict(host="localhost", topic="status", tls=True, ca_certs="ca.pem"),
                folder,
            )
            self.assertEqual(loaded["ca_certs"], str(certificate))


class ReportTests(unittest.TestCase):
    def test_success_schema_and_types(self):
        report = mqtt.build_mqtt_report(arguments(), "0.0.1", 0, warning=True)
        self.assertEqual(report["status"], "success")
        self.assertEqual(report["title"], "NAS cleanup")
        self.assertIs(type(report["exit_code"]), int)
        self.assertIs(report["warning"], True)
        self.assertEqual(report["error"], "")
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_dry_run_report_summary_is_included_in_mqtt_payload(self):
        summary = {
            "datasets_configured": 2,
            "datasets_completed": 2,
            "dataset_failures": 0,
            "snapshots_matched": 8,
            "snapshots_would_delete": 3,
            "datasets": [],
        }
        report = mqtt.build_mqtt_report(
            arguments(command="dry-run"), "0.0.14", 0, dry_run_report=summary
        )
        self.assertEqual(report["dry_run_report"], summary)
        self.assertTrue(report["dry_run"])

    def test_failure_command_diagnostics(self):
        error = app.CommandError(["zfs", "destroy", "tank/data@snap"], 7, "", "dataset is busy")
        report = mqtt.build_mqtt_report(arguments(), "0.0.1", 1, error)
        self.assertEqual(report["status"], "failure")
        self.assertEqual(report["exit_code"], 1)
        self.assertIn("Command failed (7)", report["error"])
        self.assertEqual(report["stderr"], "dataset is busy")

    def test_fallback_title_and_output_limit(self):
        error = app.CommandError(["zfs"], 1, "", "x" * 5000)
        report = mqtt.build_mqtt_report(arguments(backup_title="  "), "0.0.1", 1, error)
        self.assertEqual(report["title"], "CleanUpInSyncoidSnapshots")
        self.assertEqual(len(report["stderr"]), 4000)

    def test_shared_notification_gate(self):
        self.assertFalse(mqtt.should_send_notification(True, False))
        self.assertTrue(mqtt.should_send_notification(True, True))
        self.assertTrue(mqtt.should_send_notification(False, False))
        self.assertTrue(mqtt.should_send_notification(False, True))

    def test_disabled_and_default_success_reports_do_not_launch_worker(self):
        with patch.object(mqtt, "_run_publisher") as launch:
            mqtt.notify_mqtt(None, {"dry_run": False, "status": "success"})
            mqtt.notify_mqtt(dict(mqtt.DEFAULTS), {"dry_run": False, "status": "success"})
            mqtt.notify_mqtt(dict(mqtt.DEFAULTS), {"dry_run": True, "status": "success"})
        launch.assert_not_called()

    def test_failures_publish_for_delete_and_dry_run_when_success_reports_are_disabled(self):
        mqtt_config = dict(mqtt.DEFAULTS, host="localhost", topic="status")
        for command in ("delete", "dry-run"):
            with self.subTest(command=command), patch.object(
                mqtt, "_run_publisher", return_value=Mock(returncode=0)
            ) as launch:
                report = mqtt.build_mqtt_report(
                    arguments(command=command), "0.0.14", 1, RuntimeError("failed")
                )
                mqtt.notify_mqtt(mqtt_config, report)
                launch.assert_called_once()

    def test_worker_input_and_timeout(self):
        mqtt_config = dict(
            mqtt.DEFAULTS, host="localhost", topic="status", username="u", password="secret", on_success=True
        )
        report = mqtt.build_mqtt_report(arguments(), "0.0.1", 0)
        with patch.object(mqtt, "_run_publisher", return_value=Mock(returncode=0)) as launch:
            mqtt.notify_mqtt(mqtt_config, report)
        call = launch.call_args
        self.assertNotIn("secret", " ".join(call.args[0]))
        self.assertEqual(json.loads(call.kwargs["input"])["report"], report)
        self.assertEqual(call.kwargs["timeout"], 15)

    def test_success_requires_same_explicit_opt_in_for_delete_and_dry_run(self):
        mqtt_config = dict(mqtt.DEFAULTS, host="localhost", topic="status", on_success=True)
        for command in ("delete", "dry-run"):
            with self.subTest(command=command), patch.object(
                mqtt, "_run_publisher", return_value=Mock(returncode=0)
            ) as launch:
                report = mqtt.build_mqtt_report(arguments(command=command), "0.0.14", 0)
                mqtt.notify_mqtt(mqtt_config, report)
                launch.assert_called_once()
                self.assertEqual(
                    json.loads(launch.call_args.kwargs["input"])["report"]["dry_run"],
                    command == "dry-run",
                )

    def test_delivery_failure_is_logged_and_secret_not_echoed(self):
        logger = Mock()
        with patch.object(mqtt, "_run_publisher", return_value=Mock(returncode=1, stderr="secret")):
            mqtt.notify_mqtt(dict(mqtt.DEFAULTS), {"dry_run": False}, logger)
        self.assertIn("MQTT notification failed", logger.error.call_args.args[0])
        self.assertNotIn("secret", logger.error.call_args.args[0])

    def test_timeout_is_nonfatal(self):
        logger = Mock()
        with patch.object(mqtt, "_run_publisher", side_effect=subprocess.TimeoutExpired("worker", 1)):
            mqtt.notify_mqtt(dict(mqtt.DEFAULTS), {"dry_run": False}, logger)
        self.assertIn("timed out", logger.error.call_args.args[0])

    def test_timeout_kills_publisher_process_group(self):
        # Simulate the frozen bootloader: the launcher exits while its child keeps
        # the inherited output pipes open. Timeout must kill the remaining child.
        script = (
            "import subprocess, sys; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])"
        )
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            mqtt._run_publisher([sys.executable, "-c", script], input="", timeout=0.5)
        self.assertLess(time.monotonic() - started, 4)

    def test_worker_tls_and_auth(self):
        single = Mock()
        publish = types.ModuleType("paho.mqtt.publish")
        publish.single = single
        mqtt_config = dict(
            mqtt.DEFAULTS,
            host="localhost",
            topic="status",
            tls=True,
            username="test",
            password="secret",
            ca_certs="ca.pem",
            certfile="client.pem",
            keyfile="client.key",
        )
        with patch.dict(sys.modules, {"paho.mqtt.publish": publish}), \
                patch.object(sys, "stdin", io.StringIO(json.dumps({"config": mqtt_config, "report": {"status": "success"}}))), \
                patch.object(mqtt.ssl, "create_default_context") as context:
            mqtt.publish_worker()
        context.assert_called_once_with(cafile="ca.pem")
        context.return_value.load_cert_chain.assert_called_once_with("client.pem", "client.key")
        self.assertFalse(single.call_args.kwargs["retain"])
        self.assertEqual(single.call_args.kwargs["auth"]["password"], "secret")


class FrozenBuildTests(unittest.TestCase):
    def test_frozen_runtime_paths_use_real_executable_directory(self):
        with patch.object(app.sys, "frozen", True, create=True), \
                patch.object(app.sys, "executable", "/opt/cleanup/CleanUpInSyncoidSnapshots"):
            self.assertEqual(app.application_base_dir(), "/opt/cleanup")
            self.assertEqual(app.script_base_name(), "CleanUpInSyncoidSnapshots")

    def test_frozen_mqtt_worker_relaunches_same_executable_with_private_marker(self):
        mqtt_config = dict(
            mqtt.DEFAULTS, host="localhost", topic="status", on_success=True
        )
        report = mqtt.build_mqtt_report(arguments(), "0.0.14", 0)
        with patch.object(mqtt.sys, "frozen", True, create=True), \
                patch.object(mqtt.sys, "executable", "/opt/cleanup/CleanUpInSyncoidSnapshots"), \
                patch.object(mqtt, "_run_publisher", return_value=Mock(returncode=0)) as launch:
            mqtt.notify_mqtt(mqtt_config, report)
        call = launch.call_args
        self.assertEqual(call.args[0], ["/opt/cleanup/CleanUpInSyncoidSnapshots"])
        self.assertEqual(call.kwargs["env"]["CLEANUP_SYNCOID_INTERNAL_MQTT_WORKER"], "1")
        self.assertEqual(json.loads(call.kwargs["input"])["report"], report)
        self.assertNotIn("password", " ".join(call.args[0]).lower())

    def test_internal_frozen_worker_bypasses_public_cli_parser(self):
        with patch.dict(
            app.os.environ, {"CLEANUP_SYNCOID_INTERNAL_MQTT_WORKER": "1"}, clear=False
        ), patch.object(app, "publish_worker") as worker, patch.object(
            app, "load_config"
        ) as load_config:
            app.main()
        worker.assert_called_once_with()
        load_config.assert_not_called()

    def test_pyinstaller_build_files_bundle_runtime_dependencies(self):
        requirements = (ROOT / "dependencies.txt").read_text(encoding="utf-8")
        self.assertIn("-r dependencies.txt", (ROOT / "requirements-build.txt").read_text(encoding="utf-8"))
        spec = (ROOT / "CleanUpInSyncoidSnapshots.spec").read_text(encoding="utf-8")
        build_script = (ROOT / "build-pyinstaller.sh").read_text(encoding="utf-8")
        self.assertIn("-r requirements-mqtt.txt", requirements)
        self.assertIn("tomli>=2,<3", requirements)
        self.assertIn("pyinstaller", requirements.lower())
        self.assertIn('collect_submodules("paho")', spec)
        self.assertIn('collect_submodules("tomli")', spec)
        self.assertIn('rm -rf "$VENV_DIR" build "$DIST_DIR"', build_script)
        self.assertIn('mkdir -p "$DIST_DIR"', build_script)
        self.assertIn('"$VENV_DIR/bin/python" -m pip install -r dependencies.txt', build_script)
        self.assertNotIn("pip install --upgrade pip", build_script)
        self.assertIn('--distpath "$DIST_DIR"', build_script)
        self.assertIn('--workpath "$PROJECT_DIR/build"', build_script)
        self.assertIn('CleanUpInSyncoidSnapshots.spec', build_script)
        self.assertIn('DIST_EXE="$DIST_DIR/CleanUpInSyncoidSnapshots"', build_script)
        self.assertIn("mapfile -d '' DIST_ENTRIES", build_script)
        self.assertIn('"${#DIST_ENTRIES[@]}" -ne 1', build_script)
        self.assertIn('"${DIST_ENTRIES[0]}" != "$DIST_EXE"', build_script)
        self.assertIn('! -f "$DIST_EXE"', build_script)
        self.assertIn('! -x "$DIST_EXE"', build_script)
        self.assertIn('"$DIST_EXE" --version', build_script)
        self.assertIn('"$DIST_EXE" --help', build_script)
        self.assertNotIn("bin/CleanUpInSyncoidSnapshots", build_script)



class BlueprintTests(unittest.TestCase):
    def setUp(self):
        self.path = ROOT / "examples" / "CleanUpInSyncoidSnapshots-mqtt-persistent-notification.yaml"
        self.text = self.path.read_text(encoding="utf-8")

    def test_blueprint_is_receive_only_mqtt_reporter(self):
        self.assertIn("domain: automation", self.text)
        self.assertIn("trigger: mqtt", self.text)
        self.assertIn("topic: !input mqtt_topic", self.text)
        self.assertIn("persistent_notification.create", self.text)
        self.assertNotIn("mqtt.publish", self.text)
        self.assertNotIn("zfs destroy", self.text.lower())

    def test_blueprint_validates_cleanup_report_contract(self):
        for expected in (
            "CleanUpInSyncoidSnapshots",
            "get('status') in ['success', 'failure']",
            "get('warning', false)",
            "get('dry_run', false)",
            "get('dry_run_report') is mapping",
            "snapshots_would_delete",
            "log_files_would_delete",
            "get('exit_code', 'unknown')",
            "get('error', '')",
            "get('stderr', '')",
            "get('version', '')",
            "get('timestamp', '')",
        ):
            self.assertIn(expected, self.text)

    def test_blueprint_notification_controls_are_present(self):
        for expected in (
            "notify_success:",
            "notify_warning:",
            "notify_failure:",
            "notify_dry_run:",
            "replace_previous:",
            "notification_id:",
        ):
            self.assertIn(expected, self.text)


class LifecycleTests(unittest.TestCase):
    def invoke(self, command="delete", root=True, zfs_error=None, cleanup_error=None,
               mail_error=None, mqtt_enabled=True, mqtt_on_success=False, missing_input=False,
               mail_enabled=None, mail_on_success=None, datasets_text=None,
               continue_on_missing_dataset=True, continue_on_other_failures=True,
               report_title="NAS cleanup", real_mail=False):
        """Exercise actual config/CLI/lifecycle with harmless command and logger substitutes."""
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            folder = Path(directory)
            config_path = write_config(
                folder,
                command=command,
                mqtt_enabled=mqtt_enabled,
                mqtt_on_success=mqtt_on_success,
                mail_enabled=bool(mail_error) if mail_enabled is None else mail_enabled,
                mail_on_success=(bool(mail_error) if mail_on_success is None else mail_on_success),
                continue_on_missing_dataset=continue_on_missing_dataset,
                continue_on_other_failures=continue_on_other_failures,
                report_title=report_title,
            )
            if datasets_text is not None:
                (folder / "datasets.txt").write_text(datasets_text, encoding="utf-8")
            if missing_input:
                (folder / "datasets.txt").unlink()
            stack.enter_context(patch.object(sys, "argv", ["cleanup", "-c", str(config_path)]))
            stack.enter_context(patch.object(app.os, "geteuid", return_value=0 if root else 1000, create=True))
            stack.enter_context(patch.object(app, "get_script_log_folder", return_value=directory))
            error_logger = logging.Logger("test-errors")
            error_logger.addHandler(logging.NullHandler())
            self.last_logger = Mock()
            stack.enter_context(patch.object(app, "setup_logger", return_value=(self.last_logger, error_logger, str(folder / "absent.err"))))
            command_mock = stack.enter_context(
                patch.object(app, "run_cmd", side_effect=zfs_error, return_value=Mock(stdout=""))
            )
            log_cleanup = stack.enter_context(patch.object(app, "delete_old_files", side_effect=cleanup_error))
            if cleanup_error is None:
                log_cleanup.return_value = {"groups_matched": 0, "groups_selected": 0, "files_selected": 0}
            self.last_send_mail = stack.enter_context(patch.object(app, "send_mail", return_value=(0, "")))
            self.last_mail = stack.enter_context(
                patch.object(app, "MailTo", wraps=app.MailTo) if real_mail else
                patch.object(app, "MailTo", side_effect=mail_error)
            )
            notify = stack.enter_context(patch.object(app, "notify_mqtt"))
            exception = None
            try:
                app.main()
            except (Exception, SystemExit, KeyboardInterrupt) as exc:
                exception = exc
            return notify, command_mock, exception

    def test_named_run_reaches_mail_subject_body_and_mqtt(self):
        for command in ("delete", "dry-run"):
            for outcome in ("success", "failure", "not-root"):
                with self.subTest(command=command, outcome=outcome):
                    failure = app.CommandError(["zfs", "list"], 2, "", "unavailable")
                    notify, commands, error = self.invoke(
                        command=command, root=outcome != "not-root",
                        zfs_error=failure if outcome == "failure" else None,
                        mail_enabled=True, mail_on_success=True, mqtt_on_success=True,
                        report_title="NAS nightly cleanup", real_mail=True,
                    )
                    if outcome == "success":
                        self.assertIsNone(error)
                    else:
                        self.assertIsInstance(error, SystemExit)
                    if outcome == "not-root":
                        commands.assert_not_called()
                        status_text = "FAILED - not run as root"
                    else:
                        mode = "DRY-RUN " if command == "dry-run" else ""
                        status = "SUCCESS" if outcome == "success" else "FAILED"
                        attachment = "report/logs" if command == "dry-run" else "logs"
                        status_text = f"{mode}{status} - {attachment} attached"
                    self.last_send_mail.assert_called_once()
                    subject, body, recipient, _attachments = self.last_send_mail.call_args.args
                    self.assertEqual(subject, f"[NAS nightly cleanup] Syncoid cleanup {status_text}")
                    self.assertIn("Title: NAS nightly cleanup", body)
                    self.assertIn("After replication", body)
                    self.assertEqual(recipient, "nobody@example.invalid")
                    report = notify.call_args.args[1]
                    self.assertEqual(report["title"], "NAS nightly cleanup")
                    self.assertEqual(report["name"], report["title"])
                    self.assertEqual(report["job"], "cleanup")

    def test_blank_run_name_preserves_email_subject_and_mqtt_fallback(self):
        notify, _, error = self.invoke(
            mail_enabled=True, mail_on_success=True, mqtt_on_success=True,
            report_title="   ", real_mail=True,
        )
        self.assertIsNone(error)
        self.assertEqual(self.last_send_mail.call_args.args[0], "Syncoid cleanup SUCCESS - logs attached")
        self.assertEqual(notify.call_args.args[1]["title"], "CleanUpInSyncoidSnapshots")

    def test_multiline_run_name_is_single_line_in_subject_only(self):
        title = "  NAS\r\nnightly\t cleanup  "
        notify, _, error = self.invoke(
            mail_enabled=True, mail_on_success=True, mqtt_on_success=True,
            report_title=title, real_mail=True,
        )
        self.assertIsNone(error)
        subject, body, *_ = self.last_send_mail.call_args.args
        self.assertEqual(subject, "[NAS nightly cleanup] Syncoid cleanup SUCCESS - logs attached")
        self.assertIn("Title: " + title.strip(), body)
        self.assertEqual(notify.call_args.args[1]["title"], title.strip())

    def test_success_final_report(self):
        notify, command, error = self.invoke(mqtt_on_success=True)
        self.assertIsNone(error)
        self.assertEqual(command.call_count, 1)
        self.assertEqual(notify.call_args.args[1]["status"], "success")

    def test_dry_run_final_report_contains_zero_destructive_actions(self):
        notify, _, error = self.invoke(command="dry-run", mqtt_on_success=True)
        self.assertIsNone(error)
        report = notify.call_args.args[1]
        self.assertEqual(report["status"], "success")
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["dry_run_report"]["snapshots_would_delete"], 0)
        self.assertEqual(report["dry_run_report"]["datasets_configured"], 1)
        self.assertEqual(report["dry_run_report"]["datasets_completed"], 1)
        self.assertTrue(report["dry_run_report"]["log_retention_evaluated"])
        self.assertEqual(report["dry_run_report"]["log_files_would_delete"], 0)

    def test_success_mail_is_suppressed_for_delete_and_dry_run_by_default(self):
        for command in ("delete", "dry-run"):
            with self.subTest(command=command):
                _, _, error = self.invoke(
                    command=command, mail_enabled=True, mail_on_success=False, mqtt_enabled=False
                )
                self.assertIsNone(error)
                self.last_mail.assert_not_called()

    def test_mail_success_suppression_message_is_logged_for_delete_and_dry_run(self):
        expected = "Success mail report suppressed by mail.on_success=false."
        for command in ("delete", "dry-run"):
            with self.subTest(command=command):
                _, _, error = self.invoke(
                    command=command, mail_enabled=True, mail_on_success=False, mqtt_enabled=False
                )
                self.assertIsNone(error)
                self.last_logger.info.assert_any_call(expected)

    def test_success_dry_run_suppresses_both_mail_and_mqtt_when_on_success_is_false(self):
        notify, _, error = self.invoke(
            command="dry-run",
            mail_enabled=True,
            mail_on_success=False,
            mqtt_enabled=True,
            mqtt_on_success=False,
        )
        self.assertIsNone(error)
        self.last_mail.assert_not_called()
        notify.assert_not_called()

    def test_failed_dry_run_still_sends_both_channels_when_on_success_is_false(self):
        failure = app.CommandError(["zfs", "list"], 2, "", "unavailable")
        notify, _, error = self.invoke(
            command="dry-run",
            zfs_error=failure,
            mail_enabled=True,
            mail_on_success=False,
            mqtt_enabled=True,
            mqtt_on_success=False,
        )
        self.assertIsInstance(error, SystemExit)
        self.last_mail.assert_called_once()
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[1]["status"], "failure")

    def test_dry_run_success_mail_requires_on_success_and_uses_report_subject(self):
        _, _, error = self.invoke(
            command="dry-run", mail_enabled=True, mail_on_success=True, mqtt_enabled=False
        )
        self.assertIsNone(error)
        self.last_mail.assert_called_once()
        self.assertIn("DRY-RUN SUCCESS", self.last_mail.call_args.kwargs["subject"])
        self.assertIn("dry-run report", self.last_mail.call_args.kwargs["intro"].lower())

    def test_dry_run_failure_mail_ignores_on_success_setting(self):
        failure = app.CommandError(["zfs", "list"], 2, "", "unavailable")
        _, _, error = self.invoke(
            command="dry-run", zfs_error=failure, mail_enabled=True, mail_on_success=False, mqtt_enabled=False
        )
        self.assertIsInstance(error, SystemExit)
        self.last_mail.assert_called_once()
        self.assertIn("DRY-RUN FAILED", self.last_mail.call_args.kwargs["subject"])

    def test_original_mode_needs_no_mqtt(self):
        notify, command, error = self.invoke(mqtt_enabled=False)
        self.assertIsNone(error)
        notify.assert_not_called()
        self.assertEqual(command.call_count, 1)

    def test_root_rejection_reports_failure(self):
        notify, command, error = self.invoke(root=False)
        self.assertIsInstance(error, SystemExit)
        self.assertEqual(error.code, 1)
        command.assert_not_called()
        report = notify.call_args.args[1]
        self.assertEqual(report["status"], "failure")
        self.assertIn("root", report["error"])

    def test_command_failure_reports_stderr(self):
        failure = app.CommandError(["zfs", "list"], 2, "", "unavailable")
        notify, _, error = self.invoke(zfs_error=failure)
        self.assertIsInstance(error, SystemExit)
        self.assertEqual(error.code, 1)
        report = notify.call_args.args[1]
        self.assertIn("Other ZFS failure(s): tank/data (rc=2)", report["error"])
        self.assertIn("unavailable", report["stderr"])

    def test_missing_input_reports_failure_before_zfs(self):
        notify, command, error = self.invoke(missing_input=True)
        self.assertIsInstance(error, FileNotFoundError)
        command.assert_not_called()
        self.assertEqual(notify.call_args.args[1]["status"], "failure")

    def test_missing_dataset_continues_then_reports_failure_and_failed_mail(self):
        def zfs_result(cmd, **_kwargs):
            dataset = cmd[-1]
            if dataset == "tank/missing":
                raise app.CommandError(
                    cmd,
                    1,
                    "",
                    "cannot open 'tank/missing': dataset does not exist",
                )
            return Mock(stdout="")

        notify, command, error = self.invoke(
            zfs_error=zfs_result,
            mail_enabled=True,
            datasets_text="tank/missing\ntank/one\ntank/two\n",
        )
        self.assertIsInstance(error, SystemExit)
        self.assertEqual(error.code, 1)
        self.assertEqual(command.call_count, 3)
        self.assertEqual([call.args[0][-1] for call in command.call_args_list], [
            "tank/missing", "tank/one", "tank/two"
        ])

        report = notify.call_args.args[1]
        self.assertEqual(report["status"], "failure")
        self.assertEqual(report["exit_code"], 1)
        self.assertIn("Missing ZFS dataset(s): tank/missing", report["error"])
        self.assertIn("dataset does not exist", report["stderr"])

        self.last_mail.assert_called_once()
        mail_call = self.last_mail.call_args.kwargs
        self.assertIn("FAILED", mail_call["subject"])
        self.assertIn("Missing ZFS dataset(s): tank/missing", mail_call["intro"])
        self.assertIn("continuation option was enabled", mail_call["intro"])

    def test_missing_dataset_stops_when_continuation_is_disabled(self):
        def zfs_result(cmd, **_kwargs):
            if cmd[-1] == "tank/missing":
                raise app.CommandError(cmd, 1, "", "cannot open 'tank/missing': dataset does not exist")
            return Mock(stdout="")

        notify, command, error = self.invoke(
            zfs_error=zfs_result,
            datasets_text="tank/missing\ntank/one\ntank/two\n",
            continue_on_missing_dataset=False,
            mail_enabled=True,
        )
        self.assertIsInstance(error, app.DatasetFailuresError)
        self.assertEqual(command.call_count, 1)
        self.assertIn("Missing ZFS dataset(s): tank/missing", str(error))
        self.assertEqual(notify.call_args.args[1]["status"], "failure")
        self.last_mail.assert_called_once()
        self.assertIn("FAILED", self.last_mail.call_args.kwargs["subject"])

    def test_other_zfs_failure_continues_by_default_then_reports_failure(self):
        def zfs_result(cmd, **_kwargs):
            if cmd[-1] == "tank/denied":
                raise app.CommandError(cmd, 1, "", "cannot open 'tank/denied': permission denied")
            return Mock(stdout="")

        notify, command, error = self.invoke(
            zfs_error=zfs_result,
            datasets_text="tank/denied\ntank/one\ntank/two\n",
            mail_enabled=True,
        )
        self.assertIsInstance(error, SystemExit)
        self.assertEqual(error.code, 1)
        self.assertEqual(command.call_count, 3)
        report = notify.call_args.args[1]
        self.assertEqual(report["status"], "failure")
        self.assertIn("Other ZFS failure(s): tank/denied (rc=1)", report["error"])
        self.assertIn("permission denied", report["stderr"])
        self.last_mail.assert_called_once()
        self.assertIn("Other ZFS failure(s): tank/denied", self.last_mail.call_args.kwargs["intro"])

    def test_destroy_failure_continues_to_next_dataset_by_default(self):
        old_snap = "tank/bad@syncoid_host_2020-01-01:00:00:00-GMT+00:00"
        new_snap = "tank/bad@syncoid_host_2021-01-01:00:00:00-GMT+00:00"

        def zfs_result(cmd, **_kwargs):
            if cmd[:2] == ["zfs", "list"] and cmd[-1] == "tank/bad":
                return Mock(stdout=f"{old_snap}\n{new_snap}\n")
            if cmd[:2] == ["zfs", "destroy"]:
                raise app.CommandError(cmd, 5, "", "cannot destroy snapshot: dataset is busy")
            return Mock(stdout="")

        notify, command, error = self.invoke(
            zfs_error=zfs_result,
            datasets_text="tank/bad\ntank/good\n",
        )
        self.assertIsInstance(error, SystemExit)
        self.assertEqual(error.code, 1)
        self.assertTrue(any(call.args[0][:2] == ["zfs", "destroy"] for call in command.call_args_list))
        self.assertEqual(command.call_args_list[-1].args[0][-1], "tank/good")
        report = notify.call_args.args[1]
        self.assertIn("Other ZFS failure(s): tank/bad (rc=5)", report["error"])
        self.assertIn("dataset is busy", report["stderr"])

    def test_other_zfs_failure_stops_when_continuation_is_disabled(self):
        def zfs_result(cmd, **_kwargs):
            if cmd[-1] == "tank/denied":
                raise app.CommandError(cmd, 1, "", "cannot open 'tank/denied': permission denied")
            return Mock(stdout="")

        notify, command, error = self.invoke(
            zfs_error=zfs_result,
            datasets_text="tank/denied\ntank/one\ntank/two\n",
            continue_on_other_failures=False,
        )
        self.assertIsInstance(error, app.DatasetFailuresError)
        self.assertEqual(command.call_count, 1)
        report = notify.call_args.args[1]
        self.assertEqual(report["status"], "failure")
        self.assertIn("permission denied", report["stderr"])

    def test_mixed_continued_failures_are_combined_in_final_report(self):
        def zfs_result(cmd, **_kwargs):
            dataset = cmd[-1]
            if dataset == "tank/missing":
                raise app.CommandError(cmd, 1, "", "cannot open 'tank/missing': dataset does not exist")
            if dataset == "tank/denied":
                raise app.CommandError(cmd, 2, "", "cannot open 'tank/denied': permission denied")
            return Mock(stdout="")

        notify, command, error = self.invoke(
            zfs_error=zfs_result,
            datasets_text="tank/missing\ntank/denied\ntank/good\n",
        )
        self.assertIsInstance(error, SystemExit)
        self.assertEqual(error.code, 1)
        self.assertEqual(command.call_count, 3)
        report = notify.call_args.args[1]
        self.assertIn("Missing ZFS dataset(s): tank/missing", report["error"])
        self.assertIn("Other ZFS failure(s): tank/denied (rc=2)", report["error"])
        self.assertIn("dataset does not exist", report["stderr"])
        self.assertIn("permission denied", report["stderr"])

    def test_finalization_failure_cannot_report_success(self):
        notify, _, error = self.invoke(cleanup_error=OSError("log cleanup failed"))
        self.assertIsInstance(error, OSError)
        self.assertEqual(notify.call_args.args[1]["status"], "failure")

    def test_dry_run_log_preview_failure_reports_failure_and_failure_mail(self):
        notify, _, error = self.invoke(
            command="dry-run",
            cleanup_error=OSError("log preview failed"),
            mail_enabled=True,
            mail_on_success=False,
            mqtt_enabled=True,
        )
        self.assertIsInstance(error, OSError)
        self.assertEqual(notify.call_args.args[1]["status"], "failure")
        self.assertFalse(notify.call_args.args[1]["dry_run_report"]["log_retention_evaluated"])
        self.last_mail.assert_called_once()
        self.assertIn("DRY-RUN FAILED", self.last_mail.call_args.kwargs["subject"])

    def test_mail_warning_is_nonfatal(self):
        notify, _, error = self.invoke(
            mail_error=OSError("mail unavailable"), mqtt_on_success=True
        )
        self.assertIsNone(error)
        report = notify.call_args.args[1]
        self.assertEqual(report["status"], "success")
        self.assertTrue(report["warning"])

    def test_interrupt_is_never_success(self):
        notify, _, error = self.invoke(zfs_error=KeyboardInterrupt())
        self.assertIsInstance(error, KeyboardInterrupt)
        self.assertEqual(notify.call_args.args[1]["exit_code"], 130)
        self.assertEqual(notify.call_args.args[1]["status"], "failure")

    def test_invalid_config_stops_before_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.toml"
            path.write_text('''[cleanup]\ncommand="delete"\ndatasets_file="d"\nsyncoid_hosts_file="h"\n[mqtt]\nenabled=true\n''', encoding="utf-8")
            with patch.object(sys, "argv", ["cleanup", "-c", str(path)]), \
                    patch.object(sys, "stderr", io.StringIO()), \
                    patch.object(app, "run_cleanup") as cleanup, self.assertRaises(SystemExit) as caught:
                app.main()
            self.assertEqual(caught.exception.code, 2)
            cleanup.assert_not_called()


class LoggingLocationTests(unittest.TestCase):
    def test_logs_are_created_beside_actual_script_without_tmp_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            script_dir = Path(directory) / "scripts"
            script_dir.mkdir()
            fake_script = script_dir / "CleanUpInSyncoidSnapshots.py"
            fake_script.write_text("# test\n", encoding="utf-8")
            launcher_dir = Path(directory) / "bin"
            launcher_dir.mkdir()
            launcher = launcher_dir / "cleanup"
            launcher.symlink_to(fake_script)

            with patch.object(app, "__file__", str(launcher)):
                log_folder = Path(app.get_script_log_folder())
                logger, error_logger, err_path = app.setup_logger(
                    str(log_folder), "2026-09-16_17_00_00", "cleanup"
                )
                logger.info("normal log test")
                error_logger.error("error log test")

                for current_logger in (logger, error_logger):
                    for handler in list(current_logger.handlers):
                        handler.close()
                        current_logger.removeHandler(handler)

            self.assertEqual(log_folder, script_dir / "logs")
            self.assertTrue(log_folder.is_dir())
            self.assertEqual(Path(err_path).parent, log_folder)
            self.assertTrue((log_folder / "cleanup-Date-2026-09-16_17_00_00.log").is_file())
            self.assertTrue((log_folder / "cleanup-Date-2026-09-16_17_00_00.err").is_file())


class RetentionTests(unittest.TestCase):
    def prune(self, names, older_than=None, retain_count=0, dry_run=False):
        with patch.object(app, "run_cmd", return_value=Mock(stdout="\n".join(names))) as command:
            app.delete_syncoid_snapshots(Mock(), Mock(), "tank/data", ["host"], older_than, retain_count, dry_run)
        return [call.args[0] for call in command.call_args_list]

    def test_matching_count_and_dry_run(self):
        old = "tank/data@syncoid_host_2020-01-01:00:00:00-GMT00:00"
        new = "tank/data@syncoid_host_2021-01-01:00:00:00-GMT00:00"
        ignored = "tank/data@syncoid_other_2019-01-01:00:00:00-GMT00:00"
        self.assertEqual(self.prune([old, new, ignored], retain_count=1)[1:], [["zfs", "destroy", old]])
        self.assertEqual(len(self.prune([old, new], dry_run=True)), 1)

    def test_dry_run_returns_counts_for_final_report_without_destroy(self):
        old = "tank/data@syncoid_host_2020-01-01:00:00:00-GMT00:00"
        new = "tank/data@syncoid_host_2021-01-01:00:00:00-GMT00:00"
        logger = Mock()
        with patch.object(app, "run_cmd", return_value=Mock(stdout=f"{old}\n{new}\n")) as command:
            report = app.delete_syncoid_snapshots(
                logger, Mock(), "tank/data", ["host"], None, 1, True
            )
        self.assertEqual(report, {"dataset": "tank/data", "matched": 2, "selected": 1})
        self.assertEqual(command.call_count, 1)
        self.assertTrue(any("Would delete syncoid snapshot" in call.args[0] for call in logger.info.call_args_list))

    def test_original_no_retention_behavior_is_preserved(self):
        old = "tank/data@syncoid_host_2020-01-01:00:00:00-GMT00:00"
        self.assertEqual(self.prune([old])[1:], [["zfs", "destroy", old]])

    def test_age_and_count_work_together(self):
        names = [f"tank/data@syncoid_host_{year}-01-01:00:00:00-GMT00:00" for year in (2020, 2021, 2099)]
        self.assertEqual(self.prune(names, app.parse_older_than("7d"), 2)[1:], [["zfs", "destroy", names[0]]])

    def test_log_dry_run_and_group_retention(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            old = [folder / f"cleanup-Date-2020-01-01_00_00_00.{ext}" for ext in ("log", "err")]
            newest = folder / "cleanup-Date-2021-01-01_00_00_00.log"
            unrelated = folder / "other.log"
            for file in old + [newest, unrelated]:
                file.write_text("test", encoding="utf-8")
            report = app.delete_old_files(Mock(), Mock(), directory, "cleanup", None, 1, True)
            self.assertEqual(report["groups_selected"], 1)
            self.assertEqual(report["files_selected"], 2)
            self.assertTrue(all(file.exists() for file in old))
            app.delete_old_files(Mock(), Mock(), directory, "cleanup", None, 1, False)
            self.assertTrue(all(not file.exists() for file in old))
            self.assertTrue(newest.exists() and unrelated.exists())


def receive_packet(connection):
    """Read a complete MQTT packet from the loopback test client."""
    def read_exact(count):
        data = b""
        while len(data) < count:
            chunk = connection.recv(count - len(data))
            if not chunk:
                raise EOFError("client disconnected")
            data += chunk
        return data

    header = read_exact(1)[0]
    length, multiplier = 0, 1
    while True:
        byte = read_exact(1)[0]
        length += (byte & 127) * multiplier
        if not byte & 128:
            break
        multiplier *= 128
    return header, read_exact(length)


try:
    PAHO_AVAILABLE = importlib.util.find_spec("paho.mqtt") is not None
except ModuleNotFoundError:
    PAHO_AVAILABLE = False


@unittest.skipUnless(PAHO_AVAILABLE, "optional paho-mqtt dependency is not installed")
class BrokerIntegrationTests(unittest.TestCase):
    def exchange(self, qos=1, mode="success"):
        """Receive a real Paho publish locally, or simulate rejection/a stalled broker."""
        captured = {}
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)

        def serve():
            try:
                with listener, listener.accept()[0] as connection:
                    connection.settimeout(5)
                    captured["connect"] = receive_packet(connection)
                    if mode == "stall":
                        try:
                            captured["closed"] = connection.recv(1) == b""
                        except ConnectionResetError:
                            captured["closed"] = True
                        return
                    connection.sendall(b"\x20\x02\x00\x05" if mode == "reject" else b"\x20\x02\x00\x00")
                    if mode == "reject":
                        return
                    header, data = receive_packet(connection)
                    captured["retain"] = bool(header & 1)
                    captured["qos"] = (header >> 1) & 3
                    size = int.from_bytes(data[:2], "big")
                    captured["topic"] = data[2:2 + size].decode()
                    rest = data[2 + size:]
                    mid = rest[:2] if qos else b""
                    captured["report"] = json.loads(rest[2:] if qos else rest)
                    if qos == 1:
                        connection.sendall(b"\x40\x02" + mid)
                    elif qos == 2:
                        connection.sendall(b"\x50\x02" + mid)
                        receive_packet(connection)
                        connection.sendall(b"\x70\x02" + mid)
            except Exception as exc:
                captured["exception"] = exc

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        mqtt_config = dict(
            mqtt.DEFAULTS,
            host="127.0.0.1",
            topic="test/cleanup/status",
            port=listener.getsockname()[1],
            qos=qos,
            timeout=1 if mode == "stall" else 5,
            username="test-user",
            password="test-password",
            # Exercise real publishing: successful reports are opt-in by policy.
            on_success=True,
        )
        logger = Mock()
        report = mqtt.build_mqtt_report(arguments(), "0.0.1", 0)
        start = time.monotonic()
        mqtt.notify_mqtt(mqtt_config, report, logger)
        elapsed = time.monotonic() - start
        worker.join(6)
        self.assertFalse(worker.is_alive())
        self.assertNotIn("exception", captured, str(captured.get("exception")))
        return captured, logger, elapsed

    def test_real_qos_0_1_2_delivery(self):
        for qos in (0, 1, 2):
            with self.subTest(qos=qos):
                captured, logger, _ = self.exchange(qos)
                logger.error.assert_not_called()
                self.assertFalse(captured["retain"])
                self.assertEqual(captured["qos"], qos)
                self.assertEqual(captured["topic"], "test/cleanup/status")
                self.assertEqual(captured["report"]["status"], "success")
                self.assertNotIn("test-password", json.dumps(captured["report"]))

    def test_broker_rejection(self):
        _, logger, _ = self.exchange(mode="reject")
        logger.error.assert_called_once()

    def test_stalled_broker_is_killed_at_timeout(self):
        captured, logger, elapsed = self.exchange(mode="stall")
        self.assertTrue(captured["closed"])
        self.assertLess(elapsed, 4)
        self.assertIn("timed out", logger.error.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
