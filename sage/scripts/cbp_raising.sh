#!/bin/bash
# CBP SAGE raising session + auto-commit
# Runs a raising session, snapshots state, commits results, pushes to origin.
# Schedule: every 6 hours via crontab (1,7,13,19 — offset from other machines).

set -e

# Overridable only so the pull/restore step can be driven against a throwaway repo in tests
# (sage/gateway/tests/test_cbp_raising_restore.py); cron sets neither.
SAGE_DIR="${SAGE_DIR:-/home/dp/ai-workspace/SAGE}"
export PYTHONPATH="$SAGE_DIR"
LOG_DIR="${CBP_RAISING_LOG_DIR:-/tmp/cbp-raising-logs}"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/raising-$(date +%Y%m%d-%H%M).log"

exec > >(tee -a "$LOG_FILE") 2>&1

echo "[CBP-Raising] $(date -u +'%Y-%m-%d %H:%M UTC') — Starting raising session"

cd "$SAGE_DIR"

# One run at a time with cbp_housekeeping.sh: both pull this checkout and publish the being's record
# through the same private-context checkout. Held until this script exits.
exec 9>>"${CBP_SAGE_LOCK:-/tmp/cbp-sage-shared.lock}"
if ! flock -w "${CBP_SAGE_LOCK_WAIT:-3600}" 9; then
    echo "[CBP-Raising] ERROR: another run held the shared lock too long. NOT raising." >&2
    exit 4
fi

# --- Step 0: never raise on top of a failed restore ---
# A conflicted `git stash pop` (Step 1, below) leaves unmerged paths in this tree and the being's
# live state in the stash. A later firing must not raise on that tree either: refuse until a
# person has resolved it. Failed restore => no raising, on this run and every run after it.
if [ -n "$(git ls-files -u)" ]; then
    echo "[CBP-Raising] ERROR: $SAGE_DIR has unmerged paths (a failed stash restore?)." >&2
    echo "[CBP-Raising] ERROR: NOT raising. Check 'git -C $SAGE_DIR status' and 'git -C $SAGE_DIR stash list'." >&2
    exit 3
fi

# --- Step 1: Pull latest code ---
echo "[CBP-Raising] Pulling latest code..."
git pull --ff-only origin main 2>&1 || {
    echo "[CBP-Raising] WARNING: git pull --ff-only failed, trying rebase..."
    # Track whether THIS run actually stashed anything; only pop if so.
    # Unconditional `git stash pop` could pop a stale stash from a prior
    # run and silently inject merge markers into the working tree.
    STASH_BEFORE=$(git stash list | wc -l)
    git stash -q 2>/dev/null
    git pull --rebase origin main 2>&1 || {
        echo "[CBP-Raising] WARNING: git pull failed, continuing with local state"
        # A conflicted rebase left in place blocks the pop below, so the
        # being's uncommitted state stays in the stash and it runs on the
        # committed (old) files. Happened 2026-10-08 14:00Z for ~2h.
        # Only when a rebase is actually in progress: a pull that failed before
        # rebasing (network, auth) has nothing to abort, and a bare `--abort`
        # would then fail and kill the run under `set -e`.
        if [ -d "$(git rev-parse --git-path rebase-merge)" ] || \
           [ -d "$(git rev-parse --git-path rebase-apply)" ]; then
            git rebase --abort
        fi
    }
    if [ "$(git stash list | wc -l)" -gt "$STASH_BEFORE" ]; then
        # Named by sha, which does not move when another stash is pushed; stash@{0} does.
        STASH_SHA=$(git rev-parse -q --verify 'stash@{0}')
        if ! git stash pop -q; then
            # FAILED RESTORE => NO RAISING (GPT HOLD on #395 at d1a32c808). Going on would run the
            # being on committed/old state while its live state sits stranded in the stash: the
            # dangerous state this step exists to prevent. Stop before any beat, leave the stash
            # exactly where it is (git keeps a conflicted pop's entry; nothing here drops it), and
            # say where it is and how to get it back. Step 0 refuses later firings until resolved.
            {
                echo "[CBP-Raising] ERROR: FAILED RESTORE: git stash pop conflicted after the pull."
                echo "[CBP-Raising] ERROR: the being's live state is preserved in stash $STASH_SHA (stash@{0} now)."
                echo "[CBP-Raising] ERROR: the working tree holds a partial, conflicted restore. NOT raising."
                echo "[CBP-Raising] ERROR: recover: cd $SAGE_DIR && git status   # resolve the conflicted files, then"
                echo "[CBP-Raising] ERROR:          git reset -q, and only once its content is in the tree:"
                echo "[CBP-Raising] ERROR:          git stash drop stash@{N}   # the entry whose 'git rev-parse stash@{N}' is $STASH_SHA"
                echo "[CBP-Raising] ERROR:   or restart the restore: git reset --merge && git stash apply $STASH_SHA"
            } >&2
            exit 2
        fi
    fi
}

