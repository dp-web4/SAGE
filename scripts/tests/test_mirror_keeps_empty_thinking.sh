#!/usr/bin/env bash
# test_mirror_keeps_empty_thinking.sh: scratch/empty-thinking (whole thinking of answerless turns) IS mirrored
# and counted (dp, 2026-12-25: a being's thinking is archived, read only to improve the environment, never quoted).
# SAGE #1037 excluded it and #1039 reverted that; this test fails if an exclusion is added back.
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
mkdir -p "$INST/scratch/empty-thinking" "$T/remote.git"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"
git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

echo '{"ts": "2026-12-15T00:00:00Z", "n": 1}' > "$INST/heartbeats.jsonl"
echo thought > "$INST/scratch/empty-thinking/a.txt"
echo mine > "$INST/scratch/work.py"

run() {
  env SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    bash "$MIRROR" > "$T/out" 2>&1
}

echo "mirror: scratch/empty-thinking is archived"

if run; then pass "a home with thinking mirrors, counts agree"
else fail "run" "$(tail -3 "$T/out")"; fi
if [ -f "$M/scratch/empty-thinking/a.txt" ]; then pass "thinking is in the mirror"
else fail "thinking not mirrored" "scratch/empty-thinking/a.txt missing from the mirror"; fi
if [ -f "$M/scratch/work.py" ]; then pass "the rest of scratch/ is mirrored"
else fail "scratch" "the being's own work is missing from the mirror"; fi
if [ -f "$INST/scratch/empty-thinking/a.txt" ]; then pass "the being keeps its thinking at home"
else fail "home" "the being's home was changed"; fi

# a new capture arrives: it is published
echo more > "$INST/scratch/empty-thinking/b.txt"
if run && [ -f "$M/scratch/empty-thinking/b.txt" ]; then pass "a new capture is published"
else fail "new capture" "$(tail -3 "$T/out")"; fi

echo "mirror empty-thinking: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
