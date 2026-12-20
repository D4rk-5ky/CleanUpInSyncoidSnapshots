# Commented code map — CleanUpInSyncoidSnapshots 0.0.25

This file explains the current 0.0.25 source implementation. Release changes belong in `VERSIONING.md`. The rebuilt `dist/CleanUpInSyncoidSnapshots` executable reports 0.0.25, matching the source; `modules/mqtt_reporting.py` carries the same version for its Home Assistant discovery `origin`.

## `CleanUpInSyncoidSnapshots.py`

| Function/class | What it does and why |
| --- | --- |
| `ReportWarningHandler` | Logging handler enabled for either completion MQTT or live preview. It remembers that an ERROR-level message occurred so a run that still exits successfully can publish `warning: true`, even if log retention later deletes the original error file. |
| `ReportWarningHandler.__init__` | Stores the shared lifecycle state and configures the handler for ERROR and above. |
| `ReportWarningHandler.emit` | Sets `state["warning"] = True`; it deliberately does not duplicate message output. |
| `setup_logger` | Creates the main DEBUG-file/INFO-console logger and separate ERROR-file/ERROR-console logger, returning the error-file path for final empty-file cleanup. |
| `log_file_paths` | Returns the `<prefix>-Date-<timestamp>.log` and `.err` paths for one run, so setup, mail and final cleanup all name the same two files. |
| `reserve_log_date` | Atomically claims this run's log pair with `O_EXCL` before logging starts. Log names have one-second resolution; if another run already owns the pair (for example two configurations with the same prefix started by the same cron minute), it waits for the next second and retries (bounded, 120 s). The filename format and therefore log retention are unchanged. |
| `setup_logger._build_logger` | Shared nested helper that resets an existing named logger, applies the formatter, and attaches the requested handlers so repeated test/app invocations do not accumulate handlers. |
| `application_base_dir` | Returns the persistent runtime directory. Source runs use the real script directory; PyInstaller-frozen runs use the real executable directory instead of PyInstaller's temporary one-file extraction directory. This keeps logs beside the installed app. |
| `get_script_log_folder` | Creates and returns the `logs/` child of `application_base_dir`. There is deliberately no `/tmp` or current-directory fallback, so both source and frozen builds have deterministic log placement and permission failures remain visible. |
| `script_base_name` | Produces a filesystem-safe basename from the source script or, when frozen, from the real executable name for default log naming. |
| `CommandError` | Carries failed command, return code, stdout, and stderr so failures retain useful diagnostics for logging and MQTT reporting. |
| `CommandError.__init__` | Stores command diagnostics and builds the human-readable failure message. |
| `DatasetFailuresError` | Represents one or more dataset-level checked ZFS failures for final reporting. It can combine explicit missing-dataset failures and other list/destroy failures without changing the existing MQTT schema. |
| `DatasetFailuresError.__init__` | Stores each dataset/kind/`CommandError`, combines original stderr diagnostics, separates missing from other failures in the human-readable summary, and exposes combined `stderr` for MQTT. |
| `is_missing_dataset_error` | Recognizes checked ZFS list OR destroy failures whose stderr contains `dataset does not exist` (case-insensitive); `run_cleanup` uses that classification to choose the matching continuation option. |
| `is_held_snapshot_error` | Recognizes a `zfs destroy` refused because the snapshot has a ZFS user hold: the command must be `zfs destroy` and stderr must contain `it's being held` (case-insensitive; exact OpenZFS 2.4.1 libzfs text `cannot destroy snapshot NAME: it's being held. Run 'zfs holds -r NAME' to see holders.`). Syncoid `--use-hold` and running `zfs send` operations create such holds. Any other or translated message is not matched and stays an ordinary failure. |
| `log_command_failure` | Writes the standard `Command failed (rc=N): CMD` plus `stderr:`/`stdout:` lines to the error logger. Shared by `run_cmd` and the destroy step, so the destroy step can log a held snapshot as a warning instead and still log every other failure exactly as before. |
| `run_cmd` | Executes ZFS commands without a shell, captures stdout/stderr, logs details (failures through `log_command_failure` when an error logger is given), and raises `CommandError` on checked nonzero exit. Keeping argv as a list avoids shell interpolation. Output is decoded as UTF-8 with replacement characters, so invalid bytes from a child can never raise `UnicodeDecodeError` instead of reporting the real command result. Capture real stderr before the existing trimming/logging logic; mark CommandError diagnostics as captured to prevent duplication. |
| `log_name_pattern` | Compiled pattern for this prefix's log names (`<prefix>-Date-<timestamp>.log|err`, legacy `_date`/`Date_` spellings accepted). Callers use `fullmatch`, so a prefix never matches another job's files such as `OffsiteCleanup-...` or `Cleanup-weekly-...` in the shared `logs/` directory. |
| `get_newest_files` | Fallback lookup of the newest `.log`/`.err` pair for exactly this prefix (whole-name match), used only when `MailTo` is not given the current run's files. |
| `read_hostnames` | Reads exact Syncoid hostnames as UTF-8, dropping a leading byte-order mark and accepting CRLF line endings, ignoring blank lines and whole-line `#` comments. |
| `RECURSIVE_OPTIONS` / `_DATASET_OPTION` | The two accepted per-line dataset options (`-r`, `--recursive`) and the pattern `<name> : -<option>` (whitespace around the colon optional) that recognises an option suffix. Only a colon followed by something starting with `-` is treated as an option, because `:` is valid inside ZFS dataset names. |
| `DatasetEntry` | Small `NamedTuple` (`name`, `recursive`) for one non-empty `datasets_file` line, so the lifecycle knows which entries need expansion. |
| `parse_dataset_line` | Turns one stripped line into a `DatasetEntry`. `tank/a : -r` / `tank/a:--recursive` become recursive entries; a plain line (including names with spaces or colons) stays as is. An unknown option such as `: --recurse`, or an option with no name, raises `ValueError` naming the line number, so a typo stops the run before any ZFS command instead of reaching ZFS as part of a dataset name. |
| `read_datasets` | Reads `datasets_file` as UTF-8 (leading byte-order mark dropped, CRLF accepted), ignores blank lines, and parses each remaining line with `parse_dataset_line`. Comments remain unsupported. |
| `list_dataset_tree` | For a recursive entry only: runs the read-only `zfs list -H -o name -t filesystem,volume -r DATASET` through `run_cmd` (checked, argv list) and returns the dataset followed by all descendant filesystems and volumes. A failure raises `CommandError` and is handled like any dataset failure. `-r` is never used with `zfs destroy`. |
| `send_mail` | Invokes the host `mail` command with subject and optional attachments placed before the recipient for broad mail/mailx compatibility. Observe its phase and actual stderr for the shared in-memory report, without changing mail outcome handling. The mail program's stderr is decoded with replacement characters. |
| `print_separator` | Writes a visual separator to normal or error logging for readable reports. |
| `log_blank_line` | Adds a blank informational log line without repeating formatting code. |
| `WasMailSent` | Logs whether the external mail command succeeded; mail failure itself remains nonfatal to the cleanup result. Since 0.0.23 an exit status 0 with any error output (GNU mailutils exits 0 for a recipient it cannot parse and sends nothing) is logged as an error that keeps mail's own message and hints at `mail.recipient`, instead of "Mail was sent successfully". |
| `build_backup_mail_header` | Builds the optional title/comment block shared by success and failure email bodies; `report.title` is the same run name used by MQTT and the subject. |
| `MailTo` | Uses the current run's exact `.log`/`.err` files (passed by `run_cleanup` as `log_file`/`err_file`; falls back to `get_newest_files`), reads them with replacement of invalid bytes, assembles body text, and reuses `backup_title` (`report.title`) as a run-name prefix for the subject before calling `send_mail` and recording delivery outcome. Subject whitespace is collapsed to keep multiline titles on one line; the body keeps the full title/comment. Blank titles preserve existing subjects. This shared path covers success, failure, dry-run and root rejection. |
| `parse_syncoid_ts` | Parses Syncoid's timestamp suffix including signed or signless positive GMT offsets and returns a timezone-aware datetime for safe UTC comparison. |
| `delete_syncoid_snapshots` | Lists snapshots for one explicit dataset, keeps only lines whose dataset part (before `@`) is exactly this dataset (any other line is logged as a warning and ignored, so a parent's and child's snapshots never share one retention count; real ZFS returns only the dataset's own snapshots here), matches only configured Syncoid hosts, sorts newest-first, applies retain/age protection, and previews or destroys selected snapshots one at a time. It returns the matched/selected counts so dry-run reporting reuses the actual selection logic. Each destroy runs without an error logger: a held snapshot (`is_held_snapshot_error`) is logged as a WARNING naming the snapshot and `zfs holds -r`, recorded as a skipped outcome, counted in `held`, and pruning continues with the next selected snapshot; any other destroy failure is written with `log_command_failure` and propagates. The dataset line then reads `Deleted total: X (selected Y, skipped because held: Z)`. In delete mode the returned dict also carries `held` (not added in dry-run, so the dry-run report/MQTT payload is unchanged). Checked list/destroy failures propagate to `run_cleanup`; a failed destroy stops further work inside that dataset before any configured outer-loop continuation. |
| `log_dry_run_report` | Writes the final aggregate dry-run summary (configured entries, datasets to process after ` : -r` expansion and duplicate removal, completions, failures, snapshot counts and per-dataset lines) after snapshot selection and, on successful dry-runs, after old-log retention preview. The summary is written before optional success mail so the email body/attachment includes it. |
| `delete_old_files` | Applies the existing shared retention policy to timestamp-paired `.log`/`.err` groups whose whole filename matches `log_name_pattern(prefix)`; other jobs' logs in the same directory are never counted or deleted. It returns matched/selected group and selected-file counts for the final report; in dry-run it only reports candidates and never removes files. |
| `main` | Public entry point. Before public argument parsing, a private frozen-worker environment marker can route a PyInstaller child process directly into `publish_worker`; report/config data still arrives on stdin. Normal invocations explicitly derive argparse `prog` from the invoked filename so help/version naming also stays consistent on Python 3.14+. Help explains both TOML modes, root, notification gating, relative paths, the no-age/zero-retention deletion case, and the `datasets_file` ` : -r` / ` : --recursive` line suffix. Normal invocations provide standard `-h/--help` and `--version`, accept equivalent `-c CONFIG` / `--config CONFIG`, reject old operational flags, load/validate TOML before cleanup, preserve exit/exception behavior, and build the final MQTT report after finalization. Before calling MQTT it applies the shared success/failure gate, so successful delete and dry-run runs with `mqtt.on_success=false` never enter the notifier. The help/version actions exit before config loading or destructive work. A second private hook handles live workers. Bind RunReporting around the existing lifecycle, preserve the actual outcome/interrupt code, finalize live independently, and protect completion construction/delivery from replacing the job outcome. |
| `run_cleanup` | Cleanup lifecycle reused by the TOML interface: unique log-file reservation (`reserve_log_date`), logger setup, dataset-file reading with `read_datasets`, expansion of ` : -r` entries with `list_dataset_tree` before any pruning, removal of duplicates (a dataset reached twice is processed once and the skip is logged), the progress total `datasets_total` (datasets to process plus failed expansions), passing the exact current log files to every `MailTo` call, root guard, input-file loading, dry-run/delete processing, optional mail and log retention (the empty `.err` file is removed later by `main` via `remove_empty_err_file`). It aggregates dry-run snapshot counts, previews old-log retention before the final dry-run report on successful previews, applies identical mail success gating to delete and dry-run, and logs `Success mail report suppressed by mail.on_success=false.` on either successful mode when mail is enabled but success reporting is disabled. It records/classifies dataset failures, applies continuation settings, and prunes old logs destructively only after a successful delete run. |
| `run_cleanup` held summary | Sums `held` from each dataset result and, after the completion line, logs `WARNING - N held snapshot(s) were skipped and not destroyed.` Held snapshots never create a dataset failure. |
| `run_cleanup.record_dataset_failure` | Nested helper shared by recursive expansion and per-dataset pruning: records one checked `CommandError` (observer, dry-run count, combined `DatasetFailuresError`), classifies it as missing or other, and either logs that it continues or raises to stop when the matching `cleanup.continue_*` option is `false`. A stop during expansion happens before any snapshot is pruned. |
| `remove_empty_err_file` | Called at the very end of `main`, after mail, live and completion MQTT reporting: deletes this run's `.err` file only if it is still empty. Before 0.0.23 the file was deleted inside `run_cleanup`, so a later `MQTT notification failed` error was written into an already-deleted file and lost. |
| `warn_live_final_delivery` | Called by `main` right after live reporting finishes. When `RunReporting.finish` reports the final live update as `cancelled` (cut off by `LiveFinalWaitSeconds`) or `failed` (not delivered), logs a WARNING in the main `.log`/console that names the setting and recommends 5 s, or points at the broker settings. Only a warning: the exit code, `.err` file and completion `warning` flag are unchanged. Before 0.0.23 the loss was silent. |
| Imported `parse_older_than` | Re-exported from `modules/config_loader.py` so existing callers/tests can still use `CleanUpInSyncoidSnapshots.parse_older_than` while parsing logic lives with configuration validation. |

## `modules/config_loader.py`

Restored from the original 0.0.20 package with its recorded SHA-256 verified. The ignore-rule regression now ensures this required module remains visible to Git; layout/configuration tests use the tracked example so they work in a fresh checkout.

| Function/constant | What it does and why |
| --- | --- |
| `TOP_LEVEL_SECTIONS` | Exact accepted TOML sections. Unknown sections are rejected to catch misspelled configuration before destructive work. |
| `SECTION_KEYS` | Exact accepted keys in each section, including both cleanup continuation booleans and matching `on_success` switches for mail/MQTT. Tests use it to ensure `configs/config-example.toml` documents every supported setting. |
| `parse_older_than` | Converts `Nd`, `Nw`, or `Nm` into `timedelta`, preserving the original 30-day-month rule. Empty/optional handling is done by `load_config`. |
| `_table` | Reads one TOML table, verifies its type, enforces required sections, rejects unknown keys, and gives a targeted migration error when obsolete `mqtt.publish_dry_run` is found. |
| `_required_string` | Validates nonempty string settings such as command and required file paths without coercing wrong TOML types. |
| `_optional_string` | Validates optional string settings such as report text and log prefix while allowing empty values. |
| `_boolean` | Requires real TOML booleans rather than accepting integer lookalikes. |
| `_resolve_config_relative` | Expands `~` and resolves relative paths against the TOML file directory so service/cron current working directory does not change which input/certificate file is used. |
| `load_config` | Reads the TOML bytes, drops a leading UTF-8 byte-order mark, parses with `tomllib`/`tomli`, rejects an enabled mail recipient that starts with `-` or contains line breaks (it would be read as a `mail` option), validates all application sections, converts age/defaults, defaults both continuation switches to `true`, maps mail `on_success`, validates enabled MQTT settings including MQTT `on_success`, and calls configure_reporting for canonical/legacy MQTT aliases plus independent live settings before returning the runtime namespace. The friendly MQTT name uses report.title, then LiveBackupName, then the application name. No non-MQTT setting is remapped. |
| `tomllib` / `tomli` import fallback | Python 3.11+ uses the standard library; Python 3.10 falls back to the dependency in `requirements.txt` to preserve the project's prior Python 3.10 minimum. |

## `modules/mqtt_notifications.py`

| Function/constant | What it does and why |
| --- | --- |
| `DEFAULTS` | MQTT defaults for port, credentials, client ID, QoS, timeout, TLS paths, and success publishing (`on_success=false`). |
| `should_send_notification` | Single shared notification-policy helper used by both the main mail lifecycle and MQTT lifecycle. It returns true for every failure, and for success only when the channel's `on_success=true`, preventing dry-run from having a separate success rule. |
| `validate_mqtt_config` | Validates the enabled `[mqtt]` TOML settings, rejects unknown/wrong types and wildcard publish topics, normalizes empty optional strings to absent values, enforces username/password and certificate/key relationships, and resolves certificate files relative to the TOML directory. |
| `build_mqtt_report` | Uses the configured run name (`report.title`) in JSON `title`, with application-name fallback when blank. Sets both `name` and `title` to the friendly name, keeps `job` as the stable log prefix, and identifies this application by `job_type`. Produces the Home Assistant-facing JSON schema using cleanup result, report metadata, warning state, command, version, and typed `success`/`exit_code`/warning/dry-run fields, shared run identity and latest 4,000 characters of actual stderr (never stdout or fabricated log text). Failed datasets carry original child exit codes only as an optional project extension. Dry-run payloads additionally receive the aggregate `dry_run_report` object supplied by the cleanup lifecycle. |
| `_run_publisher` | Starts the publisher in a new Linux session with stdin and captured output pipes. `communicate` enforces the configured timeout. On timeout or interruption, `os.killpg(..., SIGKILL)` terminates that isolated process group, including PyInstaller bootloader descendants, before draining pipes and reaping the launcher. It returns a `CompletedProcess` to preserve the caller's nonfatal-delivery policy. |
| `notify_mqtt` | Defensive MQTT notification wrapper. It applies the independent `send_on_dry_run` gate and re-applies `should_send_notification` so a successful report with `mqtt.on_success=false` cannot launch the publisher even if a caller bypasses the main lifecycle gate. In source mode it starts `modules/mqtt_notifications.py --publish`; in a PyInstaller build it relaunches the same frozen executable with a private environment marker. Both forms use `_run_publisher` to pass config/report on stdin, enforce the hard timeout for the entire isolated publisher process group, keep credentials off argv, and leave cleanup outcome unchanged if publishing fails. |
| `publish_worker` | Internal Paho one-shot MQTT 3.1.1 publisher. Builds auth/TLS context, publishes with configured QoS, and always uses `retain=False`. |
| `if __name__ == "__main__"` worker gate | Accepts only the internal `--publish` argument. This is not a public application option; normal users run `CleanUpInSyncoidSnapshots.py -c CONFIG`. Unexpected worker arguments exit immediately. |

## `tests/test_project.py`

### Shared helpers

| Function | What it verifies/enables |
| --- | --- |
| `arguments` | Builds representative runtime values for MQTT report tests without invoking cleanup. |
| `write_config` | Creates temporary TOML/input files so lifecycle tests exercise the real configuration-selector path while ZFS/mail remain mocked. |
| `receive_packet` | Decodes a complete MQTT packet from the loopback integration fixture. |
| `receive_packet.read_exact` | Handles partial socket reads and detects disconnects while decoding MQTT packets. |

### `TomlConfigTests`

| Test | Purpose |
| --- | --- |
| `test_example_contains_every_supported_setting` | Ensures `configs/config-example.toml` has every supported section/key and no undocumented extras. |
| `test_example_loads_and_is_safe_by_default` | Confirms the packaged example parses, defaults to dry-run, leaves mail/MQTT disabled, and resolves paths correctly. |
| `test_defaults_and_negative_retain_compatibility` | Confirms optional defaults, both continuation defaults are `true` when omitted, and negative-retain normalization remains zero. |
| `test_invalid_cleanup_and_unknown_keys_are_rejected` | Confirms invalid commands/types, misspelled keys, and unknown sections fail before cleanup. |
| `test_continuation_options_require_real_booleans` | Confirms both continuation settings accept only real TOML booleans and reject integer lookalikes. |
| `test_mail_requires_recipient_only_when_enabled` | Confirms explicit mail enablement cannot proceed without a recipient. |
| `test_relative_paths_are_config_relative` | Confirms dataset/hostname paths follow the TOML file rather than current working directory. |
| `test_cli_rejects_old_operational_options` | Confirms an old operational CLI option is rejected and cleanup is not called. |
| `test_cli_help_is_available_without_cleanup` | Confirms standard `-h/--help` is available, documents `--version` plus both configuration spellings, shows examples, exits 0, checks the safety/mode guidance, tolerates equivalent metavar formatting across Python versions, and never loads configuration or enters cleanup. |
| `test_cli_version_is_available_without_cleanup` | Confirms `--version` prints the current application version, exits 0, and never enters cleanup or configuration loading. |
| `test_gitignore_keeps_examples_and_excludes_release_artifacts` | Checks that example files and the delivered executable are allowed while virtual environments, build intermediates, caches and extra dist files are ignored. |
| `test_cli_long_config_alias_loads_same_toml` | Confirms `--config CONFIG` loads the same TOML path and reaches the same cleanup lifecycle as `-c CONFIG`. |

### `MqttConfigTests`

| Test/helper | Purpose |
| --- | --- |
| `validate` | Supplies valid minimal broker/topic settings around each MQTT validation test. |
| `test_defaults` | Confirms MQTT defaults and empty credential normalization. |
| `test_plain_string_password_is_supported` | Protects the intended simple TOML `password = "<String>"` behavior. |
| `test_invalid_options` | Rejects invalid port/QoS/timeout/TLS/auth/certificate/client-ID combinations and unknown keys. |
| `test_invalid_topic_and_shape` | Rejects non-table input, wildcard topics, and empty topics. |
| `test_removed_publish_dry_run_has_clear_migration_error` | Confirms obsolete `mqtt.publish_dry_run` fails with a direct migration message pointing to `mqtt.on_success`. |
| `test_relative_certificate_paths` | Confirms certificate files are resolved relative to the TOML directory. |

### `ReportTests`

| Test | Purpose |
| --- | --- |
| `test_success_schema_and_types` | Protects MQTT success status/type contract and JSON serializability. |
| `test_dry_run_report_summary_is_included_in_mqtt_payload` | Confirms the aggregate dry-run summary is preserved in published MQTT JSON. |
| `test_failure_command_diagnostics` | Confirms command failures include useful bounded stderr. |
| `test_fallback_title_and_output_limit` | Confirms blank title fallback and 4,000-character diagnostic bound. |
| `test_shared_notification_gate` | Verifies the one shared truth table: failures always notify; successes notify only when `on_success=true`. |
| `test_disabled_and_default_success_reports_do_not_launch_worker` | Confirms disabled MQTT and default-suppressed success reports for both delete and dry-run do not launch the publisher. |
| `test_worker_input_and_timeout` | Confirms secrets are not placed on the worker command line and timeout is applied. |
| `test_failures_publish_for_delete_and_dry_run_when_success_reports_are_disabled` | Confirms failures publish for both delete and dry-run whenever MQTT is enabled, even with `on_success=false`. |
| `test_success_requires_same_explicit_opt_in_for_delete_and_dry_run` | Confirms the same `mqtt.on_success=true` opt-in enables successful delete and successful dry-run reports. |
| `test_delivery_failure_is_logged_and_secret_not_echoed` | Confirms publisher failures are nonfatal and worker stderr is not copied into logs where credentials could leak. |
| `test_timeout_is_nonfatal` | Confirms a stuck publisher is bounded and only logged. |
| `test_timeout_kills_publisher_process_group` | Simulates an exited launcher whose child keeps output pipes open; proves timeout cleans up descendants promptly instead of waiting for the child's sleep. |
| `test_worker_tls_and_auth` | Verifies Paho receives the configured TLS context and username/password. |

### `FrozenBuildTests`

| Test | Purpose |
| --- | --- |
| `test_frozen_runtime_paths_use_real_executable_directory` | Confirms one-file builds use the installed executable directory, not PyInstaller's temporary extraction directory, for persistent runtime paths and default naming. |
| `test_frozen_mqtt_worker_relaunches_same_executable_with_private_marker` | Confirms frozen MQTT delivery relaunches the same executable, uses the private worker marker, sends report/config through stdin, and does not place credentials on argv. |
| `test_internal_frozen_worker_bypasses_public_cli_parser` | Confirms the private frozen worker route calls `publish_worker` directly and never enters normal config loading or public argument parsing. |
| `test_pyinstaller_build_files_bundle_runtime_dependencies` | Confirms `dependencies.txt` includes MQTT, Tomli and PyInstaller and the legacy build requirements include it; the spec explicitly collects Paho/Tomli modules; and the build script starts with an empty `dist/`, explicitly targets that directory, enforces that the only final entry is the executable, and smoke-tests it without a second `bin/` copy. |

### `BlueprintTests`

| Test/helper | Purpose |
| --- | --- |
| `setUp` | Loads the packaged Home Assistant blueprint text for structural checks. |
| `test_blueprint_is_receive_only_mqtt_reporter` | Confirms MQTT receive + persistent notification behavior and absence of publish/ZFS commands. |
| `test_blueprint_validates_cleanup_report_contract` | Confirms the blueprint consumes the base report plus dry-run summary fields produced by `build_mqtt_report`. |
| `test_blueprint_notification_controls_are_present` | Confirms success/warning/failure/dry-run and replacement controls remain available. |

### `LifecycleTests`

| Test/helper | Purpose |
| --- | --- |
| `invoke` | Runs real `main()`/TOML/lifecycle flow with temporary files and safe mocks for ZFS, log cleanup, mail, and MQTT. Optional `report_title` supplies the run name; `real_mail=True` exercises real `MailTo` while mocking the external `send_mail` boundary. |
| `test_named_run_reaches_mail_subject_body_and_mqtt` | Exercises real TOML loading, cleanup lifecycle, `MailTo` and MQTT report creation for delete/dry-run success, command failure and root rejection; only external mail, ZFS and MQTT delivery are mocked. Checks the same run name reaches every subject, body and MQTT `title`, while app/job identifiers remain stable. |
| `test_blank_run_name_preserves_email_subject_and_mqtt_fallback` | Confirms blank names leave existing subjects unchanged and preserve MQTT's application-name fallback. |
| `test_multiline_run_name_is_single_line_in_subject_only` | Confirms CR/LF/tab whitespace cannot create multiline subjects; body/MQTT retain the configured title text after existing outer trimming. |
| `test_success_final_report` | Confirms a successful delete lifecycle emits MQTT success. |
| `test_dry_run_final_report_contains_zero_destructive_actions` | Confirms a successful dry-run carries the aggregate report and records no destructive actions. |
| `test_success_mail_is_suppressed_for_delete_and_dry_run_by_default` | Confirms mail success notifications are silent for both modes when `mail.on_success=false`. |
| `test_mail_success_suppression_message_is_logged_for_delete_and_dry_run` | Confirms the exact mail suppression report line is logged on successful delete and successful dry-run when `mail.on_success=false`. |
| `test_success_dry_run_suppresses_both_mail_and_mqtt_when_on_success_is_false` | End-to-end lifecycle regression for the reported bug: a successful dry-run with both channels enabled and both `on_success=false` invokes neither mail nor MQTT notifier. |
| `test_failed_dry_run_still_sends_both_channels_when_on_success_is_false` | Confirms the stronger success gate does not weaken failure reporting: a failed dry-run still invokes both enabled channels with `on_success=false`. |
| `test_dry_run_success_mail_requires_on_success_and_uses_report_subject` | Confirms successful dry-run mail requires opt-in and uses the dry-run report subject/body. |
| `test_dry_run_failure_mail_ignores_on_success_setting` | Confirms failed dry-runs mail whenever mail is enabled even with `on_success=false`. |
| `test_original_mode_needs_no_mqtt` | Confirms disabled MQTT performs no MQTT call and cleanup still runs. |
| `test_root_rejection_reports_failure` | Confirms root guard stops before ZFS and is reported as failure when MQTT is enabled. |
| `test_command_failure_reports_stderr` | Confirms a dataset-level checked ZFS failure is summarized as final failure and its original stderr reaches MQTT diagnostics. |
| `test_missing_input_reports_failure_before_zfs` | Confirms missing dataset files fail before any ZFS command. |
| `test_missing_dataset_continues_then_reports_failure_and_failed_mail` | Confirms the default missing-dataset continuation attempts later datasets but still exits 1 and reports failure through MQTT and enabled mail. |
| `test_missing_dataset_continues_then_reports_failure_and_failed_mail.zfs_result` | Nested stub that raises the exact missing-dataset diagnostic for one dataset and succeeds for later datasets. |
| `test_missing_dataset_stops_when_continuation_is_disabled` | Confirms `continue_on_missing_dataset=false` records the failure, stops before later datasets, and still reports final failure. |
| `test_missing_dataset_stops_when_continuation_is_disabled.zfs_result` | Nested stub for the stop-immediately missing-dataset path. |
| `test_other_zfs_failure_continues_by_default_then_reports_failure` | Confirms a non-missing checked ZFS failure continues by default to later datasets and still produces failure mail/MQTT/exit. |
| `test_other_zfs_failure_continues_by_default_then_reports_failure.zfs_result` | Nested permission-denied stub for default other-failure continuation. |
| `test_destroy_failure_continues_to_next_dataset_by_default` | Confirms `continue_on_other_failures=true` also covers a checked `zfs destroy` failure and resumes at the next configured dataset. |
| `test_destroy_failure_continues_to_next_dataset_by_default.zfs_result` | Nested list/destroy stub that exposes two matching snapshots, fails the destroy, then allows the following dataset to be listed. |
| `test_other_zfs_failure_stops_when_continuation_is_disabled` | Confirms `continue_on_other_failures=false` stops before later datasets while preserving failure diagnostics. |
| `test_other_zfs_failure_stops_when_continuation_is_disabled.zfs_result` | Nested permission-denied stub for the stop-immediately other-failure path. |
| `test_mixed_continued_failures_are_combined_in_final_report` | Confirms missing and other failures can both be continued and are combined in the final MQTT error/stderr report. |
| `test_mixed_continued_failures_are_combined_in_final_report.zfs_result` | Nested stub that emits one missing error, one permission error, and one successful dataset. |
| `test_finalization_failure_cannot_report_success` | Confirms log-finalization failure cannot be mislabeled successful. |
| `test_dry_run_log_preview_failure_reports_failure_and_failure_mail` | Confirms an error while previewing old-log retention turns the dry-run into failure and still uses failure mail/MQTT semantics. |
| `test_mail_warning_is_nonfatal` | Confirms mail failure leaves cleanup successful but sets MQTT warning. |
| `test_interrupt_is_never_success` | Confirms keyboard interrupt reports exit 130/failure. |
| `test_invalid_config_stops_before_cleanup` | Confirms enabled MQTT with incomplete settings is rejected during config parsing, before `run_cleanup`. |

### `LoggingLocationTests`

| Test | Purpose |
| --- | --- |
| `test_logs_are_created_beside_actual_script_without_tmp_fallback` | Confirms logs are always created in `logs/` beside the actual application script and that there is no silent `/tmp` fallback. |

### `RetentionTests`

| Test/helper | Purpose |
| --- | --- |
| `prune` | Captures safe mocked ZFS command sequences for retention assertions. |
| `test_matching_count_and_dry_run` | Protects host matching, count retention, and dry-run no-destroy behavior. |
| `test_dry_run_returns_counts_for_final_report_without_destroy` | Confirms dry-run snapshot selection returns aggregate counts without issuing a destroy command. |
| `test_original_no_retention_behavior_is_preserved` | Explicitly protects the existing behavior where no age + retain 0 selects every matching snapshot. |
| `test_age_and_count_work_together` | Protects combined age/count selection. |
| `test_log_dry_run_and_group_retention` | Protects paired log-group retention, returned report counts, and dry-run no-delete behavior. |

### `BrokerIntegrationTests`

| Test/helper | Purpose |
| --- | --- |
| `exchange` | Starts a loopback-only miniature MQTT broker fixture and invokes the real isolated Paho publisher. Its successful report sets `on_success=True` explicitly so it reaches the publisher under the same production opt-in policy; otherwise the test would wait for a connection that can never arrive. |
| `exchange.serve` | Accepts the client, sends success/rejection/stall responses, captures publish topic/payload/flags, and performs QoS acknowledgements. |
| `test_real_qos_0_1_2_delivery` | Verifies actual Paho QoS 0/1/2 loopback delivery and non-retained messages when Paho is installed. |
| `test_broker_rejection` | Confirms broker rejection is logged by the parent and does not leak into cleanup outcome. |
| `test_stalled_broker_is_killed_at_timeout` | Confirms stalled publisher work is terminated within the configured timeout. |

## Public and internal commands

| Command | What it does and why |
| --- | --- |
| `sudo python3 CleanUpInSyncoidSnapshots.py -c configs/config.toml` | Public cleanup invocation using the short configuration selector. `-c` chooses the TOML file; every cleanup/retention/reporting setting comes from it. |
| `sudo python3 CleanUpInSyncoidSnapshots.py --config configs/config.toml` | Equivalent public cleanup invocation using the long configuration selector. |
| `python3 CleanUpInSyncoidSnapshots.py -h` / `--help` | Displays the standard CLI help, every public flag, and examples, then exits before configuration loading, root checks, logging, or ZFS work. |
| `python3 CleanUpInSyncoidSnapshots.py --version` | Prints `CleanUpInSyncoidSnapshots.py 0.0.23` and exits before configuration loading, logging, root checks, or ZFS work. |
| `sudo .venv/bin/python CleanUpInSyncoidSnapshots.py -c configs/config.toml` | Same cleanup invocation when using the documented virtual environment. |
| `zfs list -H -o name -t filesystem,volume -r DATASET` | Only for ` : -r` / ` : --recursive` entries: read-only listing of the dataset and all descendant filesystems and volumes, run once per recursive entry before any pruning. Each returned dataset is then processed with the per-dataset commands below. |
| `zfs list -H -t snapshot -o name DATASET` | Lists snapshot names for one dataset (explicit, or one found by the recursive listing) in machine-readable form; no recursive traversal is requested here, so retention never spans datasets. Checked failures are recorded and the matching cleanup continuation setting decides whether the outer loop advances to the next dataset. |
| `zfs destroy SNAPSHOT` | Deletes exactly one selected snapshot. No `-r`, force, wildcard, or shell expansion is used. A checked failure stops work inside that dataset. If stderr contains `dataset does not exist` (case-insensitive), the outer loop follows `continue_on_missing_dataset`; otherwise it follows `continue_on_other_failures`. Either category makes the final run fail. |
| `mail -s SUBJECT [--attach FILE ...] RECIPIENT` | Optional external mail delivery using the current log/error files. |
| `python -B modules/mqtt_notifications.py --publish` | Internal timeout-isolated MQTT worker launched only by `notify_mqtt`; credentials/report arrive on stdin. `--publish` is not a public application flag. |
| `python3 -m venv .venv` | Creates an isolated Python environment when desired. |
| `.venv/bin/python -m pip install -r requirements.txt` | Installs `tomli` only when Python <3.11 requires it. |
| `.venv/bin/python -m pip install -r requirements-mqtt.txt` | Installs base requirements plus optional Paho MQTT. |
| `python3 -m venv .venv-build` / `source .venv-build/bin/activate` | Creates and activates the isolated build environment. |
| `python -m pip install -r dependencies.txt` | Installs the complete build dependency set in the active venv. |
| `python -m PyInstaller --clean --noconfirm --distpath dist --workpath build CleanUpInSyncoidSnapshots.spec` | Builds the one-file executable with the active venv, separating intermediates from final output. |
| `deactivate` | Leaves the active venv after building/testing. |
| `sudo apt install python3 python3-venv binutils` | Installs OS build prerequisites on Debian/Ubuntu when needed. |
| `./build-pyinstaller.sh` | Run in a separate disposable project copy to retain the supplied executable. Recreates a clean `.venv-build`, removes prior `build/` and `dist/`, recreates `dist/` empty, installs `dependencies.txt`, runs the one-file PyInstaller spec with explicit build/dist paths, fails unless `dist/` contains exactly one executable named `CleanUpInSyncoidSnapshots`, then smoke-tests that executable. |
| `sudo ./dist/CleanUpInSyncoidSnapshots -c configs/config.toml` | Runs the frozen one-file build. It accepts the same public CLI/config as source mode; Python, Paho and Tomli are bundled, while host `zfs` and optional `mail` remain external. |
| `./dist/CleanUpInSyncoidSnapshots --help` / `--version` | Smoke-safe help/version actions on the frozen build. The rebuilt binary and current source both report 0.0.23. |
| `cp configs/config-example.toml configs/config.toml` | Creates a local editable config from the complete reference. |
| `chmod 600 configs/config.toml` | Protects a config that may hold MQTT credentials and mail destinations. |
| `python3 -B -m unittest discover -s tests -v` | Runs safe regression tests; ZFS/mail are mocked or replaced by stand-in child processes, and real MQTT tests use loopback only. Does not enter `tests/sandbox/` (no `__init__.py`). |
| `sudo CLEANUP_SANDBOX_CONFIRM=I-UNDERSTAND-THIS-CREATES-A-ZFS-POOL tests/sandbox/run_sandbox.sh` | Disposable-VM-only real-environment run: creates a uniquely named file-backed pool, runs the sandbox suite against source and frozen builds, then tears everything down. |

## Files

| File | Why it exists |
| --- | --- |
| `CleanUpInSyncoidSnapshots.py` | Public application entry point and retained cleanup/email/log logic. |
| `modules/config_loader.py` | Single-TOML parsing and validation boundary before destructive work. |
| `configs/config-example.toml` | Tracked reference and complete commented reference for every supported runtime setting. Users copy it to `configs/config.toml`, which is ignored by Git and not included in the release ZIP. |
| `modules/mqtt_notifications.py` | Optional status-report validation and isolated publisher. |
| `requirements.txt` | Python 3.10 TOML parser compatibility dependency. |
| `requirements-mqtt.txt` | Optional Paho dependency plus base requirements. |
| `dependencies.txt` | Complete build dependency entry point: includes MQTT/base requirements, forces Tomli for bundling, and installs PyInstaller plus Jinja2/PyYAML for the regression suite. |
| `requirements-build.txt` | Compatibility include of `dependencies.txt` for existing build callers. |
| `CleanUpInSyncoidSnapshots.spec` | One-file PyInstaller definition. Explicit hidden-import collection includes all Paho and Tomli submodules; project/stdlib modules are discovered normally. |
| `build-pyinstaller.sh` | Build helper that recreates the isolated build venv and leaves the final executable at `dist/CleanUpInSyncoidSnapshots`, then smoke-tests it. |
| `dist/` | Generated final executable output directory. Only the delivered `CleanUpInSyncoidSnapshots` executable is allowed in Git; other contents are ignored. The helper recreates this directory for builds. Runtime logs are created only when running cleanup. |
| `configs/datasets-example` | Original dataset-list example. |
| `configs/hostnames-example` | Original hostname-list example. |
| `examples/CleanUpInSyncoidSnapshots-mqtt-persistent-notification.yaml` | Receive-only example blueprint for final MQTT reports. |
| `tests/test_project.py` | Regression and loopback integration tests. |
| `README.md` | Current usage/configuration documentation only. |
| `VERSIONING.md` | Complete release history and version policy. (The duplicate lowercase `versioning.md`, `VERIFICATION.md` and `PACKAGE_MANIFEST.json` were removed in 0.0.23: internal verification reports are not distributed.) |
| `tests/test_regressions.py` | Regression tests for the bugs fixed in 0.0.23 plus project-wide guard tests. |
| `tests/sandbox/` | Opt-in real-environment sandbox (real ZFS, Syncoid, mail, MQTT); see below and `tests/sandbox/README.md`. |
| `DISCLAIMER.md` | Existing liability/data-loss warning. |
| `.gitignore` | Keeps local runtime TOML/input files, logs, Python caches, virtual environments, and build outputs out of commits while explicitly preserving `configs/config-example.toml` and the required `modules/config_loader.py`. |
| `.github/CODEOWNERS` | Existing repository ownership metadata. |

## Safety boundaries retained

- Configuration validation occurs before `run_cleanup` and therefore before ZFS commands.
- The ZFS runner uses argument lists, never a shell command string.
- Dry-run never calls `zfs destroy` and never removes old log groups.
- Snapshot matching remains limited to exact configured hostnames and the existing Syncoid timestamp pattern.
- `zfs destroy` remains one snapshot at a time with checked failure handling.
- Dataset-level checked ZFS failures always make the final result fail. The two explicit continuation settings only control whether the next configured dataset is attempted; setting either to `false` restores stop-immediately behavior for that category.
- Mail and MQTT remain optional notification layers; neither can make snapshot-selection logic broader.
- Completion publishing stays in the existing timeout-bounded worker and remains non-retained. Live state/events are non-retained; only discovery and last real live result are retained.

## Build specification and shell commands

`CleanUpInSyncoidSnapshots.spec` uses `collect_submodules` to include optional MQTT and TOML fallback modules. `Analysis` resolves the entry point, imports, and dependencies; `PYZ` bundles Python modules; `EXE` creates the console one-file executable. No runtime config or secrets are embedded.

`build-pyinstaller.sh` uses `cd` to select its own project directory, reads optional `PYTHON_BIN` and `VENV_DIR` overrides (defaults: `python3` and `.venv-build`), and removes the selected virtualenv, `build/`, and `dist/` with `rm -rf` before recreating output with `mkdir -p`. Supply a dedicated disposable build-venv path if overriding `VENV_DIR`. `python -m venv` creates isolation; `python -m pip install -r dependencies.txt` installs the declared build dependencies. `pyinstaller --clean --noconfirm --distpath ... --workpath ... SPEC` clears its working cache, replaces output, and separates final output from build intermediates. `find` and `mapfile` enumerate every direct output entry, including hidden entries; shell count/path/regular-file/executable checks reject extra or invalid output. The executable's `--version` and `--help` smoke checks run before success is printed. `set -euo pipefail` aborts on failed commands, undefined variables, and pipeline errors.

The Home Assistant blueprint's `trigger: mqtt` receives reports for one exact configured topic. Its template conditions validate the application/status and apply notification preferences. `persistent_notification.create` displays a report, optionally reusing `notification_id`; it performs no cleanup commands.


## `modules/mqtt_reporting.py` — completion contract and independent live preview

The module docstring contains integration usage. The single adapter observes existing work; it neither selects new cleanup candidates nor issues ZFS, mail, scheduling or HA commands.

| Symbol | What it does and why |
| --- | --- |
| `_text` | Require real strings and optional nonempty values so report fields keep a predictable JSON contract. |
| `_json_text` | Validate native JSON types/finite numbers/string keys and encode UTF-8 without introducing a JSON file. |
| `_json_text.check` | Recursively reject unsupported values and non-string object keys before encoding or publishing. |
| `_dataset_list` | Detach optional dataset diagnostics supplied by actual dataset adapters; omitted diagnostics remain absent. |
| `build_report` | Build typed completion JSON from the authoritative job exit code, cap actual stderr at 4,000 characters, include run/host/time identity, and allow optional extensions without replacing core fields. |
| `encode_report` | Reject inconsistent status/success/exit code, non-boolean flags, invalid identity fields or malformed optional dataset arrays before compact JSON serialization. |
| `_now` | Return a UTC ISO timestamp for live heartbeat and lifecycle events. |
| `make_device_id` | Hash host, stable job and config path for a unique reproducible identity independent of friendly names or manufacturer. |
| `LiveConfig` | Immutable live transport/discovery/event options; passwords are excluded from its repr. Defaults leave live delivery disabled. |
| `LiveConfig.from_mapping` | Adapt supplied live option names and shared broker credentials independently of completion enablement; derive safe heartbeat expiry and device identity. |
| `LiveConfig.from_mapping.certificate` | Expand a certificate path against the application TOML directory, preserving config-relative lookup. |
| `LiveConfig.__post_init__` | Reject invalid live types, topic/device identities, booleans, timeouts, heartbeat/expiry relationships and TLS/auth combinations before workers can start. |
| `LiveConfig.state_topic` | Return this device's non-retained live state topic, separate from completion notifications. |
| `LiveConfig.result_topic` | Return this device's retained last-real-result topic for HA restarts or expired live sensors. |
| `LiveConfig.events_topic` | Return a separate non-retained lifecycle-event topic; LiveNotify flags affect only these messages. |
| `discovery_messages` | Build retained HA sensor discovery with configurable manufacturer, unique IDs, expiring non-retained state and non-expiring last result. Aggregate sensors carry stable role attributes so entity renames work. |
| `LivePreview` | One run's thread-safe in-memory snapshot, outcome records and bounded asynchronous publisher; no job logic or local persistence lives here. |
| `LivePreview.__init__` | Initialize nullable measurements and separate progress/outcome units. outcome_item_unit defaults to item_unit for generic callers; cleanup uses datasets for progress and snapshots for outcomes. |
| `LivePreview._snapshot_locked` | Detach state under its lock and attach job_type, item_unit, outcome_item_unit, run/host identity, runtime and heartbeat without inferring unknown measurements. |
| `LivePreview.snapshot` | Return local observed state for callers/tests; this is not proof of broker delivery. |
| `LivePreview.last_delivery` | Return the last delivery attempt status separately from the actual job status. |
| `LivePreview.final_delivery` | How the terminal drain in `finish` ended: `None` (no live publisher ran, e.g. a dry-run without `LiveMQTTOnDryRun`), `sent`, `failed`, or `cancelled` (still publishing when `LiveFinalWaitSeconds` ran out). Added in 0.0.23 so a lost final update can be reported instead of being silent. |
| `LivePreview.start` | Start at most one daemon only when enabled and allowed for this dry-run; optionally queue a start event without blocking the job thread on networking. |
| `LivePreview.update` | Validate and detach local updates, derive percent only from known positive totals, refresh outcome counts and wake the batching daemon. |
| `LivePreview.record_item` | Record an item's latest success/failure/skipped outcome by name, preserving reasons/optional details without incrementing generic completed/total progress. A set of present names (`_item_names`) makes new names O(1); only a genuine replacement rescans the lists, so large first runs no longer grow quadratically. `update` rebuilds the set when callers replace item lists. |
| `LivePreview.append_stderr` | Append actual supplied child stderr in memory, decoding bytes safely and keeping only the latest 4,000 characters. |
| `LivePreview.finish` | Freeze runtime/outcome exactly once; explicitly label failure, interruption or incomplete work without forcing 100%, queue allowed terminal events and bound the final send wait.  Records the drain outcome in `final_delivery` (`cancelled` when the worker had to be killed). |
| `LivePreview._cancel` | Stop the daemon and kill an active isolated publisher process group, including frozen bootloader descendants. |
| `LivePreview.close` | Reap/cancel live networking with bounded waits; closing without finish does not invent an outcome, so running state expires honestly. |
| `LivePreview._send` | Pass credentials and one message batch on worker stdin, isolate its process group, bound communication and kill/drain failed or timed-out workers without raising job errors. |
| `LivePreview._worker` | Coalesce local changes and heartbeats, periodically republish discovery, send non-retained state/events, retain last real results only, and track delivery independently. |
| `run_worker_if_requested` | Private source/frozen hook: read a batch from stdin, configure verified TLS/auth and call Paho multiple; unexpected publication errors return worker exit 1 without exposing secrets. |
| `configure_reporting` | Normalize supplied option names over legacy aliases, reuse the existing MQTT transport validator, independently construct completion/live options, and reject completion/live topic collisions. Live-only configs do not require or validate an unused completion topic; a local validation sentinel is never published or persisted. |
| `RunReporting` | Cleanup-specific observation adapter: one run ID, actual child stderr, snapshot decisions and optional dataset failures, all in memory. |
| `RunReporting.__init__` | Initialize dataset progress with an unknown total until datasets_file is read (`datasets_configured`, then `datasets_total` once ` : -r` entries are expanded), plus separate snapshot detail counters and the shared friendly name/job/run identity. |
| `RunReporting.start` | Bind the current run context and begin optional live delivery; completion can remain disabled. |
| `RunReporting.update` | Merge project details and compute processed datasets as successful dataset completions plus checked dataset failures. Set total from `datasets_total` when known (datasets to process after expansion and duplicate removal, plus failed expansions), otherwise from datasets_configured after file parsing, keeping progress independent of snapshot outcomes. |
| `RunReporting.listed` | Accumulate matched snapshot names only; listing volume never changes dataset total or processed progress. |
| `RunReporting.item` | Count a separate snapshots_processed detail and record the snapshot outcome/destruction counter; never advance main dataset progress. |
| `RunReporting.selected` | Count the existing algorithm's selected deletion candidates before attempting them, including candidates in a dataset whose destroy later fails. |
| `RunReporting.dataset_completed` | Increment successful dataset completions and synchronize processed progress; the existing cleanup return value and snapshot logic remain unchanged. |
| `RunReporting.dataset_failure` | Keep actual dataset/command/code/stderr diagnostics, increment failed dataset attempts and processed progress without discarding the known file total; avoid duplicate stderr capture. |
| `RunReporting.scan_complete` | Synchronize actual processed counts after the loop; never force completed to total or manufacture success. |
| `RunReporting.capture` | Accumulate actual ZFS/mail stderr across child commands, unmodified except decoding/tail length; never use stdout or log messages as a substitute. |
| `RunReporting.finish` | Finalize independent live state with actual code/error/warning and always close the daemon/reset the observation context.  Returns `LivePreview.final_delivery` (or `None`) so `main` can warn about a lost final live update. |
| `observe` | Best-effort facade used at existing job boundaries; instrumentation errors cannot fail cleanup or replace its exit code. |

| Constant/alias | Why it exists |
| --- | --- |
| `ALIASES`, `REPORTING_KEYS`, `LIVE_KEYS` | Keep accepted supplied/legacy settings explicit so unknown config options still fail before work. Canonical names win without duplicating independent channels. |
| `_CURRENT` | Context-local in-memory observer avoids passing notification objects into every existing cleanup helper. |
| `_json`, `STDERR_LIMIT`, `WORKER_FLAG` | Reuse one strict JSON encoder, one 4,000-character diagnostic limit, and one private worker command. |

## `tests/test_mqtt_reporting.py`

Template-derived live/card checks and project-specific integration checks use fake HA registries, captured local processes and ephemeral localhost MQTT fixtures. They never perform ZFS work or send Pushover/production mail. Every new helper/test is listed below.

| Function/class | What it does and why |
| --- | --- |
| `wait_for` | Bound asynchronous test waits so stuck publisher threads/processes fail visibly. |
| `LiveTests` | Group live  checks and their isolated fixtures. |
| `LiveTests.live` | Supply the LiveTests live fixture/helper for isolated assertions without touching production services. |
| `LiveTests.test_identity_is_stable_and_separates_configs_and_hosts` | Verify identity is stable and separates configs and hosts so the reporting/UI contract stays accurate. |
| `LiveTests.test_config_validation_and_secret_repr` | Verify config validation and secret repr so the reporting/UI contract stays accurate. |
| `LiveTests.test_manufacturer_is_configurable_in_discovery_and_state` | Verify manufacturer is configurable in discovery and state so the reporting/UI contract stays accurate. |
| `LiveTests.test_invalid_manufacturer_names_are_rejected` | Verify invalid manufacturer names are rejected so the reporting/UI contract stays accurate. |
| `LiveTests.test_aggregate_sensors_have_stable_role_markers` | Verify aggregate sensors have stable role markers so the reporting/UI contract stays accurate. |
| `LiveTests.test_disabled_module_maintains_local_progress_without_processes` | Verify disabled module maintains local progress without processes so the reporting/UI contract stays accurate. |
| `LiveTests.test_progress_is_derived_and_unknown_is_null` | Verify progress is derived and unknown is null so the reporting/UI contract stays accurate. |
| `LiveTests.test_rejects_bad_counters_and_direct_status_updates` | Verify rejects bad counters and direct status updates so the reporting/UI contract stays accurate. |
| `LiveTests.test_stderr_tail_and_utf8_replacement` | Verify stderr tail and utf8 replacement so the reporting/UI contract stays accurate. |
| `LiveTests.test_completed_success_has_typed_code_and_shared_identity` | Verify completed success has typed code and shared identity so the reporting/UI contract stays accurate. |
| `LiveTests.test_failure_and_interrupt_do_not_force_progress_to_100` | Verify failure and interrupt do not force progress to 100 so the reporting/UI contract stays accurate. |
| `LiveTests.test_zero_code_with_remaining_work_is_incomplete` | Verify zero code with remaining work is incomplete so the reporting/UI contract stays accurate. |
| `LiveTests.test_finish_is_idempotent_freezes_runtime_and_rejects_late_updates` | Verify finish is idempotent freezes runtime and rejects late updates so the reporting/UI contract stays accurate. |
| `LiveTests.test_close_without_finish_does_not_invent_a_terminal_result` | Verify close without finish does not invent a terminal result so the reporting/UI contract stays accurate. |
| `LiveTests.test_discovery_separates_expiring_state_and_retained_result` | Verify discovery separates expiring state and retained result so the reporting/UI contract stays accurate. |
| `LiveTests.test_live_has_dataset_lists_and_counts` | Verify live has dataset lists and counts so the reporting/UI contract stays accurate. |
| `LiveTests.test_dataset_retries_replace_previous_outcome_and_keep_reasons` | Verify dataset retries replace previous outcome and keep reasons so the reporting/UI contract stays accurate. |
| `LiveTests.test_dataset_lists_and_snapshots_are_detached` | Verify dataset lists and snapshots are detached so the reporting/UI contract stays accurate. |
| `LiveTests.test_failed_items_prevent_zero_code_live_success` | Verify failed items prevent zero code live success so the reporting/UI contract stays accurate. |
| `LiveTests.test_dataset_input_validation_and_no_updates_after_finish` | Verify dataset input validation and no updates after finish so the reporting/UI contract stays accurate. |
| `LiveTests.test_background_heartbeat_and_terminal_batch` | Verify background heartbeat and terminal batch so the reporting/UI contract stays accurate. |
| `LiveTests.test_background_heartbeat_and_terminal_batch.send` | Supply the LiveTests test background heartbeat and terminal batch send fixture/helper for isolated assertions without touching production services. |
| `LiveTests.test_updates_are_local_and_coalesced_while_network_is_slow` | Verify updates are local and coalesced while network is slow so the reporting/UI contract stays accurate. |
| `LiveTests.test_updates_are_local_and_coalesced_while_network_is_slow.slow` | Supply the LiveTests test updates are local and coalesced while network is slow slow fixture/helper for isolated assertions without touching production services. |
| `LiveTests.test_disabled_dry_run_does_not_start_worker` | Verify disabled dry run does not start worker so the reporting/UI contract stays accurate. |
| `LiveTests.test_opted_in_dry_run_never_overwrites_retained_last_result` | Verify opted in dry run never overwrites retained last result so the reporting/UI contract stays accurate. |
| `LiveTests.test_actual_worker_isolation_and_final_payload_with_fake_paho` | Verify actual worker isolation and final payload with fake paho so the reporting/UI contract stays accurate. |
| `LiveTests.test_real_stalled_worker_is_killed_with_bounded_final_wait` | Verify real stalled worker is killed with bounded final wait so the reporting/UI contract stays accurate. |
| `LiveTests.test_failed_delivery_does_not_change_job_outcome` | Verify failed delivery does not change job outcome so the reporting/UI contract stays accurate. |
| `LiveTests.test_frozen_launch_and_tls_worker_hook` | Verify frozen launch and tls worker hook so the reporting/UI contract stays accurate. |
| `LiveTests.test_module_imports_without_paho_and_uses_python310_syntax` | Verify module imports without paho and uses python310 syntax so the reporting/UI contract stays accurate. |
| `Entity` | Represent a fake HA sensor with its device and attributes for offline card rendering. |
| `FakeHA` | Provide an in-memory HA registry/state surface; no installed HA service is contacted. |
| `FakeHA.__init__` | Supply the FakeHA   init   fixture/helper for isolated assertions without touching production services. |
| `FakeHA.sensor` | Supply the FakeHA sensor fixture/helper for isolated assertions without touching production services. |
| `FakeHA.__call__` | Supply the FakeHA   call   fixture/helper for isolated assertions without touching production services. |
| `FakeHA.state_attr` | Supply the FakeHA state attr fixture/helper for isolated assertions without touching production services. |
| `FakeHA.device_id` | Supply the FakeHA device id fixture/helper for isolated assertions without touching production services. |
| `FakeHA.device_attr` | Supply the FakeHA device attr fixture/helper for isolated assertions without touching production services. |
| `FakeHA.device_entities` | Supply the FakeHA device entities fixture/helper for isolated assertions without touching production services. |
| `CardTests` | Group card checks and their isolated fixtures. |
| `CardTests.setUp` | Supply the CardTests setUp fixture/helper for isolated assertions without touching production services. |
| `CardTests.state` | Build actual module payloads for running, success, failure, incomplete, interrupted and unknown-measurement card scenarios. |
| `CardTests.add` | Render actual discovery definitions into fake device sensors, including expired or renamed entities and retained prior results. |
| `CardTests.render` | Render the actual Markdown card with HA-like registry helpers and optional manufacturer filtering. |
| `CardTests.render.as_datetime` | Parse fixture timestamps with a safe default, matching the card's unavailable-time handling. |
| `CardTests.test_yaml_wrapper_preserves_markdown_content` | Verify yaml wrapper preserves markdown content so the reporting/UI contract stays accurate. |
| `CardTests.test_manufacturer_filter_and_custom_name` | Verify manufacturer filter and custom name so the reporting/UI contract stays accurate. |
| `CardTests.test_devices_added_automatically_and_deduplicated` | Verify devices added automatically and deduplicated so the reporting/UI contract stays accurate. |
| `CardTests.test_running_metrics_use_current_state_over_previous_result` | Verify running metrics use current state over previous result so the reporting/UI contract stays accurate. |
| `CardTests.test_expired_terminal_state_uses_retained_result` | Verify expired terminal state uses retained result so the reporting/UI contract stays accurate. |
| `CardTests.test_newer_run_with_lost_heartbeat_does_not_claim_old_success` | Verify newer run with lost heartbeat does not claim old success so the reporting/UI contract stays accurate. |
| `CardTests.test_first_run_without_retained_result_is_visible` | Verify first run without retained result is visible so the reporting/UI contract stays accurate. |
| `CardTests.test_incomplete_and_interrupted_are_explicit` | Verify incomplete and interrupted are explicit so the reporting/UI contract stays accurate. |
| `CardTests.test_unknown_progress_stays_unknown` | Verify unknown progress stays unknown so the reporting/UI contract stays accurate. |
| `CardTests.test_snapshot_results_and_stderr_are_formatted` | Verify snapshot results and stderr are formatted so the reporting/UI contract stays accurate. |
| `CardTests.test_renamed_entities_use_role_markers` | Verify renamed entities use role markers so the reporting/UI contract stays accurate. |
| `CardTests.test_empty_registry_shows_setup_instructions` | Verify empty registry shows setup instructions so the reporting/UI contract stays accurate. |
| `IntegrationTests` | Real cleanup lifecycle with external ZFS/mail/MQTT effects intercepted. |
| `IntegrationTests.run_job` | Run actual main/config/cleanup with real command/error/retention paths, intercept only ZFS subprocess results and MQTT delivery, and return captured live/completion outcomes. |
| `IntegrationTests.run_job.command` | Supply deterministic ZFS list/destroy success, stderr, failure or interrupt; reject every other child command so tests cannot run destructive jobs. |
| `IntegrationTests.run_job.publish` | Capture the real serialized completion report or simulate timeout without contacting any external broker. |
| `IntegrationTests.run_job.adapter` | Retain the real RunReporting instance for assertions after lifecycle finalization. |
| `IntegrationTests.test_success_has_typed_completion_and_honest_snapshot_counts` | Verify success has typed completion and honest snapshot counts so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_destroy_failure_preserves_job_code_child_code_and_actual_stderr_tail` | Verify destroy failure preserves job code child code and actual stderr tail so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_failed_listing_and_interrupt_never_invent_totals_or_success` | Verify failed listings retain the known dataset-file total and advance failed attempts, while interrupts keep the current entry unfinished and preserve the failure/interrupt result. |
| `IntegrationTests.test_completion_and_live_are_independent_in_all_enablement_combinations` | Verify completion and live are independent in all enablement combinations so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_dry_run_skips_snapshot_destruction_and_preserves_last_real_result` | Verify dry run skips snapshot destruction and preserves last real result so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_broker_failures_never_replace_actual_success_or_failure` | Verify broker failures never replace actual success or failure so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_arbitrary_system_exit_is_preserved_even_when_reporting_raises` | Verify arbitrary system exit is preserved even when reporting raises so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_real_run_cmd_stderr_on_success_and_mail_stderr_are_captured_verbatim` | Verify real run cmd stderr on success and mail stderr are captured verbatim so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_canonical_options_legacy_aliases_and_non_mqtt_sections` | Verify canonical options legacy aliases and non mqtt sections so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_generic_completion_has_no_dataset_fields_and_rejects_inconsistent_types` | Verify generic completion has no dataset fields and rejects inconsistent types so the reporting/UI contract stays accurate. |
| `IntegrationTests.test_no_new_application_commands_or_scheduling_and_worker_hook_is_private` | Verify no new application commands or scheduling and worker hook is private so the reporting/UI contract stays accurate. |
| `AutomationTests` | Group automation checks and their isolated fixtures. |
| `AutomationTests.setUp` | Supply the AutomationTests setUp fixture/helper for isolated assertions without touching production services. |
| `AutomationTests.test_topic_guards_pushover_limits_and_actual_completion_payload` | Verify topic guards pushover limits and actual completion payload so the reporting/UI contract stays accurate. |
| `AutomationTests.test_generic_card_hides_dataset_details_and_unmeasured_transfer` | Verify generic card hides dataset details and unmeasured transfer so the reporting/UI contract stays accurate. |
| `LiveBrokerTests` | Group live broker checks and their isolated fixtures. |
| `LiveBrokerTests.exchange` | Run real isolated Paho publishing against an ephemeral localhost listener and return wire messages; no production topic/broker receives anything. |
| `LiveBrokerTests.exchange.serve` | Acknowledge local QoS-1 MQTT packets, capture JSON/retain flags or reject connections, with bounded thread shutdown. |
| `LiveBrokerTests.test_real_paho_live_discovery_state_result_and_event_routing` | Verify real paho live discovery state result and event routing so the reporting/UI contract stays accurate. |
| `LiveBrokerTests.test_real_live_broker_rejection_preserves_job_code` | Verify real live broker rejection preserves job code so the reporting/UI contract stays accurate. |

## Added integration files and private command

- `configs/config.toml`: your local configuration, created by copying `configs/config-example.toml`; ignored by Git and never distributed. The example uses only placeholder credentials and a placeholder completion topic; both channels default disabled.
- `examples/live-preview-card.yaml`: Markdown `content: |` template; manufacturer discovery and stable roles choose actual live or retained result data. Dataset-file progress/current position and separate snapshot outcomes appear for this job; generic item units and null measurements remain meaningful for other jobs. Lost heartbeats never assert a new success.
- `examples/success-failure-automation.yaml`: completion-topic-only Pushover example. An early preview guard and typed/consistent result condition run before actions; title/message are bounded. No sequencing/scheduling action is introduced.
- `python -B modules/mqtt_reporting.py --ha-live-preview-worker`: internal stdin-fed live publisher only; the public application CLI is unchanged. Rebuilt frozen apps dispatch the same private flag before public parsing. The preserved 0.0.16 binary does not implement it.

The existing receive-only persistent-notification blueprint now identifies the application by `job_type`, allowing friendly completion `name`/`title` values without losing its controls.

## Independent-channel edge checks

| Function/class | What it does and why |
| --- | --- |
| `IndependenceEdgeTests` | Protect independent channel, event and preview settings even with a minimal live-only config. |
| `IndependenceEdgeTests.test_live_only_does_not_require_or_validate_a_completion_topic` | Load live-only settings with no completion topic and success notifications disabled; live needs only its own broker/topics. |
| `IndependenceEdgeTests.test_live_event_and_discovery_switches_do_not_suppress_state_or_result` | Disable discovery and all events while verifying non-retained state and retained real results still publish for success/failure. |
| `IndependenceEdgeTests.test_completion_dry_run_switch_never_suppresses_live_or_starts_its_worker` | Verify the completion-only preview gate prevents its worker without changing independent live settings. |


## Dataset-file progress regressions

| Function/class | What it verifies and why |
| --- | --- |
| `DatasetFileProgressTests` | Protect dataset-file progress independently of snapshot counts and actual job outcome. |
| `DatasetFileProgressTests.run_job` | Reuse the existing intercepted real-lifecycle fixture so these tests execute no destructive commands. |
| `DatasetFileProgressTests.test_five_entries_show_two_of_five_before_third_dataset_in_both_modes` | Read five nonblank entries and verify 2/5, 40%, current position 3/5 before the third dataset, in delete and dry-run modes even with no snapshots. |
| `DatasetFileProgressTests.test_failed_entries_advance_position_without_becoming_successful` | All five failed dataset attempts reach 5/5 processed but remain failure, with zero successful dataset completions. |
| `DatasetFileProgressTests.test_stopped_failure_and_midfile_interrupt_leave_remaining_entries_unprocessed` | Stop after one checked failure at 1/5, or interrupt the third entry at 2/5; never force remaining progress. |
| `DatasetFileProgressTests.test_duplicate_entries_and_empty_file_use_exact_existing_input_rules` | Since 0.0.24 a repeated entry is processed and counted once (1/1); blank lines are ignored and a zero total keeps the percent unknown. |
| `DatasetFileProgressTests.test_card_renders_dataset_ratio_and_separate_snapshot_outcomes` | Render the real Markdown card with renamed sensors and show dataset ratio/current position while outcome rows remain snapshots. |


## Package layout and relocation checks

`modules/__init__.py` marks the shared runtime package; it performs no job action. The root app imports `modules.config_loader`, `modules.mqtt_notifications` and `modules.mqtt_reporting`. Intra-package imports are relative. Workers still launch their own absolute source paths, or use the existing frozen hooks. `CleanUpInSyncoidSnapshots.spec` discovers the imported package through the root entry point; the spec and build helper are unchanged, and a rebuilt binary was not tested here.

`configs/` holds both complete TOML examples and the unchanged dataset/hostname examples. Relative configured input paths still resolve against the selected TOML directory, so paired files work after relocation. `examples/` holds all three Home Assistant YAML examples, including the moved persistent-notification blueprint. No standalone JSON example exists.

| Function/class | What it verifies and why |
| --- | --- |
| `LayoutTests` | Protect the requested modules/configs/examples organization without changing job logic or creating duplicate files. |
| `LayoutTests.test_auxiliary_files_have_one_location_in_requested_folders` | Check the relocated files exist exactly where requested, the old runtime/config paths are gone, and internal reports (`PACKAGE_MANIFEST.json`, `VERIFICATION.md`) and the duplicate `versioning.md` are not distributed. |
| `LayoutTests.test_external_cwd_cli_and_config_relative_input_paths` | Run actual source help/version and config loading from outside the project, proving imports and paired input paths work without relying on the shell CWD. |
| `LayoutTests.test_both_source_workers_resolve_modules_from_external_cwd` | Run both real source worker subprocesses under fake Paho from another directory, capturing delivery calls without contacting a broker. |
| `LayoutTests.test_gitignore_keeps_config_examples_visible_and_private_config_ignored` | Use an isolated Git repository to prove configs examples remain visible while site-local config.toml remains ignored. |


## `tests/test_regressions.py` (0.0.23)

Every `BugRegressionTests` test fails on 0.0.22 and passes on 0.0.23 (shown during the 0.0.23 review). `GuardTests` pass on both versions, except where they check names or versions introduced by 0.0.23; they are labelled guard tests.

| Function/class | What it verifies and why |
| --- | --- |
| `quiet_logger` | Logger with only a NullHandler, so tests call real functions without console noise. |
| `write_executable` | Writes a small stand-in program (for example `zfs` or `mail`) and marks it executable; it runs as a real child process. |
| `BugRegressionTests` | Regression tests for the bugs fixed in 0.0.23. `setUp` creates a temporary folder whose name contains spaces. |
| `test_log_retention_never_touches_another_jobs_logs` | Bug A: retention for prefix `Cleanup` deleted `OffsiteCleanup-...` logs (unanchored search). |
| `test_mail_attachment_lookup_ignores_other_jobs` | Bug B: mail attached `job-weekly-...` files to a `job` report (prefix glob). |
| `test_bom_and_crlf_input_files_match_first_host_and_dataset` | Bug C: a byte-order mark became part of the first hostname, silently disabling pruning for it; uses a stand-in `zfs` child. |
| `test_bom_toml_configuration_is_accepted` | Bug C: a TOML file saved with a byte-order mark was rejected as "Invalid statement". |
| `test_command_runner_survives_non_utf8_child_output` | Bug D: invalid UTF-8 from a child raised `UnicodeDecodeError` instead of returning the result. |
| `test_mail_failure_with_non_utf8_stderr_and_err_file_is_reported` | Bug D: a non-UTF-8 `.err` file or mail stderr crashed `MailTo`, losing the failure email/report. |
| `test_live_item_recording_scales_with_large_snapshot_counts` | Bug E: 20,000 snapshot outcomes took ~18 s (quadratic); bound is 5 s and latest-outcome replacement still works. |
| `test_runs_started_in_the_same_second_get_separate_log_files` | Bug M: two real processes started in the same second shared one `.log`/`.err` pair. Skipped as root. |
| `test_mail_recipient_cannot_be_a_mail_option` | Bug T: a recipient such as `-V` was passed to `mail` as an option (prints a version, sends nothing, exits 0). |
| `test_mail_exit_zero_with_error_output_is_not_reported_as_sent` | Bug N (found by the sandbox): a stand-in `mail` printing the exact mailutils 3.20 "Malformed email address" message and exiting 0 was logged as "Mail was sent successfully". |
| `test_mqtt_delivery_failure_is_kept_in_the_err_file` | Bug O (found by the sandbox): `main` with a closed broker port; the `MQTT notification failed` error must remain in the run's `.err` file. |
| `_run_main_with_live` | Helper: runs the real `main()` as a dry-run with live preview enabled (stand-in `zfs`, root check mocked) and returns that run's `.log` text. |
| `test_cancelled_final_live_update_is_logged_as_warning` | Bug P (found by the sandbox): a real worker child whose publish outlasts `LiveFinalWaitSeconds = 0.3` was cancelled silently; now a WARNING naming `LiveFinalWaitSeconds (0.3 s)` is logged. |
| `test_failed_final_live_update_is_logged_as_warning` | Bug P: a final live update to a closed broker port (real paho worker) was lost silently; now a WARNING is logged. |
| `test_reporting_module_version_matches_application` | Bug H: `modules/mqtt_reporting.py` advertised a stale version in HA discovery. |
| `_is_third_party` | Recognises virtual environments by their `pyvenv.cfg` marker, whatever they are named, so privacy scans skip third-party code. |
| `_project_files` | Lists project files, skipping Git data, caches, logs, build output and virtual environments. |
| `GuardTests` | Project-wide invariants. |
| `test_distributed_text_uses_only_reserved_example_values` | Guard (privacy; also fails on 0.0.22, which still had a device-specific example topic and a LAN-only domain): no private IP ranges, `/home/<name>` paths other than `example_user`, LAN-only domains or non-reserved mail domains; failure messages show only file and line, never the value. |
| `test_third_party_detection_uses_pyvenv_marker` | Guard: the venv detection itself works for an arbitrarily named venv. |
| `test_code_map_mentions_every_function_and_class` | Guard: every Python function/class and shell function in the project (tests and sandbox included) is named in this file. |
| `test_application_versions_are_consistent` | Guard: config example, README, VERSIONING and this map name the current version. |

## `tests/sandbox/` — real-environment sandbox (0.0.23)

Opt-in only. No `__init__.py`, so the normal suite never collects it; `test_sandbox.py` skips itself unless `CLEANUP_SANDBOX=1`, the process is root, and a ready sandbox exists. See `tests/sandbox/README.md`.

| File / function | What it does and why |
| --- | --- |
| `sandbox_setup.sh` | Refuses to run without `CLEANUP_SANDBOX_CONFIRM=I-UNDERSTAND-THIS-CREATES-A-ZFS-POOL` and root, refuses an existing or in-repository directory, records ownership in `state.env` before creating anything, creates one uniquely named file-backed pool (`cussbx_<random>`, `cachefile=none`, owner property), a private venv (amqtt, aiosmtpd, paho-mqtt, tomli), a private ISO-8859-1 locale, a generated MQTT password, a `mail` wrapper and private copies of the source/frozen (and optional baseline) application in folders with spaces. |
| `sandbox_setup.sh: die` | Prints an error and stops setup. |
| `sandbox_setup.sh: state` | Appends one plain `KEY=VALUE` line to `state.env` (read back without `eval`/`source`). |
| `sandbox_teardown.sh` | Removes only what setup created: stops the recorded service PID only if its command line names the sandbox, destroys the pool only if its owner property matches and every vdev is a sandbox image file (retries while busy), then deletes the sandbox directory. Every step runs even if one fails; leftovers are reported and make the exit status nonzero. |
| `sandbox_teardown.sh: die` | Refuses to continue when the state file is missing or foreign. |
| `sandbox_teardown.sh: problem` | Reports one leftover item and counts it for the final status. |
| `run_sandbox.sh` | One command: setup, the suite against `source` then `frozen`, an optional informational `baseline` run, then teardown via an EXIT trap; everything is also written to a report file under `/var/tmp`. |
| `run_sandbox.sh: finish` | EXIT trap: always runs teardown and folds its result into the exit status. |
| `sandbox_services.py` | Real local services on 127.0.0.1: an amqtt MQTT broker with password authentication (anonymous refused) and an aiosmtpd SMTP sink that stores each message. Ports go to `services.env`; stops on SIGTERM. |
| `sandbox_services.py: free_port` | Picks a free loopback port. |
| `sandbox_services.py: main` | Hashes the generated password, starts broker and sink, writes `services.env`, waits for SIGTERM, shuts both down (broker shutdown limited to 8 s so the service never outlives the run). |
| `sandbox_services.py: Sink` / `Sink.handle_DATA` | SMTP handler that saves every received message as an `.eml` file. |
| `test_sandbox.py: read_state` | Parses `state.env` without executing it. |
| `test_sandbox.py: app_dir` / `app_command` | Select the application copy and command for the `source`, `frozen` or `baseline` target. |
| `test_sandbox.py: run` / `zfs` / `snapshots` | Run real commands; list one dataset's snapshot names (`-d 1`). |
| `test_sandbox.py: stamp` | Formats timestamps exactly like Syncoid 2.3 (`GMT02:00`, `GMT-05:00`). |
| `test_sandbox.py: sha256_tree` | SHA-256 of every file below a mountpoint, for byte-for-byte comparisons. |
| `test_sandbox.py: setUpModule` / `tearDownModule` | Start/stop the service process; a service that ignores SIGTERM is killed and reported as an error. |
| `test_sandbox.py: Collector` (`__init__`, `_on_message`, `wait_for`, `close`) | Real authenticated paho subscriber that records messages; a fresh one sees only retained messages, like Home Assistant after a restart. |
| `test_sandbox.py: SandboxTests` | One test class; `setUp` creates a unique dataset tree and work folder, `_destroy_base` destroys it and fails loudly if it cannot. |
| `SandboxTests.dataset` / `snap` / `write_inputs` / `config` / `mqtt_settings` | Create datasets with random files, snapshots, input files (optionally raw bytes), TOML configs and MQTT settings with unique topics. |
| `SandboxTests.run_app` | Runs the selected target and records new log files and received mails. |
| `SandboxTests.assert_clean` | After every run: no `Traceback` (unless the documented fatal path is expected), no `--- Logging error ---`, and the MQTT password absent from stdout, stderr, logs and mails. |
| `SandboxTests.log_text` / `mails` | Read this run's logs; parse this run's received mails. |
| `test_01_dry_run_then_delete_exact_selection_with_real_syncoid` | Real Syncoid creates a sync snapshot; dry-run changes nothing and previews exactly the expected set; delete removes exactly that set across offsets, hosts, a dataset with spaces and an invalid timestamp; child datasets untouched; data SHA-256 unchanged; a later incremental Syncoid still works and the replica matches byte for byte. |
| `test_02_missing_dataset_real_message_continuation_and_failure_mail` | Real OpenZFS `dataset does not exist`, continuation and stop behaviour (the stop ends through the existing fatal-error path; a traceback is accepted only for the expected `DatasetFailuresError`); one real failure mail with this run's own attachments, logged as sent without the mail warning. |
| `test_03_bom_and_crlf_input_files` | BOM/CRLF dataset and hostname files work against real ZFS. |
| `test_04_cron_like_environment_short_path_no_tty_closed_stdin` | `PATH=/usr/bin:/bin`, minimal environment, no controlling TTY, stdin closed. |
| `test_05_non_utf8_locale_failure_still_mails` | Real ISO-8859-1 locale and a non-ASCII input path: the failure mail must still be delivered. |
| `test_06_mqtt_completion_live_retained_result_and_no_secret` | Real broker: completion report, 14 retained discovery configs, retained live `last_result` matching each run's `run_id`, wrong password nonfatal and its error kept in the `.err` file, secret never logged; with `LiveFinalWaitSeconds = 5` every final live result is retained with no warning, and with 0.05 s the cut-off final update is logged as a WARNING without touching the `.err` file or exit code. |
| `test_07_two_jobs_same_prefix_same_second_keep_separate_logs` | Two jobs with the same prefix started in the same second keep separate log files. |
| `test_08_same_job_twice_concurrently_documents_no_run_lock` | Observes overlapping identical runs (no run lock): no tracebacks, and any leftover snapshots are reported as failure. |
| `test_09_killed_mid_delete_then_rerun_completes` | SIGKILL during deletion (power loss/OOM), then a rerun completes cleanly. |
| `test_10_malformed_recipient_is_not_reported_as_sent` | Real mailutils with `user@@example.com`: exits 0, nothing delivered; the app must not log success and must keep mailutils' message in `.err`. |
| `test_12_held_snapshot_is_skipped_with_warning_and_older_ones_pruned` | Added in 0.0.25. Real `zfs hold` (unique `syncoid_sbx…` tag) on the newest snapshot of a zvol under a ` : -r` entry, delete with `retain_count = 0`: exit 0, older snapshots destroyed, held one kept with its hold, WARNING lines logged, `.err` empty. A cleanup registered after `setUp` releases the hold first so the base dataset can be destroyed. |
| `test_11_recursive_entry_prunes_each_descendant_separately` | Added in 0.0.24. Real tree under a ` : -r` entry: nested filesystems (one name with spaces), a zvol, an overlapping explicit child line, and a sibling outside the entry. Dry-run reports one line per dataset (the overlap once); delete keeps the newest hostA snapshot and the hostB snapshot in every dataset, leaves the sibling untouched, and file data is unchanged by SHA-256. |

## `tests/test_recursive.py` and `tests/fake_zfs.py` (0.0.24)

`tests/fake_zfs.py` is not a test module (the unittest pattern `test*.py` does not collect it). It is a stand-in `zfs` started as a real child process from `PATH`, so the application's real subprocess path, exit codes and stderr are used. It models only what the application runs, with OpenZFS 2.x semantics from zfs-list(8): without `-r`, `zfs list -t snapshot DATASET` returns only that dataset's snapshots; `-r` adds descendants, `-d N` limits depth; a missing dataset prints `cannot open 'NAME': dataset does not exist` and exits 1. State is a JSON file named by `FAKE_ZFS_STATE`, and every call is appended to `<state>.calls`.

| Function/class | What it verifies/enables and why |
| --- | --- |
| `fake_zfs.py: depth_of` | Depth of a dataset name (number of `/`), used for `-d N`. |
| `fake_zfs.py: descendants` | The dataset and its descendants up to an optional depth, in name order. |
| `fake_zfs.py: main` | Parses the `list`/`destroy` forms, records the call, prints names or the real OpenZFS diagnostic, and removes destroyed snapshots from the state file. A snapshot named in `held` fails with the exact OpenZFS `it's being held` message; one named in `destroy_fails` fails with `permission denied`. |
| `snap` | Builds a Syncoid-style snapshot name for a dataset, day and host. |
| `FakeZfsCase` | Base class: `setUp` creates a temporary folder whose name contains spaces, a `bin dir` with a `zfs` wrapper for `fake_zfs.py`, and a tree `tank/a`, `tank/a/b`, `tank/a/b/c`, `tank/a/example data with spaces`, `tank/other` with two matching and one other-host snapshot each. |
| `FakeZfsCase.write_state` / `remaining` / `calls` | Write the stand-in's state, read remaining snapshots, read the recorded ZFS calls. |
| `FakeZfsCase.run_app` | Writes real input/TOML files and runs the real `main()` with only the root check and log folder patched; returns the exit code and this run's `.log`/`.err` text and asserts neither contains a traceback. Input-file errors propagate as for a missing file; they are recorded in `self.raised`. |
| `RecursiveDatasetTests` | Recursive entry behaviour; each test fails on 0.0.23 unless marked as a guard. |
| `test_recursive_dry_run_covers_every_descendant_with_per_dataset_retention` | `tank/a : -r` with `retain_count = 1` reports 4 datasets and 4 would-delete snapshots (one per dataset); retention across the tree would have selected 7. Siblings are not touched. |
| `test_recursive_delete_destroys_only_selected_snapshots_one_at_a_time` | `: --recursive` in delete mode removes exactly the oldest matching snapshot of each dataset; every destroy names one snapshot with no flags; `-r` appears only in the read-only expansion. |
| `test_option_spellings_spacing_bom_and_crlf` | `name:-r` without spaces, extra spaces, a dataset name with spaces, a byte-order mark and CRLF line endings. |
| `test_unknown_option_stops_before_any_zfs_command` | `: --recurse` raises `ValueError` naming line 2 and no ZFS command runs at all. |
| `test_missing_recursive_dataset_continues_and_fails_the_run` | A recursive entry that does not exist is a continued failure (real OpenZFS message in `.err`), later entries still run, exit code 1. |
| `test_missing_recursive_dataset_stops_before_pruning_when_continuation_is_off` | With `continue_on_missing_dataset = false` the run stops during expansion, before any destroy, even for an earlier plain entry. |
| `test_non_recursive_entry_is_unchanged` | Guard test (passes on 0.0.23 too): a plain line runs exactly the same two ZFS commands as before. |
| `test_listing_with_foreign_snapshots_never_mixes_retention` | Guard test for a synthetic listing that also returns a child's snapshots: they are ignored with a warning and never share retention. Fails on 0.0.23, which had no such check. |
| `test_parse_dataset_line` | Parser cases: plain names, both spellings, colons inside names, unknown option, option without a name. |
| `DuplicateDatasetTests` | Duplicate handling; both tests fail on 0.0.23. |
| `test_dataset_listed_twice_is_processed_and_counted_once` | A dataset listed twice reports 1 would-delete snapshot (0.0.23 reported 2) and logs the skip. |
| `test_explicit_child_and_recursive_parent_overlap_once` | An explicit child followed by its recursive parent lists each dataset's snapshots exactly once, in processing order. |
| `RecursiveLiveProgressTests` | Live progress with expanded datasets. |
| `test_live_total_follows_expanded_dataset_count` | One configured line expanded to three datasets reaches 3/3 live progress; on 0.0.23 the total stayed 1 and the update was rejected. |

## `tests/test_held_snapshots.py` (0.0.25)

Uses `FakeZfsCase` and `snap` from `tests/test_recursive.py` (real `main()`, `tests/fake_zfs.py` child process). Tests fail on 0.0.24 and pass on 0.0.25 unless marked as guard tests.

| Function/class | What it verifies and why |
| --- | --- |
| `HeldSnapshotTests` | Tree with a filesystem, a VM filesystem and a `.block` volume, three Syncoid snapshots each; `setUp` holds the volume's newest snapshot, like Syncoid `--use-hold`. |
| `HeldSnapshotTests.setUp` | Builds the snapshot set and writes the stand-in state with the `held` list. |
| `test_held_newest_is_skipped_and_older_snapshots_are_still_destroyed` | `: -r`, delete, `retain_count = 0`: exit 0, the held snapshot stays, the two older ones and every other dataset's snapshots are destroyed, both WARNING lines and the `zfs holds -r` hint are logged, the `.err` file is empty. On 0.0.24 the run exited 1 and the older snapshots were never attempted. |
| `test_held_snapshot_does_not_hide_a_real_failure` | Guard test (passes on 0.0.24 too): a `permission denied` destroy failure still exits 1 and is reported as an other ZFS failure. |
| `test_held_and_real_failure_in_one_run` | Held volume plus a real failure elsewhere: exit 1 for the real failure only; the held volume still loses its older snapshots and is not named in `.err`. |
| `test_dry_run_is_unchanged` | Guard test (passes on 0.0.24 too): dry-run issues no destroy, so a held snapshot is still reported as would-delete. |
| `HeldErrorClassificationTests` | Classification unit test. |
| `HeldErrorClassificationTests.error` | Builds a `CommandError` for a command and stderr. |
| `test_only_destroy_with_the_hold_message_is_classified_as_held` | Only `zfs destroy` with the hold message counts as held; `zfs list`, `dataset is busy` and `permission denied` do not. |

