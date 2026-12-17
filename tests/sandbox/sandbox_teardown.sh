#!/usr/bin/env bash
# Remove ONLY what sandbox_setup.sh created. Every step runs even if an earlier one
# fails; anything left behind is reported and makes the exit status nonzero.
set -uo pipefail

die() {
    echo "sandbox teardown: ERROR: $*" >&2
    exit 1
}

[[ "$(id -u)" -eq 0 ]] || die "must run as root"
[[ $# -eq 1 ]] || die "usage: sandbox_teardown.sh SANDBOX_DIR"
SANDBOX_DIR="$1"
STATE_FILE="$SANDBOX_DIR/state.env"
[[ -f "$STATE_FILE" ]] || die "no sandbox state file at $STATE_FILE; refusing to touch anything"

declare -A S=()
while IFS= read -r line; do
    [[ "$line" == *=* ]] || continue
    S["${line%%=*}"]="${line#*=}"
done < "$STATE_FILE"
[[ "${S[SANDBOX_DIR]:-}" == "$SANDBOX_DIR" ]] || die "state file belongs to another directory"
POOL="${S[POOL]:-}"
IMAGE="${S[IMAGE]:-}"
SANDBOX_ID="${S[SANDBOX_ID]:-}"
[[ "$POOL" == cussbx_* && -n "$SANDBOX_ID" && "$IMAGE" == "$SANDBOX_DIR/images/"* ]] \
    || die "state file is incomplete or not a sandbox state file"

problems=0
problem() {
    echo "sandbox teardown: LEFT BEHIND: $*" >&2
    problems=$((problems + 1))
}

# 1. Stop service processes the tests started (only PIDs whose command line is ours).
if [[ -f "$SANDBOX_DIR/services.pid" ]]; then
    pid="$(cat "$SANDBOX_DIR/services.pid")"
    if [[ "$pid" =~ ^[0-9]+$ ]] && [[ -r "/proc/$pid/cmdline" ]] \
        && grep -qF -- "$SANDBOX_DIR" < <(tr '\0' ' ' < "/proc/$pid/cmdline"); then
        kill -TERM "$pid" 2>/dev/null
        for _ in $(seq 1 20); do
            [[ -d "/proc/$pid" ]] || break
            sleep 0.5
        done
        if [[ -d "/proc/$pid" ]]; then
            kill -KILL "$pid" 2>/dev/null
            sleep 1
        fi
        [[ -d "/proc/$pid" ]] && problem "service process $pid still running"
    fi
fi

# 2. Destroy the pool only after proving it is the sandbox's own pool.
if zpool list -H -o name "$POOL" >/dev/null 2>&1; then
    owner="$(zfs get -H -o value "${S[OWNER_PROPERTY]}" "$POOL" 2>/dev/null)"
    # Tab-separated (-H) so vdev paths containing spaces stay intact.
    mapfile -t vdevs < <(zpool list -v -H -P "$POOL" 2>/dev/null | awk -F'\t' '$2 ~ /^\// {print $2}')
    owned=1
    [[ "$owner" == "$SANDBOX_ID" ]] || owned=0
    [[ "${#vdevs[@]}" -ge 1 ]] || owned=0
    for vdev in "${vdevs[@]}"; do
        [[ "$vdev" == "$SANDBOX_DIR/images/"* ]] || owned=0
    done
    if [[ "$owned" -ne 1 ]]; then
        problem "pool $POOL exists but ownership checks failed (property/vdevs); NOT destroyed"
    else
        destroyed=0
        for attempt in 1 2 3 4 5 6; do
            if zpool destroy "$POOL" 2>/dev/null; then
                destroyed=1
                break
            fi
            echo "sandbox teardown: pool busy (attempt $attempt); retrying" >&2
            sleep 2
        done
        if [[ "$destroyed" -ne 1 ]]; then
            zpool destroy -f "$POOL" 2>&1 || true
        fi
        zpool list -H -o name "$POOL" >/dev/null 2>&1 && problem "pool $POOL"
    fi
fi

# 3. Remove the sandbox directory (keys, password, images, venv, logs) if the pool is gone.
if ! zpool list -H -o name "$POOL" >/dev/null 2>&1; then
    rm -rf --one-file-system -- "$SANDBOX_DIR" || true
    [[ -e "$SANDBOX_DIR" ]] && problem "directory $SANDBOX_DIR"
else
    problem "directory $SANDBOX_DIR kept because pool $POOL still exists"
fi

if [[ "$problems" -ne 0 ]]; then
    echo "sandbox teardown: $problems item(s) left behind" >&2
    exit 1
fi
echo "sandbox teardown: removed pool $POOL and $SANDBOX_DIR"
