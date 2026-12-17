#!/usr/bin/env bash
# test_mirror_conversations_split.sh: conversations/<name>.jsonl is mirrored as
# conversations/<name>/YYYY-MM.jsonl.gz (SAGE#934, item 8), so an append-only conversation can never
# again hold the whole mirror at the 9 MB guard. cbp-being's reached 13.7 MB and every run from
# 2026-11-25 failed there, leaving the being's record only on cbp.
#
# Runs scripts/mirror_being_private.sh end to end against a throwaway instance and a throwaway
# private-context checkout with a bare remote, like test_mirror_partial_by_day.sh.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIRROR="$(cd "$SCRIPT_DIR/.." && pwd)/mirror_being_private.sh"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1 — $2"; FAIL=$((FAIL + 1)); }

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
INST="$T/sage/instances/test-being"
PC="$T/private-context"
mkdir -p "$INST/conversations" "$T/remote.git"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"; git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

echo '{"ts": "2026-10-22T00:00:00Z", "n": 1}' > "$INST/heartbeats.jsonl"
echo '{"note": "x"}' > "$INST/journal.md"
C="$INST/conversations"
{
  echo '{"ts": "2026-10-03T10:00:00Z", "seq": 1, "from": "seat", "text": "hello"}'
  echo '{"ts": "2026-10-03T10:01:00Z", "seq": 2, "from": "test-being", "text": "hi"}'
  echo ''
  echo '{"ts": "2026-11-12T09:00:00Z", "seq": 3, "from": "seat", "text": "november"}'
} > "$C/seat.jsonl"
echo '{"ts": "2026-11-20T08:00:00Z", "seq": 1, "from": "dp", "text": "from dp"}' > "$C/dp.jsonl"
echo '{"peer": "seat"}' > "$C/seat.meta.json"

OUT="$PC/beings/test-being/conversations"
run() {
  env SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    bash "$MIRROR" > "$T/out" 2>&1
}
sha() { sha256sum "$1" 2>/dev/null | cut -c1-64; }
rows() { cat "$@" 2>/dev/null | grep -cv '^[[:space:]]*$'; }

echo "mirror: conversations split by month"

# A plain copy left by an earlier mirror run (as on cbp today) must not survive.
mkdir -p "$OUT"; cp "$C/seat.jsonl" "$OUT/seat.jsonl"

# 1. split by month, every row present, the plain file and blank lines gone, the meta file copied
if run && [ -f "$OUT/seat/2026-10.jsonl.gz" ] && [ -f "$OUT/seat/2026-11.jsonl.gz" ] \
   && [ -f "$OUT/dp/2026-11.jsonl.gz" ] && [ -f "$OUT/seat.meta.json" ] && [ ! -e "$OUT/seat.jsonl" ] \
   && [ "$(gzip -dc "$OUT"/seat/*.jsonl.gz | grep -cv '^[[:space:]]*$')" = "$(rows "$C/seat.jsonl")" ]; then
  pass "split by month; rows, meta and no plain copy"
else fail "split" "$(tail -4 "$T/out")"; ls -R "$OUT" >&2; fi
if [ "$(git -C "$T/remote.git" log --oneline | wc -l)" -ge 2 ]; then pass "pushed"
else fail "pushed" "remote has no mirror commit"; fi
oct="$(sha "$OUT/seat/2026-10.jsonl.gz")"

# 2. unchanged source -> byte-identical months -> no change
if run && grep -q "no change" "$T/out" && [ "$(sha "$OUT/seat/2026-10.jsonl.gz")" = "$oct" ]; then
  pass "unchanged input -> no change"
else fail "deterministic" "$(tail -3 "$T/out")"; fi

# 3. an appended row rewrites only its own month
echo '{"ts": "2026-11-13T09:00:00Z", "seq": 4, "from": "test-being", "text": "later"}' >> "$C/seat.jsonl"
if run && [ "$(sha "$OUT/seat/2026-10.jsonl.gz")" = "$oct" ] \
   && [ "$(gzip -dc "$OUT/seat/2026-11.jsonl.gz" | wc -l)" = "2" ]; then
  pass "append rewrites only the changed month"
else fail "append" "$(tail -3 "$T/out")"; fi

