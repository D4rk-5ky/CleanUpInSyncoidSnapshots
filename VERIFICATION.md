# Verification — CleanUpInSyncoidSnapshots 0.0.22 (Next)

Date: 2026-12-03. Baseline: main commit `bb883c573c6f77e0ec01bcafe1d10e3b069731ec` (0.0.21).

## Scope

The replacement Next branch starts directly from main 0.0.21. It retains the restored config loader, modules/configs/examples layout and all current completion/live MQTT reporting features. The earlier Next-only 0.0.17 update is superseded; its older application tree is not merged into this source.

Add `dependencies.txt`, retain `requirements-build.txt` as a compatibility include, point the existing build helper at the new dependency file, and document Python 3 venv/manual PyInstaller steps. Jinja2 and PyYAML are included so the documented full regression suite works in a fresh venv. Ignore environments, build intermediates, caches and extra dist output; include the rebuilt executable. Existing build/ignore tests, documentation, synchronized version ledgers and manifest follow these changes.

The only application source change from main is `__version__` from 0.0.21 to 0.0.22. Every file in `modules/`, the PyInstaller spec and DISCLAIMER.md are byte-for-byte unchanged. The configuration example changes only its version comment. README disclaimer text is preserved. No application behavior, cleanup safety, configuration setting or notification policy is changed.

## Results

- Clean `./build-pyinstaller.sh` build: successful, exactly one executable in `dist/`.
- Full suite with fresh venv dependencies: **141 passed, 0 failed, 0 skipped**.
- Actual frozen completion/live MQTT worker checks: **5 passed**, covering QoS 0/1/2, rejection, process-group timeout and live discovery/state/result/event routing on localhost.
- Source and frozen `--help`, `-h` and `--version`: pass; version is 0.0.22.
- Source and frozen missing arguments, unsupported flag and missing config: fail safely with nonzero exit; no logs created.
- Python source/tests/spec compile; shell syntax and `git diff --check` pass.
- Actual Git ignore checks exclude venvs, build intermediates, caches, extra dist output and private config; allow the executable, dependency file, config example and restored loader.
- All known personal values from the earlier audit are absent from delivered source and the raw/recursively decompressed executable. Binary scan inspected 198 unique chunks and 197 zlib streams without reaching its size limit. This targeted check is not proof that every possible encoded secret is absent.

Reproduce the full suite after installing `dependencies.txt`:

```bash
.venv-build/bin/python -B -m unittest discover -s tests -v
```

## Build environment and executable

Linux x86_64, glibc 2.43, Python 3.14.4. Built in a neutral temporary directory without a personal home-directory name.

```text
altgraph==0.17.5
Jinja2==3.1.6
MarkupSafe==3.0.4
packaging==26.4
paho-mqtt==2.2.0
pyinstaller==6.22.3
pyinstaller-hooks-contrib==2026.10
PyYAML==6.0.4
setuptools==84.2.1
tomli==2.5.0
```

Executable: `dist/CleanUpInSyncoidSnapshots` (9715552 bytes).
SHA-256: `23393d9ac85486f32047ba33d36ff080321a65abe90497f9dada5c1e60d8b633`.

`PACKAGE_MANIFEST.json` lists tracked deliverables with hashes and comparisons against main 0.0.21, excluding its own hash to avoid circular metadata. No venv, temporary build directory, Git internals, private config, runtime logs or caches are delivered. This update publishes the source and executable to Next; it does not create a release/tag or change main.

## Limits

ZFS and mail are mocked; MQTT protocol tests use localhost only. Production snapshots, mail delivery, MQTT credentials/TLS/ACLs and a running Home Assistant instance were not tested. Compatibility with older glibc versions, other architectures and Python 3.10 source mode was not verified. Build on a compatible target as described in README.

The earlier privacy cleanup is preserved in the main ancestry. GitHub's old pull-request refs #1–#5, cached views, forks and old clones remain outside this branch update; this work does not remove those retained copies.
