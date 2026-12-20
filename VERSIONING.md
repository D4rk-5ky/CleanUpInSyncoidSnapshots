# Versioning

## Release rules

Every delivered version increments by 0.0.1. Patch values range from 0 to 99:
0.0.98 → 0.0.99 → 0.1.0 → 0.1.1. Never create 0.0.100.
Record every release's code and documentation changes here. Keep README.md about
current usage and commented_code_map.md about current implementation.
The source application version is `__version__` in CleanUpInSyncoidSnapshots.py;
`modules/mqtt_reporting.py` carries the same value. From 0.0.23 this file is the only
version ledger (the duplicate lowercase `versioning.md` was removed). Historical entries
below are kept as written, including their references to files that no longer exist.
When preserving an existing executable, record its independently checked version
and explain how to run the current source or rebuild in a disposable copy.

The initial historical archive had no version identifier or version history. It is the
unversioned baseline; 0.0.1 is the first numbered release, with no invented prior releases.

## 0.0.25 — 2026-12-20

Held snapshots no longer stop pruning or fail the run. Reproduced with the stand-in `zfs` child process before the fix; the tests in `tests/test_held_snapshots.py` fail on 0.0.24 and pass on 0.0.25 (except the two guard tests marked there).

Bug fixes:
- A snapshot with a ZFS user hold made `zfs destroy` fail with `it's being held. Run 'zfs holds -r ...' to see holders.` (exact OpenZFS 2.4.1 libzfs text). Syncoid 2.3's `--use-hold` keeps such a hold on the newest sync snapshot of each replicated dataset. Because snapshots are destroyed newest-first, that one held snapshot stopped all further pruning in the dataset (its older, unheld snapshots were never attempted) and made the whole run exit 1. This showed up once ` : -r` entries started including volumes. A held snapshot is now skipped with a WARNING in the `.log` that names the snapshot and the `zfs holds -r` command; the remaining selected snapshots of the dataset are still destroyed, nothing is written to the `.err` file, and the run is not failed by it. A run-level `WARNING - N held snapshot(s) were skipped and not destroyed.` line is added when it happens.

Unchanged:
- Every other `zfs destroy` failure, including a different or translated message, is still a dataset failure handled by `continue_on_other_failures`.
- Dry-run never calls `zfs destroy`, so it still lists held snapshots as "would delete".
- The dry-run report and MQTT payloads are unchanged. In delete mode the internal per-dataset result gains a `held` count used for the summary.

Internal:
- New `is_held_snapshot_error` and `log_command_failure` (the existing `Command failed` / `stderr:` error lines, now shared by `run_cmd` and the destroy step).

Documentation:
- README section "Held snapshots", `retain_count` note in `configs/config-example.toml`, code map.

Tests and tooling:
- New `tests/test_held_snapshots.py` (5 tests); `tests/fake_zfs.py` gains a `held` state list that prints the real OpenZFS message.
- New sandbox test `test_12_held_snapshot_is_skipped_with_warning_and_older_ones_pruned` (real `zfs hold` on a zvol snapshot).

Executable:
- `dist/CleanUpInSyncoidSnapshots` rebuilt from the 0.0.25 source.

## 0.0.24 — 2026-12-20

Compliance pass and a working recursive dataset option. The 0.0.23 Git commit was titled as adding `: -r` / `: --recursive` dataset options, but no such option existed in the code: a line such as `tank/data : -r` was sent to ZFS as a dataset named `tank/data : -r`, failed with `dataset does not exist`, and no descendant was ever processed. Both problems below were reproduced with the real application and a stand-in `zfs` child process before being fixed; the tests in `tests/test_recursive.py` fail on 0.0.23 and pass on 0.0.24 (except the guard tests marked there).

Added:
- Recursive dataset entries. A `datasets_file` line ending in ` : -r` or ` : --recursive` (spaces around the colon optional) processes that dataset and every descendant filesystem and volume. Descendants are found with the read-only `zfs list -H -o name -t filesystem,volume -r DATASET` before any pruning; each one is then pruned on its own, so `retain_count` and `older_than` apply per dataset, never across the tree. `zfs destroy` is unchanged: one named snapshot at a time, never `-r`.
- Any other ` : -option` on a dataset line stops the run with `Unknown dataset option ...` before any ZFS command, instead of being sent to ZFS as part of a dataset name.
- A recursive entry that ZFS cannot list is a dataset failure handled by the existing `continue_on_missing_dataset` / `continue_on_other_failures` options.
- Dry-run report and dry-run MQTT `dry_run_report`: new `datasets_to_process` count (after expansion and duplicate removal). Existing fields are unchanged.

Bug fixes:
- A dataset listed more than once was processed more than once. In a dry-run every extra occurrence was counted again, so `Snapshots that WOULD be deleted` overstated what a delete would remove (a dataset listed twice with one deletable snapshot reported 2). Each dataset is now processed once per run; later occurrences, including datasets also covered by a recursive entry, are skipped with a log line. In `delete` mode the extra pass could never delete more, so only reports, logs and progress change.
- Live MQTT progress: the total stays correct when recursive entries add datasets (it previously stayed at the number of file lines, and `completed` exceeding it stopped live progress updates).

Safety:
- Snapshots are grouped for retention only with other snapshots of the same dataset. A listing line naming another dataset's snapshot is logged as a warning and ignored (real ZFS does not return such lines for the non-recursive snapshot listing; this guard keeps a parent's and child's snapshots from ever sharing one retention count).

Compatibility:
- Configuration files are unchanged. Plain dataset lines behave as before, except that duplicates are processed once (see above).
- Live progress `details` gain `datasets_total`; MQTT report fields are otherwise unchanged.

Tests and tooling:
- New `tests/test_recursive.py` (12 tests) and `tests/fake_zfs.py`, a stand-in `zfs` run as a real child process with OpenZFS 2.x `zfs list` / `zfs destroy` semantics.
- New sandbox test `test_11_recursive_entry_prunes_each_descendant_separately` (real ZFS: nested filesystems, a name with spaces, a zvol, an overlapping explicit line, a sibling outside the tree, SHA-256 comparison of file data).
- `test_duplicate_entries_and_empty_file_use_exact_existing_input_rules` now expects a repeated dataset to be processed once.

Documentation:
- README, `configs/config-example.toml`, `configs/datasets-example` (new example line `tank/example-backups : -r`) and `commented_code_map.md` describe recursive entries and duplicate handling.

Executable:
- `dist/CleanUpInSyncoidSnapshots` rebuilt from the 0.0.24 source.

## 0.0.23 — 2026-12-17

Full code review against the code map, privacy/compliance pass and a new real-environment sandbox. Every fix below was first reproduced with real files or real child processes and has a regression test that fails on 0.0.22 and passes on 0.0.23 (`tests/test_regressions.py`).