# --- Step 2: Ensure Ollama is running ---
if ! curl -s http://localhost:11434/api/tags >/dev/null 2>&1; then
    echo "[CBP-Raising] WARNING: Ollama not responding on port 11434"
    exit 1
fi

# --- Step 3: Ensure daemon is running (sage-rs Rust binary on 8760) ---
# Cutover 2026-06-06: switched from Python sage.gateway.sage_daemon (port 8750,
# ~400-580 MB RSS, interpreted) to sage-rs Rust binary (port 8760, ~12 MB RSS,
# compiled). See shared-context/forum/cbp-sage-rs-sprint7-env-var-paths-2026-06-06.md
# for the cutover note + SAGE/sage-rs/CUTOVER.md for the recipe.
export SAGE_PORT="${SAGE_PORT:-8760}"
export SAGE_NO_BROWSER=1
SAGE_DAEMON_BIN="$SAGE_DIR/sage-rs/target/release/sage-daemon"
DAEMON_PID=$(lsof -t -i :$SAGE_PORT 2>/dev/null || true)
if [ -z "$DAEMON_PID" ]; then
    echo "[CBP-Raising] Starting Rust SAGE daemon (sage-rs)..."
    # SAGE_BEING / SAGE_BEING_INSTANCE: the entity /chat and /conversations talk to (SAGE #81).
    SAGE_MACHINE=cbp SAGE_MODEL=qwen3.8-distill:4b SAGE_BEING=cbp-being \
    SAGE_BEING_INSTANCE="$SAGE_DIR/sage/instances/cbp-qwen3.8-distill-4b" \
        nohup "$SAGE_DAEMON_BIN" > /tmp/sage-daemon.log 2>&1 9>&- &
    sleep 5
fi
# Rust binary is compiled — no interpreter-stale-code restart needed.
# If the binary itself needs an update, rebuild manually via:
#   cd "$SAGE_DIR/sage-rs" && cargo build --release && pkill sage-daemon
# Next cron firing will pick up the new binary cleanly.
echo "[CBP-Raising] Daemon PID: $(lsof -t -i :$SAGE_PORT 2>/dev/null || echo 'not running')"

# --- Step 4: Run the raising session ---
# SAGE_TOOLS=1 turns on the governed tool offer at the end of the session (default OFF):
# the being emits an intent as member `cbp-being`, the shared hestia law judges it, and
# only an allowed act runs and is witnessed (sage/raising/scripts/run_nomad_raising.sh has
# the reasoning). Wired 2026-09-12 with the qwen3.8-distill:4b mind, which calls tools natively.
export SAGE_TOOLS=1
echo "[CBP-Raising] Running governed raising session (SAGE_TOOLS=$SAGE_TOOLS)..."
python3 -m sage.raising.scripts.ollama_raising_session \
    --machine cbp \
    --model qwen3.8-distill:4b \
    -c 2>&1

