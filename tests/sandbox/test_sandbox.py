"""Real-environment sandbox tests for CleanUpInSyncoidSnapshots (see README.md).

Runs the application as root against a real file-backed ZFS pool, real Syncoid,
the real GNU mailutils ``mail`` delivering to a local SMTP sink, and a real local
MQTT broker with password authentication. Everything listens on 127.0.0.1 and lives
in the sandbox directory created by ``sandbox_setup.sh``.

Skipped unless CLEANUP_SANDBOX=1, CLEANUP_SANDBOX_DIR names a ready sandbox and the
process is root. CLEANUP_SANDBOX_TARGET selects ``source`` (default), ``frozen`` or
``baseline`` (an older copy; informational). This folder has no ``__init__.py``, so
``python3 -m unittest discover -s tests`` never collects it.
"""

import datetime
import email
import email.policy
import hashlib
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

ENABLED = os.environ.get("CLEANUP_SANDBOX") == "1"
SANDBOX = Path(os.environ.get("CLEANUP_SANDBOX_DIR", "/nonexistent-cleanup-sandbox"))
TARGET = os.environ.get("CLEANUP_SANDBOX_TARGET", "source")
HERE = Path(__file__).resolve().parent


def read_state():
    state = {}
    path = SANDBOX / "state.env"
    if path.is_file():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep:
                state[key] = value
    return state


STATE = read_state()
READY = ENABLED and os.geteuid() == 0 and STATE.get("READY") == "1"
SKIP_REASON = "sandbox not enabled (set CLEANUP_SANDBOX=1 and run tests/sandbox/run_sandbox.sh as root)"
POOL = STATE.get("POOL", "")
SECRET = (SANDBOX / "mqtt-password").read_text().strip() if READY else ""
HOST = socket.gethostname()
SERVICES = {}


def app_dir() -> Path:
    return SANDBOX / {"source": "app source", "frozen": "app frozen", "baseline": "app baseline"}[TARGET]


def app_command():
    if TARGET == "frozen":
        return [str(app_dir() / "CleanUpInSyncoidSnapshots")]
    return [str(SANDBOX / "venv" / "bin" / "python"), "-B", str(app_dir() / "CleanUpInSyncoidSnapshots.py")]


def run(cmd, check=True, **kwargs):
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if check and result.returncode != 0:
        raise AssertionError(f"command failed ({result.returncode}): {cmd}\n{result.stderr}")
    return result


def zfs(*args, check=True):
    return run(["zfs", *args], check=check)


def snapshots(dataset):
    out = zfs("list", "-H", "-t", "snapshot", "-o", "name", "-d", "1", dataset).stdout
    return {line.split("@", 1)[1] for line in out.splitlines() if line.strip()}


def stamp(when_utc: datetime.datetime, offset_minutes: int = 0) -> str:
    """Syncoid 2.3 format: local time plus GMT offset, no '+' for positive offsets."""
    local = when_utc + datetime.timedelta(minutes=offset_minutes)
    sign = "-" if offset_minutes < 0 else ""
    hours, minutes = divmod(abs(offset_minutes), 60)
    return f"{local:%Y-%m-%d:%H:%M:%S}-GMT{sign}{hours:02d}:{minutes:02d}"


def sha256_tree(root: Path):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def setUpModule():
    if not READY:
        return
    for stale in ("services.env",):
        (SANDBOX / stale).unlink(missing_ok=True)
    with open(SANDBOX / "services.log", "ab") as services_log:
        proc = subprocess.Popen(
            [str(SANDBOX / "venv" / "bin" / "python"), "-B", str(HERE / "sandbox_services.py"),
             str(SANDBOX), STATE["MQTT_USER"], str(SANDBOX / "mqtt-password")],
            stdout=subprocess.DEVNULL, stderr=services_log, start_new_session=True)
    (SANDBOX / "services.pid").write_text(str(proc.pid))
    deadline = time.monotonic() + 30
    while not (SANDBOX / "services.env").is_file():
        if proc.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("sandbox services did not start; see services.log")
        time.sleep(0.2)
    for line in (SANDBOX / "services.env").read_text().splitlines():
        key, _, value = line.partition("=")
        SERVICES[key] = int(value)
    SERVICES["proc"] = proc


