# Verification — CleanUpInSyncoidSnapshots 0.0.21

Release date: 2026-11-30. Source and rebuilt executable both report 0.0.21.

## Restored source and scope

Restored `modules/config_loader.py` byte-for-byte from the original 0.0.20
release file. Its SHA-256 matches that release's package manifest:
`4c04aca776b95421ce105a2c1a35c0c074c8588499a9796e97761110403b8587`.

The precise ignore exception keeps this module visible to Git. Existing
configuration/layout tests use the tracked example instead of an ignored local
config, and the Git ignore-rule regression covers the module. The main app
changes only its version constant. MQTT modules, selection, retention, root
enforcement, dry-run, failure continuation and notification policies are unchanged.
The cleaned history remains the baseline. Original disclaimers and all historical
version entries are preserved.

## Checks

- All 141 existing regression tests pass, including source MQTT workers,
  loopback delivery/rejection/timeout, mocked ZFS/mail, configuration validation,
  external-working-directory CLI checks and HA template rendering.
- The unchanged `build-pyinstaller.sh` and spec complete successfully. The helper
  recreates its disposable environment, verifies exactly one executable in `dist/`,
  and runs executable `--version` and `--help`.
- Source and executable help/version pass from an external directory without
  loading config, creating runtime logs or invoking ZFS/mail.
- Python sources/spec compile; shell syntax and Git whitespace checks pass.
- Static binary scanning covers raw bytes and 197 valid recursively discovered
  zlib streams (198 distinct chunks). No original personal email/username or
  correlated private dataset prefix was found. No stream reached the 64 MiB
  inspection limit. Source/package files are also checked for those values.
  This is not exhaustive reverse engineering.
- Five additional tests pass against the actual rebuilt executable: completion
  QoS 0/1/2 delivery, rejection and timeout, plus live discovery/state/result/event
  delivery and rejection. Only loopback mock brokers receive these test messages.
- The ZIP is checked for safe unique paths, CRC integrity, complete file-set
  equality and per-file SHA-256/size/mode agreement. A fresh extraction is checked,
  including source and executable help/version.

## Build platform and dependencies

Linux x86-64, glibc 2.43, Python 3.14.4. Resolved from existing requirements:

```text
altgraph==0.17.5
packaging==26.4
paho-mqtt==2.2.0
pyinstaller==6.22.3
pyinstaller-hooks-contrib==2026.10
setuptools==84.2.1
tomli==2.5.0
```

Python, Paho MQTT and Tomli are bundled. Host ZFS and optional mail/mailx remain
external. Compatibility with older glibc distributions or other architectures
has not been established; rebuild on a compatible target with
`./build-pyinstaller.sh`. This is not a Windows or macOS executable.

## Limits

No production ZFS deletion, real mail delivery, external MQTT service, Home
Assistant deployment or TLS certificate deployment was exercised. Tests use
mocks and loopback fixtures. Source and rebuilt-executable MQTT worker tests passed using loopback fixtures.
The environment initially blocked the extra worker checks; they were completed
after network permission was granted.

The ZIP includes a safe `configs/config.toml` copy of the tracked example; Git
intentionally ignores an editable local config. Examples use fictional
hostname/dataset inputs and disabled notifications. Adapt them before operation.
Existing MQTT topics remain unchanged.

`PACKAGE_MANIFEST.json` describes the ZIP and differences from the cleaned
0.0.20 Git baseline. Its own hash/size are omitted to avoid a circular digest.
The published `SHA256SUMS` covers the ZIP and standalone executable.
