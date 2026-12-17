#!/usr/bin/env bash
# test_mirror_own_index_gz.sh: a graft's own-index is mirrored gzipped, so one that has grown past
# private-context's 9 MB guard no longer stops the whole mirror.
#
# Runs scripts/mirror_being_private.sh end to end against a throwaway instance and a throwaway
# private-context checkout with a bare remote, the same way test_mirror_partial_by_day.sh does.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIRROR="$(cd "$SCRIPT_DIR/.." && pwd)/mirror_being_private.sh"
REAL_GZIP="$(command -v gzip)"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1 — $2"; FAIL=$((FAIL + 1)); }

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
INST="$T/sage/instances/test-being"
PC="$T/private-context"
MG="$PC/beings/test-being/grafts"
mkdir -p "$INST/grafts" "$T/remote.git" "$T/shim"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"; git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

echo '{"ts": "2026-10-22T00:00:00Z", "n": 1}' > "$INST/heartbeats.jsonl"
echo '{"version": 1}' > "$INST/grafts/acct.v1.json"
# Over 9 MiB of line-shaped text, as a real own-index is.
awk 'BEGIN { for (i = 1; i <= 130000; i++) printf "{\"turn\": %d, \"text\": \"some words the being wrote in a turn, kept for its index\"}\n", i }' > "$INST/grafts/acct.v1.own-index.jsonl"
echo '{"turn": 1}' > "$INST/grafts/acct.v2.own-index.jsonl"
[ "$(wc -c < "$INST/grafts/acct.v1.own-index.jsonl")" -gt 9437184 ] || { echo "fixture is not over 9 MiB"; exit 1; }

run() {  # <PATH prefix or empty>
  env ${1:+PATH="$1:$PATH"} SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    bash "$MIRROR" > "$T/out" 2>&1
}
sha() { sha256sum "$1" 2>/dev/null | cut -c1-64; }

echo "mirror: grafts/*.own-index.jsonl.gz"

# 1. an own-index over the guard mirrors, as a .gz that decompresses to the source exactly
if run "" && "$REAL_GZIP" -dc "$MG/acct.v1.own-index.jsonl.gz" | cmp -s - "$INST/grafts/acct.v1.own-index.jsonl" \
   && "$REAL_GZIP" -dc "$MG/acct.v2.own-index.jsonl.gz" | cmp -s - "$INST/grafts/acct.v2.own-index.jsonl"; then
  pass "an own-index over 9 MiB mirrors, and decompresses to the source"
else fail "over the guard" "$(tail -3 "$T/out")"; fi
if [ -e "$MG/acct.v1.own-index.jsonl" ]; then fail "plain copy" "the uncompressed file was mirrored too"
else pass "no uncompressed copy in the mirror"; fi
if [ -f "$MG/acct.v1.json" ]; then pass "the graft itself is mirrored as before"
else fail "graft" "acct.v1.json is missing from the mirror"; fi
good="$(sha "$MG/acct.v1.own-index.jsonl.gz")"

# 2. nothing changed -> the run reports no change (the .gz is not rebuilt into different bytes)
if run "" && [ "$(sha "$MG/acct.v1.own-index.jsonl.gz")" = "$good" ] && grep -q "no change" "$T/out"; then
  pass "unchanged input -> no change"
else fail "no change" "$(tail -3 "$T/out")"; fi

# 3. a mirror made before this change holds the plain file: the next run replaces it with the .gz
"$REAL_GZIP" -dc "$MG/acct.v2.own-index.jsonl.gz" > "$MG/acct.v2.own-index.jsonl"
rm -f "$MG/acct.v2.own-index.jsonl.gz"
git -C "$PC" add -A; git -C "$PC" commit -q -m "as an earlier mirror left it"; git -C "$PC" push -q
if run "" && [ ! -e "$MG/acct.v2.own-index.jsonl" ] && [ -f "$MG/acct.v2.own-index.jsonl.gz" ]; then
  pass "a plain copy from an earlier mirror is replaced by the .gz"
else fail "earlier mirror" "$(tail -3 "$T/out")"; fi

# 4. a new own-index whose compression is cut: the run fails and publishes nothing for it
echo '{"turn": 2}' > "$INST/grafts/acct.v3.own-index.jsonl"
cat > "$T/shim/gzip" <<SH
#!/bin/bash
if [ "\$1" = "-9" ]; then "$REAL_GZIP" -9 -n -c "\${@: -1}" | head -c 10; exit 0; fi
exec "$REAL_GZIP" "\$@"
SH
chmod +x "$T/shim/gzip"
if run "$T/shim"; then fail "cut stream" "the run succeeded"; else
  if [ ! -e "$MG/acct.v3.own-index.jsonl.gz" ] && ! ls -A "$MG" | grep -q '\.tmp$'; then
    pass "a cut stream fails the run; no .gz and no temp left"
  else fail "cut stream" "a cut file or a temp was left"; fi
fi
if run "" && "$REAL_GZIP" -dc "$MG/acct.v3.own-index.jsonl.gz" | cmp -s - "$INST/grafts/acct.v3.own-index.jsonl"; then
  pass "the next healthy run publishes it"
else fail "recovery" "$(tail -3 "$T/out")"; fi

# 5. a source that is gone takes its copy with it, and the counts still agree
rm -f "$INST/grafts/acct.v2.own-index.jsonl"
if run "" && [ ! -e "$MG/acct.v2.own-index.jsonl.gz" ] && [ -f "$MG/acct.v1.own-index.jsonl.gz" ]; then
  pass "source removed -> copy removed, counts agree"
else fail "source removed" "$(tail -3 "$T/out")"; fi

echo "mirror own-index gz: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