Bug fixes:
- Log retention could delete another job's logs. The filename pattern was searched rather than matched, so retention for prefix `Cleanup` also selected `OffsiteCleanup-Date-...` files in the shared `logs/` folder. Retention now matches whole filenames for exactly this prefix.
- Emails could attach another job's logs. Attachments were chosen with a `<prefix>*` glob by modification time, so a `job` report could carry `job-weekly` files. Emails now attach exactly the current run's `.log`/`.err`; the fallback lookup matches whole filenames only.
- Two runs with the same prefix started in the same second shared one `.log`/`.err` pair (mixed logs; one run could remove or mail the other's diagnostics). The pair is now claimed atomically; a second run waits for the next second. The filename format and retention are unchanged.
- A UTF-8 byte-order mark in the hostnames file became part of the first hostname, silently disabling pruning for that host (in the datasets file it turned the first dataset into a failure). Input files and the TOML file now accept a leading byte-order mark; CRLF already worked and is now tested.
- Invalid UTF-8 from a child process (ZFS diagnostics, `mail` stderr) raised `UnicodeDecodeError`; a non-UTF-8 `.err` file (for example under an ISO-8859-1 locale) crashed `MailTo`, losing the failure email. Output and log files are now decoded with replacement characters.
- With live MQTT preview enabled, recording each snapshot outcome rescanned all earlier outcomes (quadratic): 20,000 snapshots took about 18 s of CPU (about 24 s with the publisher thread running), and large first runs could take hours. New names are now recorded in constant time.
- `modules/mqtt_reporting.py` still reported version 0.0.20 as the Home Assistant discovery `origin` version; it now matches the application.
- A mail that was never sent could be logged as "Mail was sent successfully". GNU mailutils 3.20 exits 0 when it cannot parse the recipient address (for example `user@@example.com`) and sends nothing. Exit status 0 together with error output from `mail` is now logged as an error with mail's own message, a hint to check `mail.recipient`, and `warning: true` in MQTT; the cleanup result and exit code are unchanged. Found by the real-mail sandbox.
- A lost final live MQTT update was silent. The terminal live drain is bounded by `LiveFinalWaitSeconds` (default 1 s); the built executable on a busy host needed up to 2.4 s, and in a reproduction with all CPU cores busy the final update was cancelled in 8 of 8 runs, so Home Assistant kept the previous result with no trace in the logs. A cancelled or undelivered final live update is now logged as a WARNING in the `.log` naming the setting (5 s recommended). The default value, exit code, `.err` file and completion `warning` flag are unchanged. Found by the real-broker sandbox.
- The empty `.err` file was deleted before completion MQTT reporting ran, so an `MQTT notification failed` error was written into an already-deleted file and lost from disk. The empty file is now removed only at the very end of the run. Found by the real-broker sandbox.

Security and privacy:
- An enabled mail recipient that starts with `-` or contains a line break is rejected when the configuration loads. Such a value was passed to `mail` as an option (for example `-V` printed a version, sent nothing and was logged as "Mail was sent successfully").
- Replaced an infrastructure-specific device name in the example MQTT completion topic (config example, both Home Assistant examples, tests, README) with the placeholder `backup-server`, and the broker example with `mqtt.example.com`. The old value remains in earlier Git history.
- Removed internal verification reports from the distribution (`VERIFICATION.md`, `PACKAGE_MANIFEST.json`) and the duplicate lowercase `versioning.md`.

Tests and tooling:
- Added `tests/test_regressions.py` (bug regressions plus guard tests for reserved example values, virtual-environment detection, code-map completeness and version consistency).
- Added the opt-in `tests/sandbox/` suite: guarded setup/teardown of a uniquely named file-backed ZFS pool, real Syncoid, real `mail` to a local SMTP sink, a real password-protected local MQTT broker, a private ISO-8859-1 locale, and a one-command runner that tests the source and the built executable.

Documentation:
- README: log naming/sharing rules, input-file encodings, mail recipient rule, Syncoid `--identifier`, cron/systemd scheduling with PATH and overlap guidance, and testing. Updated the config example comments, the code map and this ledger.

Snapshot selection, retention rules, root enforcement, dry-run behaviour, continuation settings, notification policy, MQTT topics and the CLI are otherwise unchanged. The Linux x86-64 executable was rebuilt from this source.

## 0.0.22 — 2026-12-03

- Base the replacement Next branch directly on main 0.0.21, preserving its restored configuration loader, modules/configs/examples layout and current MQTT/live-reporting behavior.
- Increment from 0.0.21 to 0.0.22 for the build/documentation delivery.
- Add `dependencies.txt` as the complete build dependency entry point; retain `requirements-build.txt` as a compatibility include and use the new entry point in the existing build helper.
- Document Python 3 venv creation, dependency installation, manual PyInstaller commands, executable checks and tests. Include Jinja2/PyYAML test dependencies so the fresh venv can run the complete existing suite.
- Ignore virtual environments, build intermediates, caches and extra dist output while allowing the delivered executable.
- Update existing build/ignore tests, current documentation, synchronized version ledgers and package manifest. Rebuild and verify the Linux x86_64 executable from the 0.0.22 source.

Application behavior and safety checks are unchanged from main 0.0.21. This replaces the earlier Next-only 0.0.17 build update; it does not merge that older application snapshot into main.

## 0.0.21 — 2026-11-30

- Restore modules/config_loader.py exactly from the original 0.0.20 release file, verified against that release's PACKAGE_MANIFEST.json SHA-256. This restores source startup, TOML validation and reporting configuration without redesigning their behavior.
- Add a precise .gitignore exception for modules/config_loader.py so the broad config* rule cannot hide this required source module. Keep private local configuration ignored.
- Make existing configuration/layout tests use the tracked config-example.toml, assert the active application version, and extend the real Git ignore-rule regression to cover the restored module. A fresh checkout no longer needs an ignored local config merely to run tests.
- Increment source/config/docs from 0.0.20 to 0.0.21 and rebuild the Linux x86-64 one-file executable with the existing PyInstaller helper/spec.
- Update current README and code map, verification results and package manifest. Include complete source, restored module, safe configuration copies and rebuilt executable in the release ZIP; preserve the disclaimer text and all prior history entries.

Snapshot selection, retention, root enforcement, dry-run behavior, failure continuation and notification policies are unchanged. The prior privacy cleanup remains intact; existing MQTT topics are preserved.

## 0.0.20 — 2026-10-27

- Increment source version from 0.0.19 to 0.0.20, exactly one patch step.
- Move config_loader.py, mqtt_notifications.py and mqtt_reporting.py into modules/. Add a minimal modules/__init__.py package marker. Update main imports to modules.* and intra-package imports to relative imports. Preserve the existing absolute-path source worker launchers and frozen worker hooks; both source workers remain independent of the shell working directory.
- Move config.toml, config-example.toml, datasets-example and hostnames-example into configs/. Keep both TOML examples identical and preserve every parsed setting, existing completion topic and config-relative input/certificate resolution. Update only usage comments/version headers. Existing external -c/--config paths keep working.
- Move live-preview-card.yaml, success-failure-automation.yaml and the former home-assistant persistent-notification blueprint into examples/. No standalone JSON example existed; PACKAGE_MANIFEST.json is release metadata and stays at the root. Move the blueprint without changing its contents.
- Remove the now-empty home-assistant directory in the new release. Every existing project file is retained at its original or explicitly requested relocated path; do not add duplicate root wrappers or config/example copies.
- Unignore the configs/ directory and complete config example so repository ignore rules do not hide the shipped examples. Keep site-local configs/config.toml ignored as before.
- Update README/current code map, module/config usage, CLI help examples, tests, synchronized version ledgers, verification and manifest for the new layout. Keep all earlier ledger entries and disclaimer text verbatim. Add relocation mappings to the package audit so moves are distinguished from file loss.
- Add four layout regressions covering unique file locations, external-CWD CLI/config loading, both actual source MQTT worker processes under fake Paho, and real Git ignore rules in a temporary repository. Retain all previous regression coverage.

Dataset 2/5 progress, snapshot selection/deletion/retention, root enforcement, continuation/exit semantics, logging location, notifications, scheduling, public CLI flags and configuration values are unchanged. Preserve the original 0.0.16 executable, build helper/spec and requirements; run current Python source for this layout. See VERIFICATION.md.

## 0.0.19 — 2026-10-27

- Increment source version from 0.0.18 to 0.0.19, exactly one patch step.
- Make main live progress use datasets_file entries: total is len of the existing parsed dataset list, available immediately after reading the file; completed is the number of finished dataset attempts, including checked failures. Do not deduplicate or change the original blank-line/input rules.
- Observe the one-based current_dataset_index at the existing dataset loop. Expose both processed / configured count (2 / 5 = 40%) and current file position (third entry = 3 / 5). Interrupted or unstarted entries do not count as processed; continued failures advance progress while the original failed overall result remains intact.
- Reuse RunReporting.update to derive progress from successful dataset completions plus dataset failures. Snapshot matching, skipped/failed/successful snapshot outcomes and destruction counts remain separate; no snapshot can advance the dataset counter. Keep scan_complete as a synchronization call that never forces the counter to total.
- Set item_unit=datasets and add outcome_item_unit=snapshots to cleanup live/completion metadata. Generic LivePreview defaults outcome units to its progress unit, preserving generic integrations and old payload fallback behavior.
- Update the Markdown card to show dataset progress, current dataset position, successful/failed dataset results and separately labeled snapshot outcome lists. Keep discovery identities, manufacturer matching, stable role markers, completion topics and Pushover guards unchanged.
- Update module usage, README, both complete config comment sets, current function/command map, paired version ledgers, verification and package manifest. No new runtime setting or project file is added.
- Adjust existing integration/card assertions and add five dataset-file regressions plus a shared test helper: five-entry delete/dry-run 2/5 behavior, continued failures, stop-on-failure, mid-file interrupt, blank/duplicate/empty files, and actual Markdown rendering with renamed sensors and separate snapshot outcomes.

Snapshot selection, ZFS argv, retention, root enforcement, mail, MQTT delivery, continuation rules, exit codes and scheduling are unchanged. Preserve all original files and the supplied 0.0.16 executable; run current Python source for this update. See VERIFICATION.md.

## 0.0.18 — 2026-10-27

- Increment from 0.0.17 by exactly 0.0.1. Integrate the supplied reporting/live template without changing snapshot selection, root enforcement, retention, dataset continuation, mail behavior, ZFS commands, scheduling or overall job exit codes.
- The supplied template archive contains mqtt_status.py, ha_live_preview.py, manufacturer-live-preview-card.yaml and home-assistant-pushover-automation.yaml rather than the four requested basenames. Adapt their code/examples into mqtt_reporting.py, live-preview-card.yaml, success-failure-automation.yaml and the project's complete config.toml. Do not copy template prompt/docs or add a documentation directory.
- Reuse config_loader.py and the existing MQTT transport/timeout worker in mqtt_notifications.py. Accept supplied canonical options alongside existing aliases; canonical spellings take precedence. Preserve the existing completion topic and every non-MQTT configuration section/value. Allow live-only configuration without a completion topic. Add independent live enablement and the full commented option set with placeholder credentials; config.toml and config-example.toml are identical safe examples.
- Standardize completion name/title to the friendly run name, keep job as the existing stable log prefix, and add typed success, run_id, host and timestamp. Status, boolean success and integer exit_code agree. Preserve original overall failures and interrupts; carry real child command codes in optional failed_datasets. Keep original dry_run_report dataset diagnostics as a project extension; generic reports have no dataset fields.
- Capture actual ZFS and mail child stderr in memory, including successful-command stderr, and report the latest 4,000 characters. Remove the old stdout fallback. No JSON configuration/state/cache/log files are added. Existing application logs and packaging manifest remain as before.
- Observe existing snapshot listing, selection, retain/age skips, malformed-timestamp skips, dry-run previews and individual destroys. Live job_type=syncoid_snapshot_cleanup and item_unit=snapshots; outcome arrays use record_item and successful/failed/skipped item counts. Generic completed decisions/attempts stay separate from latest outcome classifications. Totals stay null until enumeration is known, and transfer bytes/rates stay null. Failure/interrupt/incomplete live states never force progress to 100%.
- Separate non-retained live state/events from completion notifications. Retain discovery/last real result only; opt-in dry-runs never overwrite the last real result. Hash host/job/config for device identity, support configurable manufacturer and stable role markers, and bound background publisher process groups including frozen descendants. Broker/reporting errors never replace job failures.
- Adapt the Markdown card to actual fields, dynamic item units, snapshot/dataset details, outcomes/reasons, runtime/heartbeat/stderr and retained results. Preserve manufacturer discovery and entity-rename support. Adapt the Pushover example to the existing topic with early dry-run/type/consistency guards, useful diagnostics and bounded title/message lengths; add no job sequence or scheduler.
- Update the existing receive-only persistent-notification blueprint's application filter to job_type, since name is now friendly. Preserve the blueprint file and all other controls.
- Retain the original executable byte-for-byte at version 0.0.16; it does not include this integration. Run current source or rebuild in a disposable copy. No PyInstaller installation/build is performed.
- Extend existing tests only where the new requested contract changes name/stderr/config expectations; add one reporting test file derived from supplied regression fixtures plus real lifecycle/command-stderr, independent-channel, HA rendering, Pushover-limit and loopback live-broker tests. Keep all original file paths and prior release entries; update current README, module/config comments, code map, synchronized ledgers, verification and package manifest. Preserve both disclaimer sections verbatim.

See VERIFICATION.md for executed results and remaining production/ZFS/TLS/HA/frozen-build limits.

## 0.0.17 — 2026-10-27

- Increment source version from 0.0.16 to 0.0.17, exactly one patch step. This is the only runtime source edit; no function, parser behavior, schema, dependency or cleanup policy changes.
- Inspect every source module, test, build file, integration example and document before editing. Use the supplied Next-branch ZIP as the baseline; keep all 22 original relative file paths.
- Clarify current usage in README and config comments: the existing missing-dataset classifier applies to checked list OR destroy failures containing `dataset does not exist`, not just listing. It is case-insensitive. No classification or continuation logic changes.
- Clarify existing log zero-age behavior and invalid-timestamp warning behavior in README, and correct the destroy-command explanation in the code map to use the same diagnostic-based classification. Keep complete flag/command/option descriptions and both owner-supplied disclaimer sections verbatim.
- Identify source and executable versions separately in README and the code map. Preserve the original standalone executable byte-for-byte at `dist/CleanUpInSyncoidSnapshots` (verified version 0.0.16); run Python source for 0.0.17 or rebuild in a disposable copy. No executable build was attempted because PyInstaller is unavailable in the active interpreter.
- Update the source version header in the complete config example and explain source/frozen log placement. All available options, defaults, and example values remain unchanged.
- Refresh the current function/command map, retaining every existing function/test/helper explanation. Add `versioning.md` as a synchronized complete copy of this original uppercase ledger; preserve all previous release entries verbatim.
- Refresh VERIFICATION.md with this environment's actual checks and limits. Regenerate PACKAGE_MANIFEST.json against the supplied original archive, retaining original/release hashes, path classifications and permission metadata; provide an external ZIP SHA-256 checksum.
- Package the complete project, including original binary, build metadata, tests, repository metadata, examples and Home Assistant blueprint, without caches, bytecode, build intermediates, runtime logs or temporary files. Verify CRCs, hashes, paths, permissions and fresh extraction.

Safety behavior is unchanged: root enforcement, snapshot matching, age/count retention, dry-run, single-snapshot destruction, continuation with failed overall result, mail/MQTT opt-in and success gates, non-retained publishing and process-group timeout remain as supplied. Live ZFS destruction, production mail/MQTT/TLS and Home Assistant remain untested here. See `VERIFICATION.md` for exact results.

## 0.0.16 — 2026-10-26

- Increment from 0.0.15 to 0.0.16.
- Reuse the existing `[report].title` as the configurable run name. It already travels in MQTT JSON `title` and the email body; include it as `[run name]` at the start of every subject through the shared `MailTo` function.
- Preserve SUCCESS/FAILED and DRY-RUN status text, including root-check failure subjects. Collapse title whitespace in subjects to keep multiline TOML titles on one line; retain the full title/comment in email bodies. Blank titles preserve the existing subject.
- Keep MQTT `name` fixed as the application identifier and `job` as the log prefix so Home Assistant filtering and existing consumers remain compatible. No duplicate configuration option, new public flag or MQTT schema change is needed.
- Add end-to-end notification regressions for named delete/dry-run success/failure and root rejection, plus blank/multiline title cases. ZFS and mail are mocked.
- Update current-use README, complete config comments, `--help` guidance and function/command map with the run-name setting and examples. Preserve the owner's disclaimer.
- Rebuild the standalone executable, refresh verification evidence and regenerate the clean package manifest against both the preceding release and the original input archive.

Cleanup selection, retention, root enforcement, dry-run protection, continuation/failure behavior, notification enablement/success gating, MQTT transport, publisher process-group timeout, log naming and topics are unchanged.

See `VERIFICATION.md` for checks and limitations.

## 0.0.15 — 2026-10-26

- Increment the application/package version from 0.0.14 to 0.0.15; retain the patch-99 rollover rule.
- Set argparse's program name explicitly from the invoked filename. Python 3.14 otherwise uses the surrounding module launcher in embedded/test invocations, breaking CLI-name/version expectations.
- Expand `--help` with TOML `dry-run`/`delete` meanings, root enforcement, notification opt-in, config-relative paths, and the existing no-age/zero-retention destructive selection behavior. No public operational flag is added.
- Fix frozen publisher timeout cleanup: replace the direct `subprocess.run` call with a shared `_run_publisher` helper that starts an isolated Linux process session and kills the entire publisher process group on timeout or interruption, then reaps the launcher. This prevents a PyInstaller child from remaining connected after its launcher was killed. Secrets stay on stdin, timeout failures stay nonfatal, and cleanup exit policy is unchanged.
- Add a regression simulating an exited launcher with a child holding output pipes, and retarget publisher-wrapper mocks to the new helper.
- Correct `BrokerIntegrationTests.exchange` to set `on_success=True` for its successful report. The fixture previously requested a success report under failure-only policy, so real-Paho tests timed out without connecting. Production notification gating is unchanged.
- Strengthen the existing help regression to check mode/safety guidance and prove configuration is not loaded; accept the equivalent short/long metavar formatting used by different supported Python versions.
- Update README for current use, exit/report semantics, dry-run side effects and early-report limitations, concurrent-run coordination, and the complete owner-supplied disclaimer. Preserve `DISCLAIMER.md` byte-for-byte.
- Refresh config example comments with version/help usage, dry-run side effects, no-age/zero-retention behavior and the existing zero-duration distinction. All available options remain represented; the schema/defaults are unchanged.
- Update the function/command map, including build-shell/spec operations and test-fixture intent. Preserve the original uppercase `VERSIONING.md` as the single version history.
- Rebuild the included `dist/CleanUpInSyncoidSnapshots` executable from this release's sources. Preserve every original relative file path, including build metadata, repository metadata, tests, input examples and Home Assistant blueprint.
- Replace verification evidence with this release's actual checks and limitations; add `PACKAGE_MANIFEST.json` with original-relative classifications and file hashes. Package only project files and the final executable, excluding caches, bytecode, build intermediates, virtualenvs and temporary files.

Snapshot selection, destruction, retention, dry-run protection, root guard, continuation/final-failure rules, mail/MQTT enablement, non-retained MQTT, publisher timeout and Home Assistant behavior remain intact. Production changes cover the version, public parser naming/help, and enforcement of the existing publisher timeout across frozen worker descendants.

See `VERIFICATION.md` for baseline findings, final results, frozen executable checks and live-system limitations.

## 0.0.14 — 2026-10-02

### Enforce a single-file `dist/` build output

- Bump the application/package version from 0.0.13 to 0.0.14.
- Harden `build-pyinstaller.sh` so every build removes the previous `dist/` directory and recreates it empty before PyInstaller starts.
- Pass explicit `--distpath` and `--workpath` locations so the final executable output and temporary PyInstaller work files cannot be mixed.
- Add a strict post-build manifest guard: a successful build requires `dist/` to contain exactly one entry, `dist/CleanUpInSyncoidSnapshots`, and that entry must be a regular executable file. Any extra file, directory, or hidden entry causes the build to fail.
- Keep the existing frozen `--version` and `--help` smoke checks after the single-file `dist/` validation.
- Extend the PyInstaller regression test and current-use documentation/code map to enforce and explain the empty-before-build / executable-only-after-build rule.

### Preserved safety behavior

No cleanup, snapshot selection/destruction, dry-run, retention, dataset continuation, mail, MQTT, Home Assistant, configuration, or runtime notification behavior changed. This release only hardens the PyInstaller build-output layout.

### Verification

See `VERIFICATION.md` for automated, CLI, shell-syntax, manifest, and packaging checks plus the explicit limitation on producing a real frozen binary in this environment.

## 0.0.13 — 2026-10-02

### Add standalone PyInstaller release build

- Bump the application/package version from 0.0.12 to 0.0.13.
- Add `CleanUpInSyncoidSnapshots.spec` for a one-file PyInstaller build. The spec explicitly collects all Paho MQTT and Tomli submodules so the frozen runtime contains the optional MQTT implementation and TOML fallback instead of depending on separate runtime Python packages.
- Add `requirements-build.txt`, which installs the normal MQTT dependency set, forces Tomli into the build environment, and installs PyInstaller.
- Add `build-pyinstaller.sh`. It recreates a clean `.venv-build`, installs the complete build requirements, clears old `build/` and `dist/` output, builds the one-file executable, and smoke-tests its `--version` and `--help` actions.
- Keep the final executable directly at `dist/CleanUpInSyncoidSnapshots`; no second `bin/` copy is created.
- Add frozen-runtime path handling so persistent logs live beside the installed executable rather than inside PyInstaller's temporary one-file extraction directory. Source-mode log placement remains beside `CleanUpInSyncoidSnapshots.py`.
- Make the timeout-isolated MQTT worker compatible with a frozen executable. Source mode still launches `mqtt_notifications.py --publish`; frozen mode relaunches the same executable with a private environment marker while report/config data and credentials remain on stdin instead of argv.
- Add regression coverage for frozen runtime paths, frozen MQTT worker relaunching, the private worker route, dependency collection, clean build-environment creation, and the required `dist/` output path.
- Update README/current code map with the build command, frozen run command, bundled-vs-external dependency boundaries, and `dist/` layout.

### Preserved safety behavior

Snapshot matching, dry-run no-destroy behavior, one-snapshot-at-a-time `zfs destroy`, retention, dataset continuation, mail/MQTT `on_success` rules, notification failure handling, and Home Assistant report behavior are unchanged. The PyInstaller changes only add an alternate packaging/runtime form and the minimum frozen-specific process/path adaptations required to preserve existing behavior.

### Verification

See `VERIFICATION.md` for source regression/CLI checks and the explicit limitation that this verification environment could not download PyInstaller/Paho/Tomli, so an actual frozen executable could not be produced here.

## 0.0.12 — 2026-10-02

### Make mail success-suppression reporting match MQTT

- Bump the application/package version from 0.0.11 to 0.0.12.
- Change the local mail suppression message to `Success mail report suppressed by mail.on_success=false.` so it mirrors `Success MQTT report suppressed by mqtt.on_success=false.`.
- The message is emitted after every successful run, including both normal delete mode and dry-run, whenever mail is enabled and `mail.on_success=false`.
- Notification behavior itself is unchanged: suppressed successes send neither mail nor MQTT; failures still notify through each enabled channel regardless of `on_success`.
- Add regression coverage for the exact mail suppression message in both delete and dry-run modes.

### Preserved safety behavior

No snapshot selection, destruction, dry-run safety, dataset continuation, log retention, mail delivery, MQTT delivery, or Home Assistant behavior changed in this release.

### Verification

See `VERIFICATION.md` for the final automated, CLI, documentation, manifest, and package checks.

## 0.0.11 — 2026-10-02

### Harden success-notification suppression for dry-run

- Bump the application/package version from 0.0.10 to 0.0.11.
- Add one shared `should_send_notification(success, on_success)` policy helper and use it for both
  mail and MQTT decisions. Failure remains notification-on for every enabled channel; success remains
  opt-in through that channel's `on_success=true`.
- Apply the MQTT success gate in `main()` before `notify_mqtt` is called. This means a successful
  delete or dry-run with `mqtt.on_success=false` does not enter the MQTT notification path at all.
- Keep the existing defensive gate inside `notify_mqtt` as a second layer, so direct/internal callers
  also cannot publish successful reports while `on_success=false`.
- Apply the same shared helper to mail success/failure selection, including the root-check failure
  path, so mail and MQTT use one truth table instead of separate policy expressions.
- Log explicit local suppression messages after successful runs when an enabled channel has
  `on_success=false`. This makes it visible in the local report why no success notification was sent.
- Add an end-to-end regression for the reported case: successful `dry-run`, mail enabled, MQTT
  enabled, and `on_success=false` on both must invoke neither notification path.
- Add the paired failure regression proving a failed dry-run still invokes both enabled channels
  when both `on_success=false`, preserving the requested failure behavior.
- Update current-use documentation, code map, config comments, and verification evidence.

### Preserved safety behavior

Dry-run reporting and snapshot/log selection are unchanged. Dry-run still never calls `zfs destroy`
or removes old logs. Dataset continuation, final failure semantics, root enforcement, one-snapshot-at-a-time
destruction, mail/MQTT enablement, non-retained MQTT transport, and notification-delivery failure handling
remain unchanged.

### Verification

See `VERIFICATION.md` for the final automated, CLI, documentation, manifest, and package checks.

## 0.0.10 — 2026-10-02

### Unified success notifications and complete dry-run reporting

- Bump the application/package version from 0.0.9 to 0.0.10.
- Give MQTT the same `on_success` setting already used by mail. For either notification channel,
  `enabled=true` + `on_success=false` means failure-only notifications, while `on_success=true`
  also enables success notifications.
- Apply the same rule to normal delete runs and dry-run previews. A successful dry-run is silent on
  a channel unless that channel's `on_success=true`; a failed dry-run is still reported through every
  enabled channel regardless of `on_success`.
- Replace the old MQTT-only `publish_dry_run` setting with `mqtt.on_success`. Configs still using
  `publish_dry_run` fail validation with a targeted migration message instead of being accepted with
  ambiguous semantics.
- Add a final dry-run report with configured/completed dataset counts, dataset failure count, matching
  snapshot count, total snapshots that would be deleted, per-dataset counts, and old-log retention
  candidate counts. The report explicitly records that zero snapshots were actually destroyed.
- Make snapshot pruning return aggregate selection counts and make log-retention processing return
  selected log-group/file counts so the final report is based on the same selection logic used by the
  cleanup itself rather than duplicated calculations.
- On successful dry-runs, preview old-log retention before writing/sending the final report. This keeps
  dry-run non-destructive while ensuring success email and MQTT reports include the log-retention
  preview. Normal delete-run finalization order remains unchanged so mail can still use the current logs
  before old-log pruning.
- Add the aggregate `dry_run_report` object to MQTT dry-run payloads. Update the Home Assistant
  receive-only blueprint to display those counts when present.
- Give dry-run mail distinct `DRY-RUN SUCCESS` / `DRY-RUN FAILED` subjects and report-oriented body
  text while preserving the existing failure-always / success-opt-in rules.
- Extend regression coverage for mail/MQTT success gating, failure delivery during dry-run, dry-run
  aggregate counts, log-retention counts, the MQTT report object, the Home Assistant blueprint, and the
  removed `publish_dry_run` migration error.
- Update `README.md`, `commented_code_map.md`, `config-example.toml`, and `VERIFICATION.md` for the
  current 0.0.10 behavior.

### Preserved safety behavior

Dry-run still never calls `zfs destroy` and never removes old log files. Snapshot matching, retention
selection, exact configured hostname matching, one-snapshot-at-a-time destruction, no-shell ZFS
execution, root enforcement, dataset continuation/final-failure semantics, deterministic log location,
non-retained MQTT publishing, timeout-isolated MQTT delivery, and optional notification channels remain
intact. Notification-delivery failures remain nonfatal to the cleanup result.

### Verification

See `VERIFICATION.md` for automated tests, compile/CLI checks, manifest/package checks, and live-system
limitations.

## 0.0.9 — 2026-10-02

### Release-hygiene correction and workflow baseline

- Bump the application/package version from 0.0.8 to 0.0.9.
- Correct the shipped `.gitignore` example exceptions so `datasets-example`, `hostnames-example`,
  and `config-example.toml` are actually unignored. The 0.0.8 archive used malformed `! ` rules
  and referenced `config-example.json`, causing its own TOML-example regression test to fail.
- Expand `.gitignore` to cover Python bytecode/cache directories, virtual environments, test/tool
  caches, build/dist/egg-info outputs, coverage output, and common temporary/editor files. This
  aligns repository hygiene with the release rule that generated cache/build/temp artifacts must
  not be packaged.
- Strengthen the existing `.gitignore` regression test so it protects the corrected example
  exceptions, required cache/build/temp exclusions, and rejects malformed spaced negation rules.
- Keep runtime cleanup, retention, ZFS command selection, continuation behavior, logging, mail,
  MQTT transport/schema, Home Assistant blueprint behavior, and TOML schema unchanged.
- Keep `config-example.toml` unchanged because no runtime setting was added or removed and its
  schema coverage test still verifies every supported option.
- Preserve the supplied disclaimer text and project-specific data-loss warning unchanged.
- Update README.md and commented_code_map.md for the current 0.0.9 release and refresh
  `VERIFICATION.md` with the actual baseline discrepancy and final release checks.
- Keep the project manifest at the same 17 relative project files as the supplied 0.0.8 archive.

### Preserved safety behavior

Snapshot matching, exact configured hostname matching, dry-run protection, one-snapshot-at-a-time
`zfs destroy`, no-shell ZFS execution, root enforcement, dataset-failure continuation/final-failure
semantics, deterministic log location, optional mail/MQTT behavior, non-retained MQTT publishing,
and the timeout-isolated MQTT worker are unchanged.

### Verification

See `VERIFICATION.md` for baseline findings, final tests, CLI/compile checks, manifest/package checks,
and live-system limitations.

## 0.0.8 — 2026-09-28

### Configurable continuation for missing and other ZFS dataset failures

- Bump the application/package version from 0.0.7 to 0.0.8.
- Add two strict `[cleanup]` TOML booleans, both defaulting to `true` even when omitted:
  - `continue_on_missing_dataset` controls whether the explicit ZFS `dataset does not exist`
    failure continues with the next configured dataset.
  - `continue_on_other_failures` controls whether other checked ZFS `list` or `destroy`
    failures continue with the next configured dataset.
- Keep every encountered dataset-level ZFS failure as an overall failed run. Continuation only decides
  whether later configured datasets are attempted; it never turns a failed command into success.
- Replace the missing-only final error container with `DatasetFailuresError`, which can aggregate both
  missing and other checked ZFS failures and preserve their original stderr for MQTT reporting.
- When continuation is disabled for the matching failure category, stop immediately after recording the
  failure and report it through the same final mail/MQTT failure paths.
- When continuation is enabled, continue at the next configured dataset. A failed `zfs destroy` still
  stops further snapshot work inside the current dataset before the outer dataset loop continues.
- Keep global/config/root/input/process-start failures and interrupts outside these continuation switches.
- If mail is enabled, any dataset failure uses the existing FAILED-mail path whether it was continued or
  stopped immediately.
- If MQTT is enabled, failure reports are now published even during `dry-run`; `publish_dry_run=false`
  suppresses only successful dry-run previews. The MQTT JSON schema and status names are unchanged.
- Keep failed runs from pruning old log groups so the failure evidence remains available.
- Update the complete config example, README current-use documentation, code map, verification evidence,
  and regression tests for both `true` and `false` behavior.

### Preserved safety behavior

Snapshot matching, retention selection, exact configured hostname matching, one-snapshot-at-a-time
`zfs destroy`, no-shell command execution, root enforcement, dry-run no-destroy behavior, mail/MQTT
opt-in, non-retained MQTT publishing, timeout-isolated MQTT delivery, Home Assistant JSON contract,
and deterministic log location remain unchanged except for the requested continuation/notification rules.

### Verification

See `VERIFICATION.md` for the full test, compile/CLI, manifest, and package checks plus live-system limits.

## 0.0.7 — 2026-09-28

### CLI/version, disclaimer, and release-hygiene maintenance

- Bump the application/package version from 0.0.6 to 0.0.7.
- Add a public `--version` argparse action. It prints the application name/version and exits
  successfully before configuration loading, log creation, root checks, notifications, or ZFS work.
- Expand the custom usage banner and `--help` output so `--version` is visible alongside the
  existing `-h/--help` and `-c/--config CONFIG` flags. No cleanup/retention behavior moved back
  onto the CLI; operational settings still come only from TOML.
- Add regression tests that protect both `--version` and its presence in `--help`.
- Correct `.gitignore` so `config-example.toml` is explicitly kept even though site-local
  `config*` files remain ignored; add a regression test for that packaging/repository rule.
- Replace the previous general liability text with the project owner's supplied disclaimer text,
  retaining project-specific data-loss and no-license notes after it.
- Update README.md for current 0.0.7 usage only, including the complete public flag table and
  the version command. Update commented_code_map.md with the new flag and tests.
- Keep `config-example.toml` unchanged because its schema test confirms it already contains
  every supported setting and remains safe by default with `command = "dry-run"`.
- Keep the 17-file project manifest unchanged: no project file was added or removed.

### Preserved behavior

Snapshot matching, retention calculation, dry-run protection, one-at-a-time `zfs destroy`, root
enforcement, missing-dataset continuation/final-failure behavior, TOML validation, mail behavior,
MQTT transport/schema, Home Assistant blueprint behavior, log location, and log retention remain
unchanged from 0.0.6.

### Verification

See VERIFICATION.md for the 47-test result, compile/CLI checks, manifest/package checks, and
remaining live-ZFS/mail/MQTT/Home Assistant limitations.

## 0.0.6 — 2026-09-25

### Missing-dataset continuation with failed overall result

- Detect the explicit ZFS `dataset does not exist` stderr returned by the per-dataset
  `zfs list -H -t snapshot -o name DATASET` command.
- Record that dataset as missing and continue processing every later configured dataset
  instead of aborting the whole run immediately.
- Keep the overall result failed when any configured dataset is missing: final process exit
  remains code 1, failure mail is sent when mail is enabled, and MQTT keeps the existing
  `status = "failure"` / `exit_code = 1` contract used by Home Assistant automation logic.
- Reuse the existing MQTT JSON schema. No fields or status values were changed. The existing
  `error` field now clearly states which ZFS dataset(s) were missing, while the existing
  `stderr` field carries the original bounded ZFS `dataset does not exist` diagnostic.
- Make the failure-mail intro explicitly identify a missing-dataset partial failure and state
  that later configured datasets were still processed. The `.err` attachment still contains
  the original command failure plus the specific continuation/final-failure log entries.
- Keep all other checked ZFS failures immediately fatal, including permission/pool/I/O/list
  failures not matching the explicit missing-dataset diagnostic and all `zfs destroy` failures.
- Do not prune old log groups after a missing-dataset run because the run is not successful.
- Add lifecycle regression coverage for a missing first dataset followed by two valid datasets,
  verifying all three are attempted and the final mail/MQTT/exit outcome is still failure.
- Update README.md, commented_code_map.md, config-example.toml, and VERIFICATION.md for the
  current behavior.

### Preserved behavior

Snapshot matching, retention calculation, one-at-a-time snapshot destruction, dry-run deletion
protection, root enforcement, TOML configuration, mail opt-in, MQTT transport/schema/status names,
Home Assistant blueprint contract, and non-missing-error handling remain unchanged.

### Verification

See VERIFICATION.md for automated tests, compile/CLI checks, package-manifest comparison, and
remaining live-ZFS/mail/MQTT/Home Assistant limitations.

## 0.0.5 — 2026-09-25

### CLI help and documentation maintenance

- Restore standard argparse `-h` / `--help` so users can inspect the supported CLI
  without supplying a configuration file or starting cleanup.
- Add `--config CONFIG` as a long-form alias for the existing `-c CONFIG` selector.
  Both forms load the same TOML configuration and enter the same validated cleanup lifecycle.
- Keep all operational settings in TOML; legacy options such as `--command` remain rejected.
- Add help examples for the short and long configuration selector.
- Add regression tests confirming help exits successfully without calling cleanup, the long
  alias reaches the same TOML loader/lifecycle, and old operational flags are still rejected.
- Update README.md so every public flag is described with purpose and usage examples.
- Update `config-example.toml` with both supported configuration-selector spellings and the
  non-destructive help command.
- Refresh `.gitignore` for the current TOML-only project: preserve the shipped example while
  ignoring local `config*.toml`, Python bytecode/cache, virtualenv, build, distribution, and
  generated log directories. Remove stale JSON/MQTT-config ignore entries from older layouts.
- Update commented_code_map.md and VERIFICATION.md for the current implementation and checks.
- Correct the old verification manifest count: the supplied 0.0.4 archive contains 17 project
  files (including `.gitignore`), and 0.0.5 preserves the same 17 relative file paths.
- Keep the supplied `DISCLAIMER.md` in the package and link to it from the README safety notes.

### Preserved behavior

Snapshot matching, dry-run/delete selection, root enforcement, retention rules, log location,
mail behavior, MQTT schema/delivery behavior, TOML validation, and ZFS command construction are
unchanged. The CLI change only improves discovery and adds an equivalent long spelling for the
existing configuration selector.

### Verification

See VERIFICATION.md for automated tests, compile/CLI checks, manifest comparison, archive
integrity checks, and the items that were not exercised against live ZFS/mail/Home Assistant.

## 0.0.4 — 2026-09-16

### Log directory fix

- Fix log placement so every run creates and uses `logs/` beside the actual
  `CleanUpInSyncoidSnapshots.py` file.
- Remove the old `/tmp/<script-name>` fallback. A permissions/filesystem error while
  creating the script-local `logs/` directory now fails visibly instead of silently
  relocating logs.
- Resolve the script location with `os.path.realpath(__file__)`, so invoking the program
  through a symlink still places logs beside the actual script file.
- Keep existing `.log`/`.err` naming, log retention, mail attachments, and cleanup
  behavior unchanged; they now all operate against the deterministic script-local folder.
- Add regression coverage that verifies `logs/` is created beside the actual script.
- Update README.md, `config-example.toml`, commented_code_map.md, VERIFICATION.md, and
  package metadata for 0.0.4.

### Preserved behavior

TOML configuration, the single `-c CONFIG` CLI, snapshot matching/deletion safety,
dry-run protection, retention rules, optional mail, and MQTT reporting are unchanged.

### Verification

See VERIFICATION.md for compile/tests, CLI checks, fixed log-location regression, and
release-package verification.

## 0.0.3 — 2026-09-15

### Configuration and CLI changes

- Replace the operational multi-flag CLI with one required public option: `-c CONFIG`.
- Move cleanup mode, dataset/hostname file paths, retention, log prefix, report metadata,
  email settings, and all MQTT settings into one TOML configuration file.
- Add `config-example.toml` containing every supported setting with inline comments.
- Default the example to `command = "dry-run"`, `mail.enabled = false`, and
  `mqtt.enabled = false` so copying the example does not enable destructive cleanup
  or notification delivery by itself.
- Resolve configured input files and MQTT certificate/key paths relative to the TOML
  file when paths are not absolute.
- Reject unknown TOML sections/options and invalid required values before any cleanup
  logging, mail, MQTT publishing, or ZFS command is started.
- Preserve the earlier negative-retain behavior by normalizing negative
  `cleanup.retain_count` values to zero.
- Preserve the original `Nd`/`Nw`/`Nm` age syntax and 30-day month behavior.

### MQTT and mail changes

- Replace the separate MQTT JSON configuration path with the `[mqtt]` TOML section.
- Keep MQTT opt-in through `mqtt.enabled`; the existing bounded worker, non-retained
  publish behavior, QoS handling, TLS/auth support, dry-run publish opt-in, report
  schema, and nonfatal delivery failure policy remain in place.
- Support plain TOML string credentials, including `password = "<String>"`.
- Normalize empty optional MQTT strings to disabled/absent values where the previous
  JSON configuration used `null`.
- Move email enablement, recipient, and success-notification policy into `[mail]`.
- Keep mail disabled unless explicitly enabled, and keep mail delivery failures nonfatal.

### Compatibility, documentation, and packaging changes

- Bump the application/package version to 0.0.3.
- Add `config_loader.py` so TOML parsing/validation is isolated from destructive ZFS logic.
- Keep Python 3.10 compatibility through `tomli`; Python 3.11+ uses standard `tomllib`.
- Add `requirements.txt` for the Python 3.10 TOML compatibility dependency and make
  `requirements-mqtt.txt` include the base requirements before Paho MQTT.
- Remove obsolete `mqtt-config-example.json`; its settings are now represented in
  `config-example.toml`.
- Update the Home Assistant blueprint description to point at `[mqtt].topic` in TOML.
- Rewrite README.md for current TOML-only usage and document the single remaining
  public CLI option plus every TOML setting.
- Update commented_code_map.md for all current functions, test helpers, commands, and files.
- Expand regression coverage for TOML schema completeness, config-relative paths,
  CLI rejection of old flags, mail opt-in validation, plain-string MQTT passwords,
  and lifecycle behavior through the new config path.

### Preserved safety behavior

Snapshot matching, exact-host filtering, nonrecursive `zfs list`, one-at-a-time checked
`zfs destroy`, root enforcement, dry-run destruction protection, retention rules, log
pruning rules, error propagation, optional mail behavior, and MQTT result reporting
remain routed through the existing cleanup functions. No shell invocation was added.

### Verification

See VERIFICATION.md for completed compile/tests, CLI checks, manifest comparison, and
remaining environment limitations.

## 0.0.2 — 2026-09-15

### Application/package changes

- Bump the application/package version to 0.0.2.
- Add a Home Assistant automation blueprint example at
  `home-assistant/CleanUpInSyncoidSnapshots-mqtt-persistent-notification.yaml`.
- The blueprint subscribes to the configured MQTT result topic, validates the
  application/status fields, and creates Home Assistant persistent notifications.
- Distinguish clean success, success-with-warning, failure, and dry-run reports.
- Add blueprint inputs to independently enable/disable success, warning, failure,
  and dry-run notifications and to choose whether the newest notification replaces
  the previous one by `notification_id`.
- Keep the blueprint receive-only: it does not publish MQTT, start cleanup, invoke
  ZFS, or change backup sequencing.
- Document blueprint installation/configuration and retain the manual integration
  example for users who prefer an existing combined Syncerate/backup automation.
- Add regression checks for the blueprint's topic input, report validation,
  persistent-notification action, and report fields.

### Preserved behavior

Snapshot selection/deletion, root enforcement, dry-run protections, email, log
retention, MQTT report schema, MQTT transport, and MQTT failure handling are
unchanged from 0.0.1.

### Verification

See VERIFICATION.md for the completed checks and release-package evidence.

## 0.0.1 — 2026-09-15

### Code changes

- Add optional `--mqtt-config FILE` and `--version` CLI options and `__version__`.
- Add mqtt_notifications.py: strict JSON configuration validation, certificate-path
  resolution, Home Assistant-compatible status JSON, and one-shot Paho publishing.
- Support broker host/port, username/password, client ID, QoS 0/1/2, timeout,
  verified TLS, CA certificates, optional client certificate/key, and dry-run opt-in.
- Always publish non-retained reports; suppress dry-run reports by default.
- Use a separate Python worker with credentials/report on stdin and a bounded
  subprocess timeout, so stalled DNS/connections/acknowledgements cannot block indefinitely.
- Keep publisher failures nonfatal and avoid logging worker output or credentials.
- Extract the existing execution body into run_cleanup(args, state). Keep main()
  responsible for CLI/config parsing and final reporting after execution and finalization.
- Report success/failure for normal completion, exceptions, root rejection, and
  caught keyboard interrupts. Preserve existing cleanup exceptions and exit outcomes.
- Add ReportWarningHandler to remember logged errors for the JSON warning boolean,
  including errors whose log files may later be removed by retention.
- Reuse backup title/comment and existing CommandError diagnostics in MQTT reports.
- Remove the duplicate script_base_name definition and retain its existing equivalent helper.
- Correct `--command` help to explain both commands and remove the inaccurate
  claim that every non-root log path is a fallback.
- Add requirements-mqtt.txt and regression tests, including real Paho loopback
  protocol tests and mocked cleanup/mail/TLS scenarios.

### Documentation and package changes

- Replace stale README app/script names and Python requirement with current usage.
- Document every CLI flag, all MQTT settings, JSON fields, dry-run side effects,
  existing retention edge cases, notification limits, and Home Assistant integration steps.
- Add a complete MQTT config example without real credentials.
- Add commented_code_map.md with each function/method, command, and file explained.
- Add this release record and VERIFICATION.md with test and package evidence.
- Preserve original legal/disclaimer text in DISCLAIMER.md and link it from README.md.
- Preserve .github/CODEOWNERS, datasets-example, and hostnames-example byte-for-byte.

### Preserved behavior

Snapshot selection, age/count rules, root restriction, dry-run deletion protections,
nonrecursive ZFS invocation, email policy, log retention, and error propagation
remain intact. In particular, no age limit plus zero retention still selects all
matching snapshots for deletion; only its incorrect README description was corrected.
The existing zero-duration snapshot-cutoff behavior is also documented, not changed.

### Verification

See VERIFICATION.md for the completed checks and remaining environment limitations.