# --- Step 5: Snapshot state ---
# Canonical CBP raising model = qwen3.8-distill:4b since 2026-09-12: empero Qwen3.8-4B-Distill
# (Q6_K, MTP head stripped, RENDERER/PARSER qwen3.5), built per sage/scripts/models/README.md.
# Same being as cbp-gemma3-4b (cbp_sage_lct, 240 sessions carried); see that instance's
# MIGRATION.md. 6.0 GB at num_ctx 16384, 100% GPU under the Windows host's ~2.5 GB hold,
# ~40 tok/s, native tools + thinking. gemma3-4b instance retained for rollback + A/B.
# Prior arcs: qwen3.5:0.8b through session 122 (April 29); gemma3:4b sessions 123-240
# (2026-04-18 to 2026-08-06); gemma4:e2b attempted 2026-06-03 (spills ~73% to CPU here).
INSTANCE_DIR="sage/instances/cbp-qwen3.8-distill-4b"

echo "[CBP-Raising] Snapshotting state..."
python3 -m sage.scripts.snapshot_state --machine cbp --model qwen3.8-distill:4b 2>&1 || {
    echo "[CBP-Raising] WARNING: snapshot_state failed, continuing"
}

# Read session number and phase from identity
IDENTITY_FILE="$INSTANCE_DIR/identity.json"
SESSION_NUM=$(python3 -c "
import json
with open('$SAGE_DIR/$IDENTITY_FILE') as f:
    print(json.load(f)['identity']['session_count'])
" 2>/dev/null || echo "?")

PHASE=$(python3 -c "
import json
with open('$SAGE_DIR/$IDENTITY_FILE') as f:
    print(json.load(f)['development']['phase_name'])
" 2>/dev/null || echo "?")

# --- Step 6: Dream consolidation (Claude reviews the session) ---
echo "[CBP-Raising] Running dream consolidation..."
python3 -m sage.raising.scripts.dream_consolidation \
    --instance "$INSTANCE_DIR" \
    --session "$SESSION_NUM" 2>&1 || {
    echo "[CBP-Raising] Dream consolidation skipped (claude --print not available or timed out)"
}

# --- Step 7: Regenerate fleet snapshot ---
echo "[CBP-Raising] Updating SESSION_FOCUS.md..."
python3 -m sage.scripts.generate_primer 2>/dev/null || true

# --- Step 7: Mirror the being's record PRIVATELY. Nothing is published. ---
# Until 2026-09-20 this step ran `git add "$INSTANCE_DIR/"`, committed, and pushed to PUBLIC SAGE
# every 6 h — journal, notes and both conversations, dp's turns included. That was deliberate while
# the being was small. dp, 2026-09-19/20: existing public records are retained; being records are
# private going forward (shared-context/FLEET_BROADCAST_being_records_private.md). So this step no
# longer stages the instance dir at all, and the record goes to private-context instead.
#
# KNOWN RESIDUE until the being moves to sage/instances/cbp-being/ (ignored): the already-tracked
# files under $INSTANCE_DIR show as modified in `git status`. Do not `git add -A` in this tree.
PRIVATE_CONTEXT_DIR="$(cd "$SAGE_DIR/.." && pwd)/private-context"
if SAGE_INSTANCE="$SAGE_DIR/$INSTANCE_DIR" PRIVATE_CONTEXT="$PRIVATE_CONTEXT_DIR" \
   SAGE_BEING="cbp-being" SEAT_ID="cbp-claude" \
   SAGE_INSTANCE_LEGACY_NAME="$(basename "$INSTANCE_DIR")" \
   "$SAGE_DIR/scripts/mirror_being_private.sh"; then
    echo "[CBP-Raising] Session $SESSION_NUM ($PHASE) mirrored privately."
else
    # Loud, and non-fatal: a failed mirror must not look like a finished session, and must not
    # tempt anyone back to the public push as a fallback.
    echo "[CBP-Raising] ERROR: private mirror FAILED — the record exists only on this machine until it succeeds." >&2
fi

echo "[CBP-Raising] $(date -u +'%Y-%m-%d %H:%M UTC') — Done."