def tearDownModule():
    proc = SERVICES.get("proc")
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            raise RuntimeError("sandbox services ignored SIGTERM and were killed")


class Collector:
    """Real MQTT subscriber (paho) recording messages under given topic filters."""

    def __init__(self, filters):
        import paho.mqtt.client as mqtt

        self.messages = []
        self.lock = threading.Lock()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.username_pw_set(STATE["MQTT_USER"], SECRET)
        connected = threading.Event()
        self.client.on_connect = lambda c, u, f, rc, p: ([c.subscribe(t, qos=1) for t in filters], connected.set())
        self.client.on_message = self._on_message
        self.client.connect("127.0.0.1", SERVICES["MQTT_PORT"])
        self.client.loop_start()
        if not connected.wait(10):
            raise AssertionError("test subscriber could not connect to the sandbox broker")
        time.sleep(0.5)

    def _on_message(self, client, userdata, msg):
        with self.lock:
            self.messages.append({"topic": msg.topic, "retain": bool(msg.retain),
                                  "payload": msg.payload.decode("utf-8", "replace")})

    def wait_for(self, predicate, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                found = [m for m in self.messages if predicate(m)]
            if found:
                return found
            time.sleep(0.1)
        return []

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()


@unittest.skipUnless(READY, SKIP_REASON)
class SandboxTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        token = secrets.token_hex(3)
        self.base = f"{POOL}/t{token}"
        zfs("create", "-p", self.base)
        self.addCleanup(self._destroy_base)
        self.work = SANDBOX / "work" / f"{self._testMethodName} {token}"
        self.work.mkdir(parents=True)
        self.logs = app_dir() / "logs"
        self.mail_dir = SANDBOX / "mail"
        self.now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)

    def _destroy_base(self):
        result = zfs("destroy", "-r", self.base, check=False)
        if result.returncode != 0:  # loud: unittest reports a cleanup error
            raise AssertionError(f"cleanup failed for {self.base}: {result.stderr}")

    # ---------------------------------------------------------------- helpers
    def dataset(self, name, files=0):
        full = f"{self.base}/{name}"
        zfs("create", "-p", full)
        mount = Path(zfs("get", "-H", "-o", "value", "mountpoint", full).stdout.strip())
        for index in range(files):
            (mount / f"file {index}.bin").write_bytes(os.urandom(256 * 1024 + index))
        return full, mount

    def snap(self, dataset, *names):
        for name in names:
            zfs("snapshot", f"{dataset}@{name}")

    def write_inputs(self, datasets, hosts, datasets_bytes=None, hosts_bytes=None):
        (self.work / "datasets").write_bytes(datasets_bytes if datasets_bytes is not None
                                             else ("\n".join(datasets) + "\n").encode())
        (self.work / "hosts").write_bytes(hosts_bytes if hosts_bytes is not None
                                          else ("\n".join(hosts) + "\n").encode())

    def config(self, command, *, older_than="7d", retain=2, prefix=None, mail=False, mqtt=None,
               continue_missing=True, datasets_file="datasets", name="config.toml",
               recipient="user@example.com"):
        prefix = prefix or f"sbx{secrets.token_hex(3)}"
        lines = ["[cleanup]", f'command = "{command}"', f'datasets_file = "{datasets_file}"',
                 'syncoid_hosts_file = "hosts"', f'older_than = "{older_than}"', f"retain_count = {retain}",
                 f"continue_on_missing_dataset = {str(continue_missing).lower()}",
                 "[logging]", f'prefix = "{prefix}"',
                 "[report]", 'title = "Sandbox cleanup"']
        if mail:
            lines += ["[mail]", "enabled = true", f"recipient = {json.dumps(recipient)}", "on_success = true"]
        if mqtt:
            lines += ["[mqtt]"] + [f"{k} = {json.dumps(v)}" for k, v in mqtt.items()]
        path = self.work / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        path.chmod(0o600)
        return path, prefix

    def mqtt_settings(self, **extra):
        token = secrets.token_hex(3)
        settings = {"broker_address": "127.0.0.1", "broker_port": SERVICES["MQTT_PORT"],
                    "mqtt_username": STATE["MQTT_USER"], "mqtt_password": SECRET,
                    "MQTT_JSON_Status": True, "SendMQTTOnSuccess": True,
                    "mqtt_json_topic": f"sandbox/{token}/status",
                    "LiveMQTTEnabled": True, "LiveTopicPrefix": f"sbx-live-{token}",
                    "LiveDiscoveryPrefix": f"sbx-ha-{token}", "LiveHeartbeatSeconds": 5,
                    "LiveNotifyStart": True}
        settings.update(extra)
        return settings

    def run_app(self, config, *, env=None, wrapper=(), allow_traceback=False, timeout=600):
        before = set(self.logs.glob("*")) if self.logs.exists() else set()
        mails_before = set(self.mail_dir.glob("*.eml")) if self.mail_dir.exists() else set()
        base_env = dict(os.environ)
        base_env["PATH"] = f"{SANDBOX / 'bin'}{os.pathsep}{base_env.get('PATH', '/usr/bin:/bin')}"
        if env is not None:
            base_env = env
        result = subprocess.run([*wrapper, *app_command(), "-c", str(config)], capture_output=True,
                                env=base_env, timeout=timeout, cwd="/")
        result.new_logs = sorted(set(self.logs.glob("*")) - before)
        time.sleep(0.3)
        result.new_mails = sorted(set(self.mail_dir.glob("*.eml")) - mails_before) if self.mail_dir.exists() else []
        self.assert_clean(result, allow_traceback)
        return result

    def assert_clean(self, result, allow_traceback=False):
        """Every run: no hidden tracebacks/logging errors and no secret anywhere."""
        texts = {"stdout": result.stdout, "stderr": result.stderr}
        texts.update({str(p.name): p.read_bytes() for p in result.new_logs})
        texts.update({str(p.name): p.read_bytes() for p in getattr(result, "new_mails", [])})
        for label, data in texts.items():
            self.assertNotIn(b"--- Logging error ---", data, label)
            if not allow_traceback:
                self.assertNotIn(b"Traceback (most recent call last)", data, label)
            if SECRET:
                self.assertNotIn(SECRET.encode(), data, f"MQTT password leaked into {label}")

    def log_text(self, result, ext):
        files = [p for p in result.new_logs if p.suffix == "." + ext]
        return "".join(p.read_text(errors="replace") for p in files)

    def mails(self, result):
        return [email.message_from_bytes(p.read_bytes(), policy=email.policy.default) for p in result.new_mails]

    # ------------------------------------------------------------------ tests
    def test_01_dry_run_then_delete_exact_selection_with_real_syncoid(self):
        data, data_mount = self.dataset("data", files=3)
        spaced, _ = self.dataset("data with spaces", files=1)
        child, _ = self.dataset("data/child")
        copy = f"{self.base}/copy"
        old = [datetime.datetime(2020, 1, day, 3, 0, 0) for day in range(1, 7)]
        for ds in (data, spaced, child):
            self.snap(ds, *[f"syncoid_hostA_{stamp(t)}" for t in old])
            self.snap(ds, f"syncoid_hostA_{stamp(self.now - datetime.timedelta(hours=1), 120)}",
                      f"syncoid_hostA_{stamp(self.now - datetime.timedelta(hours=2))}")
            self.snap(ds, *[f"syncoid_hostB_{stamp(t, -300)}" for t in old[:3]])
            self.snap(ds, f"syncoid_hostC_{stamp(old[0])}", "manual_2020-01-01",
                      "syncoid_hostA_2020-13-45:00:00:00-GMT00:00")
        # Real Syncoid replication creates a real-format sync snapshot on source and target.
        run(["syncoid", "--quiet", "--no-privilege-elevation", data, copy])
        real_sync = {s for s in snapshots(data) if s.startswith(f"syncoid_{HOST}_")}
        self.assertEqual(len(real_sync), 1)
        before = {ds: snapshots(ds) for ds in (data, spaced, child)}
        expected_deleted = ({f"syncoid_hostA_{stamp(t)}" for t in old}
                            | {f"syncoid_hostB_{stamp(old[0], -300)}"})
        self.write_inputs([data, spaced], ["hostA", "hostB", HOST])
        digest = sha256_tree(data_mount)

        cfg, _ = self.config("dry-run")
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({ds: snapshots(ds) for ds in (data, spaced, child)}, before)
        log = self.log_text(result, "log")
        would = {line.split("Would delete syncoid snapshot: ", 1)[1].strip()
                 for line in log.splitlines() if "Would delete syncoid snapshot: " in line}
        self.assertEqual(would, {f"{ds}@{s}" for ds in (data, spaced) for s in expected_deleted})
        self.assertIn(f"host={HOST} matched=1", log)  # real Syncoid timestamp parsed
        self.assertIn("bad syncoid timestamp", self.log_text(result, "err"))

        cfg, _ = self.config("delete")
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, result.stderr)
        for ds in (data, spaced):
            self.assertEqual(snapshots(ds), before[ds] - expected_deleted, ds)
        self.assertEqual(snapshots(child), before[child], "child dataset must never be touched")
        self.assertEqual(sha256_tree(data_mount), digest)
        # Newest sync snapshot was retained, so an incremental Syncoid run still works
        # and the replica matches the source byte for byte.
        (data_mount / "after cleanup.bin").write_bytes(os.urandom(4096))
        run(["syncoid", "--quiet", "--no-privilege-elevation", data, copy])
        copy_mount = Path(zfs("get", "-H", "-o", "value", "mountpoint", copy).stdout.strip())
        self.assertEqual(sha256_tree(copy_mount), sha256_tree(data_mount))

    def test_02_missing_dataset_real_message_continuation_and_failure_mail(self):
        ok, _ = self.dataset("ok")
        names = [f"syncoid_hostA_{stamp(datetime.datetime(2020, 1, d))}" for d in (1, 2)]
        self.snap(ok, *names)
        self.write_inputs([f"{self.base}/missing", ok], ["hostA"])
        cfg, prefix = self.config("delete", retain=0, mail=True)
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(snapshots(ok), set(), "continuation must still process the next dataset")
        err = self.log_text(result, "err")
        self.assertIn("dataset does not exist", err)  # exact OpenZFS diagnostic
        mails = self.mails(result)
        self.assertEqual(len(mails), 1, "exactly one failure mail expected")
        self.assertIn("[Sandbox cleanup] Syncoid cleanup FAILED", mails[0]["subject"])
        attached = {part.get_filename() for part in mails[0].iter_attachments()}
        own = {p.name for p in result.new_logs}
        self.assertTrue(attached and attached <= own, f"attachments {attached} not this run's {own}")
        self.assertIn("Mail was sent successfully", self.log_text(result, "log"))
        self.assertNotIn("may NOT have been sent", err, "a clean real send must not trigger the mail warning")

        self.snap(ok, *names)
        cfg, _ = self.config("delete", retain=0, continue_missing=False, name="stop.toml")
        # The configured stop ends through the existing fatal-error path, which (like 0.0.22)
        # lets Python print the traceback. Accept a traceback only for that expected error.
        result = self.run_app(cfg, allow_traceback=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"DatasetFailuresError: Missing ZFS dataset(s)", result.stderr)
        self.assertIn("Fatal error: Missing ZFS dataset(s)", self.log_text(result, "err"))
        self.assertEqual(snapshots(ok), set(names), "stop-on-missing must not touch later datasets")

    def test_03_bom_and_crlf_input_files(self):
        ds, _ = self.dataset("bom")
        names = [f"syncoid_hostA_{stamp(datetime.datetime(2020, 1, d))}" for d in (1, 2, 3)]
        self.snap(ds, *names)
        self.write_inputs(None, None, datasets_bytes=b"\xef\xbb\xbf" + ds.encode() + b"\r\n",
                          hosts_bytes=b"\xef\xbb\xbfhostA\r\n")
        cfg, _ = self.config("delete", retain=1)
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-2000:])
        self.assertEqual(snapshots(ds), {names[-1]})

    def test_04_cron_like_environment_short_path_no_tty_closed_stdin(self):
        ds, _ = self.dataset("cron")
        names = [f"syncoid_hostA_{stamp(datetime.datetime(2020, 1, d))}" for d in (1, 2)]
        self.snap(ds, *names)
        self.write_inputs([ds], ["hostA"])
        cfg, _ = self.config("delete", retain=0)
        env = {"PATH": "/usr/bin:/bin", "HOME": "/root", "SHELL": "/bin/sh", "LOGNAME": "root"}
        result = self.run_app(cfg, env=env, wrapper=("setsid", "--wait", "/bin/sh", "-c", 'exec "$@" <&-', "sh"))
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-2000:])
        self.assertEqual(snapshots(ds), set())

    @unittest.skipUnless(STATE.get("LATIN1_LOCALE"), "ISO-8859-1 locale not available")
    def test_05_non_utf8_locale_failure_still_mails(self):
        self.write_inputs([f"{self.base}/x"], ["hostA"])
        cfg, _ = self.config("delete", mail=True, datasets_file="datasets mangler æøå")
        env = dict(os.environ, LOCPATH=str(SANDBOX / "locale"), LC_ALL=STATE["LATIN1_LOCALE"],
                   PATH=f"{SANDBOX / 'bin'}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}")
        env.pop("PYTHONUTF8", None)
        result = self.run_app(cfg, env=env, allow_traceback=True)  # missing input: documented fatal path
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"FileNotFoundError", result.stderr)
        self.assertEqual(len(self.mails(result)), 1, "failure mail must be delivered under a Latin-1 locale")

    def test_06_mqtt_completion_live_retained_result_and_no_secret(self):
        ds, _ = self.dataset("mqtt")
        self.snap(ds, *[f"syncoid_hostA_{stamp(datetime.datetime(2020, 1, d))}" for d in range(1, 6)])
        self.write_inputs([ds], ["hostA"])
        # README recommendation: 5 s leaves room for the final publish on a busy host
        # (the 1 s default lost it in the 0.0.23 sandbox; that loss is now logged, see below).
        settings = self.mqtt_settings(LiveFinalWaitSeconds=5)
        live = settings["LiveTopicPrefix"]
        prefix = f"sbxmqtt{secrets.token_hex(3)}"  # same job + config path => same live device
        delivered = 0
        attempts = 3
        for attempt in range(attempts):
            self.snap(ds, f"syncoid_hostA_{stamp(datetime.datetime(2020, 2, attempt + 1))}")
            watcher = Collector([settings["mqtt_json_topic"], f"{live}/#"])
            cfg, _ = self.config("delete", retain=1, mqtt=settings, prefix=prefix, name="mqtt.toml")
            result = self.run_app(cfg)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-2000:])
            completion = watcher.wait_for(lambda m: m["topic"] == settings["mqtt_json_topic"])
            watcher.close()
            self.assertEqual(len(completion), 1, "one completion report expected")
            report = json.loads(completion[0]["payload"])
            self.assertEqual((report["status"], report["exit_code"], report["title"]), ("success", 0, "Sandbox cleanup"))
            # A fresh subscriber sees only retained messages: like HA after a restart.
            fresh = Collector([f"{live}/+/last_result", f"{settings['LiveDiscoveryPrefix']}/#"])
            time.sleep(2)
            fresh.close()
            results = [m for m in fresh.messages if m["topic"].endswith("/last_result")]
            discovery = [m for m in fresh.messages if m["topic"].endswith("/config")]
            self.assertEqual(len(discovery), 14)
            self.assertTrue(all(m["retain"] for m in results + discovery))
            if results and json.loads(results[-1]["payload"]).get("run_id") == report["run_id"]:
                delivered += 1
            self.assertNotIn("Live MQTT:", self.log_text(result, "log"), "no live-delivery warning expected")
        print(f"\n[{TARGET}] retained live last_result matched the run in {delivered}/{attempts} runs", file=sys.stderr)
        self.assertEqual(delivered, attempts, "final live result was not retained for every run")

        # A final wait far shorter than one worker start: the final update is cut off,
        # and the run must now say so instead of failing silently.
        short = self.mqtt_settings(LiveFinalWaitSeconds=0.05, MQTT_JSON_Status=False)
        cfg, _ = self.config("delete", retain=1, mqtt=short, name="short.toml")
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, "a lost live update must not change the job result")
        self.assertIn("WARNING - Live MQTT: the final live update was still being published", self.log_text(result, "log"))
        self.assertEqual(self.log_text(result, "err"), "", "the live warning must not mark the run as an error")

        # Wrong broker password: delivery fails, job result and exit code do not change.
        bad = self.mqtt_settings(mqtt_password="wrong-" + secrets.token_hex(4), LiveMQTTEnabled=False)
        cfg, _ = self.config("dry-run", mqtt=bad, name="bad.toml")
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0)
        self.assertIn("MQTT notification failed", self.log_text(result, "err"))

    def test_07_two_jobs_same_prefix_same_second_keep_separate_logs(self):
        ok, _ = self.dataset("ok")
        self.snap(ok, f"syncoid_hostA_{stamp(datetime.datetime(2020, 1, 1))}")
        (self.work / "a").mkdir()
        (self.work / "b").mkdir()
        (self.work / "a" / "datasets").write_text(ok + "\n")
        (self.work / "b" / "datasets").write_text(f"{self.base}/missing\n")
        for sub in ("a", "b"):
            (self.work / sub / "hosts").write_text("hostA\n")
        prefix = f"sbxsame{secrets.token_hex(2)}"
        cfgs = []
        for sub in ("a", "b"):
            path = self.work / sub / "config.toml"
            path.write_text(f'[cleanup]\ncommand = "dry-run"\ndatasets_file = "datasets"\n'
                            f'syncoid_hosts_file = "hosts"\n[logging]\nprefix = "{prefix}"\n'
                            '[mail]\nenabled = true\nrecipient = "user@example.com"\n')
            cfgs.append(path)
        env = dict(os.environ, PATH=f"{SANDBOX / 'bin'}{os.pathsep}{os.environ['PATH']}")
        time.sleep(1.05 - time.time() % 1)
        procs = [subprocess.Popen([*app_command(), "-c", str(c)], env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) for c in cfgs]
        codes = [p.wait(timeout=300) for p in procs]
        for proc in procs:
            proc.stdout.close()
            proc.stderr.close()
        self.assertEqual(codes, [0, 1])
        logs = sorted(p.name for p in self.logs.glob(f"{prefix}-Date-*.log"))
        errs = sorted(p for p in self.logs.glob(f"{prefix}-Date-*.err"))
        self.assertEqual(len(logs), 2, "each run must have its own log file")
        self.assertEqual(len(errs), 1, "only the failing run keeps a non-empty .err")
        self.assertIn("dataset does not exist", errs[0].read_text())

    def test_08_same_job_twice_concurrently_documents_no_run_lock(self):
        ds, _ = self.dataset("twice")
        names = [f"syncoid_hostA_{stamp(datetime.datetime(2020, 1, 1) + datetime.timedelta(hours=h))}" for h in range(40)]
        self.snap(ds, *names)
        self.write_inputs([ds], ["hostA"])
        cfg, _ = self.config("delete", retain=0)
        env = dict(os.environ, PATH=f"{SANDBOX / 'bin'}{os.pathsep}{os.environ['PATH']}")
        procs = [subprocess.Popen([*app_command(), "-c", str(cfg)], env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) for _ in range(2)]
        outputs = [p.communicate(timeout=600) for p in procs]
        codes = [p.returncode for p in procs]
        for out, err in outputs:
            self.assertNotIn(b"Traceback", out + err)
        left = len(snapshots(ds))
        # Observation only: there is no run lock, so overlapping runs race on the same
        # snapshots. A run that loses a race records a failed dataset and exits 1.
        print(f"\n[{TARGET}] overlapping identical runs exited with {codes}; {left} of 40 snapshots left",
              file=sys.stderr)
        self.assertTrue(set(codes) <= {0, 1})
        if left:
            self.assertIn(1, codes, "snapshots left behind must be reported as a failure")

    def test_09_killed_mid_delete_then_rerun_completes(self):
        ds, _ = self.dataset("killed")
        names = [f"syncoid_hostA_{stamp(datetime.datetime(2020, 1, 1) + datetime.timedelta(hours=h))}" for h in range(120)]
        self.snap(ds, *names)
        self.write_inputs([ds], ["hostA"])
        cfg, _ = self.config("delete", retain=0)
        env = dict(os.environ, PATH=f"{SANDBOX / 'bin'}{os.pathsep}{os.environ['PATH']}")
        proc = subprocess.Popen([*app_command(), "-c", str(cfg)], env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + 120
        while len(snapshots(ds)) > 110 and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        os.killpg(proc.pid, signal.SIGKILL)  # like power loss / OOM kill mid-run
        proc.wait(timeout=30)
        remaining = snapshots(ds)
        self.assertTrue(0 < len(remaining) < 120, len(remaining))
        self.assertTrue(remaining <= set(names), "a killed run must not leave unexpected snapshots")
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-2000:])
        self.assertEqual(snapshots(ds), set())


    def test_10_malformed_recipient_is_not_reported_as_sent(self):
        # Real GNU mailutils exits 0 for an address it cannot parse and sends nothing.
        ds, _ = self.dataset("mailcheck")
        self.write_inputs([ds], ["hostA"])
        cfg, _ = self.config("dry-run", mail=True, recipient="user@@example.com")
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, "a mail problem must not change the cleanup result")
        self.assertEqual(self.mails(result), [], "mailutils must not deliver to a malformed address")
        self.assertNotIn("Mail was sent successfully", self.log_text(result, "log"))
        err = self.log_text(result, "err")
        self.assertIn("may NOT have been sent", err)
        self.assertIn("Malformed email address", err)  # exact mailutils diagnostic, kept for the user

    def test_11_recursive_entry_prunes_each_descendant_separately(self):
        # Real tree: parent, nested children (one with spaces), a zvol, and a sibling that
        # is not under the recursive entry. Each gets two hostA snapshots plus one hostB.
        parent, parent_mount = self.dataset("rec", files=2)
        child, child_mount = self.dataset("rec/child data", files=2)
        grandchild, _ = self.dataset("rec/child data/grand")
        zvol = f"{parent}/vol"
        zfs("create", "-V", "8M", zvol)
        sibling, _ = self.dataset("sibling")
        old, new = stamp(self.now - datetime.timedelta(days=20)), stamp(self.now - datetime.timedelta(days=10))
        tree = [parent, child, grandchild, zvol]
        for ds in tree + [sibling]:
            self.snap(ds, f"syncoid_hostA_{old}", f"syncoid_hostA_{new}", f"syncoid_hostB_{old}")
        data_before = {**sha256_tree(parent_mount), **sha256_tree(child_mount)}
        # The explicit child line overlaps the recursive entry and must run only once.
        self.write_inputs([child, f"{parent} : -r"], ["hostA"])
        cfg, _ = self.config("dry-run", older_than="", retain=1)
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-2000:])
        log = self.log_text(result, "log")
        self.assertIn("Snapshots that WOULD be deleted: 4", log)
        for ds in tree:
            self.assertEqual(log.count(f"[{ds}] report: matched=2 would_delete=1"), 1, ds)
        cfg, _ = self.config("delete", older_than="", retain=1)
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-2000:])
        for ds in tree:
            self.assertEqual(snapshots(ds), {f"syncoid_hostA_{new}", f"syncoid_hostB_{old}"}, ds)
        self.assertEqual(len(snapshots(sibling)), 3, "a dataset outside the recursive entry is untouched")
        self.assertEqual({**sha256_tree(parent_mount), **sha256_tree(child_mount)}, data_before)

    def test_12_held_snapshot_is_skipped_with_warning_and_older_ones_pruned(self):
        # Real user hold on the newest sync snapshot of a zvol, like Syncoid --use-hold.
        parent, _ = self.dataset("held")
        zvol = f"{parent}/vm.block"
        zfs("create", "-V", "8M", zvol)
        days = [stamp(self.now - datetime.timedelta(days=d)) for d in (30, 20, 10)]
        names = [f"syncoid_hostA_{d}" for d in days]
        self.snap(zvol, *names)
        newest = f"{zvol}@{names[-1]}"
        tag = f"syncoid_sbx{secrets.token_hex(2)}"
        zfs("hold", tag, newest)
        # Registered after setUp's cleanup, so it runs first: release before destroy -r.
        self.addCleanup(lambda: zfs("release", tag, newest, check=False))
        self.write_inputs([f"{parent} : -r"], ["hostA"])
        cfg, _ = self.config("delete", older_than="", retain=0)
        result = self.run_app(cfg)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-2000:])
        self.assertEqual(snapshots(zvol), {names[-1]}, "older snapshots are pruned, the held one stays")
        log = self.log_text(result, "log")
        self.assertIn(f"Skipped held snapshot (ZFS refused to destroy it: it's being held): {newest}", log)
        self.assertIn("1 held snapshot(s) were skipped", log)
        self.assertEqual(self.log_text(result, "err"), "", "a held snapshot is not an error")
        self.assertIn(tag, zfs("holds", "-H", newest).stdout)


if __name__ == "__main__":
    unittest.main()
