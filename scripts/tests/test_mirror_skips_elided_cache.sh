#!/usr/bin/env bash
# test_mirror_skips_elided_cache.sh: scratch/elided (the tool loop's 24-hour cache) is not mirrored and
# not counted; everything else under scratch/ still is, and the being's own home is left alone.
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
mkdir -p "$INST/scratch/elided" "$INST/scratch/notes/elided" "$T/remote.git" "$T/pruned"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"
# a mirror made before this change holds cached results: the next run must take them out
mkdir -p "$M/scratch/elided"; echo old > "$M/scratch/elided/old.txt"
git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

echo '{"ts": "2026-12-15T00:00:00Z", "n": 1}' > "$INST/heartbeats.jsonl"
echo cached > "$INST/scratch/elided/a.txt"
echo cached > "$INST/scratch/elided/b.txt"
echo mine > "$INST/scratch/work.py"
echo mine > "$INST/scratch/notes/elided/kept.md"

run() {
  env SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    bash "$MIRROR" > "$T/out" 2>&1
}

echo "mirror: scratch/elided"

if run; then pass "a home with cached results mirrors, counts agree"
else fail "run" "$(tail -3 "$T/out")"; fi
if [ ! -e "$M/scratch/elided" ]; then pass "no cached result in the mirror, earlier copies gone"
else fail "cache mirrored" "$(ls "$M/scratch/elided")"; fi
if [ -f "$M/scratch/work.py" ] && [ -f "$M/scratch/notes/elided/kept.md" ]; then
  pass "the rest of scratch/ is mirrored, a deeper directory named elided included"
else fail "scratch" "the being's own work is missing from the mirror"; fi
if [ -f "$INST/scratch/elided/a.txt" ] && [ -f "$INST/scratch/elided/b.txt" ]; then
  pass "the being keeps its cache"
else fail "home" "the being's home was changed"; fi

# between runs one cached file goes (as the loop's pruning does) and two arrive: nothing to publish
mv "$INST/scratch/elided/a.txt" "$T/pruned/a.txt"
echo c > "$INST/scratch/elided/c.txt"; echo d > "$INST/scratch/elided/d.txt"
if run && grep -q "no change" "$T/out"; then pass "cache churn alone publishes nothing"
else fail "churn" "$(tail -3 "$T/out")"; fi

echo "mirror elided cache: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
