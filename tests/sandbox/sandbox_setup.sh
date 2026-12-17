#!/usr/bin/env bash
# Create a disposable real-ZFS sandbox for CleanUpInSyncoidSnapshots (see README.md).
# Intended ONLY for a disposable VM or container. Creates one uniquely named,
# file-backed pool plus a private directory; touches nothing else.
set -euo pipefail

CONFIRM_VALUE="I-UNDERSTAND-THIS-CREATES-A-ZFS-POOL"
REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"

die() {
    echo "sandbox setup: ERROR: $*" >&2
    exit 1
}

state() {
    # Plain KEY=VALUE lines; readers split on the first '=' and never eval them.
    printf '%s=%s\n' "$1" "$2" >> "$STATE_FILE"
}

[[ "${CLEANUP_SANDBOX_CONFIRM:-}" == "$CONFIRM_VALUE" ]] \
    || die "refusing to run: set CLEANUP_SANDBOX_CONFIRM=$CONFIRM_VALUE (disposable VM/container only)"
[[ "$(id -u)" -eq 0 ]] || die "must run as root (creates a ZFS pool)"
[[ $# -eq 1 ]] || die "usage: sandbox_setup.sh SANDBOX_DIR"
SANDBOX_DIR="$1"
[[ "$SANDBOX_DIR" == /* ]] || die "SANDBOX_DIR must be an absolute path"
[[ ! -e "$SANDBOX_DIR" ]] || die "SANDBOX_DIR already exists; choose a new, unused path"
case "$SANDBOX_DIR/" in
    "$REPO_DIR"/*) die "SANDBOX_DIR must be outside the repository" ;;
esac
for tool in zpool zfs syncoid python3 mail localedef setsid truncate; do
    command -v "$tool" >/dev/null 2>&1 || die "required tool not found: $tool"
done

SANDBOX_ID="$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')"
POOL="cussbx_${SANDBOX_ID}"
if zpool list -H -o name "$POOL" >/dev/null 2>&1; then
    die "pool name collision: $POOL"
fi

mkdir -p -- "$(dirname -- "$SANDBOX_DIR")"
mkdir -m 700 -- "$SANDBOX_DIR"
mkdir -m 700 -- "$SANDBOX_DIR/images" "$SANDBOX_DIR/bin" "$SANDBOX_DIR/work"
STATE_FILE="$SANDBOX_DIR/state.env"
IMAGE="$SANDBOX_DIR/images/disk0.img"
# Record ownership BEFORE creating anything, so teardown can clean up partial setups.
state SANDBOX_ID "$SANDBOX_ID"
state SANDBOX_DIR "$SANDBOX_DIR"
state POOL "$POOL"
state IMAGE "$IMAGE"
state OWNER_PROPERTY "org.example:cleanup-sandbox"

truncate -s 1G -- "$IMAGE"
# cachefile=none: the pool is never auto-imported after a reboot of the VM.
zpool create -o cachefile=none \
    -O mountpoint="$SANDBOX_DIR/mnt" \
    -O "org.example:cleanup-sandbox=$SANDBOX_ID" \
    "$POOL" "$IMAGE"
echo "sandbox setup: created pool $POOL on $IMAGE"

# Python environment for the real broker/SMTP sink and for running the source app.
python3 -m venv -- "$SANDBOX_DIR/venv"
"$SANDBOX_DIR/venv/bin/python" -m pip install --quiet \
    "amqtt>=0.11" "aiosmtpd>=1.4" "paho-mqtt>=2.1,<3" "tomli>=2,<3"

# A real ISO-8859-1 locale, generated privately (LOCPATH), for non-UTF-8 tests.
mkdir -m 755 -- "$SANDBOX_DIR/locale"
if localedef -i da_DK -f ISO-8859-1 "$SANDBOX_DIR/locale/da_DK.ISO-8859-1" 2>/dev/null; then
    state LATIN1_LOCALE "da_DK.ISO-8859-1"
else
    echo "sandbox setup: WARNING: could not build da_DK.ISO-8859-1; locale test will skip" >&2
fi

# Generated MQTT credential; never printed, stays inside the sandbox directory.
umask 077
od -An -N18 -tx1 /dev/urandom | tr -d ' \n' > "$SANDBOX_DIR/mqtt-password"
umask 022
state MQTT_USER "sandbox_user"

# `mail` wrapper: the real GNU mailutils binary, delivering to the local SMTP sink.
REAL_MAIL="$(command -v mail)"
cat > "$SANDBOX_DIR/bin/mail" <<EOF
#!/bin/sh
SMTP_PORT=\$(sed -n 's/^SMTP_PORT=//p' "$SANDBOX_DIR/services.env")
exec "$REAL_MAIL" --no-config --mailer="smtp://127.0.0.1:\$SMTP_PORT" "\$@"
EOF
chmod 755 "$SANDBOX_DIR/bin/mail"

# Private copies of the application, in folders whose names contain spaces.
mkdir -p -- "$SANDBOX_DIR/app source"
cp -a -- "$REPO_DIR/CleanUpInSyncoidSnapshots.py" "$REPO_DIR/modules" "$REPO_DIR/configs" "$SANDBOX_DIR/app source/"
find "$SANDBOX_DIR/app source" -name '__pycache__' -prune -exec rm -rf {} +
if [[ -x "$REPO_DIR/dist/CleanUpInSyncoidSnapshots" ]]; then
    mkdir -p -- "$SANDBOX_DIR/app frozen"
    cp -a -- "$REPO_DIR/dist/CleanUpInSyncoidSnapshots" "$SANDBOX_DIR/app frozen/"
    state FROZEN_AVAILABLE 1
fi

if [[ -n "${CLEANUP_SANDBOX_BASELINE_DIR:-}" ]]; then
    [[ -f "$CLEANUP_SANDBOX_BASELINE_DIR/CleanUpInSyncoidSnapshots.py" ]] \
        || die "CLEANUP_SANDBOX_BASELINE_DIR does not contain CleanUpInSyncoidSnapshots.py"
    mkdir -p -- "$SANDBOX_DIR/app baseline"
    cp -a -- "$CLEANUP_SANDBOX_BASELINE_DIR/CleanUpInSyncoidSnapshots.py" "$CLEANUP_SANDBOX_BASELINE_DIR/modules" \
        "$CLEANUP_SANDBOX_BASELINE_DIR/configs" "$SANDBOX_DIR/app baseline/"
    find "$SANDBOX_DIR/app baseline" -name '__pycache__' -prune -exec rm -rf {} +
    state BASELINE_AVAILABLE 1
fi

state READY 1
echo "sandbox setup: ready in $SANDBOX_DIR"
