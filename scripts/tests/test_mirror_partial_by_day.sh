#!/usr/bin/env bash
# test_mirror_partial_by_day.sh: heartbeat.partial.jsonl is published as one gzip per day, a finished day
# is never rewritten, and a failed write never publishes a cut file (NOVA HOLD at 012ae47c on SAGE #509).
#
# Runs scripts/mirror_being_private.sh end to end against a throwaway instance and a throwaway
# private-context checkout with a bare remote. The failed write is real: a `python3` first on PATH puts a
# file-size limit on the partial split alone, so the write stops partway, as on a full disk. AFTER_SPLIT
# runs between the split and the check.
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
D="$PC/beings/test-being/heartbeat.partial"
OLD="$PC/beings/test-being/heartbeat.partial.jsonl.gz"
SRC="$INST/heartbeat.partial.jsonl"
mkdir -p "$INST" "$T/remote.git" "$T/bin"
git init -q --bare "$T/remote.git"
git init -q "$PC"
git -C "$PC" config user.name test; git -C "$PC" config user.email test@example.invalid
git -C "$PC" remote add origin "$T/remote.git"
echo seed > "$PC/README"; git -C "$PC" add -A; git -C "$PC" commit -q -m seed
git -C "$PC" push -q -u origin HEAD 2>/dev/null

REAL_PYTHON="$(command -v python3)"; export REAL_PYTHON
cat > "$T/bin/python3" <<'SH'
#!/usr/bin/env bash
case "${2:-}" in */heartbeat.partial.jsonl) ;; *) exec "$REAL_PYTHON" "$@" ;; esac
( [ -z "${CAP_KB:-}" ] || ulimit -f "$CAP_KB"; exec "$REAL_PYTHON" "$@" ); rc=$?
eval "${AFTER_SPLIT:-:}"
exit "$rc"
SH
chmod +x "$T/bin/python3"

