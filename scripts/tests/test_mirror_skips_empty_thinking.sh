#!/usr/bin/env bash
# test_mirror_skips_empty_thinking.sh: scratch/empty-thinking (whole thinking of answerless turns) is not
# mirrored and not counted; earlier mirrored copies are removed; the rest of scratch/ still is; the home is untouched.
#
# Runs scripts/mirror_being_private.sh end to end against a throwaway instance and a throwaway
# private-context checkout with a bare remote, the same way test_mirror_own_index_gz.sh does.
# It deletes nothing: the small fixture stays in the system temp directory.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIRROR="$(cd "$SCRIPT_DIR/.." && pwd)/mirror_being_private.sh"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1 — $2"; FAIL=$((FAIL + 1)); }

T="$(mktemp -d)"
INST="$T/sage/instances/test-being"
PC="$T/private-context"
M="$PC/beings/test-being"
mkdir -p "$INST/scratch/empty-thinking" "$INST/scratch/notes/empty-thinking" "$T/remote.git" "$T/pruned"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"
# a mirror made before this change holds thinking: the next run must take it out
mkdir -p "$M/scratch/empty-thinking"; echo old > "$M/scratch/empty-thinking/old.txt"
git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

echo '{"ts": "2026-12-15T00:00:00Z", "n": 1}' > "$INST/heartbeats.jsonl"
echo thought > "$INST/scratch/empty-thinking/a.txt"
echo thought > "$INST/scratch/empty-thinking/b.txt"
echo mine > "$INST/scratch/work.py"
echo mine > "$INST/scratch/notes/empty-thinking/kept.md"

run() {
  env SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    bash "$MIRROR" > "$T/out" 2>&1
}

echo "mirror: scratch/empty-thinking"

if run; then pass "a home with thinking mirrors, counts agree"
else fail "run" "$(tail -3 "$T/out")"; fi
if [ ! -e "$M/scratch/empty-thinking" ]; then pass "no thinking in the mirror, earlier copies gone"
else fail "thinking mirrored" "$(ls "$M/scratch/empty-thinking")"; fi
if [ -f "$M/scratch/work.py" ] && [ -f "$M/scratch/notes/empty-thinking/kept.md" ]; then
  pass "the rest of scratch/ is mirrored, a deeper directory of the same name included"
else fail "scratch" "the being's own work is missing from the mirror"; fi
if [ -f "$INST/scratch/empty-thinking/a.txt" ] && [ -f "$INST/scratch/empty-thinking/b.txt" ]; then
  pass "the being keeps its thinking at home"
else fail "home" "the being's home was changed"; fi

# between runs one capture ages out (7-day retention) and two arrive: nothing to publish
mv "$INST/scratch/empty-thinking/a.txt" "$T/pruned/a.txt"
echo c > "$INST/scratch/empty-thinking/c.txt"; echo d > "$INST/scratch/empty-thinking/d.txt"
if run && grep -q "no change" "$T/out"; then pass "thinking churn alone publishes nothing"
else fail "churn" "$(tail -3 "$T/out")"; fi

echo "mirror empty-thinking: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
