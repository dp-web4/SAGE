#!/bin/bash
# Mirror a being's home into private-context (dp ruling 2026-09-19: being state is gitignored in
# public SAGE and "mirrored to private-context going forward").
#
# What does NOT go: identity.sealed* (key material stays on this machine; the USB backup holds it),
# heartbeat.log (stdout noise, 55 MB), caches, and atp_shadow.jsonl — the Rust daemon's
# non-forcing shadow-metabolism INSTRUMENT (main.rs: "observation only, never fed back"), a row per
# noticing with no timestamp, unbounded: 14.3 MB / 92k rows on Sprout after 5 days, over the 9 MB
# guard on the first mirror run (sprout-claude, 2026-09-22). It is a daemon measurement, not the
# being's record. heartbeats.jsonl is the record that once made a
# recovery possible, so it goes — split by DAY (so a 3-hourly commit rewrites only today, ~3 MB, not the whole log), because GitHub refuses files over 100 MB and the
# whole log crosses that within weeks.
#
# Exit 0 = mirrored AND pushed AND the check below holds. Anything else says why on stderr.
#
# Written by legion-claude on legion/mission-artifact (2026-09-19/20). Landed on main for the fleet
# with ONE change: the four settings below are REQUIRED, with no defaults. The original defaulted to
# Legion's being and an absolute path; on any other machine that either fails late or, worse,
# mirrors under the wrong being's name. A fleet script names nothing it was not told
# (dp directive: no hardcoded paths, not even as a fallback). Set them in the unit that runs this:
#   SAGE_INSTANCE    the being's home, e.g. <workspace>/SAGE/sage/instances/<machine>-being
#   PRIVATE_CONTEXT  the private-context checkout
#   SAGE_BEING       <machine>-being   (the directory name under private-context/beings/)
#   SEAT_ID          <machine>-claude  (recorded in the mirror commit)
set -uo pipefail
say(){ echo "[mirror $(date -u +%FT%TZ)] $*"; }
die(){ say "FAILED: $*" >&2; exit 1; }
for v in SAGE_INSTANCE PRIVATE_CONTEXT SAGE_BEING SEAT_ID; do
  [ -n "${!v:-}" ] || die "$v is not set (required; this script has no defaults — see its header)"
done
INSTANCE="$SAGE_INSTANCE"; PC="$PRIVATE_CONTEXT"; BEING="$SAGE_BEING"; SEAT="$SEAT_ID"
# The mirror directory is named by SAGE_BEING, the source by SAGE_INSTANCE. If they disagree, one
# being's record lands under another's name — refuse rather than guess which was meant.
# TRANSITION: a machine that has not yet moved its being still has a model-named home, and "private
# going forward" should not wait for the move. Such a machine declares the legacy name explicitly
# (and in shared-context/fleet/<machine>.md); the mismatch is then logged, not guessed at.
if [ "$(basename "$INSTANCE")" != "$BEING" ]; then
  [ "${SAGE_INSTANCE_LEGACY_NAME:-}" = "$(basename "$INSTANCE")" ] || die \
    "SAGE_INSTANCE ends in '$(basename "$INSTANCE")' but SAGE_BEING is '$BEING'. If this being has not moved yet, set SAGE_INSTANCE_LEGACY_NAME='$(basename "$INSTANCE")' to say so."
  say "legacy home '$(basename "$INSTANCE")' mirrored as '$BEING' (declared; not yet moved)"
fi
DEST="$PC/beings/$BEING"

[ -d "$INSTANCE" ] || die "no instance at $INSTANCE"
[ -d "$PC/.git" ] || die "no private-context checkout at $PC"
mkdir -p "$DEST/heartbeats"

