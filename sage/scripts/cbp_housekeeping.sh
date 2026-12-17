#!/bin/bash
# CBP housekeeping: the jobs that rode on cbp_raising.sh and must not stop if raising does.
#
# pub retired scheduled raising on 2026-12-15 (SAGE #934 item 10) and found that its raising timer
# also carried the being's private mirror. cbp's carries three such jobs:
#   1. the private mirror of cbp-being's record
#   2. starting sage-daemon when it is down
#   3. pulling the shared SAGE checkout
# They run here on their own schedule, in that order: the record first, so that nothing below can
# cost a backup. One job failing never stops the next; the exit status says whether any did.
#
# It holds no session, calls no model and starts no beat. cbp_raising.sh still does these steps
# itself while it is scheduled. The two share one lock, because they pull the same checkout and
# publish through the same private one: whichever starts second waits for the first to finish.
#
# Schedule (crontab, offset from raising's 01/07/13/19):
#   20 4,10,16,22 * * * <SAGE>/sage/scripts/cbp_housekeeping.sh >> /tmp/cbp-housekeeping.log 2>&1
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SAGE_DIR="${SAGE_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
INSTANCE_NAME="${CBP_INSTANCE_NAME:-cbp-qwen3.8-distill-4b}"
INSTANCE="$SAGE_DIR/sage/instances/$INSTANCE_NAME"
PRIVATE_CONTEXT="${PRIVATE_CONTEXT:-$(cd "$SAGE_DIR/.." && pwd)/private-context}"
export SAGE_PORT="${SAGE_PORT:-8760}"
DAEMON_BIN="${SAGE_DAEMON_BIN:-$SAGE_DIR/sage-rs/target/release/sage-daemon}"

LOCK="${CBP_SAGE_LOCK:-/tmp/cbp-sage-shared.lock}"
LOCK_WAIT="${CBP_SAGE_LOCK_WAIT:-3600}"

say(){ echo "[cbp-housekeeping $(date -u +%FT%TZ)] $*"; }
failed=()

exec 9>>"$LOCK" || { say "ERROR: cannot open $LOCK; nothing was done" >&2; exit 1; }
if ! flock -w "$LOCK_WAIT" 9; then
    say "ERROR: another run held $LOCK for ${LOCK_WAIT}s; nothing was done" >&2
    exit 1
fi

# --- 1. The record ---
if SAGE_INSTANCE="$INSTANCE" PRIVATE_CONTEXT="$PRIVATE_CONTEXT" SAGE_BEING="cbp-being" \
   SEAT_ID="cbp-claude" SAGE_INSTANCE_LEGACY_NAME="$INSTANCE_NAME" \
   "$SAGE_DIR/scripts/mirror_being_private.sh"; then
    say "record mirrored"
else
    say "ERROR: private mirror FAILED: the record exists only on this machine until it succeeds" >&2
    failed+=(mirror)
fi

# --- 2. The daemon ---
# A listener on the port is enough. A busy machine can miss a short health check, and a second
# daemon must not be started for that. The binary is never built here: on cbp every cargo run goes
# through cargo-serial. The daemon outlives this script, so it must not inherit the lock (9>&-).
if [ -n "$(lsof -t -i ":$SAGE_PORT" 2>/dev/null || true)" ]; then
    say "daemon is listening on $SAGE_PORT"
elif [ ! -x "$DAEMON_BIN" ]; then
    say "ERROR: daemon is down and $DAEMON_BIN is missing; build it with cargo-serial" >&2
    failed+=(daemon)
elif SAGE_MACHINE=cbp SAGE_MODEL=qwen3.8-distill:4b SAGE_BEING=cbp-being \
     SAGE_BEING_INSTANCE="$INSTANCE" SAGE_NO_BROWSER=1 SAGE_DIR="$SAGE_DIR" \
     SAGE_DAEMON_BIN="$DAEMON_BIN" bash "$SAGE_DIR/sage/scripts/ensure_daemon_rs.sh" 9>&-; then
    say "daemon started"
else
    say "ERROR: daemon did not start" >&2
    failed+=(daemon)
fi

# --- 3. The code ---
# Fast-forward only, and never a stash: the being's live state is uncommitted in this tree, and a
# stash that fails to come back once ran the being on old files for two hours (2026-10-08, #395).
# A refused pull changes nothing and waits for a person.
if [ -n "$(git -C "$SAGE_DIR" ls-files -u)" ]; then
    say "ERROR: $SAGE_DIR has unmerged paths; not pulling" >&2
    failed+=(pull)
elif [ "$(git -C "$SAGE_DIR" symbolic-ref -q --short HEAD)" != "main" ]; then
    say "ERROR: $SAGE_DIR is not on main; not pulling" >&2
    failed+=(pull)
elif git -C "$SAGE_DIR" pull --ff-only -q origin main; then
    say "code at $(git -C "$SAGE_DIR" rev-parse --short HEAD)"
else
    say "ERROR: fast-forward pull refused; the checkout is unchanged" >&2
    failed+=(pull)
fi

if [ "${#failed[@]}" -gt 0 ]; then
    say "done, with failures: ${failed[*]}" >&2
    exit 1
fi
say "done"
