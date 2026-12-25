#!/usr/bin/env bash
# test_mirror_keeps_thinking_home.sh: output_stream.jsonl* (every streamed think token) is not mirrored and
# not counted, and earlier copies are removed; a heartbeat row's `thinking` reaches the mirror only as length
# and sha256; a row without thinking stays byte-identical; a `thinking` flag is left alone; the home is untouched.
#
# Same harness as test_mirror_skips_empty_thinking.sh. It deletes nothing: the fixture stays in the temp dir.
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
mkdir -p "$INST/notes" "$T/remote.git"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"
# a mirror made before this change holds the stream: the next run must take it out
mkdir -p "$M"; echo '{"k": "think", "s": "old"}' > "$M/output_stream.jsonl.1"
git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

PLAIN='{"ts": "2026-12-15T00:00:00Z", "n": 1, "note": "é"}'
FLAG='{"ts": "2026-12-15T01:00:00Z", "n": 2, "config": {"thinking": true}}'
THINK='{"ts": "2026-12-16T00:00:00Z", "n": 3, "turns": {"answer": {"reply": "hi", "thinking": ["SECRET-ONE", "SECRET-TWO"]}}, "message": {"thinking": "SECRET-THREE"}, "interventions": [{"kind": "retake", "original_thinking": "SECRET-FOUR"}]}'
printf '%s\n%s\n%s\n' "$PLAIN" "$FLAG" "$THINK" > "$INST/heartbeats.jsonl"
echo '{"k": "think", "s": "SECRET-STREAM"}' > "$INST/output_stream.jsonl"
echo '{"k": "think", "s": "SECRET-STREAM"}' > "$INST/output_stream.jsonl.1"
echo mine > "$INST/notes/thoughts.md"

run() {
  env SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    bash "$MIRROR" > "$T/out" 2>&1
}

echo "mirror: thinking stays home (stream, heartbeat rows)"

if run; then pass "a home with a stream and thinking rows mirrors, counts agree"
else fail "run" "$(tail -3 "$T/out")"; fi
if ! ls "$M"/output_stream.jsonl* >/dev/null 2>&1; then pass "no stream in the mirror, earlier copy gone"
else fail "stream mirrored" "$(ls "$M"/output_stream.jsonl*)"; fi
if [ -f "$M/notes/thoughts.md" ]; then pass "the being's own notes are still mirrored"
else fail "notes" "notes/thoughts.md missing from the mirror"; fi
if ! gzip -dc "$M"/heartbeats/*.jsonl.gz | grep -q SECRET; then pass "no thinking text in the mirrored beats"
else fail "beats" "thinking text reached the mirror"; fi
D16="$(gzip -dc "$M/heartbeats/2026-12-16.jsonl.gz")"
H1="$(printf %s SECRET-ONE | sha256sum | cut -d' ' -f1)"
if printf %s "$D16" | python3 -c '
import sys, json; r = json.loads(sys.stdin.read()); a = r["turns"]["answer"]["thinking"]; m = r["message"]["thinking"]
ok = a["thinking_kept_home"] and [p["chars"] for p in a["pieces"]] == [10, 10] and a["pieces"][0]["sha256"] == sys.argv[1] \
     and m["pieces"][0]["chars"] == 12 and r["turns"]["answer"]["reply"] == "hi" \
     and r["interventions"][0]["original_thinking"]["pieces"][0]["chars"] == 11 and r["interventions"][0]["kind"] == "retake"
sys.exit(0 if ok else 1)' "$H1"; then pass "each thinking piece is kept as its length and sha256, the rest of the row intact"
else fail "marker" "$D16"; fi
if [ "$(gzip -dc "$M/heartbeats/2026-12-15.jsonl.gz")" = "$(printf '%s\n%s' "$PLAIN" "$FLAG")" ]; then
  pass "rows without thinking text (a flag of that name included) are byte-identical"
else fail "byte-identical" "$(gzip -dc "$M/heartbeats/2026-12-15.jsonl.gz")"; fi
if grep -q SECRET-ONE "$INST/heartbeats.jsonl" && [ -f "$INST/output_stream.jsonl.1" ]; then
  pass "the being keeps its thinking at home"
else fail "home" "the being's home was changed"; fi

echo '{"k": "think", "s": "more"}' >> "$INST/output_stream.jsonl"
if run && grep -q "no change" "$T/out"; then pass "stream churn alone, and the same thinking rows, publish nothing"
else fail "churn" "$(tail -3 "$T/out")"; fi

echo "mirror keeps thinking home: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
