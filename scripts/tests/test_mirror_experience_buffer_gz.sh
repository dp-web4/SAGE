#!/usr/bin/env bash
# test_mirror_experience_buffer_gz.sh: experience_buffer.json (the home's and each snapshots/ copy) is
# mirrored gzipped, so one that has grown past private-context's 9 MB guard no longer stops the mirror.
# The instance is reached through a symlink, as Sprout's is (sage/instances/<being> -> the being's home).
#
# Runs scripts/mirror_being_private.sh end to end against a throwaway instance and a throwaway
# private-context checkout with a bare remote, the same way test_mirror_own_index_gz.sh does.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIRROR="$(cd "$SCRIPT_DIR/.." && pwd)/mirror_being_private.sh"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1 — $2"; FAIL=$((FAIL + 1)); }

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
HOME_DIR="$T/being-home"
INST="$T/sage/instances/test-being"
PC="$T/private-context"
M="$PC/beings/test-being"
mkdir -p "$HOME_DIR/snapshots" "$T/sage/instances" "$T/remote.git"
ln -s "$HOME_DIR" "$INST"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"; git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

echo '{"ts": "2026-12-15T00:00:00Z", "n": 1}' > "$INST/heartbeats.jsonl"
echo '{"name": "test-being"}' > "$INST/account.json"
# Over 9 MiB of JSON, as Sprout's buffer is.
awk 'BEGIN { printf "["; for (i = 1; i <= 260000; i++) printf "%s{\"salience\": %d, \"text\": \"an experience the being kept\"}", (i > 1 ? "," : ""), i; printf "]" }' > "$INST/experience_buffer.json"
cp "$INST/experience_buffer.json" "$INST/snapshots/experience_buffer.json"
[ "$(wc -c < "$INST/experience_buffer.json")" -gt 9437184 ] || { echo "fixture is not over 9 MiB"; exit 1; }

run() {
  env SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    bash "$MIRROR" > "$T/out" 2>&1
}
sha() { sha256sum "$1" 2>/dev/null | cut -c1-64; }

echo "mirror: experience_buffer.json.gz"

# 1. a buffer over the guard mirrors, home and snapshot, as .gz that decompress to the source exactly
if run && gzip -dc "$M/experience_buffer.json.gz" | cmp -s - "$INST/experience_buffer.json" \
   && gzip -dc "$M/snapshots/experience_buffer.json.gz" | cmp -s - "$INST/snapshots/experience_buffer.json"; then
  pass "a buffer over 9 MiB mirrors (home and snapshot), and decompresses to the source"
else fail "over the guard" "$(tail -3 "$T/out")"; fi
if [ -e "$M/experience_buffer.json" ] || [ -e "$M/snapshots/experience_buffer.json" ]; then
  fail "plain copy" "the uncompressed file was mirrored too"
else pass "no uncompressed copy in the mirror"; fi
if [ -f "$M/account.json" ]; then pass "other files are mirrored as before"
else fail "other files" "account.json is missing from the mirror"; fi
good="$(sha "$M/experience_buffer.json.gz")"

# 2. nothing changed -> no change (the .gz is not rebuilt into different bytes)
if run && [ "$(sha "$M/experience_buffer.json.gz")" = "$good" ] && grep -q "no change" "$T/out"; then
  pass "unchanged input -> no change"
else fail "no change" "$(tail -3 "$T/out")"; fi

# 3. the buffer grows -> the .gz follows it
echo ' ' >> "$INST/experience_buffer.json"
if run && gzip -dc "$M/experience_buffer.json.gz" | cmp -s - "$INST/experience_buffer.json"; then
  pass "a changed buffer is republished"
else fail "changed" "$(tail -3 "$T/out")"; fi

# 4. a mirror made before this change holds the plain file: the next run replaces it with the .gz
echo '[]' > "$M/snapshots/experience_buffer.json"
git -C "$PC" add -A; git -C "$PC" commit -q -m "as an earlier mirror left it"; git -C "$PC" push -q
if run && [ ! -e "$M/snapshots/experience_buffer.json" ] && [ -f "$M/snapshots/experience_buffer.json.gz" ]; then
  pass "a plain copy from an earlier mirror is replaced by the .gz"
else fail "earlier mirror" "$(tail -3 "$T/out")"; fi

# 5. a source that is gone takes its copy with it, and the check still holds
rm -f "$INST/snapshots/experience_buffer.json"
if run && [ ! -e "$M/snapshots/experience_buffer.json.gz" ] && [ -f "$M/experience_buffer.json.gz" ]; then
  pass "source removed -> copy removed, check holds"
else fail "source removed" "$(tail -3 "$T/out")"; fi

echo "mirror experience_buffer gz: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
