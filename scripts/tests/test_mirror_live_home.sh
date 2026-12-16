#!/usr/bin/env bash
# test_mirror_live_home.sh: the home changes while the mirror runs. What came or went during the copy
# does not fail the run; a file that was there throughout and is not in the mirror still does, and so
# does a file the mirror must never hold.
#
# Runs scripts/mirror_being_private.sh end to end against a throwaway instance and a throwaway
# private-context checkout with a bare remote, like the other mirror tests. An `rsync` placed first on
# PATH runs the real one with a change to the home (BEFORE_COPY, AFTER_COPY) on either side of it, so
# each change lands between the script's two listings.
# It deletes nothing outside its own fixture, which stays in the system temp directory.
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
export INST M
mkdir -p "$INST/scratch" "$INST/conversations" "$INST/grafts" "$T/remote.git" "$T/bin"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"
git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

REAL_RSYNC="$(command -v rsync)"; export REAL_RSYNC
cat > "$T/bin/rsync" <<'SH'
#!/usr/bin/env bash
eval "${BEFORE_COPY:-:}"
"$REAL_RSYNC" "$@"; rc=$?
eval "${AFTER_COPY:-:}"
exit "${FORCE_RC:-$rc}"
SH
chmod +x "$T/bin/rsync"

echo '{"ts": "2026-12-15T00:00:01Z", "n": 1}' > "$INST/heartbeats.jsonl"
echo '{"ts": "2026-12-15T00:00:00Z", "text": "hello"}' > "$INST/conversations/seat.jsonl"
for f in keep.md work.py old1.txt old2.txt; do echo "$f" > "$INST/scratch/$f"; done
echo '{"p": 1}' > "$INST/heartbeat.partial.jsonl"
echo log > "$INST/membot.log"
echo '{"g": 1}' > "$INST/grafts/a.v1.own-index.jsonl"
echo key > "$INST/identity.sealed"

