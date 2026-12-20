# Real-environment sandbox

These tests run CleanUpInSyncoidSnapshots as root against real services instead of
mocks. **Use them only in a disposable VM or container.** They create a ZFS pool and
destroy snapshots inside it.

## Run

```bash
sudo CLEANUP_SANDBOX_CONFIRM=I-UNDERSTAND-THIS-CREATES-A-ZFS-POOL tests/sandbox/run_sandbox.sh
```

The runner sets up the sandbox, runs `test_sandbox.py` against the Python source and then
against `dist/CleanUpInSyncoidSnapshots` (if present), and always tears down, even
after a failure. Output is also saved to `/var/tmp/cleanup-syncoid-sandbox-report-<time>.txt`.
The exit status is nonzero if any test fails or teardown leaves anything behind.

Optional environment variables:

| Variable | Meaning |
| --- | --- |
| `CLEANUP_SANDBOX_DIR` | Sandbox directory (must not exist, must be outside the repository). Default `/var/tmp/cleanup syncoid sandbox <time>-<pid>`; the space is deliberate. |
| `CLEANUP_SANDBOX_REPORT` | Report file path. |
| `CLEANUP_SANDBOX_BASELINE_DIR` | An older project copy. Also runs an informational `baseline` target; its failures show which tests detect bugs fixed since then and do not fail the run. |

Requirements: root, OpenZFS (`zpool`, `zfs`), Syncoid, GNU mailutils `mail`,
`localedef` with `da_DK` locale sources, Python 3 with `venv`, and network access for
`pip` (amqtt, aiosmtpd, paho-mqtt, tomli are installed into the sandbox's own venv).

The normal suite (`python3 -m unittest discover -s tests`) never runs these tests: this
folder has no `__init__.py`, and `test_sandbox.py` skips itself unless
`CLEANUP_SANDBOX=1`, the process is root and a ready sandbox exists.

## What gets created

Everything lives in the sandbox directory, outside the repository:

- `images/disk0.img`: a 1 GiB sparse file, the only vdev of pool `cussbx_<random>`. The pool
  is created with `cachefile=none` (never auto-imported after reboot), mountpoint inside
  the sandbox directory, and the property `org.example:cleanup-sandbox=<random id>`.
- `venv/`: Python environment for the services and the source application.
- `locale/`: a private `da_DK.ISO-8859-1` locale (used through `LOCPATH`).
- `mqtt-password`: a generated broker password (mode 600). It is never printed; every
  test run asserts it is absent from output, logs and mails.
- `bin/mail`: wrapper that runs the real `mail` with `--no-config --mailer=smtp://127.0.0.1:<port>`.
- `app source/`, `app frozen/` (and `app baseline/`): private copies of the application;
  their `logs/` folders receive the application logs.
- While tests run: `sandbox_services.py` (an amqtt MQTT broker with password
  authentication and anonymous access refused, plus an aiosmtpd SMTP sink), both on
  127.0.0.1 only, and `mail/*.eml` (received messages).

`state.env` records ownership before anything is created, as plain `KEY=VALUE`
lines that are parsed, never executed.

## Teardown safety

`sandbox_teardown.sh SANDBOX_DIR` removes only what setup created:

1. Stops the recorded service process only if its command line contains the sandbox path.
2. Destroys the pool only if its owner property matches the recorded id **and** every vdev
   is a file under the sandbox's `images/` folder. Retries while the pool is busy.
3. Deletes the sandbox directory (`rm --one-file-system`) only once the pool is gone.

Every step runs even if an earlier one fails. Anything left behind is listed, and the exit
status is nonzero. Each test also destroys its own datasets and fails loudly if it cannot.

## What is covered

| Test | Real behaviour checked |
| --- | --- |
| `test_01` | Real Syncoid sync snapshot format parsed; dry-run changes nothing and lists exactly the expected snapshots; delete removes exactly that set (GMT offsets, several hosts, a dataset name with spaces, an invalid timestamp skipped); child datasets untouched; file SHA-256 unchanged; a later incremental Syncoid succeeds and the replica matches byte for byte. |
| `test_02` | Real OpenZFS `dataset does not exist` message; continue and stop settings; one real failure mail through SMTP with only this run's attachments, logged as sent with no mail warning. |
| `test_03` | BOM and CRLF in the dataset and hostname files. |
| `test_04` | Cron-like run: `PATH=/usr/bin:/bin`, minimal environment, no controlling terminal, stdin closed. |
| `test_05` | Real ISO-8859-1 locale with a non-ASCII input path: the failure mail is still delivered. |
| `test_06` | Real broker: completion JSON, 14 retained discovery configs, a retained live `last_result` matching each run's `run_id` (checked with a fresh subscriber, like Home Assistant after a restart), wrong password is nonfatal and its "MQTT notification failed" message stays in the `.err` file, the password never appears in output. |
| `test_07` | Two jobs with the same prefix started in the same second keep separate logs. |
| `test_08` | Two identical runs overlapping (there is no run lock): records the outcome; no tracebacks; leftover snapshots must come with a failure exit. |
| `test_09` | SIGKILL during deletion, then a clean rerun. |
| `test_10` | Malformed mail recipient with the real `mail`: mailutils exits 0 and sends nothing; the app must not log "Mail was sent successfully" and must keep mailutils' own message in the `.err` file. |
| `test_11` | Recursive dataset entry (`<parent> : -r`) against a real tree: nested filesystems (one name with spaces), a zvol, an overlapping explicit child line and a sibling outside the entry. Dry-run reports each dataset once; delete keeps the newest matching snapshot per dataset (retention is per dataset, not across the tree), leaves other hosts' snapshots and the sibling alone, and file data is unchanged by SHA-256. |
| `test_12` | Real `zfs hold` on the newest snapshot of a zvol (like Syncoid `--use-hold`): the held snapshot is skipped with a WARNING and kept, older ones are destroyed, exit 0 and an empty `.err` file. The test releases its hold before cleanup. |

After every application run, the tests also check for `Traceback` (except on the documented
fatal path for a missing input file), for `--- Logging error ---`, and that the secret is absent.

## Limits

- The broker is amqtt, not Mosquitto, and Home Assistant itself is not run; HA behaviour
  is approximated by a retained-message subscriber.
- TLS to the broker, a real mail relay and remote (SSH) Syncoid targets are not exercised.
- The pool is file-backed on the VM's kernel ZFS module; no real disks, no other
  architectures or older ZFS/glibc versions.
- `test_08` records, rather than asserts, how overlapping identical runs end.