# 4. a conversation over the 9 MB guard (the cbp failure) now mirrors, and nothing published is over it
python3 - "$C/big.jsonl" <<'PY'
import json, sys
with open(sys.argv[1], "w") as f:
    for i in range(24000):
        m = 1 + i % 6
        f.write(json.dumps({"ts": f"2026-{m:02d}-15T00:00:00Z", "seq": i, "from": "seat",
                            "text": f"row {i} " + "words of a long reply " * 22}) + "\n")
PY
size=$(stat -c %s "$C/big.jsonl")
if [ "$size" -gt 9437184 ] && run && [ -z "$(find "$PC/beings/test-being" -type f -size +9M)" ] \
   && [ "$(gzip -dc "$OUT"/big/*.jsonl.gz | wc -l)" = "24000" ]; then
  pass "a $(( size / 1048576 )) MB conversation mirrors; no published file over 9 MB"
else fail "over the guard" "size=$size; $(tail -3 "$T/out")"; fi

# 5. one oversized row is elided, not dropped, and the row count still agrees
python3 -c 'import json; print(json.dumps({"ts": "2026-12-01T00:00:00Z", "seq": 9, "from": "seat", "text": "x" * 1500000}))' >> "$C/dp.jsonl"
if run && gzip -dc "$OUT/dp/2026-12.jsonl.gz" | grep -q '"elided_by_mirror": true' \
   && grep -q "oversized row(s) elided" "$T/out"; then
  pass "oversized row elided and counted"
else fail "elide" "$(tail -3 "$T/out")"; fi

# 6. a conversation whose source is gone takes its mirror directory with it
rm -f "$C/big.jsonl"
if run && [ ! -e "$OUT/big" ]; then pass "removed source -> mirror directory removed"
else fail "removal" "$(tail -3 "$T/out")"; fi

# 6b. corruption cases the conversation readers already survive (SAGE #652): malformed text and
# non-object JSON rows between valid turns. Each is kept verbatim under `unparsed`, the valid turns
# on both sides are kept, and the run succeeds (NOVA HOLD on #935).
{
  echo '{"ts": "2026-11-01T00:00:00Z", "seq": 1, "from": "seat", "text": "before"}'
  echo '{"ts": "2026-11-01T00:01:00Z", "seq": 2, "text": "cut off'
  echo '[1, 2]'
  echo '42'
  echo '"just a string"'
  echo 'null'
  echo '{"ts": "2026-11-01T00:02:00Z", "seq": 3, "from": "seat", "text": "after"}'
} > "$C/odd.jsonl"
if run && [ "$(gzip -dc "$OUT/odd/unparsed.jsonl.gz" | wc -l)" = "5" ] \
   && [ "$(gzip -dc "$OUT/odd/2026-11.jsonl.gz" | wc -l)" = "2" ] \
   && gzip -dc "$OUT/odd/unparsed.jsonl.gz" | grep -qx '\[1, 2\]' \
   && gzip -dc "$OUT/odd/unparsed.jsonl.gz" | grep -qx 'null'; then
  pass "malformed and non-object rows kept as unparsed; neighbours kept; run succeeds"
else fail "corruption cases" "$(tail -4 "$T/out")"; fi
rm -f "$C/odd.jsonl"

# 7. membot.log over the guard (cbp's second blocker, 17.8 MB) goes gzipped and decompresses exactly
for i in $(seq 1 160000); do echo "[23:29:33] Hamming search: sign_zero blended 70%/30%, $i patterns"; done > "$INST/membot.log"
MG="$PC/beings/test-being/membot.log.gz"
if [ "$(stat -c %s "$INST/membot.log")" -gt 9437184 ] && run && [ -f "$MG" ] \
   && [ ! -e "$PC/beings/test-being/membot.log" ] && gzip -dc "$MG" | cmp -s - "$INST/membot.log"; then
  pass "membot.log over 9 MB published gzipped, byte-exact"
else fail "membot.log" "size=$(stat -c %s "$INST/membot.log"); $(tail -3 "$T/out")"; fi
rm -f "$INST/membot.log"
if run && [ ! -e "$MG" ]; then pass "membot.log gone -> its .gz goes too"
else fail "membot.log removal" "$(tail -3 "$T/out")"; fi

echo "  $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