run() {   # run [VAR=value ...]
  env SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    PATH="$T/bin:$PATH" "$@" bash "$MIRROR" > "$T/out" 2>&1
}
head_of() { git -C "$PC" rev-parse HEAD; }
beats() { gzip -dc "$M"/heartbeats/*.jsonl.gz | wc -l | tr -d ' '; }

echo "mirror: a home that changes during the copy"

if run; then pass "a still home mirrors"; else fail "still home" "$(tail -2 "$T/out")"; fi

if run AFTER_COPY='echo new > "$INST/scratch/new.md"' && [ ! -e "$M/scratch/new.md" ]; then
  pass "a file added after the copy does not fail the run"
else fail "file added" "$(tail -2 "$T/out")"; fi
if run && [ -f "$M/scratch/new.md" ]; then pass "the next run takes it"
else fail "file added, next run" "$(tail -2 "$T/out")"; fi

# here the mirror holds MORE than the home does afterwards
if run AFTER_COPY='rm "$INST/scratch/old1.txt"' && [ -e "$M/scratch/old1.txt" ]; then
  pass "a file pruned after the copy does not fail the run"
else fail "file pruned" "$(tail -2 "$T/out")"; fi
if run && [ ! -e "$M/scratch/old1.txt" ]; then pass "the next run drops it"
else fail "file pruned, next run" "$(tail -2 "$T/out")"; fi

if run BEFORE_COPY='echo x > "$INST/scratch/blink.md"' AFTER_COPY='rm "$INST/scratch/blink.md"'; then
  pass "a file that came and went during the copy does not fail the run"
else fail "file came and went" "$(tail -2 "$T/out")"; fi

if run BEFORE_COPY='rm "$INST/scratch/old2.txt"' FORCE_RC=24; then
  pass "rsync 24 (a file vanished before it was copied) does not fail the run"
else fail "rsync 24" "$(tail -2 "$T/out")"; fi
h=$(head_of)
if ! run FORCE_RC=23 && grep -q "rsync (23)" "$T/out" && [ "$(head_of)" = "$h" ]; then
  pass "any other rsync error still fails, and publishes nothing"
else fail "rsync 23" "$(tail -2 "$T/out")"; fi

# these two land between the first count and the split, so the mirror holds more than the first count
if run AFTER_COPY='echo "{\"ts\": \"2026-12-15T00:00:02Z\", \"n\": 2}" >> "$INST/heartbeats.jsonl"' \
   && [ "$(beats)" = 2 ]; then pass "a beat written during the run does not fail it"
else fail "beat" "$(tail -2 "$T/out")"; fi
if run AFTER_COPY='echo "{\"ts\": \"2026-12-15T00:00:03Z\", \"text\": \"hi\"}" >> "$INST/conversations/seat.jsonl"'; then
  pass "a conversation row written during the run does not fail it"
else fail "row" "$(tail -2 "$T/out")"; fi
if run AFTER_COPY='echo "{\"ts\": \"2026-12-15T00:00:03Z\", \"p\": 2}" >> "$INST/heartbeat.partial.jsonl"' \
   && [ "$(gzip -dc "$M"/heartbeat.partial/*.jsonl.gz | wc -l | tr -d ' ')" = 2 ]; then
  pass "a partial row written during the run does not fail it"
else fail "partial row" "$(tail -2 "$T/out")"; fi

# half a beat on disk when the split reads it
printf '{"ts": "2026-12-15T00:00:04Z", ' >> "$INST/heartbeats.jsonl"
if run && [ "$(beats)" = 2 ] && [ ! -e "$M/heartbeats/unparsed.jsonl.gz" ]; then
  pass "a half-written beat is left for the next run"
else fail "half beat" "$(tail -2 "$T/out")"; fi
echo '"n": 3}' >> "$INST/heartbeats.jsonl"
if run && [ "$(beats)" = 3 ]; then pass "the next run takes it whole"
else fail "half beat, next run" "$(tail -2 "$T/out")"; fi

# what must still fail, and publish nothing
h=$(head_of)
if ! run AFTER_COPY='rm "$M/scratch/keep.md"' && grep -q "not in the mirror, first: ./scratch/keep.md" "$T/out" \
     && [ "$(head_of)" = "$h" ]; then
  pass "a file missing from the mirror fails, and is named"
else fail "missing" "$(tail -2 "$T/out")"; fi
# a listing that fails says nothing about the mirror, so it must not read as agreement
printf '#!/bin/sh\n[ -e "%s/find-ran" ] || { : > "%s/find-ran"; exit 1; }\nexec "%s" "$@"\n' \
  "$T" "$T" "$(command -v find)" > "$T/bin/find"; chmod +x "$T/bin/find"
if ! run && grep -q "listed no files" "$T/out" && [ "$(head_of)" = "$h" ]; then
  pass "an empty first listing fails"
else fail "empty listing" "$(tail -2 "$T/out")"; fi
rm "$T/bin/find"
# one file missing while another arrives: equal counts, which a count alone calls agreement
if ! run BEFORE_COPY='echo y > "$INST/scratch/late.md"' \
     AFTER_COPY='rm "$M/scratch/work.py" "$INST/scratch/late.md"' && grep -q "work.py" "$T/out"; then
  pass "a missing file is not hidden by one that arrived"
else fail "missing hidden" "$(tail -2 "$T/out")"; fi
if ! run AFTER_COPY='cp "$INST/identity.sealed" "$M/identity.sealed"' \
     && grep -q "must not: ./identity.sealed" "$T/out" && [ "$(head_of)" = "$h" ]; then
  pass "a sealed identity in the mirror fails, and is not published"
else fail "sealed" "$(tail -2 "$T/out")"; fi
# a record that shrank is not a busy home
cp "$INST/heartbeats.jsonl" "$T/beats"
if ! run AFTER_COPY='echo "{\"ts\": \"2026-12-15T00:00:01Z\", \"n\": 1}" > "$INST/heartbeats.jsonl"' \
     && grep -q "beat count mismatch" "$T/out"; then pass "beats lost during the run fail it"
else fail "beats lost" "$(tail -2 "$T/out")"; fi
cp "$T/beats" "$INST/heartbeats.jsonl"
cp "$INST/conversations/seat.jsonl" "$T/rows"
if ! run AFTER_COPY='echo "{\"ts\": \"2026-12-15T00:00:00Z\"}" > "$INST/conversations/seat.jsonl"' \
     && grep -q "conversation row count mismatch" "$T/out"; then pass "conversation rows lost during the run fail it"
else fail "rows lost" "$(tail -2 "$T/out")"; fi
cp "$T/rows" "$INST/conversations/seat.jsonl"
cp "$INST/heartbeat.partial.jsonl" "$T/partial"
if ! run AFTER_COPY='echo "{\"p\": 1}" > "$INST/heartbeat.partial.jsonl"' \
     && grep -q "partial row count mismatch" "$T/out"; then pass "partial rows lost during the run fail it"
else fail "partial lost" "$(tail -2 "$T/out")"; fi
cp "$T/partial" "$INST/heartbeat.partial.jsonl"
# a day file the home has no beats for: the mirror holds more than the home ever did
if ! run AFTER_COPY='echo "{\"n\": 0}" | gzip -c > "$M/heartbeats/2020-01-01.jsonl.gz"' \
     && grep -q "beat count mismatch" "$T/out"; then pass "more beats than the home ever had fails"
else fail "extra beats" "$(tail -2 "$T/out")"; fi
rm "$M/heartbeats/2020-01-01.jsonl.gz"
if run; then pass "and the home mirrors again afterwards"; else fail "recovery" "$(tail -2 "$T/out")"; fi

echo "mirror live home: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
