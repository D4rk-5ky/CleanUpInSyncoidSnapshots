#!/usr/bin/env bash
# One-command sandbox run: setup -> tests (source, then frozen executable) -> teardown.
# Usage (disposable VM/container only):
#   sudo CLEANUP_SANDBOX_CONFIRM=I-UNDERSTAND-THIS-CREATES-A-ZFS-POOL tests/sandbox/run_sandbox.sh
# Optional: CLEANUP_SANDBOX_BASELINE_DIR=/path/to/older/project also runs an
# informational "baseline" target against that older copy.
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SANDBOX_DIR="${CLEANUP_SANDBOX_DIR:-/var/tmp/cleanup syncoid sandbox $(date +%Y%m%d-%H%M%S)-$$}"
REPORT="${CLEANUP_SANDBOX_REPORT:-/var/tmp/cleanup-syncoid-sandbox-report-$(date +%Y%m%d-%H%M%S).txt}"

# shellcheck disable=SC2329  # invoked by the EXIT trap below
finish() {
    local rc=$?
    if [[ -f "$SANDBOX_DIR/state.env" ]]; then
        "$HERE/sandbox_teardown.sh" "$SANDBOX_DIR" 2>&1 | tee -a "$REPORT" || rc=1
    fi
    echo "sandbox run: exit status $rc; report: $REPORT"
    exit "$rc"
}
trap finish EXIT

: > "$REPORT"
"$HERE/sandbox_setup.sh" "$SANDBOX_DIR" 2>&1 | tee -a "$REPORT"

targets=(source)
if grep -q '^FROZEN_AVAILABLE=1$' "$SANDBOX_DIR/state.env"; then
    targets+=(frozen)
else
    echo "sandbox run: no dist/CleanUpInSyncoidSnapshots; frozen target skipped" | tee -a "$REPORT"
fi

status=0
for target in "${targets[@]}"; do
    echo "=== sandbox target: $target ===" | tee -a "$REPORT"
    if ! CLEANUP_SANDBOX=1 CLEANUP_SANDBOX_DIR="$SANDBOX_DIR" CLEANUP_SANDBOX_TARGET="$target" \
        "$SANDBOX_DIR/venv/bin/python" -B "$HERE/test_sandbox.py" -v 2>&1 | tee -a "$REPORT"; then
        status=1
    fi
done

# Optional, informational: the same tests against an older project copy, to show
# which sandbox tests detect bugs fixed since then. Its failures are expected.
if grep -q '^BASELINE_AVAILABLE=1$' "$SANDBOX_DIR/state.env"; then
    echo "=== sandbox target: baseline (informational; failures expected) ===" | tee -a "$REPORT"
    CLEANUP_SANDBOX=1 CLEANUP_SANDBOX_DIR="$SANDBOX_DIR" CLEANUP_SANDBOX_TARGET=baseline \
        "$SANDBOX_DIR/venv/bin/python" -B "$HERE/test_sandbox.py" -v 2>&1 | tee -a "$REPORT" || true
fi
exit "$status"