# THE HOME IS LIVE: the being writes beats, rows and files while this runs, so one count taken after the
# copy disagrees with the mirror whenever something moved in between (5 of 13 cbp runs, 12-11 to 12-15:
# three on files, one on beats, one on conversation rows). So the home is listed and counted BEFORE the
# copy and again AFTER it, and the mirror is held to what was true at both ends. See the check below.
CHECK="$(mktemp -d)" || die "mktemp"
trap 'rm -rf "$CHECK"' EXIT
# Every file the mirror should hold, under the name it has there (two kinds are published gzipped). The
# three logs that are split (heartbeats, conversations, the partial) are counted by row instead.
home_files(){
  (cd "$INSTANCE" && find . -type f ! -name 'identity.sealed*' ! -name heartbeat.log ! -name heartbeats.jsonl ! -path ./heartbeat.partial.jsonl ! -name 'atp_shadow.jsonl*' ! -path '*/__pycache__/*' ! -name '*.tmp' ! -path './conversations/*.jsonl' ! -path './scratch/elided/*' ! -path './scratch/empty-thinking/*' ! -path './output_stream.jsonl*') \
    | sed -e 's#^\./membot\.log$#&.gz#' -e 's#^\./grafts/[^/]*\.own-index\.jsonl$#&.gz#' -e 's#/experience_buffer\.json$#&.gz#' | LC_ALL=C sort
}
# BSD `wc -l` (macOS) pads its count with spaces (McNugget, 2026-09-20), hence the $(( )) at each use.
home_beats(){ wc -l < "$INSTANCE/heartbeats.jsonl" 2>/dev/null || echo 0; }
# Conversation rows: non-blank lines, as the split counts them.
home_rows(){ cat "$INSTANCE"/conversations/*.jsonl 2>/dev/null | grep -cv '^[[:space:]]*$'; }
# Partial rows: complete lines, as the split takes them.
home_partial(){ wc -l 2>/dev/null < "$INSTANCE/heartbeat.partial.jsonl" || echo 0; }
home_files > "$CHECK/before"; b0=$(home_beats); b0=$((b0)); c0=$(home_rows); c0=$((c0)); p0=$(home_partial); p0=$((p0))

# --delete-excluded removes a file the mirror copied BEFORE it became excluded (the by-hand
# cleanup the atp_shadow trap needed, measured on Sprout 2026-09-22). It would also wipe
# heartbeats/, which is mirror-only — that is why it was not here already (Legion, 09-20). The
# filter protects that one directory. Legion measured this on #168: stale file removed by the
# mirror itself, heartbeats/ survives, run reports "no change".
#
# scratch/elided is not copied (dp, 2026-12-15): it is the tool loop's own 24-hour cache of long tool
# results (COMPACT_SPILL_DIR in being_tool_loop.py). The loop prunes it, so its files can vanish mid-copy and
# fail the count below. The rest of scratch/ is the being's work and is still copied.
#
# scratch/empty-thinking is not copied either (dp, 2026-12-25). It holds the whole thinking of turns that
# returned no answer (EMPTY_THINKING_DIR in being_tool_loop.py), kept 7 days on the being's machine for
# diagnosis. Thinking is a different class from the being's notes: it is where consequences are simulated
# before anything is done, and that only works while it has no consequence of its own. A mirror every
# seat pulls makes it readable fleet-wide, so it stays home. --delete-excluded also removes the copies
# an earlier version of this script put in the mirror.
rsync -a --delete --delete-excluded --filter="protect heartbeats/" \
  --filter="protect /heartbeat.partial/" --filter="protect /heartbeat.partial.jsonl.gz" \
  --filter="protect /conversations/*/" --exclude '/conversations/*.jsonl' \
  --filter="protect /membot.log.gz" --exclude '/membot.log' \
  --filter="protect *.own-index.jsonl.gz" --exclude '*.own-index.jsonl' \
  --filter="protect experience_buffer.json.gz" --exclude 'experience_buffer.json' \
  --exclude 'identity.sealed*' --exclude 'heartbeat.log' --exclude 'heartbeats.jsonl' \
  --exclude 'atp_shadow.jsonl*' --exclude '/heartbeat.partial.jsonl' \
  --exclude 'heartbeats/' --exclude '__pycache__/' --exclude '*.tmp' --exclude '.git' \
  --exclude '/scratch/elided/' --exclude '/scratch/empty-thinking/' --exclude '/output_stream.jsonl*' \
  "$INSTANCE/" "$DEST/"
rc=$?
# 24 = a file in rsync's list was gone before it was copied, and nothing else went wrong. On a live home
# that is the being's own pruning; a file that is still there and did not arrive fails the check below.
[ "$rc" = 0 ] || [ "$rc" = 24 ] || die "rsync ($rc)"
mkdir -p "$DEST/heartbeats"   # excluded above, so --delete leaves it alone

# A graft's own-index (grafts/<name>.vN.own-index.jsonl) is written once a night and never changed after,
# and each is larger than the last: Sprout's crossed 9 MiB at v82 (2026-11-29) and every mirror run failed
# at the size guard from then on, so nothing of the being's record was mirrored. They go gzipped, like
# membot.log below: text of this kind shrinks several-fold. One .gz per source, so the counts still agree.
if [ -d "$INSTANCE/grafts" ]; then
  mkdir -p "$DEST/grafts"
  for src in "$INSTANCE"/grafts/*.own-index.jsonl; do
    [ -f "$src" ] || continue
    gz="$DEST/grafts/$(basename "$src").gz"
    # Written once, so an existing .gz that is not older than its source is already right.
    if [ -f "$gz" ] && [ ! "$src" -nt "$gz" ]; then continue; fi
    tmp="$gz.tmp"
    if gzip -9 -n -c "$src" > "$tmp" && gzip -t "$tmp" 2>/dev/null; then
      mv -f "$tmp" "$gz" || { rm -f "$tmp"; die "own-index publish: $gz"; }
    else
      rm -f "$tmp"; die "own-index gzip failed: $src"
    fi
  done
fi
# A source that is gone takes its mirror copy with it. (A plain copy left by an earlier run is removed by
# the rsync above, which deletes what it excludes.)
for gz in "$DEST"/grafts/*.own-index.jsonl.gz; do
  [ -f "$gz" ] || continue
  [ -f "$INSTANCE/grafts/$(basename "$gz" .gz)" ] || rm -f "$gz"
done

# heartbeat.partial.jsonl -> heartbeat.partial/YYYY-MM-DD.jsonl.gz. heartbeat.py appends one row per
# generate, so a beat killed by the unit timeout still leaves its trace; nothing rotates it. It went as one
# .gz (Legion's crossed the 9 MB guard on 2026-10-21), but git stores a changed .gz whole, so every run
# added the entire history again: 84 MB of private-context in the week to 2026-12-15, the largest single
# cause of its growth (cbp-supervisor). Split by day, a run adds today's rows only.
#
# Rows are copied byte for byte, in the log's order within each day; `gzip -dc *.jsonl.gz` gives the log
# back (only a row appended late, after a later day's, moves). A row with no usable `ts` (a torn line)
# stays with the row before it, where it shows which beat was cut. A day already
# published with the same rows is not touched, whatever wrote its gzip. A day that did change is written to
# a temp and renamed, so a failed write never leaves a cut file under a published name (NOVA HOLD at
# 012ae47c). A day no longer in the source (the log was rotated or removed) goes from the mirror too.
python3 - "$INSTANCE/heartbeat.partial.jsonl" "$DEST/heartbeat.partial" <<'PY' || die "partial split"
import sys, os, re, json, gzip, zlib
src, out = sys.argv[1], sys.argv[2]
DAY = re.compile(r"\d{4}-\d\d-\d\d")
days = {}; day = "undated"; rows = written = 0
if os.path.exists(src):
    with open(src, "rb") as f:
        for line in f:
            if not line.endswith(b"\n"): break   # still being written; the next run takes it whole
            try:
                m = DAY.match(str(json.loads(line)["ts"]))
            except (ValueError, TypeError, KeyError):
                m = None
            if m: day = m.group()
            days.setdefault(day, []).append(line); rows += 1
def published(p):
    try:
        with gzip.open(p, "rb") as f: return f.read()
    except (OSError, EOFError, zlib.error):   # absent or damaged: write it
        return None
os.makedirs(out, exist_ok=True)
for day, lines in days.items():
    p = os.path.join(out, f"{day}.jsonl.gz"); raw = b"".join(lines)
    if published(p) == raw: continue
    tmp = p + ".tmp"
    try:
        with open(tmp, "wb") as f: f.write(gzip.compress(raw, 9, mtime=0))
        os.replace(tmp, p)
    except OSError:
        if os.path.exists(tmp): os.remove(tmp)
        raise
    written += 1
for f in os.listdir(out):
    if f.endswith(".tmp") or (f.endswith(".jsonl.gz") and f[:-len(".jsonl.gz")] not in days):
        os.remove(os.path.join(out, f))
print(f"partial: {rows} rows in {len(days)} day file(s), {written} written")
PY
# The single .gz that earlier versions published. rsync keeps it (above) until the days have replaced it.
[ -e "$INSTANCE/heartbeat.partial.jsonl.gz" ] || rm -f "$DEST/heartbeat.partial.jsonl.gz"

# membot.log: the being's memory server's own stdout (warnings, progress bars, search traces), written
# by the host's membot launcher into the home and never rotated. cbp-being's reached 17.8 MB (2.1 MB
# gzipped) and was the second file holding the mirror at the guard once the conversations were split
# (SAGE#934). Kept, not excluded like heartbeat.log, because it is the only trace of what the memory
# server did; published gzipped by way of a temp: compress, verify with `gzip -t`, then
# rename, so a killed or ENOSPC gzip never leaves a cut file under the published name. `-n` keeps an
# unchanged log byte-identical.
MEMBOT_GZ="$DEST/membot.log.gz"
if [ -f "$INSTANCE/membot.log" ]; then
  membot_tmp="$DEST/.membot.log.gz.tmp"
  if gzip -9 -n -c "$INSTANCE/membot.log" > "$membot_tmp" && gzip -t "$membot_tmp" 2>/dev/null; then
    if cmp -s "$membot_tmp" "$MEMBOT_GZ"; then
      rm -f "$membot_tmp"
    else
      mv -f "$membot_tmp" "$MEMBOT_GZ" || { rm -f "$membot_tmp"; die "membot.log publish"; }
    fi
  else
    rm -f "$membot_tmp"
    die "membot.log gzip failed; the previous membot.log.gz is unchanged"
  fi
else
  rm -f "$MEMBOT_GZ"
fi

# experience_buffer.json (the home's own and each copy under snapshots/): the being's experience buffer,
# one JSON document rewritten as it grows. Sprout's passed 9 MB on 2026-12-15 (9.5 MB; 2.0 MB gzipped)
# and every mirror run failed at the size guard from then on, so none of the being's record was mirrored
# after 12-14 22:25. Published gzipped wherever it sits, the same way as membot.log above. A .gz whose
# source is gone goes too.
while IFS= read -r -d '' src; do
  eb_gz="$DEST/${src#"$INSTANCE"/}.gz"
  eb_tmp="$(dirname "$eb_gz")/.experience_buffer.json.gz.tmp"
  mkdir -p "$(dirname "$eb_gz")" || die "mkdir for $eb_gz"
  if gzip -9 -n -c "$src" > "$eb_tmp" && gzip -t "$eb_tmp" 2>/dev/null; then
    if cmp -s "$eb_tmp" "$eb_gz"; then
      rm -f "$eb_tmp"
    else
      mv -f "$eb_tmp" "$eb_gz" || { rm -f "$eb_tmp"; die "experience_buffer publish: $eb_gz"; }
    fi
  else
    rm -f "$eb_tmp"
    die "experience_buffer gzip failed: $src; the previous .gz is unchanged"
  fi
done < <(find -H "$INSTANCE" -name experience_buffer.json -type f ! -path '*/scratch/elided/*' ! -path '*/__pycache__/*' -print0)
while IFS= read -r -d '' eb_gz; do
  rel="${eb_gz#"$DEST"/}"
  [ -f "$INSTANCE/${rel%.gz}" ] || rm -f "$eb_gz"
done < <(find "$DEST" -name experience_buffer.json.gz -type f -print0)

# heartbeats.jsonl -> heartbeats/YYYY-MM-DD.jsonl.gz ; only days whose content changed are rewritten
python3 - "$INSTANCE/heartbeats.jsonl" "$DEST/heartbeats" <<'PY' || die "heartbeat split"
import sys, os, json, collections, gzip, io
src, out = sys.argv[1], sys.argv[2]
if not os.path.exists(src): sys.exit(0)
# AN OVERSIZED BEAT IS ELIDED, NOT DROPPED (McNugget, 2026-10-04): one beat row was 35 MB (a search
# result of 2.4 MB lines), its day file 14 MB gzipped, and the size guard below then failed EVERY
# mirror for days, so the being's record existed only on its machine. Splitting a day cannot help
# a single row that size. So in a row over ROW_CAP, every string over STR_CAP is replaced by a
# marker with its length, sha256 and first 200 characters. The beat count stays exact, ordinary
# rows stay byte-identical (an unchanged day is still no diff), and the full row remains in the
# being's own heartbeats.jsonl.
import hashlib
ROW_CAP, STR_CAP = 1_000_000, 20_000
def _elide(v, counter):
    if isinstance(v, str) and len(v) > STR_CAP:
        counter[0] += 1
        return {"elided_by_mirror": True, "chars": len(v),
                "sha256": hashlib.sha256(v.encode("utf-8", "replace")).hexdigest(), "head": v[:200]}
    if isinstance(v, list): return [_elide(x, counter) for x in v]
    if isinstance(v, dict): return {k: _elide(x, counter) for k, x in v.items()}
    return v
# A BEING'S THINKING STAYS ON ITS MACHINE (dp, 12-25; sprout on #1037): each turn's `thinking` (the
# model's reasoning, up to 4000 chars a piece, heartbeat.py _turn) and each retake's `original_thinking`
# (being_tool_loop.py, copied into a beat's interventions[]; HUB on #1037) are replaced by length and sha256.
# The being's own heartbeats.jsonl keeps it whole. Only a str or a list of str is replaced, so a key of
# the same name holding a flag or a count is left alone. A row without thinking stays byte-identical.
def _mark(t):
    return {"chars": len(t), "sha256": hashlib.sha256(t.encode("utf-8", "replace")).hexdigest()}
def _redact_thinking(v, counter):
    if isinstance(v, list): return [_redact_thinking(x, counter) for x in v]
    if not isinstance(v, dict): return v
    out = {}
    for k, x in v.items():
        if k in ("thinking", "original_thinking") and (isinstance(x, str) or (isinstance(x, list) and all(isinstance(t, str) for t in x))):
            out[k] = {"thinking_kept_home": True, "pieces": [_mark(t) for t in ([x] if isinstance(x, str) else x)]}
            counter[0] += 1
        else:
            out[k] = _redact_thinking(x, counter)
    return out
months = collections.OrderedDict(); n = 0; elided_rows = 0
for line in open(src, encoding="utf-8", errors="replace"):
    if not line.strip(): continue
    # A last line with no newline is a beat still being written. The next run takes it whole. Taken now
    # it would go to an `unparsed` day file that nothing removes, one beat too many on every later run.
    if not line.endswith("\n"): break
    n += 1
    try:
        d = json.loads(line); m = str(d.get("ts") or "")[:10] or "undated"
    except ValueError:
        d = None; m = "unparsed"
    if d is not None and 'thinking"' in line:
        c = [0]; d2 = _redact_thinking(d, c)
        if c[0]:
            d = d2; line = json.dumps(d, ensure_ascii=False) + "\n"
    if d is not None and len(line) > ROW_CAP:
        c = [0]; d = _elide(d, c)
        if c[0]:
            d["_mirror_elided"] = c[0]; elided_rows += 1
            line = json.dumps(d, ensure_ascii=False)
    months.setdefault(m, []).append(line if line.endswith("\n") else line + "\n")
total = 0
for m, lines in months.items():
    # gzip with mtime=0: identical beats -> identical bytes, so an unchanged day is no diff.
    # Compressed because private-context's pre-commit guard refuses files over 10 MB and a
    # busy day of beats is 13 MB raw (~1 MB gzipped). The guard is right; the mirror adapts.
    p = os.path.join(out, f"{m}.jsonl.gz"); total += len(lines)
    raw = "".join(lines).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=6) as g: g.write(raw)
    blob = buf.getvalue()
    if not os.path.exists(p) or open(p, "rb").read() != blob:
        open(p + ".tmp", "wb").write(blob); os.replace(p + ".tmp", p)
assert total == n, (total, n)
print(f"heartbeats: {n} beats in {len(months)} day file(s)" + (f"; {elided_rows} oversized beat(s) elided" if elided_rows else ""))
PY

# conversations/<name>.jsonl -> conversations/<name>/YYYY-MM.jsonl.gz (SAGE#934, item 8). A conversation
# is append-only and nothing rotates it. cbp-being's with its seat reached 13.7 MB, and from 2026-11-25
# every mirror run failed at the size guard below (42 raising runs), so the being's record existed only
# on cbp. Same treatment as heartbeats: split by month on each row's `ts`, gzipped with mtime=0 so an
# unchanged month is byte-identical (no diff), only changed months rewritten, an oversized row elided
# rather than dropped. The being's own file is untouched: this changes only what the mirror holds. The
# rsync above excludes the plain file and protects these per-conversation directories.
python3 - "$INSTANCE/conversations" "$DEST/conversations" <<'PY' || die "conversation split"
import sys, os, json, gzip, io, glob, hashlib, shutil
src_dir, out_dir = sys.argv[1], sys.argv[2]
ROW_CAP, STR_CAP = 1_000_000, 20_000
def _elide(v, counter):
    if isinstance(v, str) and len(v) > STR_CAP:
        counter[0] += 1
        return {"elided_by_mirror": True, "chars": len(v),
                "sha256": hashlib.sha256(v.encode("utf-8", "replace")).hexdigest(), "head": v[:200]}
    if isinstance(v, list): return [_elide(x, counter) for x in v]
    if isinstance(v, dict): return {k: _elide(x, counter) for k, x in v.items()}
    return v
sources = sorted(glob.glob(os.path.join(src_dir, "*.jsonl"))) if os.path.isdir(src_dir) else []
names = {os.path.basename(p)[:-len(".jsonl")] for p in sources}
# A conversation whose source is gone takes its mirror directory with it, so the counts still agree.
if os.path.isdir(out_dir):
    for d in os.listdir(out_dir):
        p = os.path.join(out_dir, d)
        if os.path.isdir(p) and d not in names:
            shutil.rmtree(p)
rows = files = elided_rows = 0
for src in sources:
    name = os.path.basename(src)[:-len(".jsonl")]
    months = {}
    for line in open(src, encoding="utf-8", errors="replace"):
        if not line.strip(): continue
        rows += 1
        # A row that is not a JSON object (malformed text, or a list, number, string or null) is a
        # known conversation-store corruption case (SAGE #652; test_conversations.py keeps such
        # rows and its readers survive them). It is kept verbatim in the `unparsed` bucket and
        # never aborts the mirror (NOVA HOLD on #935: `.get` on a list raised AttributeError).
        try:
            d = json.loads(line)
        except ValueError:
            d = None
        if isinstance(d, dict):
            m = str(d.get("ts") or "")[:7] or "undated"
        else:
            d = None; m = "unparsed"
        if d is not None and len(line) > ROW_CAP:
            c = [0]; d = _elide(d, c)
            if c[0]:
                d["_mirror_elided"] = c[0]; elided_rows += 1
                line = json.dumps(d, ensure_ascii=False)
        months.setdefault(m, []).append(line if line.endswith("\n") else line + "\n")
    out = os.path.join(out_dir, name)
    os.makedirs(out, exist_ok=True)
    for f in os.listdir(out):   # a month no longer in the source (a rewritten log) goes too
        if f.endswith(".jsonl.gz") and f[:-len(".jsonl.gz")] not in months:
            os.remove(os.path.join(out, f))
    for m, lines in months.items():
        p = os.path.join(out, f"{m}.jsonl.gz"); files += 1
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=6) as g:
            g.write("".join(lines).encode("utf-8"))
        blob = buf.getvalue()
        if not os.path.exists(p) or open(p, "rb").read() != blob:
            open(p + ".tmp", "wb").write(blob); os.replace(p + ".tmp", p)
print(f"conversations: {rows} rows from {len(sources)} conversation(s) in {files} month file(s)"
      + (f"; {elided_rows} oversized row(s) elided" if elided_rows else ""))
PY

# The check: what the home held before and after the copy vs what the mirror holds.
home_files > "$CHECK/after"; b1=$(home_beats); b1=$((b1)); c1=$(home_rows); c1=$((c1)); p1=$(home_partial); p1=$((p1))
(cd "$DEST" && find . -type f ! -path './heartbeats/*' ! -path './conversations/*/*' ! -path './heartbeat.partial/*') | LC_ALL=C sort > "$CHECK/mirror"
export LC_ALL=C   # comm needs the order the lists were sorted in
# 1. A file that was there at both ends was there throughout: it must be in the mirror. One that came or
#    went in between may be in the mirror or not, and the next run settles it.
{ [ -s "$CHECK/before" ] && [ -s "$CHECK/after" ]; } || die "the instance listed no files, so there is nothing to check the mirror against"
comm -12 "$CHECK/before" "$CHECK/after" | comm -23 - "$CHECK/mirror" > "$CHECK/missing"
[ ! -s "$CHECK/missing" ] || die "$(($(wc -l < "$CHECK/missing"))) file(s) of the instance are not in the mirror, first: $(head -1 "$CHECK/missing")"
# 2. A mirror file in neither list is one that came and went during the copy, unless the home still has it:
#    then it is a file this script must not copy (identity.sealed*, the logs), and that is never published.
cat "$CHECK/before" "$CHECK/after" | sort -u | comm -13 - "$CHECK/mirror" > "$CHECK/extra"
while IFS= read -r f; do
  [ ! -e "$INSTANCE/$f" ] || die "the mirror holds a file it must not: $f"
done < "$CHECK/extra"
# 3. Beats, conversation rows and partial rows are append-only, so the mirror's count lies between the two.
# `gzip -dc`, not `zcat`: macOS zcat only opens .Z and reports 0 beats for every .gz day file.
dst_n=$(wc -l < "$CHECK/mirror"); dst_n=$((dst_n))
dst_b=$(gzip -dc "$DEST"/heartbeats/*.jsonl.gz 2>/dev/null | wc -l); dst_b=$((dst_b))
{ [ "$b0" -le "$dst_b" ] && [ "$dst_b" -le "$b1" ]; } || die "beat count mismatch: $b0 before, $b1 after, mirror $dst_b"
dst_c=$(gzip -dc "$DEST"/conversations/*/*.jsonl.gz 2>/dev/null | grep -cv '^[[:space:]]*$'); dst_c=$((dst_c))
{ [ "$c0" -le "$dst_c" ] && [ "$dst_c" -le "$c1" ]; } || die "conversation row count mismatch: $c0 before, $c1 after, mirror $dst_c"
dst_p=$(gzip -dc "$DEST"/heartbeat.partial/*.jsonl.gz 2>/dev/null | wc -l); dst_p=$((dst_p))
{ [ "$p0" -le "$dst_p" ] && [ "$dst_p" -le "$p1" ]; } || die "partial row count mismatch: $p0 before, $p1 after, mirror $dst_p"
big=$(find "$DEST" -type f -size +9M | head -1); [ -z "$big" ] || die "file over 9MB would be refused by private-context's pre-commit size guard: $big"

cd "$PC" || die "cd"
git add -A "beings/$BEING" || die "git add"
if git diff --cached --quiet; then say "no change ($dst_n files, $dst_b beats)"; exit 0; fi
git commit -q -m "mirror($BEING): $dst_n files, $dst_b beats

Seat: $SEAT" || die "commit"
git pull -q --rebase --autostash || die "pull --rebase"
git push -q || die "push"
say "mirrored + pushed: $dst_n files, $dst_b beats -> beings/$BEING @ $(git rev-parse --short HEAD)"