rows() {  # rows <day> <count>: random text, so a day's gzip is larger than the limit used below
  "$REAL_PYTHON" - "$1" "$2" <<'PY'
import json, random, sys
for i in range(int(sys.argv[2])):
    print(json.dumps({"ts": f"{sys.argv[1]}T00:00:{i % 60:02d}Z", "turn": i, "text": "%0200x" % random.getrandbits(800)}))
PY
}
run() {  # run [VAR=value ...]
  env SAGE_INSTANCE="$INST" PRIVATE_CONTEXT="$PC" SAGE_BEING=test-being SEAT_ID=test-seat \
    PATH="$T/bin:$PATH" "$@" bash "$MIRROR" > "$T/out" 2>&1
}
sha() { git hash-object "$1" 2>/dev/null; }
whole() { gzip -dc "$D"/*.jsonl.gz | cmp -s - "$SRC"; }   # the days in order are the log
days() { ls "$D" | tr '\n' ' '; }
head_of() { git -C "$PC" rev-parse HEAD; }

echo "mirror: heartbeat.partial by day"

echo '{"ts": "2026-10-22T00:00:00Z", "n": 1}' > "$INST/heartbeats.jsonl"
echo '{"note": "x"}' > "$INST/journal.md"
{ rows 2026-10-20 30; rows 2026-10-21 30; rows 2026-10-22 30; } > "$SRC"
mkdir -p "$(dirname "$OLD")"; gzip -9 -n -c "$SRC" > "$OLD"
git -C "$PC" add -A; git -C "$PC" commit -q -m "a mirror from before the split"; git -C "$PC" push -q

# 1. the changeover fails: the old copy stays, and nothing is published
h=$(head_of)
if ! run CAP_KB=1 && grep -q "partial split" "$T/out" && [ -f "$OLD" ] && [ "$(head_of)" = "$h" ]; then
  pass "a failed first split keeps the old single .gz, and publishes nothing"
else fail "failed changeover" "$(tail -3 "$T/out")"; fi

# 2. the changeover works
if run && whole && [ "$(days)" = "2026-10-20.jsonl.gz 2026-10-21.jsonl.gz 2026-10-22.jsonl.gz " ] && [ ! -e "$OLD" ]; then
  pass "one file per day, together equal to the source; the old single .gz is gone"
else fail "published" "$(days) $(tail -3 "$T/out")"; fi

# 3. nothing new: no commit
if run && grep -q "no change" "$T/out"; then pass "unchanged input: no change"
else fail "unchanged" "$(tail -3 "$T/out")"; fi

# 4. the point of it: a new row today commits today's file and no other
rows 2026-10-22 1 >> "$SRC"
if run && whole && [ "$(git -C "$PC" show --name-only --format= HEAD)" = "beings/test-being/heartbeat.partial/2026-10-22.jsonl.gz" ]; then
  pass "a new row commits that day's file and nothing else"
else fail "one day" "$(git -C "$PC" show --name-only --format= HEAD | tr '\n' ' ')"; fi

# 5. the same rows compressed by something else (another zlib) are left as they are
gzip -1 -n -c < <(gzip -dc "$D/2026-10-20.jsonl.gz") > "$T/other.gz"; cp "$T/other.gz" "$D/2026-10-20.jsonl.gz"
if run && [ "$(sha "$D/2026-10-20.jsonl.gz")" = "$(sha "$T/other.gz")" ]; then
  pass "a finished day is not rewritten because its gzip bytes differ"
else fail "other gzip" "$(tail -3 "$T/out")"; fi

# 6. a write that stops partway. 1 KB stops inside the write, 8 KB (today's file is a little larger) at its end.
good="$(sha "$D/2026-10-22.jsonl.gz")"; h=$(head_of)
rows 2026-10-22 60 >> "$SRC"
for cap in 1 8; do
  if ! run CAP_KB=$cap && [ "$(sha "$D/2026-10-22.jsonl.gz")" = "$good" ] && [ "$(head_of)" = "$h" ] \
     && ! ls -A "$D" | grep -q '\.tmp$'; then
    pass "a write cut at $cap KB: run fails, previous copy unchanged, no temp left"
  else fail "cut write, $cap KB" "$(tail -3 "$T/out")"; fi
done
if run && whole; then pass "the next healthy run publishes the grown day"
else fail "recovery" "$(tail -3 "$T/out")"; fi

# 7. a damaged day file is repaired, not kept
head -c 100 "$D/2026-10-21.jsonl.gz" > "$T/cut"; cp "$T/cut" "$D/2026-10-21.jsonl.gz"
if run && whole; then pass "a cut day file in the mirror is written again"
else fail "damaged day" "$(tail -3 "$T/out")"; fi

# 8. a torn row stays beside the row before it, and no stray file appears for it
{ echo '{"ts": "2026-10-22T09:00:00Z", "tex'; echo '[1]'; echo; echo '{"ts": "../../x"}'; rows 2026-10-23 2; } >> "$SRC"
if run && whole && [ "$(ls "$D" | wc -l | tr -d ' ')" = 4 ]; then pass "rows with no usable ts stay in place, byte for byte"
else fail "torn row" "$(days) $(tail -3 "$T/out")"; fi

# 9. a half-written last row waits for the next run
cp "$SRC" "$T/before"; printf '{"ts": "2026-10-23T09:00:00Z", ' >> "$SRC"
if run && gzip -dc "$D"/*.jsonl.gz | cmp -s - "$T/before"; then pass "a half-written row is left for the next run"
else fail "half row" "$(tail -3 "$T/out")"; fi
echo '"n": 1}' >> "$SRC"
if run && whole; then pass "the next run takes it whole"; else fail "half row, next run" "$(tail -3 "$T/out")"; fi

# 10. a row the log never had
h=$(head_of); export D
if ! run AFTER_SPLIT='echo "{}" | gzip -c > "$D/2020-01-01.jsonl.gz"' \
   && grep -q "partial row count mismatch" "$T/out" && [ "$(head_of)" = "$h" ]; then
  pass "more rows than the log ever had fails"
else fail "extra rows" "$(tail -3 "$T/out")"; fi
if run && whole; then pass "and the next run drops them"; else fail "extra rows, next run" "$(tail -3 "$T/out")"; fi

# 11. the log is rotated by hand: days it no longer holds go, the rotated file is mirrored as a file
gzip -c "$SRC" > "$INST/heartbeat.partial.through-2026-10-23.jsonl.gz"; rows 2026-10-24 3 > "$SRC"
if run && whole && [ "$(days)" = "2026-10-24.jsonl.gz " ] \
   && [ -f "$PC/beings/test-being/heartbeat.partial.through-2026-10-23.jsonl.gz" ]; then
  pass "a rotated log: old days go, the rotated file is kept"
else fail "rotated" "$(days) $(tail -3 "$T/out")"; fi

# 12. the source gone: its days go, and the run still passes
rm "$SRC"
if run && [ -z "$(days)" ] && ! grep -qi "no such file" "$T/out"; then pass "source removed: its days go, the check holds"
else fail "source removed" "$(days) $(tail -3 "$T/out")"; fi

# 13. what was pushed is what was checked
if [ "$(git -C "$T/remote.git" rev-parse HEAD)" = "$(head_of)" ]; then pass "the remote holds the last good run"
else fail "remote" "behind"; fi

echo "mirror partial by day: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
