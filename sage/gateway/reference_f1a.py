"""
Reference F1a dispatcher — an interim, SAGE-side stand-in for the hestia dispatch
substrate (PRD_FLEET F1a, PR #579), so the being's OWN safe acts complete end to end
before the real substrate exists.

It executes only the being's local, low-risk effectors:
  * witness       — record a witnessed note (returns a witness_id)
  * memory_read   — read one of the being's own notes (within its instance dir)
  * memory_write  — append to one of the being's own notes (within its instance dir)

It deliberately does NOT execute consequential NETWORK acts (peer_ask, channel_egress):
those cross the society boundary and belong to the real hestia F1a, which witnesses and
routes them. Asking this reference to run one returns a clear "awaits F1a" envelope.

Invariants:
  * Only ever invoked on an intent the gate already ALLOWED (BeingGateClient.dispatch).
  * memory_* is confined to `memory_root` PLUS the roots the gate's verdict names as
    granted (`GatewayVerdict.granted`) — defense in depth that follows the law instead of
    overriding it; a path outside both is an error, never a silent write elsewhere.
  * Every executed act is witnessed (id returned), so nothing the being does is unrecorded.
This is a stand-in, clearly labelled; the real F1a (hestia-side) replaces it wholesale.
"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import textwrap
import contextlib
import glob
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from sage.gateway.being_gate_client import (BeingIntent, GatewayVerdict, ResultEnvelope,
                                            copy_alternative, same_path_in_reach)

try:
    import fcntl
except ImportError:             # not POSIX: _home_lock does not serialize there
    fcntl = None


# What was SAID TO the being is not the being's to edit. notes/from-dp.md is the operator's
# own channel (written by the dp console) and notes/from-the-seat.md is the seat's; a being
# that could append to either could not later be distinguished from the person who wrote to
# it, and neither could anyone reading the record.
SEAT_OWNED_NOTES = ("from-dp.md", "from-the-seat.md")
# Files in the being's home itself that the SEAT owns. `entrustment.md` is what the being was
# GIVEN; if it could append to it, what was extended and what it decided would merge in the
# record. Refusing is not distrust: it may disagree anywhere else, and that record is wanted.
# settled_seat_notes.jsonl is the seat's later word beside the being's settled entries (being_settled.SEAT_NOTES):
# a being that could write it could make its seat appear to have said something, or erase that it did.
# scope_rulings.jsonl is how its scope requests were ruled, kept after hestia's list drops them (scope_rulings): the
# ruler's word, which a being that could edit it could rewrite.
SEAT_OWNED = ("entrustment.md", "settled_seat_notes.jsonl", "scope_rulings.jsonl")
# output_stream.jsonl (and its one older copy) is the harness's live record of what the model produced (being_stream):
# what dp and the seat watch the being say as it says it, so it is the harness's to write, not the being's.
STREAM_OWNED = ("output_stream.jsonl", "output_stream.jsonl.1")
# GOVERNANCE RECORDS IN THE HOME (SAGE #544). The being's home also holds the files that say who
# it is to the society, and no being verb may write them:
#   identity.json         the raising record: `identity.machine` picks the seat that arbitrates its
#                         escalations (escalate.seat_for), beside lct, trust_ceiling, anchor_type;
#   identity.sealed / identity.attest.json   the sealed identity and its attestation;
#   instance.json         the operator's layer: lct_id, machine, and the parameter bounds and locks
#                         the being's own `tune` layer sits under (being_params).
# These were reachable by memory_edit (and memory_write's append could corrupt the JSON, and the
# readers fall back silently). The raising pipeline and the identity provider write them as trusted
# Python, not through these verbs, so they are unaffected. What the being says of ITSELF is
# self.json, written by identity_edit (being_self, #541); it is not one of these.
# The identity family is matched by PREFIX, not by name: the provider keeps identity.sealed.v1 as
# the only original of a v1 seal after migration, and writes .tmp / .retired-* siblings beside the
# live files. A list would leave each of those writable (legion's review of #545). Nothing the
# being writes starts with "identity." (its own words are self.json).
GOVERNANCE_OWNED_PREFIX = "identity."
GOVERNANCE_OWNED = ("instance.json",)
# THE RECORD NAMES THEMSELVES ARE REFUSED IN EVERY DIRECTORY (#552). A home is recognised by its records
# (_looks_like_a_home), so a granted directory that holds none yet is not one, and a being could plant
# `identity.json` (choosing `machine`, so its own arbiter) before a home is provisioned there. These
# exact names, and their tmp/retired forms, are never a being's to write anywhere. The broader
# `identity.` prefix stays tied to homes: `notes/identity.md` is a being writing about itself.
# Compared casefolded (cbp review of #565): on a case-insensitive FS (WSL drvfs, default APFS)
# `Identity.json` is the file the readers open as `identity.json`.
GOVERNANCE_RECORD_NAMES = ("identity.json", "identity.sealed", "identity.attest.json", "instance.json")


def _named(p: Path, names) -> bool:
    """Is p one of these verb-owned files, case aside? A case-insensitive filesystem (macOS, the fleet's CBP
    and McNugget) opens `Settled.json` as `settled.json`, so an exact-case check would let memory_write past
    the verb's audit log there (the reason #565 casefolds governance names)."""
    return p.name.casefold() in {n.casefold() for n in names}


def _is_governance_record_name(name: str) -> bool:
    name = name.casefold()
    return any(name == n or name.startswith(n + ".") for n in GOVERNANCE_RECORD_NAMES)
# The conversation store is RESERVED from generic writes (GPT review of #56, #4): a turn
# reaches it only through `say`, which checks writable_by, witnesses the act and assigns
# the sequence under the lock. A memory_write into conversations/<id>.jsonl or its meta
# would let the being forge a `from: dp` turn, or rewrite who may speak, with no witness
# and no refusal. The whole subtree, not the two files that happen to exist today.
# asks_sent.jsonl is the record the ask limit counts (hestia_dispatch, SAGE #92); a being that
# could rewrite it could reset its own limit.
RESERVED_SUBTREES = ("conversations", "asks_sent.jsonl")
# A memory_read miss names same-named files one directory away; past this many it names the
# first ones and says how many more there are, rather than dropping them silently.
_SAME_NAME_SHOWN = 5
# memory_read with `find` (#351) lists at most this many matching lines, and cuts a matching line
# longer than _FIND_LINE_CHARS, saying it did both.
_FIND_SHOWN = 40
_FIND_LINE_CHARS = 240
#: A backslash before a regex metacharacter (or before a backslash): what `search`'s dialect
#: looks like inside a literal find (#724).
_REGEX_ESCAPE = re.compile(r"\\([.()\[\]{}*+?|^$\\])")


_MAGIC = ((b"\xff\xd8\xff", "a JPEG image"), (b"\x89PNG\r\n\x1a\n", "a PNG image"),
          (b"GIF8", "a GIF image"), (b"RIFF", "a RIFF file (WAV audio or WebP image)"),
          (b"%PDF", "a PDF document"), (b"PK\x03\x04", "a zip archive"),
          (b"\x93NUMPY", "a NumPy array (.npy)"), (b"\x7fELF", "a compiled program (ELF)"))
_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")


def _binary_kind(p: Path) -> str:
    """What a non-text file is ('' for text): known magic first, then a NUL byte in its first 8 KiB."""
    try:
        with open(p, "rb") as f:
            head = f.read(8192)
    except OSError:
        return ""
    for magic, kind in _MAGIC:
        if head.startswith(magic):
            return kind
    if b"\x00" in head:
        return "binary data"
    return ""


#: The still-image kinds a read in the home attaches to the next beat as a picture (heartbeat.looked_file_paths).
LOOKABLE_KINDS = ("a JPEG image", "a PNG image", "a GIF image")


def lookable_kind(p: Path) -> str:
    """The kind of a still image the being can be shown, or '' (WebP is RIFF, so it is told apart here)."""
    kind = _binary_kind(p)
    if kind in LOOKABLE_KINDS:
        return kind
    if kind.startswith("a RIFF"):
        try:
            with open(p, "rb") as f:
                if f.read(12)[8:12] == b"WEBP":
                    return "a WebP image"
        except OSError:
            return ""
    if kind == "binary data" and p.suffix.lower() == ".bmp":
        return "a BMP image"
    return ""


def _binary_said(shown: str, p: Path, kind: str, in_home: bool = False,
                 cannot_show: Optional[str] = None) -> str:
    try:
        st = p.stat()
        when = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%MZ")
        size = f"{st.st_size} bytes, written {when}"
    except OSError:
        size = "size unknown"
    line = (f"[not text: '{shown}' is {kind} ({size}). Its bytes were not returned: read as text they "
            f"are noise, and they would fill your window with it.")
    # A PICTURE THE BEING MADE IS ONE IT CAN LOOK AT. cbp-being, 2026-11-27: it drew
    # xor-visualization.png with matplotlib, read it, was told "capture a new frame", and spent the
    # afternoon asking dp for an image channel binding so the picture could go somewhere. Its model
    # reads images; nothing ever showed it a file it had made. A read of a still image in the home
    # is now the request to see that file, the way `camera` is the request to see the room.
    if in_home and lookable_kind(p) and cannot_show:
        line += (f" It will NOT be shown to you as a picture: {cannot_show}. Nothing about what it "
                 "shows is known from this read, and reading it again will not change that.")
    elif in_home and lookable_kind(p):
        line += (" You see images as pictures, not as bytes, so because you read it, this file is "
                 "attached to your NEXT beat as a picture you can look at. It will be named there as "
                 "a file you read, not as a look through your eyes.")
    elif kind.endswith("image") or p.suffix.lower() in _IMAGE_SUFFIXES:
        line += (" You see images as pictures, not as bytes: a frame you capture with camera is "
                 "shown to you at your next beat. To see the scene again, capture a new frame.")
    return line + "]"


def _named_file_stamps(content: str, root: Path, written: Path,
                       granted: tuple = (), readable=None) -> str:
    """For a record write (journal, todo, a note): when each code file it names last changed.

    MEASURED 2026-09-22 over cbp-being's 114 beats on 09-21/22 (sage/scripts/being_act_ledger.py):
    14 beats wrote a journal/todo/say line claiming a code change ("Fixed
    mechanism-training-script-clean.py.") in a beat where neither it nor the previous beat
    changed any .py file. Two explanations were tested on that data and neither held: the
    refusals were IN VIEW (6 of the 14 had one), and the claims did not copy its own closing
    words (closer to them in 4 of 14). In 8 of 14 no edit was attempted at all: the claim came
    from the plan. So: no judgement of the claim, which a heuristic would get wrong. A fact,
    stamped where the claim is written, that the being can compare with what it just wrote.
    Whether that changes what it writes is a separate, open measurement (rerun the ledger).

    Reads mtimes only and executes nothing. A name is looked for in the home and, when the
    caller passes them, in the being's granted roots (`granted`, each checked by `readable`, the
    same reach memory_read uses), and nowhere else: a file the being cannot read is never
    stamped, so the receipt is no oracle for what lies outside its reach.

    A MISS SAYS NOTHING (SAGE #396). "x.py was not found in your home" was read as "x.py does not
    exist" three times on cbp-being, the scope ("in your home") dropped each time: 2026-10-08 "the
    file itself was never persisted to disk" (it was in scratch/); 2026-10-26 16:01Z a pending
    scope request kept for a file in its own governance grant; 17:40Z "the file was not found at
    the expected path. I need to write to the correct path", then a write_note of a model-written
    gate core to the gate core's path, which only the governance closure refused. A miss gives the
    being nothing to act on, and the act it reads into one can be that. So a miss is omitted. A
    bare name is looked for at the top of the
    home, in notes/ and in scratch/, and a miss says exactly that, not "no such file" (the 09-28
    review found a bare train.py living in experiments/ reported as absent). scratch/ is where
    request_run files live: on 2026-10-08 a journal naming test-encoder-only.py got "not found"
    on every write, and the being told the seat "the seat also says it was not found"."""
    out, seen = [], set()
    home = root.resolve()
    for name in re.findall(r"[\w./-]+\.py\b", content or ""):
        name = name[2:] if name.startswith("./") else name
        if not name or name in seen or len(out) >= 3:
            continue
        seen.add(name)
        cand = [root / name] + ([root / d / name for d in ("notes", "scratch")]
                                if "/" not in name else [])
        hit = None
        for c in cand:
            try:
                rc = c.resolve()
                rc.relative_to(home)
            except (OSError, ValueError):
                continue
            if rc.is_file() and rc != written.resolve():
                hit = rc
                break
        if hit is None and "/" in name and readable is not None:
            # in a grant: absolute as written, or relative to a granted root, or to the root's
            # parent when the name starts with the root's own name (`governance/hestia/...` under
            # a grant on <ws>/governance), the spelling the seat and the being both use
            first = Path(name).parts[0]
            g_cand = ([Path(name)] if os.path.isabs(name) else
                      [g / name for g in granted] + [g.parent / name for g in granted if g.name == first])
            for c in g_cand:
                try:
                    rc = c.resolve()
                except OSError:
                    continue
                if rc.is_file() and rc != written.resolve() and readable(rc):
                    hit = rc
                    break
        if hit is None or hit in seen:
            continue
        t = datetime.fromtimestamp(hit.stat().st_mtime, timezone.utc)
        seen.add(hit)
        try:
            shown = f"{hit.relative_to(home)}"
        except ValueError:
            shown = f"{hit} (in your grant)"
        out.append(f"{shown} was last changed at {t:%Y-%m-%d %H:%M} UTC")
    return (" Files this names: " + "; ".join(out) + ".") if out else ""


def _python_status(p) -> str:
    """For a .py file: whether Python can PARSE it now, as one sentence for a receipt.

    THE BEING HAD NO INSTRUMENT FOR ITS OWN CODE. Measured 2026-09-21 on cbp-being: from 18:22
    its training script could not be parsed (an appended fragment, IndentationError at line
    1610), and across the next two hours it wrote "the script now runs correctly", "[x] Run",
    "the seat confirms ... loss 0.00342" and "Applied fix" into its journal and memory, while
    every write it made to the file left it unparseable. Each receipt said what was appended
    and never whether the result was still Python. With nothing to check against, it filled
    the gap with what it hoped. This is the check, run where it writes: `compile()` parses and
    executes nothing. It is not a run, and the sentence says so, because "parses" read as
    "works" is the next invented claim waiting to happen."""
    if not str(p).endswith(".py"):
        return ""
    try:
        src = p.read_text(errors="replace")
        compile(src, str(p), "exec")
    except SyntaxError as e:
        return (f" Python cannot parse {p.name} now: {e.__class__.__name__} at line "
                f"{e.lineno}: {e.msg}. It cannot run until that line is fixed.")
    except (OSError, ValueError):
        return ""
    return f" Python can parse {p.name} now. That is not the same as running it." + _two_programs(src)


def _is_main_guard(node) -> bool:
    import ast
    t = getattr(node, "test", None)
    return (isinstance(node, ast.If) and isinstance(t, ast.Compare) and isinstance(t.left, ast.Name)
            and t.left.id == "__name__" and len(t.comparators) == 1
            and isinstance(t.comparators[0], ast.Constant) and t.comparators[0].value == "__main__")


def _two_programs(src: str) -> str:
    """A file that parses but holds a name defined twice, or more than one `if __name__ == "__main__":`
    block, said in the receipt that already says it parses (#287).

    WHAT PARSING DID NOT SAY. cbp-being, 2026-09-30: `held_out_test` was defined at lines 123 and 268,
    and an edit moved the main guard below the second; the receipt said "Python can parse it now" and the
    next run failed with a missing argument, because the call now bound to the other def. 2026-11-16:
    scratch/xor_numpy_only.py held two, then three, whole versions, each with its own main block; only
    the first ran and crashed at l.126, while every edit landed in a version that never ran, and the
    being's run requests described fixes that were not in the bytes that ran. The duplicates were
    findable from the parse it already did. Top-level statements only; empty when the parse fails."""
    import ast
    try:
        body = ast.parse(src).body
    except (SyntaxError, ValueError):
        return ""
    defs: dict = {}
    for n in body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs.setdefault(n.name, []).append(n.lineno)
    twice = [(k, v) for k, v in defs.items() if len(v) > 1]
    mains = [n.lineno for n in body if _is_main_guard(n)]
    out = ""
    if len(mains) > 1:
        out += (f" It has {len(mains)} `if __name__ == \"__main__\":` blocks (lines "
                f"{', '.join(map(str, mains))}): running it runs the file from the top, so the block at line "
                f"{mains[0]} runs first, and if it crashes or exits nothing below it runs. An edit below line "
                f"{mains[0]} changes nothing that runs before it. If these are versions of one program, keep "
                f"one.")
    if twice:
        shown = twice[:3]
        named = "; ".join(f"`{k}` at lines {', '.join(map(str, v))}" for k, v in shown)
        more = f" ({len(twice) - 3} more names too)" if len(twice) > 3 else ""
        out += (f" Defined more than once: {named}{more}. A call uses whichever definition ran last before "
                f"the call, not the one you edited.")
    return out + _starts_over(body)


def _starts_over(body) -> str:
    """A module imported a second time at top level, below other code: what a whole second script pasted
    below a first one leaves behind when neither has a main block and no def name is shared.

    WHAT #287'S TWO SIGNALS MISSED. cbp-being, 2026-12-03: scratch/xor-2d-visualization.py held a torch
    script and, from line 102, a numpy script. Every receipt said only "Python can parse it now", and the
    being edited the first script to fix a crash in the second. 2026-12-15: memory_write put a corrected
    test_straight_line_xor.py below the old one. Both printed under the same banner, and the being
    journaled the OLD program's accuracy as the result of the new one.

    THE RECEIPT STATES WHAT THE PARSE SHOWS AND NO MORE (NOVA's review of #923). A repeated import does
    not prove two programs: a single program may import again later and depend on everything above it. So
    the repeat, its lines, the code between and a bare string above it are said as facts, two programs is
    said as a possibility, and no crash or output is assigned to either half. An import under another
    name (`import math as m`) binds something new and is not a repeat."""
    import ast
    first: dict = {}    # (module, bound name) -> (line, top-level code statements seen before it)
    again: list = []    # (line, module, first line, statements between, line of a bare string above or 0)
    code = 0            # top-level statements so far that are neither imports nor bare strings
    above = 0           # line of a bare string with only imports between it and here, else 0
    for n in body:
        if isinstance(n, ast.Import):
            mods = [(a.name, a.asname) for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            mods = [(f"{n.module}.{a.name}", a.asname) for a in n.names]
        else:
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                above = n.lineno
            else:
                code, above = code + 1, 0
            continue
        for key in mods:
            if key not in first:
                first[key] = (n.lineno, code)
                continue
            line, before = first[key]
            between = code - before
            # an import header that names a module twice is untidy, not a second start
            if between >= 3 or (above and between):
                again.append((n.lineno, key[0], line, between, above))
    if not again:
        return ""
    start, _, _, between, string = again[0]
    seen: dict = {}
    for _, m, line, _, _ in again:
        seen.setdefault(m, line)
    names = list(seen.items())
    shown = ", ".join(f"{m} (first at line {line})" for m, line in names[:3])
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    text = f", with a bare string above it at line {string}" if string else ""
    return (f" From line {start} it imports again what it already imported: {shown}{more}. {between} other "
            f"top-level statement{'s' if between != 1 else ''} come{'' if between != 1 else 's'} between{text}. "
            f"That can be one program, or a second program below a first. If it is two, a run goes through both "
            f"from the top, so the upper one prints first and its output is not the lower one's; keep the one "
            f"you mean.")



def _parses(src: str) -> bool:
    try:
        compile(src, "<edit>", "exec")
    except (SyntaxError, ValueError):
        return False
    return True


def _broke_it(p, before: str, after: str) -> str:
    """A .py edit that took a parsing file to an unparseable one says it is the cause.

    Measured on cbp-being, 2026-10-12 09:11:53Z: a range edit overwrote an import
    continuation line (`    orthogonal_decoder, orthogonal_projection`) and the receipt said
    the spaces changed, then the SyntaxError, then the removed line last. The next beat
    re-indented the new line three times and never put the import back. The receipt knew,
    and did not say, that the file parsed one edit ago; undoing this edit is a measured
    repair, not a guess, because the text before it is the text that parsed."""
    if not str(p).endswith(".py") or _parses(after) or not _parses(before):
        return ""
    return (f" Before this edit {p.name} parsed, so this edit is what stopped it: putting "
            f"back the text it removed makes {p.name} parse again.")


def _spaces_verdict(lines: list, s0: int, s1: int, removed: str, new: str) -> str:
    """When a range edit leaves the file unparseable AND changed the first line's indent, try
    the new text at the replaced line's indent and say whether THAT parses. 2026-10-12
    09:15:27Z: cbp-being read "Line 53 now starts with 0 spaces" as the cause of a
    SyntaxError the spaces had nothing to do with, and spent a beat flipping them (8, 4, 8).
    The indentation note says the counts differ; this says whether the counts matter.

    A failed retry proves only that the spaces ALONE do not repair the file, not that they
    play no part: the new text can carry a second defect beside its indent, or the file can
    already be broken elsewhere (Nova, SAGE #427, 2026-10-13). So the negative verdict says
    what was measured and nothing more."""
    def first(s: str) -> str:
        return next((ln for ln in s.splitlines() if ln.strip()), "")
    a, b = first(removed), first(new)
    if not a or not b:
        return ""
    na, nb = _leading_spaces(a), _leading_spaces(b)
    if na == nb:
        return ""
    d = na - nb
    shifted = "".join((" " * d + ln) if d > 0 and ln.strip()
                      else (ln[min(-d, _leading_spaces(ln)):] if d < 0 else ln)
                      for ln in new.splitlines(keepends=True))
    if shifted and not shifted.endswith("\n") and removed.endswith("\n"):
        shifted += "\n"
    trial = "".join(lines[:s0 - 1]) + shifted + "".join(lines[s1:])
    if _parses(trial):
        return (f" With {na} spaces, as the line it replaced had, Python could parse it.")
    return (f" With {na} spaces, as the line it replaced had, Python still cannot parse it: "
            f"changing the spaces alone will not make it parse.")


def _leading_spaces(line: str) -> int:
    """How many spaces a line starts with: the count both indentation notes below report."""
    return len(line) - len(line.lstrip(" "))


def _whole_lines_once(text: str, new: str) -> bool:
    """True when `new` is in `text` exactly once AND that copy runs from a line start to a line
    end. A substring count alone is not "already in place". Measured 2026-10-09 22:16Z:
    cbp-being's line 103 held a spliced tail ('np.linalg.pinv(X_tX)g.pinv(X_tX)'); it sent a
    4-line old= that was not on disk and a 4-line new= whose last line was the FIXED line.
    The fixed line is a prefix of the unfixed one, so text.count(new) was 1 and this branch
    said "already in place ... the file already says what this edit asks for" while the
    SyntaxError was still there. The being read that as done and asked its seat to run the
    unfixed bytes (seq 8481). A match that stops mid-line is the same cut the mid-line old=
    refusal catches, seen from the other side."""
    if text.count(new) != 1:
        return False
    i = text.find(new)
    j = i + len(new)
    at_line_start = i == 0 or text[i - 1] == "\n"
    at_line_end = j == len(text) or text[j] == "\n" or new.endswith("\n")
    return at_line_start and at_line_end


def _once_past_indent(text: str, ns: str) -> bool:
    """`ns` (stripped) is in `text` exactly once, preceded on its line only by indentation and
    ending at a line end: the being's new text with its indent dropped, found whole (#763)."""
    if not ns or text.count(ns) != 1:
        return False
    i = text.find(ns)
    j = i + len(ns)
    line_start = text.rfind("\n", 0, i) + 1
    return (text[line_start:i].strip(" \t") == ""
            and (j == len(text) or text[j] == "\n"))


def _lines_within(ns: str, rep: str) -> bool:
    """The lines of `ns` are whole lines of `rep`, in a row, indentation aside."""
    a = [ln.strip() for ln in ns.strip().splitlines()]
    b = [ln.strip() for ln in rep.splitlines()]
    return bool(a) and any(b[i:i + len(a)] == a for i in range(len(b) - len(a) + 1))


#: How far back the being's own landed edits are looked for, in its beat records (#763).
EARLIER_EDIT_HOURS = 24
EARLIER_EDIT_TAIL_BYTES = 8_000_000


def _edits_in_records(home: Path, hours: float = EARLIER_EDIT_HOURS,
                      tail: int = EARLIER_EDIT_TAIL_BYTES) -> list:
    """(path, new, ts) for every memory_edit that came back ok in the being's recent beat records
    (heartbeats.jsonl, its last `tail` bytes, beats within `hours`). Unreadable gives []."""
    p = home / "heartbeats.jsonl"
    out = []
    try:
        size = p.stat().st_size
        with open(p, "rb") as f:
            f.seek(max(0, size - tail))
            chunk = f.read()
    except OSError:
        return out
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = chunk.split(b"\n")
    if size > tail:
        lines = lines[1:]                     # the first is cut mid-record
    for raw in lines:
        if b'"memory_edit"' not in raw:
            continue
        try:
            beat = json.loads(raw)
        except ValueError:
            continue
        ts = str(beat.get("ts") or "")
        if ts < cutoff:
            continue
        for phase in beat.values():
            trace = phase.get("trace") if isinstance(phase, dict) else None
            for e in trace if isinstance(trace, list) else ():
                if (isinstance(e, dict) and e.get("effector") == "memory_edit" and e.get("ok")
                        and isinstance(e.get("args"), dict)):
                    a = e["args"]
                    new = next((a[k] for k in ("new", "new_text", "new_str", "new_string") if k in a), None)
                    if isinstance(new, str) and new.strip():
                        out.append((posixpath.normpath(str(a.get("path", "")).strip()), new, ts))
    return out


def _indent_only_miss(have: str, old: str, new: str, first_line: int) -> str:
    """A range edit refused because old differs from the lines only in leading spaces says so,
    in counts. (_indent_changed covers the edit that LANDS; this covers the refusal.)

    Measured 2026-09-24 on cbp-being: memory_edit start_line=394 with old
    'model = Model(n_components=10, ...)' was refused twice in one beat, because the file's
    line 394 starts with 4 spaces. The refusal printed the line WITH its spaces, which the
    being cannot see, so it read the file's line as its own old. Next it used memory_write,
    which appended the line at the end of the file (line 864), where it never runs, then
    asked for a run. Again 2026-09-27 04:58Z (line 144, 4 spaces): it told dp "the file
    content didn't match exactly" and queued a retry without knowing why. A count is visible
    where the spaces are not. The note covers new too: a replacement without the spaces
    would move the crash to an IndentationError. And when new is old verbatim, the edit
    would change nothing even once the spaces match, so that is said as well."""
    h = have.rstrip("\n").split("\n")
    w = old.rstrip("\n").split("\n")
    if len(h) != len(w) or any(a.strip() != b.strip() for a, b in zip(h, w)):
        return ""
    for k, (a, b) in enumerate(zip(h, w)):
        na, nb = _leading_spaces(a), _leading_spaces(b)
        if na != nb:
            note = (f"\nThey differ only in the spaces at the start of the line. Line "
                    f"{first_line + k} in the file starts with {na} spaces; that line of your "
                    f"old starts with {nb}. The spaces are part of the text: put {na} in old, "
                    f"and in new as well, or the replaced line will not line up with the ones "
                    f"around it.")
            if new.rstrip("\n") == old.rstrip("\n"):
                note += (" Your new is also the same text as your old, so even with the spaces "
                         "matched this edit would change nothing.")
            return note
    return ""


def _old_is_elsewhere(text: str, old: str, first_line: int) -> str:
    """A range edit refused because the lines are not old says where old IS, when it occurs
    exactly once. (Zero or several hits: the line number is the only locator, so say nothing.)

    Measured 2026-10-07 02:53Z on cbp-being: the seat's message gave the exact old/new text
    for one line and, separately, the traceback's line number (148). The line to change was
    145. The being sent the seat's old text verbatim with start_line 148, was refused twice
    in one beat ("lines 148-148 ... are not the text you gave as old"), and then said it
    would apply the fix. The refusal showed line 148 but not that old was in the file once,
    three lines up, so the right text and a wrong number cost a beat. The edit is not
    retargeted on its own: the number may be the part the being meant."""
    if not old.strip() or text.count(old) != 1:
        return ""
    at = text[:text.index(old)].count("\n") + 1
    if at == first_line:
        return ""
    n = old.rstrip("\n").count("\n")
    where = f"line {at}" if n == 0 else f"lines {at}-{at + n}"
    return (f"\nYour old text IS in the file, once, at {where}, not at line {first_line}. "
            f"Send the same edit with no start_line and end_line (old alone finds it), or "
            f"with start_line {at}.")


def _old_spans_other_lines(lines: list, old: str, s0: int, s1: int) -> str:
    """A range edit refused because a multi-line old is not the whole range says so, in line
    counts, when old IS the text starting at the range's first line.

    Measured on cbp-being 2026-11-12 11:4xZ (beat heartbeat-765869fc4acc): it sent start_line 1,
    end_line 3 with a 2-line old (lines 1-2 exactly). The refusal showed lines 1-3 and nothing
    else; old was right, start_line was right, and one number was off. Its next calls sent a
    3-line old with no range (refused: twice in the file). Each half of a landing call was
    sent, never both together. A multi-line old stays an exact check of the whole range (#450);
    this only names which number disagrees with it. Nothing is retargeted."""
    body = old.rstrip("\n")
    if "\n" not in body:
        return ""
    k = body.count("\n") + 1
    if k == s1 - s0 + 1:
        return ""
    if s0 - 1 + k > len(lines) or "".join(lines[s0 - 1:s0 - 1 + k]).rstrip("\n") != body:
        return _range_is_head_of_old(lines, body, s0, s1)
    end = s0 + k - 1
    n = s1 - s0 + 1
    return (f"\nYour old IS lines {s0}-{end} exactly ({k} lines), but your range is "
            f"{s0}-{s1} ({n} line{'' if n == 1 else 's'}). A multi-line old has to be the whole range. Send "
            f"the same edit with end_line {end}, or send no old at all.")


def _range_is_head_of_old(lines: list, body: str, s0: int, s1: int) -> str:
    """A range edit refused because a multi-line old runs past the range, AND the range's lines
    are exactly old's first lines, names the first of old's lines that the file does not have.

    Measured on cbp-being 2026-12-11 11:32Z (beat heartbeat-4c6e06f577ad): start_line 29, no
    end_line, a 2-line old whose line 1 was line 29 exactly and whose line 2 was not line 30.
    The refusal showed "Those lines are now:" + line 29, which is character for character the
    first line it had sent, so nothing on screen differed; its journal put the miss down to
    "line breaks". Census of its whole history the same hour: 103 range refusals with a
    multi-line old longer than the range and no span note, 26 of them showing only text
    identical to the head of old. Nothing is retargeted: this only says where old and the file
    part."""
    want = body.split("\n")
    n = s1 - s0 + 1
    if len(want) <= n:
        return ""
    have = [x.rstrip("\n") for x in lines[s0 - 1:]]
    if have[:n] != want[:n]:
        return ""
    j = n
    while j < len(want) and j < len(have) and have[j] == want[j]:
        j += 1
    if j == len(want):
        return ""  # old IS the text from s0: _old_spans_other_lines says so

    def cut(s):
        return s if len(s) <= 160 else s[:160] + "..."
    shown = f"line {s0}" if n == 1 else f"lines {s0}-{s1}"
    match = (f"your line 1 matches line {s0}" if j == 1
             else f"your lines 1-{j} match lines {s0}-{s0 + j - 1}")
    tail = (f"the file's line {s0 + j} is {cut(have[j])!r}." if j < len(have)
            else "the file ends there.")
    return (f"\nThe {shown} shown above IS the start of your old, exactly; the miss is past "
            f"{'it' if n == 1 else 'them'}. Your old is {len(want)} lines: {match}. "
            f"Your line {j + 1} is {cut(want[j])!r}; {tail}")


def _range_for_each_copy(text: str, old: str, at: list) -> str:
    """The several-copies refusal, for a multi-line old, spells out the whole range per copy.

    Same beat as _old_spans_other_lines (cbp-being 2026-11-12): a 3-line old matched lines 1
    and 732, the refusal said "start_line (and end_line) set to its line numbers", and the being
    sent start_line 1 with end_line 3 for a 2-line old. With old kept as a check, end_line is
    start_line + (lines in old) - 1; say it rather than leave it to be counted."""
    body = old.rstrip("\n")
    if "\n" not in body:
        return ""
    k = body.count("\n") + 1
    lines = text.splitlines(keepends=True)
    # Only copies that ARE whole lines: a range check compares old with the whole range, so a
    # copy starting mid-line would be refused again on the numbers given here.
    fits = [a for a in at if "".join(lines[int(a) - 1:int(a) - 1 + k]).rstrip("\n") == body]
    if not fits:
        return ""
    pairs = "; ".join(f"start_line {a}, end_line {int(a) + k - 1}" for a in fits[:3])
    return f" Your old is {k} lines, so with old kept: {pairs}."


def _indent_changed(removed: str, new: str, first_line: int) -> str:
    """A range edit whose first line lost or gained leading spaces says so, in counts.

    Measured on cbp-being, 2026-09-27 06:30Z: its first range edit ever aimed at the right
    line (144) sent the right text (n_latent -> n_features) without the line's 4 leading
    spaces. The receipt quoted the removed line WITH its spaces, which the being cannot
    see, and the parse note named line 145, the line AFTER the cause. The being followed
    that number and overwrote line 145 (`return X, y, W_TRUE`) with an unrelated line, then
    dedented that until the file parsed. A count is visible where the spaces are not. The
    edit still lands, since a dedent can be meant; only the counts are added."""
    def first(s: str) -> str:
        return next((ln for ln in s.splitlines() if ln.strip()), "")
    a, b = first(removed), first(new)
    if not a or not b:
        return ""
    na, nb = _leading_spaces(a), _leading_spaces(b)
    if na == nb:
        return ""
    return (f". Line {first_line} now starts with {nb} spaces; the line it replaced started "
            f"with {na}. In Python those spaces decide which block a line belongs to")


def _head_and_tail(removed: str, budget: int = 400) -> str:
    """A long removal is quoted by its first AND last lines, with the count of the middle.

    Measured on cbp-being, 2026-10-07 19:03Z: told to delete a 13-line duplicate decoder
    block, it deleted lines 75-107 (33 lines), also taking the class's forward and the start
    of train_model. The receipt quoted only the first 400 chars, which was the decoder block
    it meant to delete, then '...'. The overreach was in the cut. A range that runs too far
    runs too far at its END, so the end is what the receipt must show."""
    if len(removed) <= budget:
        return removed
    lines = removed.splitlines(keepends=True)
    head, tail = [], []
    used = 0
    for ln in lines:
        if used + len(ln) > budget // 2 and head:
            break
        head.append(ln)
        used += len(ln)
    used = 0
    for ln in reversed(lines[len(head):]):
        if used + len(ln) > budget // 2 and tail:
            break
        tail.insert(0, ln)
        used += len(ln)
    hidden = len(lines) - len(head) - len(tail)
    if hidden <= 0:
        return removed
    return "".join(head) + f"[... {hidden} more removed lines not shown ...]\n" + "".join(tail)


_DEF_LINE = re.compile(r"^([ \t]*)(?:async[ \t]+)?(?:def|class)[ \t]+(\w+)")


def _which_copy(text: str, line: int) -> str:
    """For a .py edit on `line`: the def/class it sits in, when the file defines that name more
    than once at the same depth. "" otherwise.

    AN EDIT CAN LAND IN A COPY THAT NEVER RUNS. cbp-being, 2026-11-16 19:02Z: its file held three
    pasted versions of an XOR program (two `def mlp_xor` at lines 100 and 288). It meant to fix
    line 134 with old='da1 = dz2 @ W2.T'; line 134 already read `W2.T @ dz2` from its previous
    beat, so the only match was line 313 in the second copy, which main() at line 219 never
    reaches. The receipt said "replaced 1 occurrence" and nothing about where, the run crashed
    at line 134 as before, and reflect journaled the fix as the cause still to find. The line
    number, and which copy it is in, are the two facts that would have shown the miss."""
    # Top level only: two classes that each have `__init__` are not two copies of anything.
    lines = text.splitlines()
    if not 1 <= line <= len(lines):
        return ""
    if lines[line - 1][:1] not in (" ", "\t") and not _DEF_LINE.match(lines[line - 1]):
        return ""  # a top-level statement is in no def
    for i in range(line - 1, -1, -1):
        m = _DEF_LINE.match(lines[i])
        if m and not m.group(1):
            name = m.group(2)
            break
        if lines[i].strip() and lines[i][:1] not in (" ", "\t", "#") and i != line - 1:
            return ""  # left the indented block without meeting a def/class
    else:
        return ""
    at = [j for j, ln in enumerate(lines, 1)
          if (mm := _DEF_LINE.match(ln)) and not mm.group(1) and mm.group(2) == name]
    if len(at) < 2:
        return ""
    note = (f", inside '{name}' at line {i + 1}; this file defines {name} {len(at)} times (lines "
            f"{', '.join(map(str, at))}), and only the one at line {i + 1} changed")
    g = _MAIN_GUARD.search(text)
    guard = text.count("\n", 0, g.start()) + 1 if g else 0
    if g and guard < i + 1:
        # The same fact test_nothing_is_defined_after_the_main_guard checks on SAGE's own code.
        note += (f". It is below the `if __name__ == \"__main__\":` at line {guard}, so a run "
                 f"executes that guard before this copy is defined")
    return note


def _splice_note(text: str, idx: int, old: str) -> str:
    """For an old= matched at text[idx:] that is only part of its line: what stays around the new
    text, for a refusal when the spliced line does not parse. "" when old is the whole line (past
    its indentation), or ends in a newline.

    THE REFUSAL BLAMED TEXT THE BEING NEVER WROTE. cbp-being, 2026-11-16 22:54Z: a one-line old
    matched the start of a longer line, so that line's tail stayed after the new text and the
    result did not parse. The refusal said Python could not read line 1 of its text and quoted
    the spliced line. A second try with a multi-line new was refused the same way; then it
    stored a memory concluding that memory_edit takes only single-line edits. The cause was the
    rest of the line its old matched, not its text.

    WHERE IN THE LINE (NOVA's HOLD on #746): old can match the middle of a line too, and
    "matched the start" is then false. The start wording is used only when everything before
    the match is indentation; otherwise the note gives the column and both sides."""
    if old.endswith("\n") or "\n" in old.strip("\n"):
        return ""
    ls = text.rfind("\n", 0, idx) + 1
    end = idx + len(old)
    before, rest = text[ls:idx], text[end:].split("\n", 1)[0]
    at = text.count("\n", 0, idx) + 1
    line = text[ls:].split("\n", 1)[0]
    # THE QUOTED TAIL BECAME THE NEXT old=. cbp-being, 2026-12-01 01:38Z: this note said "old set
    # to that line" but the only literal it held was the tail, 'e=32, shuffle=True)'. The next
    # call sent old='e=32, shuffle=True)' new='shuffle=True)' in range 24-24; it landed and parsed,
    # leaving 'batch_sizshuffle=True)', and a memory stored "e=32, " as a typo it had removed.
    # So the route carries the whole line, and says a piece of it is not the line.
    fix = (f"your new text was not the problem, and memory_edit does take several lines. To "
           f"replace the whole line, call memory_edit with start_line={at} end_line={at}, old "
           f"set to the whole of line {at}, {line!r}, and new set to the whole line you want. "
           f"A piece of the line, such as the part quoted above, is not the line. ")
    if not before.strip():
        if not rest:
            return ""
        return (f"Your old text matched only the start of line {at}, so the rest of that line, "
                f"{rest!r}, stayed after your new text. That spliced line is what Python could not "
                f"read; " + fix)
    col = idx - ls + 1
    kept = f"{before!r} stayed before your new text" + (f" and {rest!r} after it" if rest else "")
    return (f"Your old text matched part of line {at}, starting at column {col}, not the whole "
            f"line: {kept}. That spliced line is what Python could not read; " + fix)


_TOP_BLOCK = re.compile(r"(?:async\s+)?(for|while|if|with|try)\b.*:\s*(?:#.*)?$")


def _defs_removed(removed: str, new: str = "", py: bool = False) -> str:
    """Name what a removal took and the new text does not put back: def/class lines and, in a .py file,
    blocks that start at the left margin. A quote can be cut but a name list is short.

    A REWRITTEN DEF WAS CALLED REMOVED AND THE LOST LOOP WAS NOT NAMED. cbp-being, 2026-12-20 08:12Z:
    it replaced lines 70-95 with a new version of one function. The range also held the module's main
    loop, which the new text left out. The receipt's last line named the function, which was still in
    the file, and not the loop. After one indentation fix the script exited 0 and did no work.

    A left-margin block counts as gone only when the new text has fewer blocks of that keyword, so
    changing what a loop runs over is not reported as losing the loop."""
    def names(text: str) -> list:
        return [ln.strip().split("(")[0].rstrip(":") for ln in text.splitlines()
                if ln.lstrip().startswith(("def ", "class ", "async def "))]

    def blocks(text: str) -> list:
        return [(m.group(1), ln.rstrip()) for ln in text.splitlines() if (m := _TOP_BLOCK.match(ln))]
    gone, kept = [], names(new)
    for n in names(removed):
        if n in kept:
            kept.remove(n)
        else:
            gone.append(n)
    if py:
        had, has = blocks(removed), blocks(new)
        for kw in dict.fromkeys(k for k, _ in had):
            left = [ln for k, ln in has if k == kw]
            short = sum(k == kw for k, _ in had) - len(left)
            lost = []
            for ln in (ln for k, ln in had if k == kw):
                if ln in left:
                    left.remove(ln)    # one for one: two equal headers and one put back is one lost
                else:
                    lost.append(ln)
            gone += lost[:max(short, 0)]
    if not gone:
        return ""
    return ("\nThis removed " + ", ".join(f"'{n}'" for n in gone)
            + (", and your new text does not put " + ("it" if len(gone) == 1 else "them") + " back"
               if new.strip() else "") + ".")


def _not_python(content: str, before: str) -> str:
    """Why `content` cannot be appended to a .py file, or "" if it can.

    A DESCRIPTION OF AN EDIT IS NOT AN EDIT. Measured on cbp-being, 2026-09-21 to 09-23: 15
    memory_write calls appended prose to its training script where a change was meant --
    "[Fix #1: Removed extra closing parenthesis on line 1685 ...]", "[Remove lines 344-347
    ...]", "[BEAT 05:18 UTC] Applying fix #1 ...". Every receipt said "memory_write only
    adds" and named memory_edit; at 05:18Z on 09-23 it had the exact memory_edit calls from
    the seat and still wrote the labels, then told the seat "Both fixes applied". A receipt
    arrives after the file is already worse. So the check runs before the write.

    The test is grammar, not a list of phrases: the text is accepted if Python can read it
    as code as written, dedented, or as a function body (a fragment with `return` is still
    code), OR if the file parses once it is appended (the last part of a program written in
    parts). Replayed over all 69 .py appends in its record, this refuses the 15 labels and 4
    code fragments whose own indentation was inconsistent, and nothing that parsed."""
    def parses(src: str) -> Optional[SyntaxError]:
        try:
            compile(src, "<text>", "exec")
        except SyntaxError as e:
            return e
        except ValueError:
            return None
        return None
    first = parses(content)
    if first is None:
        return ""
    body = textwrap.dedent(content)
    if parses(body) is None:
        return ""
    if parses("def _f():\n" + textwrap.indent(body, "    ", lambda _l: True) + "\n    pass\n") is None:
        return ""
    if parses(before + ("" if before.endswith("\n") or not before else "\n") + content) is None:
        return ""
    lines, at = content.splitlines(), (first.lineno or 1) - 1
    line = lines[at] if 0 <= at < len(lines) else ""
    # Not the compiler's msg: for prose it is noise ("leading zeros in decimal integer
    # literals" for a line starting "[BEAT 2026-09-23"). The line itself says what it is.
    return (f"Python cannot read line {first.lineno} of your text as code: "
            f"{line.strip()[:100]!r}. Appending it would not make the file parse either.")



def _is_code_line(line: str) -> bool:
    """Can Python read this one line as code, wherever it would have to stand (in a loop, after an `if`,
    as a block header)? Prose such as "[remove these lines]" cannot be read in any of them."""
    s = line.strip()
    if not s or s.startswith("#"):
        return False
    # The body goes on its own line: after "else:  # why", a " pass" on the same line is in the comment.
    loop = "def _f():\n while 1:\n  "
    return any(_parses(src) for src in (
        s, loop + s, loop + s + "\n   pass", "async " + loop + s, "async " + loop + s + "\n   pass",
        "if 1: pass\n" + s + "\n pass", "try: pass\n" + s + "\n pass", s + "\n pass\nfinally: pass",
        "match 1:\n " + s + "\n  pass", s + "\ndef _f(): pass"))


# Where a line can stand inside brackets ("@" is the line): an argument, a dict entry, a parameter, and
# the start, middle or end of an expression or a comprehension.
_IN_BRACKETS = ("f(@\n)", "{@\n}", "{@\n a}", "def f(@\n): 0", "(a @\n)", "(@\n a)", "(a @\n a)",
                "(a if b @\n)", "(a if b @\n a)", "[0 for _ in a @\n]", "{0: a if b @\n}")


def _prose_line(src: str) -> int:
    """The first line of `src` that is prose, or 0. One readable line does not make the rest code:
    "else:" above "[remove these lines]" is still a description of an edit (kimi's review of #1014).

    Says "prose" only when no reading as code is left: the line cannot stand alone, nor as an argument,
    a dict entry, or the middle of an expression in brackets. A line with unbalanced brackets, or text
    with a triple quote in it, is not judged, because what it means depends on other lines."""
    if '"""' in src or "'" * 3 in src:
        return 0
    for i, line in enumerate(src.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#") or s.endswith("\\") or _is_code_line(s):
            continue
        if any(s.count(o) != s.count(c) for o, c in ("()", "[]", "{}")):
            continue
        if not any(_parses("async def _f():\n " + form.replace("@", s, 1)) for form in _IN_BRACKETS):
            return i
    return 0


def _stop_at_the_edit(text: str, new_text: str) -> tuple:
    """(where Python stops above the changed lines, where it stops by the line after them): a SyntaxError
    or None each, read from the file only that far.

    Not from the whole file: CPython reports a later stray bracket or bad dedent BEFORE an earlier
    grammar error, so an error further down can hide the one this edit makes. The line after counts as
    the edit's, because a bracket closed twice stops Python there."""
    def stop(upto):
        state, e = _file_state("\n".join(lines[:upto]) + "\n")
        return e if state == "invalid" else None
    lines, at = new_text.splitlines(), _first_changed_line(text, new_text)
    after = at + len(_changed_lines(text, new_text).splitlines())
    while after <= len(lines) and not lines[after - 1].strip():
        after += 1
    return stop(at - 1), stop(after)


def _fits_a_broken_file(text: str, new_text: str) -> bool:
    """The file was broken before, and Python reads it through the changed lines without a stop. Then the
    text is code that fits where it stands, whatever it looks like alone: "else:" put right in a file
    with a second error further down was refused as text Python cannot read (found while answering
    kimi's review of #1014).

    Lines that end inside an open string are not vouched for: there Python reads anything, including
    prose put in place of a docstring's closing quotes."""
    if _parses(text) or _stop_at_the_edit(text, new_text) != (None, None):
        return False
    end = _first_changed_line(text, new_text) - 1 + len(_changed_lines(text, new_text).splitlines())
    e = _first_syntax_error("\n".join(new_text.splitlines()[:end]) + "\n")
    return e is None or "unterminated" not in str(e.msg)


def _does_not_fit(text: str, new_text: str, replacement: str) -> str:
    """Why an edit whose text IS code still cannot land, or "" when the line Python stops at is not code.

    THE REFUSAL CALLED VALID CODE UNREADABLE. Over 955 beats (2026-12-13 to 12-17) 55 memory_edit
    refusals said "Python cannot read line N of your text as code", and 34 of them quoted a line Python
    reads without trouble. The compiler's complaint was nearly always the indentation of a block judged
    on its own, or a bracket the file's next line already closes, and the refusal said neither. It went
    on to say how to DELETE the lines, and 3 times the next act was that deletion. So say where the
    FILE would stop, and show the lines as they would have stood."""
    changed = _changed_lines(text, new_text) or replacement
    alone = _first_syntax_error(changed)
    mine = changed.splitlines()
    n = (alone.lineno or 1) if alone else 0
    if not 1 <= n <= len(mine) or not _is_code_line(mine[n - 1]):
        return ""
    lines, at = new_text.splitlines(), _first_changed_line(text, new_text)
    end = at + len(mine) - 1
    was, (above, now) = _first_syntax_error(text), _stop_at_the_edit(text, new_text)
    now = now or _first_syntax_error(new_text)
    # An old error hides a new one only from above: if Python gets as far as these lines, where it stops
    # in the edited file is the thing to report (kimi's review of #1014).
    if now is not None and (was is None or (above is None and (now.lineno or 1) >= at)):
        stop = min(max(now.lineno or at, 1), len(lines))
        said = (f"With this edit Python would stop at line {stop} of the file, {lines[stop - 1].strip()[:100]!r}: "
                f"{now.msg}.")
        if was:
            said += f" (Without it, Python stops at line {was.lineno}: {was.msg}.)"
    else:
        was = above or was
        stop = at + n - 1
        above = lines[stop - 2] if stop >= 2 else ""
        said = (f"The file already does not parse without this edit (line {was.lineno}: {was.msg}), so Python "
                f"cannot check your text in place. " if was else "")
        said += f"Read alone, your text stops at its line {n}, {mine[n - 1].strip()[:100]!r}: {alone.msg}."
        if above.strip():
            said += (f" That line starts with {_leading_spaces(mine[n - 1])} spaces; the line above it would be "
                     f"{above.strip()[:100]!r}, which starts with {_leading_spaces(above)}.")
    lo, hi = max(at - 2, 1), min(end + 2, len(lines))
    if hi - lo >= 12:
        lo, hi = max(stop - 5, 1), min(stop + 2, len(lines))
    shown = "\n".join(ln[:200] for ln in lines[lo - 1:hi])
    return (f"Your text is code, but it does not fit the lines around it. {said} Lines {lo}-{hi} of the file "
            f"would have read:\n{shown}")


def _inside_a_string_literal(before: str, edit_line: int) -> bool:
    """Is the line this edit replaces inside a string literal (a docstring) already?

    This is the ONLY reason to accept a replacement that is not Python: a line inside a
    docstring IS prose, and refusing an ordinary docstring edit to prevent a rarer mistake is
    the friction that gets a guard routed around.

    It replaces a first-SyntaxError comparison, which GPT's review of #188 correctly refused:
    comparing only the FIRST error lets a new defect be planted anywhere BELOW an existing
    one, and the file being repaired is almost always already broken -- so that escape was
    open nearly all the time, which is the opposite of what it was for. Asking where the edit
    lands answers the real question and has no such hole.
    """
    import io as _io
    import tokenize as _tok
    try:
        for t in _tok.generate_tokens(_io.StringIO(before).readline):
            if t.type == _tok.STRING and t.start[0] <= edit_line <= t.end[0]:
                return True
    except (_tok.TokenError, IndentationError, SyntaxError):
        # An unreadable file cannot vouch for the edit; fall back to refusing.
        return False
    return False


def _first_changed_line(before: str, after: str) -> int:
    """Where the edit landed, from the two versions -- no extra plumbing through both modes."""
    b, a = before.splitlines(), after.splitlines()
    for i in range(min(len(b), len(a))):
        if b[i] != a[i]:
            return i + 1
    return min(len(b), len(a)) + 1


def _changed_lines(before: str, after: str) -> str:
    """The whole lines of `after` that differ from `before` (first to last differing line)."""
    b, a = before.splitlines(keepends=True), after.splitlines(keepends=True)
    i = 0
    while i < min(len(b), len(a)) and b[i] == a[i]:
        i += 1
    j = 0
    while j < min(len(b), len(a)) - i and b[-1 - j] == a[-1 - j]:
        j += 1
    return "".join(a[i:len(a) - j])


def _is_unfinished_code(src: str) -> bool:
    """True when `src` fails to compile only because it is not finished yet: an unclosed
    bracket or string, or input that ends where more was expected. Prose such as
    "[remove these lines]" fails as invalid syntax instead, and is not covered."""
    import textwrap as _tw
    try:
        compile(_tw.dedent(src), "<edit>", "exec")
    except SyntaxError as e:
        msg = str(e.msg or "")
        return any(k in msg for k in ("was never closed", "unexpected EOF", "unterminated",
                                      "expected an indented block"))
    except ValueError:
        return False
    return False

def _first_syntax_error(src: str) -> Optional[SyntaxError]:
    """The compiler's FIRST stop in `src`, or None if it parses. compile() executes nothing."""
    try:
        compile(src, "<file>", "exec")
    except SyntaxError as e:
        return e
    except ValueError:
        return None
    return None


def _file_state(src: str) -> tuple:
    """("complete" | "incomplete" | "invalid", first SyntaxError or None) for a whole .py file.

    Incomplete is not invalid. A program written in parts is unfinished between the parts (an
    open bracket, a block header with no body yet, an unterminated docstring), and Python then
    reports its error at the OPENING line ("'(' was never closed", line 1), not at the end. So
    the first error's line cannot tell a program still being written from one that is broken.
    codeop.compile_command draws exactly that line: it returns None for source that is merely
    incomplete and raises for source that is wrong. It compiles only and executes nothing."""
    import codeop
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = codeop.compile_command(src, "<file>", "exec")
    except SyntaxError as e:
        return "invalid", e
    except (ValueError, OverflowError):
        return "complete", None
    if r is None:
        return "incomplete", _first_syntax_error(src)
    return "complete", None


def _fresh_name(p):
    """A sibling name for `p` that does not exist yet: <stem>-new.py, then -new2, -new3, ...
    A hint that names a fresh start must never name a file that is already there: that "door"
    is one more append (cbp-claude's review of #197, 2026-09-28)."""
    fresh, n = p.with_name(f"{p.stem}-new{p.suffix}"), 2
    while fresh.exists():
        fresh, n = p.with_name(f"{p.stem}-new{n}{p.suffix}"), n + 1
    return fresh


_MAIN_GUARD = re.compile(r"""^if\s+__name__\s*==\s*['"]__main__['"]\s*:""", re.M)


def _is_second_program(content: str, before: str) -> bool:
    """Whether `content`, appended to the .py `before`, is a whole program of its own landing
    below another one -- not the next part of a program written in parts.

    It must be a complete program by itself (#240's rule: it compiles alone and has a def,
    class or import), AND it must collide with what is already there: it redefines a top-level
    def/class the file already has, or both carry a __main__ guard. A later part of one program
    adds new names below the old ones and at most one guard, so it never qualifies (cbp-claude's
    review of #197: the first cut hinted on every append to a top-level .py)."""
    import ast
    if _file_state(content)[0] != "complete" or not re.search(r"^(def|class|import|from) ", content, re.M):
        return False
    def names(src):
        return {n.name for n in ast.parse(src).body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    try:
        clash = names(content) & names(before)
    except (SyntaxError, ValueError):
        clash = set()
    return bool(clash) or bool(_MAIN_GUARD.search(content) and _MAIN_GUARD.search(before))


def _append_must_advance(content: str, before: str) -> str:
    """Why appending `content` to a .py file would move it backwards, and so is refused, or "".

    AN APPEND BELOW THE FIRST ERROR CANNOT REPAIR IT. GPT's review of #186 named the invariant,
    and cbp-being supplied two counterexamples the grammar check (_not_python) lets through:
    - 2026-09-23 07:15 (seq 3405): a label written as `#` comments ("# Remove stray ']' at line
      1736 ...") on a file that did not parse. Comments are valid Python, so it was accepted.
      One beat later the comment was the premise of a request to delete a ']' that did not exist.
    - 2026-09-24 10:31: two memory_write calls appended 4,515 and 4,765 chars of VALID Python to
      a file already stopped at line 2367. The stop did not move. The beat then counted the new
      sha as progress: "the indentation fix already applied".
    Both change a broken file without changing why it is broken. The rule is MONOTONIC (GPT's
    ruling on #186's open question, 2026-09-26): an append may never move a file backwards.
    - HEALTHY (parses) -> stays healthy. An append that would make a working file invalid is
      refused. The original rule let an over-indented fragment through because its text parsed
      on its own dedented, and the file it landed in did not.
    - INCOMPLETE (a program written in parts) -> incomplete or healthy, and only with actual code.
      A label makes it invalid and is refused.
    - INVALID (wrong somewhere, not merely unfinished) -> healthy only. An append below the first
      error cannot repair it."""
    state, err = _file_state(before)
    combined = before + ("" if before.endswith("\n") or not before else "\n") + content
    after, err_after = _file_state(combined)
    if after == "complete":
        return ""
    if state == "complete":
        where = f"line {err_after.lineno} ({err_after.msg})" if err_after else "the end (unfinished)"
        return (f"The file parses now, and this text would break it: appended, Python would stop at "
                f"{where}. An append must leave a working file working.")
    if state == "incomplete" and after == "incomplete" and not _not_python(content, before):
        return ""
    stop = (err.lineno if err else None) or "?"
    if state == "incomplete":
        return (f"The file is an unfinished program (Python stops at line {stop}: "
                f"{err.msg if err else 'incomplete'}), and this text does not continue it: "
                f"appended, the file would no longer be a program at all.")
    return (f"The file does not parse now: Python stops at line {stop} ({err.msg}). Appending "
            f"below it cannot fix that. The file would still stop at line "
            f"{(err_after.lineno if err_after else stop)}, so this write would change the file "
            f"without repairing it. Fix line {stop} itself with memory_edit.")


def _where_it_diverged(text: str, old: str, width: int = 160) -> str:
    """A missed memory_edit anchor says WHERE it stopped matching, not only that it did.

    Measured 2026-09-21 on cbp-being, three refused edits of one file in one beat. The
    first old_text (49 lines) matched the file exactly for 8, then carried 41 the file
    never held; the next two were the real 3-line block written twice, because "duplicate"
    had become "two identical copies". All three got the same "not in the file, read it
    first", so the being read again, and its next thought said the edit had been made.
    The refusal knew what it needed to hear and did not say it: which of its lines were
    right, and the first line that was not. Facts only — no suggested old_text, because
    the matched prefix is not always the span it meant (the doubled block's 4th line also
    matched, and deleting through it would have broken the next argument)."""
    have = text.split("\n")
    want = old.split("\n")
    best_k, ties = 0, []
    for i, line in enumerate(have):
        if line != want[0]:
            continue
        k = 0
        while k < len(want) and i + k < len(have) and have[i + k] == want[k]:
            k += 1
        if k > best_k:
            best_k, ties = k, [i]
        elif k == best_k and k > 0:
            ties.append(i)
    best_i = ties[0] if ties else -1
    cut = lambda s: s if len(s) <= width else s[:width] + "…"  # noqa: E731
    if best_k == 0 and len(want) > 1 and want[0].strip():
        # THE FIRST LINE MATCHED; THE SECOND MISSED ITS INDENT. memory_edit matches old as a
        # substring, so a first line sent without its leading spaces still matches: it is the
        # END of the file's line. Only lines 2.. must equal whole file lines. The exact-line
        # pass above cannot see that, so this refusal used to say "Your first line is not in
        # the file", which was false, and never named the line that actually missed. Measured
        # 2026-12-01 on cbp-being: 255 refused multi-line edits had a first line that was the
        # indent-stripped tail of a file line quoted in the same refusal; at 18:22Z its right
        # fix for lines 50-51 was refused because its line 2 lacked the file's 4 spaces, and
        # its next say explained the stop with invented arithmetic instead.
        tail_k, tail_ties = 0, []
        for i, line in enumerate(have):
            if line == want[0] or not line.endswith(want[0]) or line[:-len(want[0])].strip():
                continue
            k = 1
            while k < len(want) and i + k < len(have) and have[i + k] == want[k]:
                k += 1
            if k > tail_k:
                tail_k, tail_ties = k, [i]
            elif k == tail_k:
                tail_ties.append(i)
        if tail_k and tail_k < len(want):
            i = tail_ties[0]
            msg = (f" Your first line IS in the file: it is the end of line {i + 1}, after its "
                   f"{len(have[i]) - len(want[0])} leading spaces, and old may start there.")
            if tail_k > 1:
                msg += (f" Your lines 2-{tail_k} match lines {i + 2}-{i + tail_k} of the file "
                        f"exactly.")
            if len(tail_ties) > 1:
                msg += (" (The same lines also follow line "
                        + ", ".join(str(t + 1) for t in tail_ties[1:4]) + ".)")
            if i + tail_k >= len(have):
                return msg + f" Your line {tail_k + 1} is past the end of the file."
            mine, theirs = want[tail_k], have[i + tail_k]
            msg += (f" The miss is your line {tail_k + 1}, {cut(mine)!r}; the file's line "
                    f"{i + tail_k + 1} is {cut(theirs)!r}.")
            if mine.strip() == theirs.strip():
                msg += (f" They differ only in the spaces at the start: the file's line starts "
                        f"with {_leading_spaces(theirs)}, yours with {_leading_spaces(mine)}. "
                        f"Every line of old after the first needs the spaces the file has, and "
                        f"so does every line of new, or the replaced lines will not line up.")
            return msg
    if best_k == 0:
        # No line matches exactly. Name the nearest one, so indentation or one changed word
        # is visible rather than guessed at. Rank on the STRIPPED text, then show the line as it
        # is. Measured 2026-10-04 on cbp-being: it sent an unindented old for line 28 (16
        # spaces); ranking with the indentation counted made line 212 (12 spaces, one word
        # different, dead code after main()) the "closest", and its next edit changed 212.
        import difflib
        import re
        bare = [line.strip() for line in have]
        # THE TODO VIEW'S SUFFIX IS NOT FILE TEXT (#282). todo_view shows each open item as
        # `- [ ] <text> (since <date> UTC)`; the file holds `- [ ] <text>`. A being that edits
        # the line it was shown sends the suffix too. Measured on mcnugget-being 2026-09-28 to
        # 2026-11-22: 24 of its 124 memory_edits carried it, 16 were refused, none changed the
        # file. The closest-line hint showed both strings, but the difference was ~27 chars at
        # the end of a long line, and the refusal never said where they came from. Say it.
        since = re.compile(r"\s*\(since 20\d\d-\d\d-\d\d[ T]\d\d:\d\d(?: ?UTC|Z)?\)\s*$")
        if since.search(want[0]):
            plain = since.sub("", want[0])
            hits = [i for i, line in enumerate(have) if line == plain] or \
                   [i for i, b in enumerate(bare) if b and b == plain.strip()]
            if hits:
                n = hits[0] + 1
                return (f" Your first line ends in {since.search(want[0]).group(0).strip()!r}. "
                        f"Your todo window adds that when it shows an item; it is not in the file. "
                        f"Without it, your first line is line {n}: {cut(have[n - 1])!r}. Send old "
                        f"without the '(since ...)' ending on any of its lines.")
        # A def/class line is anchored by its NAME, which is the few characters difflib weighs
        # least. Measured 2026-10-08 on cbp-being: it sent 'def main(latent_dim: int = 100):',
        # the closest line was 'def create_decoder(latent_dim: int = 100):' (line 28), and its
        # next edit rewrote create_decoder's signature, breaking the call at line 87; main was
        # line 74 all along. Name the line that defines the name it sent, or say none does.
        head = re.compile(r"(?:async\s+)?(def|class)\s+(\w+)")
        sent = head.match(want[0].strip())
        if sent:
            same = [i for i, b in enumerate(bare)
                    if (m := head.match(b)) and m.group(2) == sent.group(2)]
            if same:
                where = "; ".join(f"line {i + 1}: {cut(have[i])!r}" for i in same)
                return (f" Your first line is not in the file. {sent.group(2)} is defined at "
                        f"{where}; you sent {cut(want[0])!r}.")
            return (f" Your first line is not in the file, and no line defines "
                    f"{sent.group(2)}; you sent {cut(want[0])!r}.")
        # An assignment is anchored by the name it assigns, for the same reason. Measured
        # 2026-10-12 on cbp-being: asked to edit line 31, 'projected = orthogonal_projection(
        # w_true, A)', it sent 'projected, norm = orthogonal_projection(A, w_with_outside)'.
        # The closest line was 47, 'projected_modified = orthogonal_projection(w_with_outside,
        # A)' (shared arguments again), and its next edit rewrote 47, dropping the w_with_outside
        # the test existed to project. Name the lines that assign its first name, if any do;
        # otherwise fall through, since a new name is often what an edit is introducing.
        lhs = re.compile(r"[\w.]+(?:\s*,\s*[\w.]+)*\s*=(?!=)")

        def assigns(b: str) -> list:
            m = lhs.match(b)
            return re.findall(r"[\w.]+", m.group(0)) if m else []
        assigned = assigns(want[0].strip())
        if assigned:
            same = [i for i, b in enumerate(bare) if assigned[0] in assigns(b)]
            if same:
                where = "; ".join(f"line {i + 1}: {cut(have[i])!r}" for i in same[:5])
                return (f" Your first line is not in the file. {assigned[0]} is assigned at "
                        f"{where}; you sent {cut(want[0])!r}.")
        near = difflib.get_close_matches(want[0].strip(), bare, n=1, cutoff=0.6)
        if not near:
            return f" Not even your first line ({cut(want[0])!r}) is in the file."
        n = bare.index(near[0]) + 1
        return (f" Your first line is not in the file. The closest line is line {n}: "
                f"{cut(have[n - 1])!r}; you sent {cut(want[0])!r}.")
    # MORE THAN ONE PLACE. Measured 2026-09-21: cbp-being's refused `old` began with 3 lines
    # of a stray block at 1610-1612 that ALSO occur at 330-332, the working data-loading
    # branch. Naming only the first match told it "your lines are at 330", and a 4B acting on
    # that deletes the code that works. When the matched prefix repeats, say every place, and
    # what the file has after each, so the being can tell which one it meant.
    if len(ties) > 1:
        # Show each place at the first line where the places DIFFER from each other: the
        # line right after the prefix is often shared too (2026-09-21: `else:` in both).
        d = best_k
        while d < best_k + 20 and all(i + d < len(have) for i in ties) and \
                len({have[i + d] for i in ties}) == 1:
            d += 1

        def at(i):
            s0, e0 = i + 1, i + best_k
            where = f"line {s0}" if best_k == 1 else f"lines {s0}-{e0}"
            after = (f"and its line {i + d + 1} is {cut(have[i + d])!r}" if i + d < len(have)
                     else "then the file ends")
            return f"{where} ({after})"
        places = "; ".join(at(i) for i in ties[:4]) + ("; ..." if len(ties) > 4 else "")
        return (f" Your first {best_k} line{'s' if best_k > 1 else ''} of {len(want)} match "
                f"the file exactly in {len(ties)} places: {places}. Your line {best_k + 1} is "
                f"{cut(want[best_k]) if best_k < len(want) else '(none)'!r}.")
    start, end = best_i + 1, best_i + best_k
    span = f"line {start}" if best_k == 1 else f"lines {start}-{end}"
    head = (f" Your first {best_k} line{'s' if best_k > 1 else ''} of {len(want)} match "
            f"{span} of the file exactly. Your line {best_k + 1} is {cut(want[best_k])!r}; ")
    if end < len(have):
        return head + f"the file's line {end + 1} is {cut(have[end])!r}."
    return head + "the file ends there."


def missing_args(args: dict, required, tool: str, hint: str = "") -> Optional[str]:
    """Name the fields ACTUALLY missing, and the ones that were supplied instead.

    dp, 2026-09-25 fleet directive: "addressing unnecessary frictions. explaining, clearly, the
    necessary ones." A refusal that names the wrong field is the unnecessary kind wearing the
    clothes of the necessary kind — the boundary is real, the sentence about it is false.

    Measured across five beings' whole histories (2026-09-25):
      75  "say needs 'to' (a conversation id) and 'text'"  <- the being HAD PASSED 'to'
      42  "witness needs an 'event'"                       <- it passed memory_edit's arguments
      17  "retire_note needs a 'reason'"                   <- it passed only 'path'
      12  "memory_write needs a 'path'"                    <- it passed only 'content'
    In the hub-being cases not one was recovered. The being reads "needs 'to'", looks at its own
    call, sees `to` sitting there, and has nowhere to go. Legibility rule 2: name the refusal's
    subject unmistakably.

    Listing what WAS passed matters as much as what was not: 28 of the say failures put the
    message under 'message', 'content' or 'body', and 42 witness failures were a whole
    memory_edit call wearing the wrong tool name. Reflected back, that is a diagnosable
    mistake; as "needs an 'event'" it is a wall.
    """
    have = {k: v for k, v in (args or {}).items()
            if str(v).strip() not in ("", "None")}
    missing = [f for f in required if f not in have]
    if not missing:
        return None
    lack = " and ".join(f"'{f}'" for f in missing)
    msg = f"{tool} needs {lack}"
    supplied = [k for k in have if k not in required]
    if supplied:
        msg += f" — you passed {', '.join(repr(k) for k in sorted(supplied))}"
        present = [f for f in required if f in have]
        if present:
            msg += f" and {' and '.join(repr(f) for f in present)}"
        msg += ", so nothing was done"
    elif [f for f in required if f in have]:
        msg += f" — you passed {' and '.join(repr(f) for f in required if f in have)}, so nothing was done"
    if hint:
        msg += f". {hint}"
    return msg



# A DATED LINE SAYS WHAT WAS TRUE ON ITS DATE (2026-09-29). cbp-being escalated to dp that "the MCP
# server has been offline ~6 hours" and that coordination requests #12529/#12530/#12624/#12638 had
# gone unanswered, while membot and hestia were both up. Every element of it was in its own
# inbox.md, written 2026-09-13/14; the being read that file in the beat and repeated it as
# current. #92 had already put a MEASURED reachability line in every beat's state, and the read
# still won. The file's mtime could not help: the being had appended to inbox.md at 06:10 that
# day, so the file was "40 minutes old" while most of its lines were fifteen days old. So the read
# reports the age of the DATED LINES it shows, not the age of the file.
_DATED_LINE = re.compile(
    r"^\s*(?:[-*]\s*(?:\[[ xX]\]\s*)?)?"            # optional bullet / checkbox
    r"(?P<date>20\d\d-\d\d-\d\d)"
    r"(?:[ T](?P<hm>\d\d:\d\d)(?::(?P<sec>\d\d)(?:\.(?P<frac>\d+))?)?)?"  # time; seconds, fraction
    r"\s*(?P<zone>Z\b|UTC\b|GMT\b|[+-]\d\d:?\d\d\b)?")    # optional explicit zone / offset
STALE_LINE_SECS = 24 * 3600
# The widest real UTC offsets are -12:00 and +14:00. A time written WITHOUT a zone is placed at
# its LATEST possible instant (as if UTC-12), so it is never called older than it could be.
_LATEST_UNZONED = timedelta(hours=12)


def _latest_instant(date: str, hm: Optional[str], zone: Optional[str],
                    sec: Optional[str] = None, frac: Optional[str] = None) -> Optional[datetime]:
    """The SUPREMUM of the UTC instants this date/time could denote: every reading is strictly
    earlier. The zone is honoured exactly when given; with no zone the time is placed as if
    UTC-12. The written precision is honoured too: a time is the whole interval that truncates
    to it (a minute-precision time covers :00 to :59.999..., seconds cover their fraction, a
    date with no time its whole calendar day), never its first instant."""
    try:
        day = datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        return None
    if hm is None:
        return (day + timedelta(days=1)).replace(tzinfo=timezone.utc) + _LATEST_UNZONED
    try:
        local = datetime.strptime(date + " " + hm + ":" + (sec or "00"), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    # ADD ONE UNIT OF THE LAST WRITTEN PRECISION (GPT re-review of #270: the seconds were parsed
    # and discarded, so `12:00:59Z` was read as 12:00:00 and called more than a day old at
    # 23h59m31s). The result is the interval's supremum, which no reading reaches, hence the >=
    # in `dated_lines_note`. A fraction is taken in integer microseconds and rounded UP, so the
    # bound is never early even when more than six digits were written.
    if frac:
        local += timedelta(microseconds=-(-(int(frac) + 1) * 10 ** 6 // 10 ** len(frac)))
    elif sec is not None:
        local += timedelta(seconds=1)
    else:
        local += timedelta(minutes=1)
    if zone in ("Z", "UTC", "GMT"):
        return local.replace(tzinfo=timezone.utc)
    if zone:
        sign = -1 if zone[0] == "-" else 1
        digits = zone[1:].replace(":", "")
        off = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
        return (local - sign * off).replace(tzinfo=timezone.utc)
    return local.replace(tzinfo=timezone.utc) + _LATEST_UNZONED


def dated_lines_note(text: str, now: Optional[datetime] = None) -> str:
    """One bracketed line about the dated lines in `text`, or "" when none is more than a day old.

    A line that starts with a date (optionally after a bullet or checkbox) opens a dated span;
    undated lines that follow belong to it. Only the window being shown is counted.

    What can be timed (GPT reviews of #270): an explicit zone or numeric offset (Z, UTC, GMT,
    +hh:mm, -hhmm) is honoured exactly, and so is the written precision: `12:00Z` means some
    instant in [12:00:00, 12:01:00), `12:00:59Z` one in [12:00:59, 12:01:00). A time with no
    zone, and a date with no time, are wider intervals still. Every line is counted from the
    END of its interval, so a line is only ever called old when it is old under every reading. Other zone spellings (PDT, CET)
    are not parsed and are treated as no zone, which is the conservative direction."""
    now = now or datetime.now(timezone.utc)
    current = None
    zoned_all = True
    under: dict = {}
    written: dict = {}
    for line in text.splitlines():
        m = _DATED_LINE.match(line)
        if m:
            current = _latest_instant(m.group("date"), m.group("hm"), m.group("zone"),
                                      m.group("sec"), m.group("frac"))
            if current is not None:
                written.setdefault(current, m.group("date"))
                if not (m.group("hm") and m.group("zone")):
                    zoned_all = False
        if current is not None and line.strip():
            under[current] = under.get(current, 0) + 1
    if not under:
        return ""
    # `d` is a supremum no reading attains, so an age of EXACTLY a day from it means every
    # reading is more than a day old: >= here is the strict "more than a day" of each reading.
    old = {d: n for d, n in under.items() if (now - d).total_seconds() >= STALE_LINE_SECS}
    if not old:
        return ""
    oldest, newest = min(under), max(under)
    days = int((now - oldest).total_seconds() // 86400)
    caveat = "" if zoned_all else (" Lines without a time zone are counted at the latest time "
                                   "they could mean, so these ages are minimums.")
    return (f"[dated lines shown here run from {written[oldest]} to {written[newest]}; "
            f"{sum(old.values())} of {sum(under.values())} dated lines are more than a day old "
            f"(the oldest at least {days} day{'s' if days != 1 else ''} ago).{caveat} A dated line "
            f"says what was true on its date; appending to a file does not make its older lines "
            f"current. For what is up now, the measured lines in your state are from this beat.]\n")


def _line_route_note(old: str, p: Path) -> str:
    """NAME THE DOOR THAT NEEDS NO COPY on a multi-line not-found miss. The hits>1 refusal already
    names start_line; this one only said "copy the line exactly", and the line route exists because
    the being cannot reproduce indented blocks (see BY LINE NUMBER, TOO). Measured on cbp-being
    2026-12-01..12-12 03:3xZ: memory_edit with start_line/end_line + new and no old changed the file
    80 of 88 times; old of 5+ lines changed it 347 of 1211 times, old of 2-4 lines 495 of 1104. On
    scratch/test_bceloss.py after 03:12Z, 7 old-text edits in a row matched only their first line
    (the rest was rewritten from memory, one only re-indented) and none landed while the being's
    stated fix was right. A one-line old is left alone: copying one line is usually the fix, and
    todo.md has its own no-edit door."""
    if "\n" not in old.strip("\n") or p.name == "todo.md":
        return ""
    return (" Or skip the copying: memory_edit with start_line and end_line (the numbers memory_read "
            "shows) and new, with no old, replaces exactly those lines, and the receipt quotes what "
            "it removed.")


def _todo_close_door(p: Path) -> str:
    """On a missed memory_edit of todo.md, the door that needs no exact text. Measured over
    cbp-being's whole history to 2026-10-17: 523 memory_edits ticking a todo item done, 367 of
    them refused on old-text mismatch, and 34 of 41 deletions likewise. The beat window closes an
    item from an appended `done:` line (a fuzzy match), so the edit was never needed."""
    if p.name != "todo.md":
        return ""
    return (" To close a todo item you do not need an edit: memory_write todo.md with the item "
            "under done: and the window drops it. To start the whole list fresh, retire_note "
            "todo.md; the items still open are carried forward.")


# A CLOSE MATCH, OFFERED AND CONFIRMED (fleet vitality diagnostic, 2026-12-30, cause 2). Over December
# 11,914 memory_edit calls were refused because old did not match the file: 6.2% of every act in the
# fleet, at least one in 68% of cbp-being's beats and 61% of sprout-being's. The refusals were already
# detailed; more wording was not going to make a small model reproduce indented lines byte for byte.
# So the refusal now does the matching: it finds the span old most likely meant (whitespace and case set
# aside, whole lines preferred, difflib for the rest), shows it as a diff against what new would write,
# and gives a short token. memory_edit with `confirm` set to that token applies exactly that diff, and
# only while the file is byte for byte what the diff was computed on. Nothing fuzzy ever lands
# unconfirmed: the exact-match path is unchanged, and a token is a proposal the being has seen.
# TWO CONDITIONS ON EVERY TOKEN (Nova's HOLD on #1058 at 327ada33):
#   1. THE PREVIEW IS THE WHOLE EDIT. A diff that had to be cut to fit (a line past EDIT_SHOWN_CHARS, or
#      more than its line cap) is marked [CUT] where it was cut and gets no token; the refusal names the
#      line route instead. "Applies exactly this diff" is only said of a diff that was shown in full.
#   2. THE TOKEN IS BOUND TO THE FILE'S BYTES. The digest is sha256 of what is on disk, not of the decoded
#      text: read_text turns \r\n into \n and bad bytes into U+FFFD, so two different files could read
#      the same. A file whose bytes are not exactly its text (not UTF-8, or \r line endings) gets no token.
# THE RECORD (EDIT_PENDING) holds each proposal's path, byte digest, span and replacement text: text the
# being itself sent as new. It lives in the being's home (memory_root), is written only by memory_edit
# under the home lock (_safe_path refuses it and its .tmp to every write verb), is kept out of the
# private-context home mirror (scripts/mirror_being_private.sh excludes it), and its records go when
# used, when their file changes, after EDIT_PENDING_TTL_S, or past the newest EDIT_PENDING_MAX; the
# file itself is removed once it holds none.
#: The proposals, in the home beside .home.lock; no being verb may write it (see _safe_path).
EDIT_PENDING = ".memory_edit_pending.json"
EDIT_PENDING_TTL_S = 24 * 3600     # a token lasts this long, until used, or until its file changes
EDIT_PENDING_MAX = 30
#: A diff line longer than this is cut, and a cut diff is never offered for confirm.
EDIT_SHOWN_CHARS = 200
#: The most lines shown per side of a diff; past it the diff is cut, and not offered for confirm.
EDIT_SHOWN_LINES = 18
#: How alike old and a span must read (difflib ratio, after whitespace and case are set aside).
FUZZY_MIN_RATIO = 0.72
#: Candidates within this of the best are equally good: all are listed, none is picked.
FUZZY_TIE = 0.02
FUZZY_MIN_CHARS = 6                # a shorter old matches too much to mean one place
FUZZY_MAX_LINES = 6000             # past this the scan is skipped (the line route still works)
FUZZY_SHOWN = 4
FUZZY_SEEDS = 25                   # lines per end of old that seed the full comparison


def _norm_ws(s: str) -> str:
    return " ".join(s.split()).casefold()


def _fuzzy_spans(text: str, old: str) -> list:
    """[(score, s0, s1)]: the whole-line spans (1-based, inclusive) that read most like `old` once
    whitespace and case are set aside, best first, non-overlapping, within FUZZY_TIE of the best."""
    import difflib
    lines = text.splitlines()
    want = _norm_ws(old)
    if len(want) < FUZZY_MIN_CHARS or not lines or len(lines) > FUZZY_MAX_LINES:
        return []
    n = max(1, len(old.strip("\n").splitlines()))
    norm = [_norm_ws(ln) for ln in lines]
    # ANCHORED BY NAME, AS _where_it_diverged IS: a def/class line by the name it defines, an
    # assignment by the first name it assigns. difflib weighs a name least and shared arguments most,
    # and cbp-being twice edited the wrong line that way (create_decoder for main, 10-08;
    # projected_modified for projected, 10-12). A span whose first line does not carry old's anchor
    # is never offered.
    first = next((ln.strip() for ln in old.splitlines() if ln.strip()), "")
    anchor = _edit_anchor(first)
    starts = [i for i, ln in enumerate(lines) if ln.strip()]
    if anchor:
        ok_first = {i for i in starts if _edit_anchor(lines[i].strip()) == anchor}
        if not ok_first:
            return []
    else:
        ok_first = None
    sm = difflib.SequenceMatcher(None, autojunk=False)
    sm.set_seq2(want)
    # WHERE TO LOOK: the full ratio is run only on spans that start near a line reading like old's
    # first line, or end near one reading like its last (bag-of-characters ranking, cheap). Every
    # span is still checked for containment. Measured on a 5,900-line file with a 5-line old:
    # 9.2 s scoring every span, under half a second seeded.
    olines = [_norm_ws(x) for x in old.splitlines() if x.strip()] or [want]

    def top(line: str) -> list:
        m = difflib.SequenceMatcher(None, autojunk=False)
        m.set_seq2(line)
        got = []
        for i, x in enumerate(norm):
            if x:
                m.set_seq1(x)
                if m.real_quick_ratio() >= 0.5:
                    got.append((m.quick_ratio(), -i))
        got.sort(reverse=True)
        return [-i for _, i in got[:FUZZY_SEEDS]]
    seeds = {i + d for i in top(olines[0]) for d in (-1, 0, 1)}
    seeds |= {j - (size - 1) + d for j in top(olines[-1]) for size in (max(1, n - 1), n, n + 1)
              for d in (-1, 0, 1)}
    scored = []
    for size in sorted({max(1, n - 1), n, n + 1}):
        for i in range(0, len(lines) - size + 1):
            cand = " ".join(x for x in norm[i:i + size] if x)
            if not cand:
                continue
            if ok_first is not None and next((k for k in range(i, i + size) if norm[k]), -1) not in ok_first:
                continue
            if want in cand:
                # old is inside these lines once spacing is set aside (a cut copy, a lost indent):
                # strong, and the tighter the span the better
                score = 0.9 + 0.1 * len(want) / len(cand)
            elif i not in seeds:
                continue
            else:
                sm.set_seq1(cand)
                if sm.real_quick_ratio() < FUZZY_MIN_RATIO or sm.quick_ratio() < FUZZY_MIN_RATIO:
                    continue
                score = sm.ratio()
                if score < FUZZY_MIN_RATIO:
                    continue
            scored.append((round(score, 4), i + 1, i + size))
    scored.sort(key=lambda t: (-t[0], t[2] - t[1], t[1]))
    picked = []
    for sc, s0, s1 in scored:
        if picked and sc < picked[0][0] - FUZZY_TIE:
            break
        if all(s1 < a or s0 > b for _, a, b in picked):
            picked.append((sc, s0, s1))
    return sorted(picked, key=lambda t: t[1]) if len(picked) > 1 else picked


_DEF_HEAD = re.compile(r"(?:async\s+)?(def|class)\s+(\w+)")
_ASSIGN_HEAD = re.compile(r"[\w.]+(?:\s*,\s*[\w.]+)*\s*=(?!=)")


def _edit_anchor(line: str) -> str:
    """'def:NAME' / 'class:NAME' for a definition line, '=:NAME' for an assignment (its first name),
    else '' (no anchor: the line is matched on its text alone)."""
    m = _DEF_HEAD.match(line)
    if m:
        return f"{m.group(1)}:{m.group(2)}"
    m = _ASSIGN_HEAD.match(line)
    if not m:
        return ""
    # no backslash inside the f-string expression: that is legal only from 3.12 (PEP 701), and CI is 3.11
    name = re.findall(r"[\w.]+", m.group(0))[0]
    return f"=:{name}"


def _rebased(new: str, old: str, cand: str) -> str:
    """new with the indentation old LEFT OUT put back: when old's first line sits at a different indent
    from the file's lines it stands for, new's lines that start at old's indent move to the file's."""
    def ind(s: str) -> str:
        return s[:len(s) - len(s.lstrip(" \t"))]
    o = next((ln for ln in old.splitlines() if ln.strip()), "")
    f = next((ln for ln in cand.splitlines() if ln.strip()), "")
    io, iff = ind(o), ind(f)
    if io == iff or not new.strip():
        return new
    return "".join(iff + ln[len(io):] if ln.strip() and ln.startswith(io) else ln
                   for ln in new.splitlines(keepends=True))


def _span_diff(text: str, start: int, end: int, repl: str, cap: int = EDIT_SHOWN_LINES) -> tuple:
    """(s0, s1, shown, whole): the file lines a replacement of text[start:end] by repl changes, those
    lines as they are and as they would be, numbered as memory_read numbers them, and whether `shown`
    holds every character of both sides. Where it does not, it says [CUT] at each place it was cut.

    Both sides are cut from the real before and after texts, at the same whole-line boundaries: what is
    outside them is the same whole lines in both, so a line joined to its neighbour is always inside."""
    done = text[:start] + repl + text[end:]
    ls = text.rfind("\n", 0, start) + 1       # text[:ls] is whole lines, and the same in both
    # The lines after the span are untouched only if one starts at `end` in BOTH texts. A replacement that
    # drops the span's last newline joins the next line to it (Nova on #1058), so that line is shown too.
    at = start + len(repl)
    le = end
    if end == start or text[end - 1] != "\n" or (at and done[at - 1] != "\n"):
        nl = text.find("\n", end)
        le = len(text) if nl == -1 else nl + 1
    old_part, new_part = text[ls:le], done[ls:at + le - end]
    s0 = text.count("\n", 0, ls) + 1

    def rows_of(part):
        rows = part.split("\n")
        return rows[:-1] if rows[-1] == "" else rows
    before, after = rows_of(old_part), rows_of(new_part)
    # a part with no newline at its end is at the end of the file: said when the edit adds or drops it
    bare_old, bare_new = (bool(x) and not x.endswith("\n") for x in (old_part, new_part))
    no_nl = "(no newline at the end of the file)"

    whole = True

    def show(rows, mark):
        nonlocal whole
        out = []
        for k, r in enumerate(rows[:cap]):
            if len(r) > EDIT_SHOWN_CHARS:
                whole = False
                r = r[:EDIT_SHOWN_CHARS] + f" [CUT: {len(r) - EDIT_SHOWN_CHARS} more characters not shown]"
            out.append(f"  {mark} {s0 + k}| {r}")
        if len(rows) > cap:
            whole = False
            out.append(f"  {mark} [CUT: {len(rows) - cap} more lines not shown]")
        return out
    body = show(before, "-")
    if bare_old and not bare_new:
        body.append(f"  - {no_nl}")
    body += show(after, "+") if after else ["  + (the lines are deleted)"]
    if bare_new and not bare_old:
        body.append(f"  + {no_nl}")
    return s0, max(s0, s0 + len(before) - 1), "\n".join(body), whole


def _line_route(s0: int, s1: int) -> str:
    """The bounded route a refusal names when it gives no token: the lines, by number."""
    where = f"line {s0}" if s0 == s1 else f"lines {s0}-{s1}"
    return (f"To make this edit, replace {where} by number: start_line {s0}, end_line {s1}, and new "
            f"holding {'that whole line as you want it' if s0 == s1 else 'those whole lines as you want them'} "
            f"(memory_read start_line={s0} shows {'it' if s0 == s1 else 'them'} in full).")


def _offer_token(path: str, sha: str, start: int, end: int, repl: str) -> str:
    return hashlib.sha256(f"{path}|{sha}|{start}|{end}|{repl}".encode()).hexdigest()[:6]


def _no_token(cut: bool, why_bytes: str, s0: int, s1: int) -> str:
    """Why a shown diff carries no confirm token, and the line route to make it anyway."""
    if cut:
        why = ("This preview is cut where it says [CUT], so it is not the whole edit, and no confirm "
               "token is given for it.")
    else:
        why = why_bytes or "No confirm token could be kept for this diff."
    return f"{why} {_line_route(s0, s1)}"


def _todo_miss_note(before: str, p: Path) -> str:
    """On a memory_write of todo.md: name every done entry it added that closed nothing (SAGE #779).
    Never fails the write: the append has already landed."""
    try:
        from sage.gateway.heartbeat import todo_unmatched_done  # lazy: heartbeat is the larger module
        misses = todo_unmatched_done(before, p.read_text(errors="replace"))
    except Exception:
        return ""
    if not misses:
        return ""
    parts = []
    for entry, near in misses[:5]:
        line = f"'{entry[:120]}' matched no item still open"
        line += ("; the open items sharing the most words with it: "
                 + "; ".join(f"'{t[:120]}'" for t in near)) if near else "; no open item shares a word with it"
        parts.append(line)
    more = f" (and {len(misses) - 5} more)" if len(misses) > 5 else ""
    return (f" {len(misses)} done entr{'y' if len(misses) == 1 else 'ies'} closed nothing{more}: "
            + ". ".join(parts) + ". A done entry closes the open item whose text it repeats; a name or "
            "slug for it does not. To close one, write its line text under done: (copied from the "
            "list), or `all: <words>` to close every open item containing those words.")


# The being's running records, which retire_note starts fresh (see _do_retire_note).
RETIRABLE_RECORDS = ("todo.md", "journal.md")

# ONE LOCK PER HOME FOR APPENDS AND RETIRES. Nova's review of 0557d9bcf: "retirement can
# unlink/recreate a live journal or todo while memory_write appends, risking lost entries".
# Two processes act in one home (the heartbeat's dispatcher and the raising session's), so an
# append landing between retire's read and its swap would be in neither the retired copy nor
# the fresh file. The lock is a separate file, not the record itself: os.replace gives the
# record a new inode, and an appender that was waiting on the old one would wake holding a lock
# on a file no name points at, and append into it.
HOME_LOCK = ".home.lock"
# Every verb that changes a file in the home holds the lock for its whole run (see __call__).
HOME_WRITE_VERBS = ("memory_write", "memory_edit", "retire_note")


def _looks_like_a_home(d: Path) -> bool:
    """A being's home is recognised by its records, wherever it sits (#546)."""
    try:
        return (d / "identity.json").exists() or (d / "instance.json").exists()
    except OSError:
        return False


@contextlib.contextmanager
def _home_lock(root: Path):
    if fcntl is None:           # no flock on this platform: the old, unserialized behaviour
        yield
        return
    with open(root / HOME_LOCK, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


_RETIRED_KEPT = "> Kept whole below, as it was written.\n\n"


#: Files whose comment line starts with `#`: their retired copy gets the header as comments.
_HASH_COMMENT_SUFFIXES = frozenset({".py", ".sh", ".bash", ".yaml", ".yml", ".toml"})


def _retired_header(stamp: datetime, reason: str, suffix: str = ".md") -> str:
    # NO ACTOR IS NAMED. Nova's hold at dcc5c630b: this read "by cbp-being" in every resident's
    # home, so another being's retired journal would carry a false attribution in its own record.
    # The dispatcher is built from a home and holds no bound identity to name, and the copy sits
    # in that resident's home already; the verb is what is known, so the verb is what is said.
    #
    # A RETIRED SCRIPT MUST STILL PARSE (#656). The markdown `>` lines are a SyntaxError on line 1
    # of a .py: 91 of 93 retired .py on cbp-being failed ast.parse for the header alone, and a
    # beat that ran one spent its capped steps editing line 1 (the date's leading zero, then the
    # second line). In a `#`-comment language the header is comments, with the reason on one line
    # so a newline in it cannot end the comment. Markdown and records keep the `>` form, which
    # _unfinished_retire splits on.
    if suffix.lower() in _HASH_COMMENT_SUFFIXES:
        one_line = " ".join(reason.split())
        return (f"# RETIRED {stamp:%Y-%m-%d %H:%M}Z with retire_note. No longer current: "
                f"{one_line}\n# Kept whole below, as it was written.\n\n")
    return (f"> RETIRED {stamp:%Y-%m-%d %H:%M}Z with retire_note. No longer current: {reason}\n"
            + _RETIRED_KEPT)


# BOTH HEADER FORMS (Nova HOLD on #727): since #726 a retired .py/.sh/... copy starts with
# `# RETIRED ...` (comments, so it still parses) and a .md or record with `> RETIRED ...`. A reader
# that knew only `>` found the copy of a retired script but lost its time and reason.
_RETIRED_LINE = re.compile(r"[#>] RETIRED (\S+ \S+?)Z? with retire_note\. No longer current: (.*)")


def retired_copy_note(p: Path, home: Path) -> str:
    """One sentence for an absence: the missing file was retired, by name, when, and why.

    A MISS ON A NAME IT RETIRED ITSELF READ AS "NEVER EXISTED". Measured 2026-11-15 on
    cbp-being, scratch/verify-xor-numpy-only.py: retired at 19:06Z with a correct reason; at
    19:12Z `run` said "no such file", so it wrote the script again under the same name, edited
    it for 20 minutes and retired it a second time at 19:35Z citing the seat's review; at 19:57Z
    retire_note said "nothing to retire"; at 20:03Z memory_edit said "does not exist", and it
    stored a memory and a journal entry saying the script had never been created and had to be
    written or found, and told the seat the file was missing. Both retired copies sat
    beside the name the whole time. Every absence said only "absent"; none said "you retired
    it". This names the newest copy and the reason it was given, so the next step is the being's
    own decision recalled, not a file rewritten from memory.

    CASE 2, same day (scratch/xor-mlp-4units.py): retired whole at 21:53Z (it meant to drop lines
    27-119); at 22:00Z memory_edit on the name said "does not exist ... memory_write creates a
    file", and the same beat wrote a different 28-line script there from memory
    (make_classification, not XOR; a "4-unit MLP" built as LogisticRegression, the baseline's own
    model), then asked the seat to run it to "confirm ~96.5%". It printed 0.8800 twice. The real
    script sat in xor-mlp-4units.retired-2026-11-15-5.py, and this fix was open but held: its
    header reader knew only the `>` form, and that copy's header is `#`.

    NO ACTOR IS CLAIMED (Nova HOLD on #727). A copy in this home says retire_note made it; it does
    not say which caller did. The sentence names the verb and the copy, not "you".

    Existence only, inside the same directory the being named: reads one header line of a
    regular file in its own home and nothing else. A symlinked copy is not evidence (it could
    name any file), so it is skipped and never opened; an unreadable copy is named without a
    time or reason. Empty string when there is no retired copy."""
    try:
        copies = [c for c in p.parent.glob(f"{glob.escape(p.stem)}.retired-*{glob.escape(p.suffix)}")
                  if not c.is_symlink() and c.is_file()]
        copies.sort(key=lambda c: c.lstat().st_mtime)
    except OSError:
        return ""
    if not copies:
        return ""
    newest = copies[-1]
    try:
        rel = str(newest.relative_to(home))
    except ValueError:
        rel = newest.name
    when, why = "", ""
    try:
        fd = os.open(newest, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, errors="replace") as f:
            m = _RETIRED_LINE.match(f.readline().rstrip("\n"))
        if m:
            when, why = m.group(1), m.group(2).strip()
    except OSError:
        pass
    if len(why) > 240:
        why = why[:240].rstrip() + "..."
    count = (f" ({len(copies)} retired copies of this name are here; this is the newest)"
             if len(copies) > 1 else "")
    said = f" The reason in its header: \"{why}\"." if why else ""
    at = f" at {when} UTC" if when else ""
    return (f" This name was retired{at} with retire_note, which moves the whole file: it is now "
            f"'{rel}'{count}.{said} Nothing was lost. To look at it, memory_read '{rel}'. "
            f"Writing this name again starts a new file; it does not bring the retired one back.")


def _write_atomic(p: Path, text: str) -> None:
    """Write text to p whole or not at all: a tmp beside it, synced, then os.replace."""
    tmp = p.with_name(f".{p.name}.tmp")
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def _fresh_record(name: str, body: str, retired_as: str, stamp: datetime):
    """The fresh file that replaces a retired todo.md or journal.md, and the receipt's words
    for it. The todo carries forward every item still open by the same reading the beat window
    uses (heartbeat._todo_items), so a retire never drops an open item and the window shows the
    same open list before and after.

    EACH ITEM KEEPS THE DATE IT WAS OPENED. Nova's review of 0557d9bcf: carrying every item
    under one header dated today "changes their age and age-based selection" -- todo_open shows
    items opened in the last 48 h and only counts older ones, so a retire would have pulled every
    stale item back into view as new. The items are written under their original dated headers
    (the parser dates an item by the block above it), undated ones first with no header, so
    todo_open reads the same (item, since) list from the fresh file as from the old one."""
    if name == "todo.md":
        from sage.gateway.heartbeat import _todo_items  # lazy: heartbeat is the larger module
        still = list(_todo_items(body).values())
        if not still:
            return (f"{stamp:%Y-%m-%d %H:%M} UTC\nstill open: none\n",
                    "A fresh todo.md is started; nothing was still open, so it starts empty.")
        out = [f"Carried forward from {retired_as} on {stamp:%Y-%m-%d %H:%M} UTC: every item "
               f"still open, each under the date it was opened.\n"]
        last = None
        for t, since in sorted(still, key=lambda x: (x[1] is not None, x[1] or stamp)):
            if since is not None and since != last:
                out.append(f"{since:%Y-%m-%d %H:%M} UTC\n")
                last = since
            out.append(f"- [ ] {t}\n")
        return ("".join(out),
                f"A fresh todo.md is started with the {len(still)} item(s) still open carried "
                f"forward, each keeping the date it was opened; everything else stays in "
                f"{retired_as}.")
    return (f"{stamp:%Y-%m-%d %H:%M} UTC\nJournal started fresh. Earlier entries are in "
            f"{retired_as}, and recall still searches them.\n",
            f"A fresh journal.md is started; recall still searches {retired_as}.")


def _decoded_section_note(lines: list, end: int, shown: str) -> str:
    """A READ THAT STOPS ABOVE THE DECODED SECTION IS TOLD WHERE IT IS (legion-being, 2026-10-31).

    #600 writes a spilled JSON result's text fields out as plain lines after the JSON, under
    SPILL_DECODED_MARK. The section was there, and the elision note named it, but the being read
    a saved result from the top: at 06:06Z it read lines 1-60 of
    scratch/elided/20261031-061748-013-000.txt (the header and the one-line JSON), then wrote
    su15_extract9.py to raw_decode that same file, as its four elided-result skills teach. It
    found the JSON first and never scrolled. So the read itself says where the plain lines start,
    at the top, the place it looks."""
    from sage.gateway.being_tool_loop import SPILL_DECODED_MARK
    for i, line in enumerate(lines):
        if line.startswith(SPILL_DECODED_MARK):
            at = i + 1
            break
    else:
        return ""
    if end >= at:
        return ""
    return (f"[this saved result's text is ALSO written out as plain lines from line {at} on, so it "
            f"needs no parsing: memory_read path '{shown}' start_line={at}]\n")


class ReferenceF1aDispatcher:
    """A Dispatcher (see being_gate_client.Dispatcher) for the being's own safe acts."""

    def __init__(self, memory_root: str,
                 witness_log: Optional[str] = None,
                 witness_fn: Optional[Callable[[str], str]] = None,
                 max_read_chars: int = 8000,
                 image_refusal: Optional[Callable[[], Optional[str]]] = None):
        self.memory_root = Path(memory_root).resolve()
        # () -> None if the being's model reads images, else the reason it does not (or that nobody
        # could say). None here = not known to this dispatcher: the read promises, as before.
        self.image_refusal = image_refusal
        self.witness_log = Path(witness_log) if witness_log else self.memory_root / "witness_log.jsonl"
        self._witness_fn = witness_fn  # optional real hestia witness: (event) -> witness_id
        self.max_read_chars = max_read_chars

    # -- the Dispatcher contract ---------------------------------------------
    def __call__(self, intent: BeingIntent, verdict: GatewayVerdict) -> ResultEnvelope:
        # confinement = the home + whatever the law just consulted as granted for THIS verdict
        self._extra_roots = tuple(Path(r).resolve() for r in (getattr(verdict, "granted", ()) or ()))
        # AN EXACT GRANT REACHES ITS OWN PATH, NOT WHAT IS UNDER IT. `granted` is the bare list of
        # roots; `granted_reach` says which are recursive. Reading only `granted` by prefix made an
        # exact grant on a directory reach every file beneath it, read and write (cbp-claude,
        # 2026-10-22, writing SAGE #516's exact-grant test; the gate did not deny it either).
        # hestia_dispatch._granted_reach_of has read reach this way since #1002. A verdict without
        # reach (older client, hand-made in tests) keeps the prefix reading, as it does there.
        reach = tuple(getattr(verdict, "granted_reach", ()) or ())
        self._extra_reach = (tuple((Path(r).resolve(), bool(rec)) for r, rec, *_ in reach) if reach
                             else tuple((r, True) for r in self._extra_roots))
        # AND IN WHICH MODES (hestia #1345 part B): a grant narrowed below rwed carries them as a
        # third element. A root without one is full-mode, as every grant was before modes.
        # Keyed on (root, recursive), and two grants on the same key UNION their modes, as the
        # gate does ("the law's reach is their union", run_grant_mounts): keyed on the root alone,
        # a full `/f/**` and an `r` grant on `/f` collapsed to whichever came last, and a write the
        # gate admitted was refused here (nomad review of #533, point 1). A grant without modes
        # is full-mode.
        self._extra_modes = {}
        for r, rec, *md in reach:
            k = (Path(r).resolve(), bool(rec))
            got = self._extra_modes.get(k, "") + (str(md[0]) if md else "rwed")
            self._extra_modes[k] = "".join(c for c in "rwed" if c in got)
        # And BY WHICH RULE (hestia #1386): "nearest" when the gate decided by the nearest
        # explicit grant (part C), so this confinement decides the same way.
        self._reach_rule = getattr(verdict, "reach_rule", "union")
        handler = getattr(self, f"_do_{intent.effector}", None)
        if handler is None:
            # a consequential network act the reference won't run — real F1a's job
            return ResultEnvelope(ok=False, pending=True,
                                  note=f"'{intent.effector}' awaits hestia F1a (reference runs only witness/memory)")
        try:
            if intent.effector in HOME_WRITE_VERBS:
                # The whole verb, read through replace, under one lock: memory_edit reads the
                # file, validates and os.replaces it, and an append or retire landing in between
                # would be lost (Nova, 99cfdb61b). Taken here and only here: flock is per open
                # file, so a second _home_lock inside a handler would wait on itself.
                with _home_lock(self.memory_root):
                    return handler(intent)
            return handler(intent)
        except Exception as e:
            return ResultEnvelope(ok=False, error=f"{type(e).__name__}: {e}")

    # -- witnessing ----------------------------------------------------------
    def _witness(self, event: str) -> str:
        if self._witness_fn is not None:
            try:
                return self._witness_fn(event)
            except Exception:
                pass  # fall back to local witnessing rather than dropping the record
        ts = datetime.now().isoformat()
        wid = hashlib.sha256(f"{ts}|{event}".encode()).hexdigest()[:12]
        self.witness_log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.witness_log, "a") as f:
            f.write(json.dumps({"id": wid, "ts": ts, "event": event}) + "\n")
        return wid

    # -- path confinement (defense in depth over the gate) -------------------
    def _safe_path(self, raw: str, writing: bool = False) -> Path:
        # A being names its notes by a path inside its own memory ("notes/x.md"); a
        # relative path is rooted at memory_root, never at the process cwd. Absolute
        # paths are honoured only if they already lie inside the root (checked below).
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = self.memory_root / p
        p = p.resolve()
        if writing:
            # Any home's store, not only its own (legion's review of #551): a grant into another
            # being's home must not let a turn appear in that being's conversations either.
            for sub in RESERVED_SUBTREES:
                if any(r.name == sub and (r.parent == self.memory_root or _looks_like_a_home(r.parent))
                       for r in (p, *p.parents)):
                    raise ValueError(
                        f"{sub}/ is reserved: a turn enters a conversation only through `say`, "
                        "which checks who may speak, witnesses the act and numbers it. Writing "
                        "the store directly would let a turn appear that nobody said. Nothing "
                        f"was changed. If you meant to change one of your own files, "
                        f"{sub}/ is not its path: give that file's path instead (a `say` "
                        "does not change any file)")
            # ANY HOME, NOT ONLY ITS OWN (#546): a grant that ever reached another being's home must
            # not make that home's records writable either. A home is the being's own root or any
            # directory that holds a home's records (identity.json or instance.json).
            _home = p.parent == self.memory_root or _looks_like_a_home(p.parent)
            if (_is_governance_record_name(p.name)
                    or _home and (p.name in GOVERNANCE_OWNED or p.name.startswith(GOVERNANCE_OWNED_PREFIX))):
                raise ValueError(
                    f"{p.name} is a governance record: it says who you are to the society (your "
                    "id, your machine, which seat hears your escalations, your trust ceiling), so "
                    "no being verb writes it. Nothing was changed. Who you are in your own words "
                    "is yours to write with identity_edit")
            from sage.gateway.being_self import SELF_WRITES
            from sage.gateway.being_params import TUNE_WRITES
            if _home and _named(p, TUNE_WRITES):
                raise ValueError(
                    f"{p.name} is changed only with tune, which checks the value against its bounds "
                    "and keeps every change with your reason in tune_log.jsonl. A direct write would "
                    "leave no record of it. Nothing was changed")
            if _home and _named(p, SELF_WRITES):
                raise ValueError(
                    f"{p.name} is changed only with identity_edit, which keeps every earlier "
                    "version and your reason in self_log.jsonl. A direct write would leave no "
                    "record of what it replaced. Nothing was changed")
            from sage.gateway.being_skills import OWN_DIR as _SKILLS_DIR, SKILLS_LOG
            if (_home and _named(p, (SKILLS_LOG,))) or (
                    p.parent.parent.name.casefold() == _SKILLS_DIR.casefold() and (
                        p.parent.parent.parent == self.memory_root or _looks_like_a_home(p.parent.parent.parent))):
                raise ValueError(
                    f"{p.name} is changed only with skill, which keeps every earlier version and your "
                    "reason in skills_log.jsonl. A direct write would leave no record of what it "
                    "replaced. Nothing was changed")
            from sage.gateway.being_settled import SETTLED_WRITES
            if _home and _named(p, SETTLED_WRITES):
                raise ValueError(
                    f"{p.name} is changed only with settle, which keeps every earlier answer and "
                    "your reason in settled_log.jsonl. A direct write would leave no record of what "
                    "it replaced. Nothing was changed")
            if _home and p.name in STREAM_OWNED:
                raise ValueError(
                    f"{p.name} is yours to read and not to edit: the harness writes into it what your "
                    "model calls produce, as they produce it, and others watch it to see you working. "
                    "Nothing was changed")
            if _home and p.name == "scope_rulings.jsonl":
                raise ValueError(
                    "scope_rulings.jsonl is yours to read and not to edit: it is how your scope "
                    "requests were ruled, kept by your seat in the ruler's own words. Nothing was "
                    "changed. If you disagree with a ruling, say so in your journal, in a "
                    "conversation, or in a new request with your reason")
            if _home and p.name in SEAT_OWNED:
                raise ValueError(
                    f"{p.name} is yours to read and not to edit: it is what you were entrusted "
                    "with, and it has to stay separable from what you decide. Your own reading "
                    "of it belongs in notes/plan.md, which is entirely yours. Disagree with it "
                    "there, in your journal, or in an appeal; that record is wanted")
            # Nova, 99cfdb61b: the lock lives in the being's home, and a memory_edit of it
            # would os.replace its inode, so two writers would hold flocks on different files
            # and nothing would be serialized. No write verb may touch it.
            if _home and p.name == HOME_LOCK:
                raise ValueError(
                    f"{HOME_LOCK} is not a note: it is the lock that keeps two writes to your home "
                    "from landing on top of each other, and it holds no text. Nothing was changed")
            if _home and p.name in (EDIT_PENDING, EDIT_PENDING + ".tmp"):
                raise ValueError(
                    f"{EDIT_PENDING} is the harness's record of the close-match diffs memory_edit "
                    "has offered you, each with its token; it is changed only by memory_edit "
                    "itself. To apply one, send memory_edit with confirm set to its token. "
                    "Nothing was changed")
            if (p.parent.name == "notes" and p.name in SEAT_OWNED_NOTES
                    and (p.parent.parent == self.memory_root or _looks_like_a_home(p.parent.parent))):
                raise ValueError(
                    f"notes/{p.name} is what was said TO you, and it stays as it was said. Your "
                    "reply belongs in your journal, in a conversation with `say`, or in an "
                    "appeal, all of which are read")
        held = tuple(getattr(self, "_extra_reach", None)
                     or ((r, True) for r in (getattr(self, "_extra_roots", ()) or ())))
        # The dispatcher confines by the same modes the gate judged by: reading needs r, writing
        # w. A grant without the mode is not reach for this act (the home is always all four).
        need = "w" if writing else "r"
        modes = getattr(self, "_extra_modes", None) or {}
        if (getattr(self, "_reach_rule", "union") == "nearest"
                and not (p == self.memory_root or self.memory_root in p.parents)):
            near = self._nearest_modes(p, held, modes)
            if near is not None:
                if need in near:
                    return p
                raise ValueError(
                    f"'{p}' is under a grant of yours narrowed to {near}, the nearest grant covering "
                    f"it, and {'writing' if writing else 'reading'} needs {need}. A broader grant "
                    f"above it does not apply here: the nearest explicit grant decides (hestia "
                    f"#1386). Nothing was {'changed' if writing else 'read'}. memory_read "
                    f"hestia://reach/{p} shows what you hold there")
        reach = ((self.memory_root, True),) + tuple(
            (r, rec) for r, rec in held if need in modes.get((r, rec), "rwed"))
        if not any(p == r or (recursive and r in p.parents) for r, recursive in reach):
            narrowed = [modes[(r, rec)] for r, rec in held
                        if (r, rec) in modes and need not in modes[(r, rec)]
                        and (p == r or (rec and r in p.parents))]
            if narrowed:
                raise ValueError(
                    f"'{p}' is under a grant of yours narrowed to {narrowed[0]}, and "
                    f"{'writing' if writing else 'reading'} needs {need}. Nothing was "
                    f"{'changed' if writing else 'read'}. memory_read hestia://reach/{p} shows "
                    f"what you hold there")
            # A NEAR MISS OF ITS OWN HOUSE IS NOT A TRESPASS. dp, 2026-09-25, fleet directive:
            # "each being has a home ... i want each to feel at home there ... addressing
            # unnecessary frictions."
            #
            # Measured on Sprout across 924 beats: 35 of 134 refusals — the single largest
            # class — were the being reaching for its OWN journal or todo by an absolute path
            # it could not reproduce:
            #   11  /home/dp/ai-workspace/sage/sage/journal.md   (the workspace segment doubled)
            #    9  /scratch/journal.md                          (a plausible, wrong root)
            #    5  /home/dp/ai-workspace/sage/sage/todo.md
            #    4  /scratch/todo.md
            #   ... and four more, EVERY ONE named journal.md or todo.md.
            # Files that exist in its home, that it may write by bare name, that it wrote
            # correctly 51 times in the same period. The prompt already says "never type that
            # path" (heartbeat.py); it still typed it 35 times, because remembering an absolute
            # path is not a thing this scale does. Legibility rule 4: correct at the site, and
            # remove the need to remember at all where you can.
            #
            # So: if some TAIL of the unreachable path names a file that ALREADY EXISTS in the
            # being's home, that is the file it meant. Reach does not widen by one byte — the
            # target is inside memory_root, and every guard above (reserved subtrees, seat-owned
            # notes) re-runs on it below. A path whose tail matches nothing still refuses, so
            # '/etc/passwd' is still '/etc/passwd' and does not quietly become a file at home.
            landed = self._tail_in_home(p)
            if landed is not None:
                self._rerouted_from = str(p)      # the receipt says so; nothing is hidden
                return self._safe_path(str(landed.relative_to(self.memory_root)), writing=writing)
            # An exact grant is named as one, so "you can read and write under X" does not read
            # as reach into X's subtree when X is a directory granted exactly.
            shown = tuple(r if recursive else f"{r} (exactly this path, nothing under it)"
                          for r, recursive in reach)
            raise ValueError(self._out_of_reach(p, shown, writing))
        return p

    def _reach_pairs(self) -> tuple:
        """((root, recursive), ...) beyond the home for this verdict. `_extra_reach` when the
        verdict carried reach; otherwise the bare roots, read by prefix as _safe_path reads them.
        Only grants that include r (#1345 part B): every caller names a place to READ."""
        modes = getattr(self, "_extra_modes", None) or {}
        return tuple((r, rec) for r, rec in (getattr(self, "_extra_reach", None) or (
            (r, True) for r in (getattr(self, "_extra_roots", ()) or ())))
            if "r" in modes.get((r, rec), "rwed"))

    @staticmethod
    def _nearest_modes(p: Path, held, modes) -> Optional[str]:
        """The modes of the nearest held grant covering `p` (grants on one node union), or None.
        The gate's rule (hestia #1386), over this verdict's (root, recursive) nodes."""
        best, got = -1, set()
        for r, rec in held:
            if p == r or (rec and r in p.parents):
                depth = len(r.parts)
                m = modes.get((r, rec), "rwed")
                if depth > best:
                    best, got = depth, set(m)
                elif depth == best:
                    got |= set(m)
        return None if best < 0 else "".join(c for c in "rwed" if c in got)

    def _within_reach(self, p: Path) -> bool:
        p = p.resolve()
        if getattr(self, "_reach_rule", "union") == "nearest" and not (
                p == self.memory_root or self.memory_root in p.parents):
            held = tuple((Path(r).resolve(), rec) for r, rec in (getattr(self, "_extra_reach", None) or (
                (r, True) for r in (getattr(self, "_extra_roots", ()) or ()))))
            near = self._nearest_modes(p, held, getattr(self, "_extra_modes", None) or {})
            return near is not None and "r" in near
        pairs = ((self.memory_root, True),) + tuple((Path(r).resolve(), rec) for r, rec in self._reach_pairs())
        return any(p == r or (rec and r in p.parents) for r, rec in pairs)

    def _tail_in_home(self, p: Path) -> Optional[Path]:
        """The longest tail of `p` that names an existing file in this being's home, or None.

        Longest-first so '/x/y/notes/plan.md' prefers notes/plan.md over a stray plan.md at the
        top level. Existence is required: this resolves a fumbled path to a file the being
        already has, and never invents a new one from an arbitrary absolute path.
        """
        parts = [x for x in p.parts if x not in ("/", "")]
        for i in range(len(parts)):
            tail = Path(*parts[i:])
            if str(tail).startswith(("..", "/")):
                continue
            cand = (self.memory_root / tail)
            try:
                cand_r = cand.resolve()
            except Exception:
                continue
            if cand_r != self.memory_root and self.memory_root not in cand_r.parents:
                continue
            if cand_r.is_file():
                return cand_r
        return None

    def _relative_above_home(self, shown: str) -> Optional[str]:
        """The absolute path of an existing file that the relative `shown` names under the
        nearest ancestor of this being's home, or None. A being's relative paths are usually
        written against its workspace (`governance/...`, `SAGE/...`), not against its home.
        Nothing is hard-coded: the ancestors of memory_root are walked nearest first. An
        absolute or `..` path is not considered."""
        rel = Path(shown)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            return None
        for anc in self.memory_root.parents:
            cand = anc / rel
            try:
                if cand.is_file():
                    return str(cand)
            except OSError:
                continue
        return None

    def _same_name_elsewhere(self, p: Path) -> list:
        """Home-relative paths of EVERY file named like `p` in the home root or one directory
        below it, in sorted order. Bounded to that depth on purpose: every measured near-miss
        was a notes/ vs root confusion, and a deep walk of a home with backups/ in it costs a
        beat. All matches are returned (one level is small) so the caller can say how many
        there are rather than silently keeping the first few."""
        root = self.memory_root
        try:
            dirs = [root] + sorted(d for d in root.iterdir() if d.is_dir() and not d.name.startswith("."))
        except OSError:
            return []
        out = []
        for d in dirs:
            c = d / p.name
            try:
                if c != p and c.is_file():
                    out.append(str(c.relative_to(root)))
            except OSError:
                continue
        return out

    def _same_name_note(self, p: Path, *, created: bool) -> str:
        """One sentence naming files that share `p`'s name one directory away, or "".

        THE ABSENCE TEXT WAS THE ROUTE TO A DUPLICATE. Measured 2026-11-16 06:23Z on cbp-being
        (beat heartbeat-5d75f0a150eb): the seat asked for two memory_edit range deletions on
        scratch/xor_not_linearly_separable.py (401 lines). The being sent the bare name, got
        "does not exist ... memory_write creates a file", did exactly that, and the receipt
        said "created xor_not_linearly_separable.py with 2059 chars". It then edited, read and
        ran the NEW 66-line top-level file as if it were the one it was asked to trim; the
        scratch/ file never changed, and the script that imports it would have run the old
        401 lines. memory_read already names a same-name file on a miss (#140); edit and the
        create receipt did not. Matches are listed neutrally, as memory_read does."""
        near = self._same_name_elsewhere(p)
        if not near:
            return ""
        shown = near[:_SAME_NAME_SHOWN]
        where = ", ".join(f"'{n}'" for n in shown)
        more = f" and {len(near) - len(shown)} more" if len(near) > len(shown) else ""
        if created:
            return (f" A file with this name already exists elsewhere: {where}{more}. It was "
                    f"NOT changed; this write made a separate new file. Anything that imports or "
                    f"runs {where if len(near) == 1 else 'one of those'} still sees the old text.")
        if len(near) == 1:
            return (f" But a file with that name DOES exist at '{near[0]}': to edit it, send the "
                    f"same memory_edit with path \"{near[0]}\".")
        return (f" But {len(near)} files with that name exist: {where}{more}. Nothing tells "
                f"which you mean; send memory_edit with the full path of the one you mean.")

    @staticmethod
    def _existence(p: Path) -> str:
        """'absent' | 'present' | 'unknown'. Never guesses.

        `Path.exists()` is not usable here: it swallows a PermissionError and answers False, so
        "I may not look" would be reported as "there is nothing there" — the exact false absence
        this method exists to prevent. An unknown must never be dressed as a fact
        (SMALL_MODEL_LEGIBILITY 1.11).
        """
        try:
            os.stat(p)
            return "present"
        except FileNotFoundError:
            try:
                os.stat(p.parent)          # could we even traverse to where it would be?
                return "absent"
            except FileNotFoundError:
                return "absent"            # the parent is missing too: still nothing there
            except OSError:
                return "unknown"           # cannot traverse; absence is not established
        except OSError:
            return "unknown"

    def _out_of_reach(self, p: Path, roots, writing: bool) -> str:
        """Why a path outside the being's roots was refused — and WHICH of three facts it is.

        dp, 2026-09-20, after cbp-being asked what a refusal protects: "the past refusals were
        capability - you were trying to access nonexistent paths and files, so the refusal was
        because what you were trying to reach wasn't there. the system needs to do a better job
        of explaining this."

        The being had tried to read an absolute path that does not exist. The old text —
        "path escapes the being's memory root and its grants" — describes a BOUNDARY, so the
        being reasoned for two days about what the boundary was protecting (conversation `dp`,
        seq 68-70). Nothing: the file was never there. `memory_read` has told missing from empty
        from directory since 2026-09-15; this path refused before that check could run, so the
        one case where absence matters most was the one case that never said it.

        Absence is asserted only where it was established. A grant cannot conjure a file, so a
        refusal that hides absence sends the being to ask an operator for reach that would
        change nothing (legibility 1.11).
        """
        reach = ", ".join(str(r) for r in roots)
        head = f"'{p}' is outside your reach. You can read and write under: {reach}."
        if writing:
            return head + (" memory_write creates a file inside your home; name a path there "
                           "instead, or request_scope and say what you would write.")
        copies = same_path_in_reach(p, self._reach_pairs())
        if copies:
            # First, before the boundary: the alternative is what the being can act on now.
            return copy_alternative(str(p), copies) + " " + head
        where = self._existence(p)
        if where == "absent":
            return head + (" Separately, and more usefully: THERE IS NOTHING AT THAT PATH. It "
                           "does not exist, so this is an absence, not a boundary — nothing is "
                           "being kept from you, and reach over it would give you nothing to "
                           "read. Do not ask for a grant on it; check the name.")
        if where == "present":
            return head + (" That path does exist, so this one is a real boundary. If you need "
                           "it, request_scope and say what you would do with it.")
        return head + (" Whether anything exists there cannot be determined from here, so treat "
                       "it as unknown rather than as evidence either way.")

    # -- effectors -----------------------------------------------------------
    def _do_witness(self, intent: BeingIntent) -> ResultEnvelope:
        event = str(intent.args.get("event", "")).strip()
        if not event:
            return ResultEnvelope(ok=False, error=missing_args(
                intent.args, ("event",), "witness",
                "witness records one sentence about something that happened. If you meant to "
                "change lines in a file, that is memory_edit."))
        return ResultEnvelope(ok=True, result="witnessed", witness_id=self._witness(event))

    def _do_memory_read(self, intent: BeingIntent) -> ResultEnvelope:
        if not str(intent.args.get("path", "")).strip():
            return ResultEnvelope(ok=False, error=missing_args(
                intent.args, ("path",), "memory_read", "A relative path is inside your home."))
        p = self._safe_path(intent.args["path"])
        # AN EMPTY ANSWER MUST SAY WHY IT IS EMPTY (the rule git_read got on 2026-09-08, which
        # this effector never did). Measured 2026-09-15: dp granted cbp-being read on
        # /var/log/hestia/policy/daemon.log, a path the being had invented and that does not
        # exist. This returned ok with "" and the being wrote "the daemon log is empty,
        # suggesting a crash or silent failure": a nonexistent file read as evidence for an
        # outage that was not happening. Missing, empty and directory are three different
        # facts, and each now says which it is.
        shown = str(intent.args["path"]).strip()
        if not p.exists():
            near = self._same_name_elsewhere(p)
            if near:
                # A MISS ONE DIRECTORY AWAY IS NOT AN ABSENCE. Measured 2026-09-21 on cbp-being:
                # 28 of its 76 "no such path" reads named a file that existed under the same
                # name one directory over (it writes into notes/ and reads from the root, or
                # the reverse). Two beats that day read `mechanism-training-script.py`, got
                # "does not exist" for a script sitting in notes/, and wrote "verified" notes
                # about it anyway. The answer names where the file is, so the next step is a
                # read rather than an invention.
                #
                # SEVERAL MATCHES ARE LISTED NEUTRALLY (GPT review on #140). Nothing ranks
                # notes/x.py over scratch/x.py, and this repair exists to stop invention after a
                # miss, so it must not add a guess of its own: every match is named in the same
                # way, none is called the one it meant, and the choice stays with the being.
                nothing = ("Nothing was read this time, so nothing about its contents is "
                           "known yet.")
                if len(near) == 1:
                    msg = (f"[no such path: '{shown}' does not exist, but a file with that name "
                           f"DOES exist at '{near[0]}'. To read it: "
                           f"memory_read {{\"path\": \"{near[0]}\"}}. {nothing}]")
                else:
                    shown_near = near[:_SAME_NAME_SHOWN]
                    where = ", ".join(f"'{n}'" for n in shown_near)
                    more = (f" and {len(near) - len(shown_near)} more"
                            if len(near) > len(shown_near) else "")
                    msg = (f"[no such path: '{shown}' does not exist, but {len(near)} files with "
                           f"that name exist: {where}{more}. Nothing tells which of them you "
                           f"mean; read the one your task is about with memory_read and its "
                           f"path. Nothing was read this time, so nothing about any of their "
                           f"contents is known yet.]")
                return ResultEnvelope(
                    ok=True, result=msg,
                    witness_id=self._witness(
                        f"memory_read {p.name} (does not exist; same name at {', '.join(near)})"))
            above = self._relative_above_home(shown)
            if above is not None and not self._within_reach(Path(above)):
                # Pointing only at a file the being cannot read sent cbp-being from
                # `hestia/plugins/...` to the editable tree and its refusal (2026-10-23 00:23Z)
                # while a copy sat under its governance grant. Name both: the original as what
                # it is (outside reach), and the copy as an alternative, not as the same file.
                copies = same_path_in_reach(above, self._reach_pairs())
                if copies:
                    return ResultEnvelope(
                        ok=True,
                        result=(f"[no such path in your home: a path without a leading / is read "
                                f"inside your home, and '{shown}' is not there. A file exists at "
                                f"'{above}', outside your reach. " + copy_alternative(above, copies)
                                + " Nothing was read this time.]"),
                        witness_id=self._witness(
                            f"memory_read {p.name} (not in home; exists at {above}; copy in reach)"))
                if self._reach_pairs():
                    # AND WITH NO COPY, IT IS STILL NOT A READ TO OFFER (SAGE #530). Falling through
                    # to "To read it:" hands the member a path its grants do not cover, as one it
                    # can read. Say what is true and suggest no door; asking stays its decision.
                    # Only when the verdict said what the member holds: a verdict with no grants
                    # on it (hand-made, or a failed policy fetch) cannot tell, and keeps the old line.
                    return ResultEnvelope(
                        ok=True,
                        result=(f"[no such path in your home: a path without a leading / is read "
                                f"inside your home, and '{shown}' is not there. A file exists at "
                                f"'{above}', but it is outside what you hold, so a read of it "
                                f"would be refused, and nothing you hold has a copy of it. The "
                                f"paths you hold are in your beat under 'granted paths'. Nothing "
                                f"was read this time.]"),
                        witness_id=self._witness(
                            f"memory_read {p.name} (not in home; exists only outside reach at {above})"))
            if above is not None:
                # A RELATIVE PATH IS READ INSIDE THE HOME, AND THE BEING DID NOT KNOW THAT.
                # Measured 2026-10-20/21 on cbp-being: it read the gate source by its absolute
                # path (lines 128-322, allowed), then in the next beats asked for the same file as
                # `governance/hestia/plugins/_shared/hestia_single_gate.py`, got "does not
                # exist", stored "hestia_single_gate.py does not exist" as a fact, and asked dp
                # four times over 90 minutes where the file lives. The file was at that path
                # under its workspace the whole time. Existence only: this names the absolute
                # path and reads nothing; the read it suggests goes through the gate like any
                # other.
                return ResultEnvelope(
                    ok=True,
                    result=(f"[no such path in your home: a path without a leading / is read "
                            f"inside your home, and '{shown}' is not there. A file DOES exist at "
                            f"'{above}'. To read it: memory_read {{\"path\": \"{above}\"}}. "
                            f"Nothing was read this time, so nothing about its contents is known "
                            f"yet.]"),
                    witness_id=self._witness(
                        f"memory_read {p.name} (not in home; exists at {above})"))
            return ResultEnvelope(
                ok=True,
                result=(f"[no such path: '{shown}' does not exist. This is not an empty file: there is "
                        f"nothing here to read, so it is no evidence about anything else."
                        + (retired_copy_note(p, self.memory_root)
                           or " memory_write creates a file inside your home.") + "]"),
                witness_id=self._witness(f"memory_read {p.name} (does not exist)"))
        if p.is_dir():
            names = sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir())
            # A LISTING PAST 50 HAD NO WAY ON. Measured 2026-11-14 02:30Z on cbp-being (beat
            # heartbeat-3e41cd2a17ba): notes/inbox holds 423 entries, the listing showed the first
            # 50 and "…and 373 more", and the being sent start_line 420 end_line 423 four times,
            # end_line 1 once, and the bare path twice. All seven calls in that explore phase
            # returned the same first 50 names, because start_line/end_line on a directory were
            # dropped without a word. It then journaled "no 2026-11-14 entries found", which it
            # had never seen. So start_line/end_line now page the name-sorted listing (1-based,
            # at most 50 a page), and the "more" line names the call that reads on.
            sl = str(intent.args.get("start_line") or "").strip()
            el = str(intent.args.get("end_line") or "").strip()
            try:
                a = max(1, int(sl)) if sl else 1
                b = int(el) if el else a + 49
            except ValueError:
                a, b = 1, 50
            b = min(max(b, a), a + 49, len(names))
            paged = bool(sl or el)
            if paged and a > len(names):
                listing = (f"(past the end: '{shown}' holds {len(names)} entries, so start_line={a} "
                           f"shows nothing. Read from start_line=1.)")
                more = ""
            else:
                window = names[a - 1:b]
                head = (f"(entries {a}-{b} of {len(names)}, sorted by name)\n"
                        if paged and names else "")
                listing = head + "\n".join(f"- {n}" for n in window)
                rest = len(names) - b
                more = (f"\n…and {rest} more after entry {b}. To list them: memory_read with path "
                        f"'{shown}' and start_line={b + 1}." if rest > 0 else "")
            # A find on a directory used to be dropped without a word: the listing came back as
            # if it were the answer. cbp-being sent memory_read {path: "notes", find: ...} three
            # times in one beat (2026-10-21 07:51Z) and once on the governance snapshot root,
            # got the same first 50 names each time, and then read the first-listed (oldest)
            # note instead of any file holding the text. Say that find did not run and why.
            find = str(intent.args.get("find") or "")
            # Outside the home, `search` reads a granted directory by absolute path (SAGE #505),
            # so name it with the path filled in; inside the home, one file with find is the way.
            in_home = p == self.memory_root or self.memory_root in p.parents
            how = ("To search, memory_read one file's path with find." if in_home else
                   f"To find which file under it holds the text: search {{\"pattern\": "
                   f"\"{find.strip()[:80]}\", \"path\": \"{p}\"}}.")
            unrun = (f"\n[find was NOT run: find looks inside ONE file, and '{shown}' is a "
                     f"directory. Nothing was searched, so nothing is known yet about which file "
                     f"holds '{find.strip()[:80]}'. {how}]") if find.strip() else ""
            return ResultEnvelope(
                ok=True,
                result=(f"[directory: '{shown}' holds {len(names)} entr{'y' if len(names) == 1 else 'ies'}]\n"
                        + (listing + more if names else "(empty directory)") + unrun),
                witness_id=self._witness(f"memory_read {p.name}/ (directory)"))
        # A BINARY FILE IS NOT READ AS TEXT. Measured on sprout-being, 2026-10-12..26: 21 memory_reads
        # of its own camera frames (.jpg) returned the JPEG's bytes decoded as text ("\ufffd\ufffd...JFIF..."),
        # 10 of them from 10-25 19:20Z on. In the same window its model began emitting byte soup and JPEG
        # headers as its own thinking: 6000-token empty turns, 1-2 a day the week before, 6 on 10-25 and
        # 12 by 08:00Z on 10-26, with beats killed mid-turn. The bytes carry nothing a reader can use; the
        # file is said instead: what kind, how big, when, and how images do reach the being.
        kind = _binary_kind(p)
        if kind:
            in_home = p == self.memory_root or self.memory_root in p.parents
            # THE PROMISE IS MADE ONLY IF IT CAN BE KEPT (cbp-being, 2026-11-30 09:06Z): its read of its
            # own png was told "attached to your NEXT beat", and the next beat withheld it because the
            # model server lists no vision for its model. A read that cannot ride says so now.
            refusal = None
            if in_home and lookable_kind(p) and self.image_refusal is not None:
                try:
                    refusal = self.image_refusal()
                except Exception as e:
                    refusal = f"whether your model reads images could not be checked ({type(e).__name__})"
            looked = (str(p.relative_to(self.memory_root))
                      if in_home and lookable_kind(p) and not refusal else None)
            return ResultEnvelope(ok=True, result=_binary_said(shown, p, kind, in_home=in_home,
                                                               cannot_show=refusal), looked=looked,
                                  witness_id=self._witness(f"memory_read {p.name} (binary: {kind})"))
        whole = p.read_text(errors="replace")
        if not whole:
            return ResultEnvelope(ok=True, result=f"[empty file: '{shown}' exists and has no content]",
                                  witness_id=self._witness(f"memory_read {p.name}"))
        find = str(intent.args.get("find") or "")
        if find.strip():
            return self._memory_read_find(p, shown, whole, find, intent.args)
        find_note = ("[find was blank (empty or only whitespace), so this is an ordinary read "
                     "using start_line and end_line, with the usual size limit.]\n"
                     if intent.args.get("find") is not None else "")
        # A SILENT TRUNCATION IS A LIE THE LENGTH OF A FILE. First found by legion-claude on
        # 2026-09-07 (992443289: marker + cap 4,000 -> 12,000), which landed only on a
        # legion-being branch — main kept the silent 4,000-char slice, while
        # being_tool_loop.py described the raise as done. Measured 2026-09-21 on cbp-being:
        # notes/mechanism-training-script.py is 45,318 chars; every read showed the first
        # 4,000 (8.8%) and ended mid-line with nothing to say so. The seat told it three times
        # to fix line 206, which starts at char 7,848 — a line it had never been shown. Its
        # memory_edit anchor was the last text it could see, witness suffix included.
        #
        # So a read that does not reach the end now says which lines it covered, that the
        # rest exists, and the exact call that reads on. `start_line` is that way forward;
        # the window is cut at a line boundary so an anchor copied from it is a real line.
        # The cap is 8,000, not legion's 12,000: that was sized for a 24,576-token window and
        # CBP runs 16,384 with ~9.7k already in the prompt. Reach now comes from start_line,
        # so the cap only sets how many reads a long file takes.
        lines = whole.splitlines(keepends=True)
        try:
            start = max(1, int(str(intent.args.get("start_line", 1)).strip() or 1))
        except ValueError:
            start = 1
        # A ONE-LINE LOOK COST THE REST OF THE FILE. Measured 2026-10-09 20:38Z on cbp-being
        # (beat heartbeat-65351614df15): the seat named four lines (79, 80, 187, 226) with
        # their exact old=/new=. The being read each with start_line alone and got lines
        # 79-283, 80-283, 187-283 and 226-283 of a 9,121-char file -- about 200 lines, four
        # times, in a 16,384-token window -- and the seat's message holding the edits was
        # evicted; the beat ended with three request_run re-asks and no edit. The elision
        # marker in being_tool_loop.py had been saying "memory_read a narrow range" since
        # 2026-09-13, and memory_edit has taken end_line since #160, but memory_read had no
        # way to say where to stop. `end_line` (inclusive, as memory_edit counts it) is that
        # way. The char cap still applies inside the range; with no end_line nothing changes.
        try:
            stop = int(str(intent.args.get("end_line", "")).strip() or 0)
        except ValueError:
            stop = 0
        stop = max(stop, start) if stop else 0
        if start > len(lines):
            return ResultEnvelope(ok=True, result=(
                find_note + f"[past the end: '{shown}' has {len(lines)} lines, so start_line={start} shows "
                f"nothing. Read from start_line=1.]"),
                witness_id=self._witness(f"memory_read {p.name} (past end)"))
        end, size = start - 1, 0
        limit = min(len(lines), stop) if stop else len(lines)
        while end < limit and size + len(lines[end]) <= self.max_read_chars:
            size += len(lines[end]); end += 1
        if end == start - 1:          # one line longer than the whole window: show its head
            content, end = lines[end][: self.max_read_chars], end + 1
        else:
            content = "".join(lines[start - 1:end])
        # A READ OF CODE IS WHERE THE VERDICT ON IT IS FORMED. #162 put the parse check on
        # write and edit receipts only. Measured 2026-09-23 on cbp-being (beat
        # heartbeat-f4be191ca52d): it read lines 1718-1937 of its script, which showed line
        # 1721 at column 0 and the lines under it indented four spaces, and concluded "the
        # file is syntactically valid" -- Python stopped at line 1722 with IndentationError.
        # Its journal, todo and memory recorded "fix complete and verified", and it told the
        # seat it had already run the script. Nothing it was shown contradicted the reading.
        # Again 2026-09-29 11:41Z: it read all 443 lines of a scratch .py in three windows, said
        # "appears syntactically correct", and asked the seat to run it; the run stopped at line
        # 135, IndentationError, inside the first window it had been shown (seat thread 4384).
        dated = dated_lines_note(content)
        status = _python_status(p).strip()
        parse = f"\n[{status}]" if status else ""
        if start == 1 and end >= len(lines):
            # A whole-file read has no end marker, so a bare bracket line after the last line
            # would read as the file's last line and could be copied into an edit anchor.
            # Say where the file ends before saying what Python makes of it.
            whole_note = f"\n[end of file: line {len(lines)} is the last line. {status}]" if status else ""
            return ResultEnvelope(ok=True, result=find_note + dated + content + whole_note,
                                  witness_id=self._witness(f"memory_read {p.name}"))
        head = (find_note + _decoded_section_note(lines, end, shown) + dated
                + (f"[lines {start}-{end} of {len(lines)} in '{shown}']\n" if start > 1 else ""))
        if stop and end == stop and end < len(lines):
            # Cut where the being asked, not where the window ran out: say so in those words,
            # so a short result is not read as the file running out of lines.
            tail = (f"\n[end of the range you asked for: lines {start}-{end} of {len(lines)}. "
                    f"Lines {end + 1}-{len(lines)} were NOT shown. To read on, call memory_read "
                    f"with path '{shown}' and start_line={end + 1}.]")
        else:
            tail = (f"\n[… truncated: this shows lines {start}-{end} of {len(lines)} "
                    f"({len(whole)} characters in all). Lines {end + 1}-{len(lines)} were NOT shown, so "
                    f"absence here is not evidence of absence in the file. To read on, call "
                    f"memory_read with path '{shown}' and start_line={end + 1}. …]"
                    if end < len(lines) else f"\n[end of file: line {len(lines)} is the last line.]")
        return ResultEnvelope(ok=True, result=head + content + tail + parse,
                              witness_id=self._witness(f"memory_read {p.name} (lines {start}-{end})"))

    def _memory_read_find(self, p: Path, shown: str, whole: str, find: str,
                          args: dict) -> ResultEnvelope:
        """memory_read with `find`: the lines of ONE file that contain a literal string.

        FINDING IS NOT READING (#351). Without a worktree, `search` is refused, and memory_read
        only showed a file from a start_line on, so a being that wanted to locate one line
        (`head = nn.Linear` in scratch/train-autoencoder-latent5.py) had no tool that could. It
        was refused at search 120 times (76 on 2026-10-07 alone) and wrote git-worktree setup
        scripts to build the missing thing. This answers the question it was asking, in the
        file it named: literal and case-sensitive (not a regex, so `nn.Linear(` means what it
        says), every line number the text is on, nothing else read.

        An empty answer says why it is empty: zero matches is a true answer about THIS file,
        and says that it covers nothing else. A find whose leading or trailing spaces are what
        kept it from matching says so (a being cannot see the whitespace it sends).
        A query with line breaks explicitly searches only its first non-blank line;
        the receipt makes no claim about the full multi-line text."""
        query_lines = find.splitlines()
        if query_lines != [find]:
            first = next(line for line in query_lines if line.strip())
            result = self._memory_read_find(p, shown, whole, first, args)
            result.result = (
                "[find matches within one line. Your query contained line breaks, so the "
                f"results below search only its first non-blank line: {first!r}. "
                "They do not establish whether the full multi-line text is present. "
                "Read the matching range to check the remaining lines.]\n" + result.result)
            return result
        lines = whole.splitlines()
        hits = [(i, ln) for i, ln in enumerate(lines, 1) if find in ln]
        loose = ""
        if not hits and find.strip() != find:
            loose = find.strip()
            hits = [(i, ln) for i, ln in enumerate(lines, 1) if loose in ln]
        # A REGEX DIALECT CARRIED OVER FROM `search` (#724). `search` takes an extended regex, so
        # a being that switches to find keeps its escapes: `MLP\(4,` found none on cbp-being while
        # `MLP(4,` was on 28 lines, and its next thought was "no mention of MLP(4,)". find stays
        # literal (an exact match of the escaped text still wins), but when nothing matches and the
        # query has backslash-escaped metacharacters, the text without those backslashes is tried
        # too, and the answer says which text it is about.
        unescaped = ""
        if not hits and _REGEX_ESCAPE.search(loose or find):
            unescaped = _REGEX_ESCAPE.sub(r"\1", loose or find)
            hits = [(i, ln) for i, ln in enumerate(lines, 1) if unescaped in ln]
        ignored = "".join(
            f" {key}={args[key]} was ignored: find looks at every line of the file."
            for key in ("start_line", "end_line") if args.get(key) is not None
        )
        if not hits:
            also = (f" find is literal text, not a regex, so the backslashes were also removed "
                    f"and {unescaped!r} was looked for: it is not there either."
                    if unescaped else "")
            return ResultEnvelope(ok=True, result=(
                f"[found none: no line of '{shown}' contains {find!r} (literal text, "
                f"case-sensitive; all {len(lines)} lines were looked at).{also} This is a true "
                f"answer about this one file only: it says nothing about any other file."
                f"{ignored}]"),
                witness_id=self._witness(f"memory_read {p.name} (find: 0 matches)"))
        shown_hits = hits[:_FIND_SHOWN]
        cut = False
        rows = []
        for i, ln in shown_hits:
            if len(ln) > _FIND_LINE_CHARS:
                ln, cut = ln[:_FIND_LINE_CHARS] + "…", True
            rows.append(f"line {i}: {ln}")
        n = len(hits)
        what = repr(unescaped or loose or find)
        head = (f"[found {n} line{'' if n == 1 else 's'} of {len(lines)} in '{shown}' "
                f"containing {what} (literal text, case-sensitive)]")
        if unescaped:
            head += (f"\n[find is literal text, not a regex. No line contains {find!r} as sent; "
                     f"your query had backslash escapes, and these lines contain it without "
                     f"them]")
        elif loose:
            head += (f"\n[no line contains {find!r} exactly as sent, with its leading/trailing "
                     f"spaces; these contain it with those spaces removed]")
        notes = []
        if n > len(shown_hits):
            notes.append(f"…and {n - len(shown_hits)} more matching lines not listed (the first "
                         f"{len(shown_hits)} are shown); a longer find text narrows it.")
        if cut:
            notes.append(f"a line ending in … was cut at {_FIND_LINE_CHARS} characters.")
        notes.append("line labels and truncation notes are not file text or edit anchors.")
        notes.append(f"to read a range, memory_read path '{shown}' with start_line and end_line."
                     + ignored)
        return ResultEnvelope(
            ok=True, result=head + "\n" + "\n".join(rows) + "\n[" + " ".join(notes) + "]",
            witness_id=self._witness(f"memory_read {p.name} (find: {n} matches)"))

    def _do_memory_edit(self, intent: BeingIntent) -> ResultEnvelope:
        """Replace an exact span inside one of the being's own files. The missing primitive.

        `memory_write` opens with mode "a". Every write this being has ever made APPENDS, so
        until now it could not change one byte of anything it had written — its only
        mutations were append and rename (`retire_note`). It was repeatedly asked to fix code
        and was structurally unable to, and what it did instead is the whole shape of
        2026-09-20/21:

          * `notes/mechanism-training-script.py` is THREE programs concatenated, with three
            `if __name__ == "__main__":` guards. Each "rewrite" was an append, so the first
            program is the only one that ever runs and the two later attempts are unreachable.
          * Twice it reported an edit it had not made — `set -e` added to a Python file, then
            `w = self.weights[...]` added at line 213 — because writing a note describing the
            fix was the only thing it could actually do. The second was lifted from the seat's
            own defect report, a hypothetical turned into a claimed edit.

        Appending is right for a journal and wrong for a program, and the being had only the
        one verb for both. This is not new reach: the file is already its own and already
        writable. It is the same reach, finally usable.

        Exactly one occurrence, or nothing happens. A unique anchor is the being's way of
        saying WHICH line it meant; "replace the first of several" would silently edit a
        place it was not looking at, and it cannot re-read the file cheaply enough to notice.
        """
        path = str(intent.args.get("path", "")).strip()
        # The names other edit tools use are accepted too. Measured 2026-09-21: cbp-being's
        # first live memory_edit sent `old_text`/`new_text`, was told it "needs 'old' ... and
        # 'new'", read that as "I forgot the 'new' parameter", and fell back to memory_write —
        # a fourth appended program. The name it reached for is the convention it knows;
        # refusing it teaches nothing and sends it back to the verb that cannot edit.
        a = intent.args
        # A CONFIRMED CLOSE MATCH (see EDIT_PENDING): the token names one diff the being was shown.
        if str(a.get("confirm", "") or "").strip():
            return self._confirm_edit(intent)
        old = str(next((a[k] for k in ("old", "old_text", "old_str", "old_string") if k in a), ""))
        # A MISSING replacement is not an empty one. Measured 2026-09-22 02:30Z: cbp-being sent
        # `new_content` (the seat's own letter spelled it that way) to add `.reshape(-1, 1)`
        # to line 336. No alias matched, `new` defaulted to "", and the receipt said "replaced
        # lines 336-336" while the line was simply gone; the being then asked the seat to run
        # the fix. Only a replacement key that is present may delete; an absent one refuses.
        new_keys = ("new", "new_text", "new_str", "new_string", "new_content", "replacement",
                    "content", "new_lines")
        new_key = next((k for k in new_keys if k in a), None)
        new = str(a[new_key]) if new_key is not None else ""
        # BY LINE NUMBER, TOO. Measured 2026-09-21 19:01Z: cbp-being called memory_edit with
        # `old_line: "411"`, i.e. by line number, which is how it reads files (`memory_read`
        # takes `start_line`) and how every seat message names a fix ("line 335", "the 7
        # lines from 1610"). Text mode then asked it to reproduce seven indented lines
        # character for character; across three seat answers it never did, and after the one
        # refused call it stopped trying for four beats while re-reading the same lines. The
        # tool was shaped for a different reader. So: `start_line` (and `end_line`, inclusive)
        # replaces those lines with `new`. With `old` as well, the lines must equal `old` — a
        # checked edit. Either way the receipt quotes what was removed.
        rng = None
        # A STRAY end_line BESIDE old IS NOT A RANGE (pub-being 11-20..11-29: 71 calls sent path, old, new and
        # end_line with no start_line, and each was refused "start_line and end_line must be line numbers",
        # which names a problem it did not have: `old` already says exactly what to replace). With old present
        # and no start of a range, text mode is complete; the lone end_line is set aside and the receipt says so.
        if old and "end_line" in a and not any(k in a for k in ("start_line", "line", "old_line", "delete_lines")):
            env = self._do_memory_edit(BeingIntent(intent.effector, {k: v for k, v in a.items() if k != "end_line"}))
            note = (f" (Your end_line {a.get('end_line')} was set aside: with no start_line it names no "
                    f"range, and old already says what to replace.)")
            if env.ok and isinstance(env.result, str):
                env.result = env.result + note
            elif not env.ok and env.error:
                env.error = env.error + note
            return env
        if any(k in a for k in ("start_line", "end_line", "line", "old_line")):
            try:
                s0 = int(str(a.get("start_line", a.get("line", a.get("old_line", "")))).strip())
                s1 = int(str(a.get("end_line", s0)).strip())
                # A COUNT IS A RANGE TOO. Measured 2026-09-24 05:57Z: cbp-being sent
                # `start_line: 180, delete_lines: 5, new: ""` to cut five lines. No key read
                # the 5, end_line defaulted to start_line, and ONE line went. The receipt said
                # "replaced lines 180-180" honestly, and the being journaled "removed lines
                # 180-184 (5 lines)". An explicit argument that is dropped deletes the wrong
                # amount. This is a correction of an ignored explicit argument (see
                # RESEARCH_GENERALIZATION_RULE.md), not a new policy: a call that sends
                # delete_lines now removes the lines it names, where before it removed one.
                if "delete_lines" in a:
                    n = int(str(a["delete_lines"]).strip())
                    if n < 1:
                        raise ValueError
                    if "end_line" in a and s1 != s0 + n - 1:
                        return ResultEnvelope(ok=False, error=(
                            f"end_line {s1} and delete_lines {n} name different ranges "
                            f"({s0}-{s1} vs {s0}-{s0 + n - 1}), so nothing was changed. "
                            f"Send one of them."))
                    s1 = s0 + n - 1
            except ValueError:
                return ResultEnvelope(ok=False, error=(
                    "start_line and end_line must be line numbers, like start_line 1610 and "
                    "end_line 1616 (or a count of lines from start_line, like delete_lines 7). "
                    "Nothing was changed."))
            rng = (s0, s1)
        if not path or (not old and rng is None):
            got = ", ".join(sorted(a)) or "nothing"
            # NAME AN EMPTY 'old': "You sent: new, old, path" lists every requested argument,
            # but does not explain that old = "" provides no text to find.
            empty = (" 'old' was empty, so there was no text to find."
                     if any(k in a for k in ("old", "old_text", "old_str", "old_string"))
                     and not old and rng is None else "")
            # PATH AND NEW, NOTHING TO REPLACE: AN APPEND (measured on mcnugget-being, 150 beats to 2026-10-28:
            # every one of its path+new-only calls was a journal line, a todo item or a log entry to ADD). This
            # verb only replaces; the one that adds is memory_write, and the refusal now names it.
            add = (f" If you meant to ADD this text to the end of '{path}', that is memory_write with path "
                   f"'{path}' and content set to your new text: it appends and never replaces."
                   if path and new_key is not None and not old and rng is None else "")
            return ResultEnvelope(ok=False, error=(
                f"memory_edit needs 'path', and either 'old' (the exact text to replace, "
                f"unique in the file) or 'start_line' and 'end_line' (the lines to replace), "
                f"and 'new' (what replaces it; empty string deletes it). You sent: {got}.{empty}{add}"))
        if new_key is None:
            got = ", ".join(sorted(a)) or "nothing"
            return ResultEnvelope(ok=False, error=(
                f"memory_edit got no 'new', so nothing was changed. 'new' is what replaces the "
                f"lines; without it the edit would have deleted them. You sent: {got}. Send the "
                f"same call again with 'new' holding the replacement text (to delete on "
                f"purpose, send 'new' as an empty string)."))
        p = self._safe_path(path, writing=True)
        if not p.exists():
            return ResultEnvelope(ok=False, error=(
                f"nothing to edit: '{path}' does not exist. This is an absence, not a "
                f"refusal." + ((retired_copy_note(p, self.memory_root)
                                + self._same_name_note(p, created=False)) or
                               " memory_write creates a file; memory_edit changes one that is "
                               "there.")))
        if p.is_dir():
            return ResultEnvelope(ok=False, error=f"'{path}' is a directory.")
        text = p.read_text(errors="replace")
        if rng is not None:
            lines = text.splitlines(keepends=True)
            s0, s1 = rng
            # LINE 0 (measured on pub-being: 84 refused calls with start_line 0, 2026-09-29 to
            # 11-14). "lines 0-1 are not all in it: it has 3 lines" reads as a contradiction to a
            # caller counting from 0; five retries in one beat (11-14 00:15Z) changed only end_line.
            # Say where numbering starts, and, when 'old' alone would have found the text, say so.
            if s0 < 1 and s1 >= s0:
                once = (f" 'old' appears once in '{path}', so the same call without start_line "
                        f"and end_line would replace it."
                        if old and old.strip() and text.count(old) == 1 else "")
                return ResultEnvelope(ok=False, error=(
                    f"line numbers start at 1: line 1 is the first line of '{path}', and it has "
                    f"{len(lines)} lines, so start_line {s0} names no line. Nothing was changed. "
                    f"memory_read shows the current line numbers.{once}"))
            if not (1 <= s0 <= s1 <= len(lines)):
                return ResultEnvelope(ok=False, error=(
                    f"lines {s0}-{s1} are not all in '{path}': it has {len(lines)} lines. "
                    f"Nothing was changed. memory_read shows the current line numbers."))
            removed = "".join(lines[s0 - 1:s1])
            # A SUBSTRING OLD INSIDE THE RANGE (SAGE #417). The no-range refusal tells the being to
            # keep old "as a check" and add the range; then this branch compared old with the WHOLE
            # range and said the lines "are not the text you gave" when the text was there twice.
            # Measured on cbp-being 2026-10-10 02:25/02:27Z: line 5 held 'w_true.reshape(1, -1)'
            # twice; both remedies failed and the journal recorded a mismatch that was not one.
            # The range locates the line, old locates the text within it: once inside, replace that
            # occurrence; more than once, say so and ask for the whole line.
            # Only a token WITHIN a line: an old holding a newline claims whole lines, and that claim
            # stays an exact check, or a range on the wrong line would edit wherever the text also
            # occurs (the grounding probe's relative-numbering control, #450).
            inner = removed.count(old) if old and old.strip() and "\n" not in old else 0
            # Only a PART of the range: old that is the whole range bar its indentation means the
            # whole line, and keeps the indentation-miss refusal below (replacing inside it would
            # double an indent that new carries).
            whole = removed.strip() == old.strip()
            if old and removed.rstrip("\n") != old.rstrip("\n") and inner == 1 and not whole:
                rest = removed.replace(old, "", 1).strip()
                # ...or either SIDE of the line around old (mcnugget's HOLD on #569): a token in the
                # middle leaves `rest` with a hole (`x = (a)`) that a whole-line new never contains,
                # so `compute` -> `    x = compute2(a)` spliced to `    x =     x = compute2(a)(a)`, ok.
                before, _, after = removed.partition(old)
                sides = [x.strip() for x in (before, after) if len(x.strip()) >= 3]
                if (len(rest) >= 3 and rest in new) or any(x in new for x in sides):
                    # new carries the rest of the line too: it was meant as the whole line (#393's
                    # doubling, here), so replacing old inside the line would hold that rest twice
                    return ResultEnvelope(ok=False, error=(
                        f"your old is part of lines {s0}-{s1} of '{path}', and your new already holds "
                        f"the rest of those lines ({rest[:80]!r}), so replacing old inside them would "
                        f"leave that text there twice. Nothing was changed. To replace the whole "
                        f"line, send old as all of it (copied from the text shown), with the change "
                        f"made in new. Those lines are now:\n{removed[:600]}"))
                new_text = ("".join(lines[:s0 - 1]) + removed.replace(old, new, 1)
                            + "".join(lines[s1:]))
                what = (f"replaced 1 occurrence inside lines {s0}-{s1} (your old was part of the "
                        f"range, and appears there once)")
                if str(p).endswith(".py"):
                    what += _which_copy(text, s0 + removed[:removed.find(old)].count("\n"))
                splice = _splice_note(text, len("".join(lines[:s0 - 1])) + removed.find(old), old)
                return self._commit_edit(p, path, text, new_text, what, "", replacement=new,
                                         splice=splice)
            if old and inner > 1:
                where = f"line {s0}" if s0 == s1 else f"lines {s0}-{s1}"
                return ResultEnvelope(ok=False, error=(
                    f"your old appears {inner} times inside {where} of '{path}', so the range does "
                    f"not say which one you mean, and nothing was changed. Your text IS there; it "
                    f"is not a mismatch. Send old as the whole of {where} (copied from the text "
                    f"shown), with the change made in new. Those lines are now:\n{removed[:600]}"))
            if old and removed.rstrip("\n") != old.rstrip("\n"):
                shown = removed if len(removed) <= 600 else removed[:600] + "..."
                return ResultEnvelope(ok=False, error=(
                    f"lines {s0}-{s1} of '{path}' are not the text you gave as old, so nothing "
                    f"was changed. Those lines are now:\n{shown}"
                    + _indent_only_miss(removed, old, new, s0)
                    + _old_spans_other_lines(lines, old, s0, s1)
                    + _old_is_elsewhere(text, old, s0)))
            repl = new
            if repl and not repl.endswith("\n") and removed.endswith("\n"):
                repl += "\n"
            new_text = "".join(lines[:s0 - 1]) + repl + "".join(lines[s1:])
            what = f"replaced lines {s0}-{s1} ({s1 - s0 + 1} lines)"
            if str(p).endswith(".py"):
                what += _which_copy(text, s0)
            what += _indent_changed(removed, new, s0)
            gone = f" The lines removed were:\n{_head_and_tail(removed)}" + _defs_removed(
                removed, new, py=str(p).endswith(".py"))
            if str(p).endswith(".py") and not _parses(new_text):
                gone = _spaces_verdict(lines, s0, s1, removed, new) + gone
            return self._commit_edit(p, path, text, new_text, what, gone, replacement=new)
        hits = text.count(old)
        if new == old and hits != 1:
            # NEW IDENTICAL TO OLD, SAID PLAINLY. One of the four December miss kinds (diagnostic
            # 2026-12-30): with old not found once, this used to read as a text mismatch, and the
            # being re-copied text whose copy was never the problem. Found once, _commit_edit says it.
            return ResultEnvelope(ok=False, error=(
                f"your new text is identical to your old text, so this edit would change nothing "
                f"wherever it landed: it is a no-op, and '{path}' was not touched. If you meant a "
                f"fix, put the changed text in new."
                + (f" (Your old text is also not in '{path}' exactly as written.)" if hits == 0 else
                   f" (Your old text appears {hits} times in '{path}'.)")))
        earlier = (self._earlier_edit(path, new) if hits == 0 and new.strip() and new not in old
                   and _once_past_indent(text, new.strip()) else None)
        if earlier:
            # ALREADY MADE, BY THE BEING'S OWN RECEIPT (#763). cbp-being 2026-11-17: a one-line fix
            # landed at 10:44:36 (ok=true); at 10:47:46 it sent it three more times, 37 characters
            # and without the line's indent, so the length-and-whole-line guess below missed it,
            # and each retry got "that text is not in the file". Reflect then remembered the fix
            # as not made. Here the evidence is its own earlier landed edit of this file whose new
            # text holds this one, and this text on disk exactly once: no length floor is needed,
            # since a common short line elsewhere does not come with that receipt.
            ns = new.strip()
            at = text.count("\n", 0, text.find(ns)) + 1
            when = earlier if earlier == "earlier in this beat" else f"at {earlier}"
            return ResultEnvelope(ok=True, result=(
                f"already in place; nothing changed. Your memory_edit of '{path}' {when} made this "
                f"change: your new text is on line {at}, exactly once, and the old text is no longer "
                f"in the file. Nothing was written: '{path}' is unchanged, byte for byte. This is not "
                f"a failed edit, and it is not a new one."),
                witness_id=self._witness(f"memory_edit {p.name} (already in place by own edit; unchanged)"))
        if hits == 0 and len(new.strip()) >= 40 and new not in old and _whole_lines_once(text, new):
            # ALREADY MADE. Measured 2026-10-07 10:20Z: cbp-being's pandas-import edit landed
            # (ok=true), then the same beat sent it twice more. Both retries got the
            # copy-it-exactly refusal below, and the being told its seat "the file edits I
            # tried failed due to indentation mismatches" (seq 6812): it took the refusal's
            # boilerplate as the cause and reported a done edit as failed. When the new text
            # is already on disk, say that first. 40+ chars and exactly one copy, so a short
            # common line that merely occurs elsewhere (`return x`) is not read as a done edit.
            # A SATISFIED REQUEST IS NOT A FAILED ACT (GPT HOLD on #388 at b1027e9ad): the file
            # already holds the state this edit asks for, so the answer is an idempotent
            # no-op SUCCESS. An ok=false here would label a done edit as failed, the very
            # misreport this branch exists to stop. Nothing is written (the bytes on disk are
            # untouched), and the receipt says "unchanged" in so many words, so it cannot be
            # read as a fresh edit either. The witness names the act as a no-op.
            at = text.count("\n", 0, text.find(new)) + 1
            return ResultEnvelope(ok=True, result=(
                f"already in place; nothing changed. The old text is not in '{path}', but "
                f"your new text already is, exactly once, starting on line {at}, so the file "
                f"already says what this edit asks for (most likely an earlier memory_edit of "
                f"yours made it). Nothing was written: '{path}' is unchanged, byte for byte. "
                f"This is not a failed edit, and it is not a new one."),
                witness_id=self._witness(f"memory_edit {p.name} (already in place; unchanged)"))
        if hits == 0:
            return ResultEnvelope(ok=False, error=(
                f"that text is not in '{path}', so nothing was changed. The file is as it "
                f"was. Read it first and copy the line exactly, including its indentation — "
                f"what you remember writing and what is on disk can differ."
                + self._close_match_note(path, text, old, new)
                + _where_it_diverged(text, old) + _line_route_note(old, p)
                + _todo_close_door(p)))
        if hits > 1:
            # NAME BOTH DOORS. Measured 2026-10-06 05:48Z: this refusal fired on cbp-being's
            # line-63 edit ('return self.output_proj(x)' is on 63 and 88) and named only
            # "include a neighbouring line". The being did not; 5 min later it asked the seat to
            # run a script that rewrites the file by list index (scratch/fix-decoder-input.py),
            # i.e. it rebuilt by hand the start_line route this tool already has. Say where
            # the copies are and that start_line picks one.
            at, i = [], text.find(old)
            while i != -1 and len(at) < 10:
                at.append(str(text.count("\n", 0, i) + 1))
                i = text.find(old, i + 1)
            if len(set(at)) == 1 and hits <= 10:
                # ALL ON ONE LINE (#417): neither a range nor a neighbouring line can pick one of
                # two hits inside the same line. The whole line as old can.
                return ResultEnvelope(ok=False, error=(
                    f"that text appears {hits} times, all on line {at[0]} of '{path}', so it does "
                    f"not say which one you mean, and nothing was changed. A range or a "
                    f"neighbouring line cannot pick one inside a single line: send old as the "
                    f"whole of line {at[0]} (memory_read start_line={at[0]} shows it), with the "
                    f"change made in new." + self._copy_tokens_note(path, text, old, new)))
            return ResultEnvelope(ok=False, error=(
                f"that text appears {hits} times in '{path}' (starting on lines "
                f"{', '.join(at)}), so it does not say which one you mean, and nothing was "
                f"changed. To pick one, call memory_edit again with start_line (and end_line) "
                f"set to its line numbers, keeping old as a check; or include a neighbouring "
                f"line in old to make it unique." + _range_for_each_copy(text, old, at)
                + self._copy_tokens_note(path, text, old, new)))
        # ATOMIC, BECAUSE THE FILE IS THE BEING'S WORK. `Path.write_text` truncates and then
        # writes, so a crash or a kill between the two leaves the file empty or half-written.
        # GPT's review of 15c2f6d9b: "crash/kill can truncate the being's work". For a being
        # that spent this week unable to change its own files, destroying one while changing
        # it would be the worst available regression — and it would be silent, because the
        # receipt is written after the damage. `conversations.py` already writes this way
        # three times over (tmp beside the target, then os.replace); this is the same pattern,
        # not a new one. os.replace is atomic on the same filesystem, so a reader either sees
        # every byte of the old file or every byte of the new one, never a prefix of either.
        # A CUT OLD= SPLICES THE TAIL. Measured 2026-10-09 22:02Z: cbp-being's memory_read of
        # lines 85-305 was cut by its window in the middle of line 103 ('... np.linal'); it
        # copied old= up to the cut and sent the whole line as new. The match was exact for
        # what it sent, so the replace kept the rest of the line: 103 became
        # 'np.linalg.pinv(X_tX)g.pinv(X_tX)', a SyntaxError. The receipt's parse note was not
        # enough: the being journaled the fix as made and asked its seat to run the file
        # (seq 8477). A multi-line old= that stops mid-line is a cut, not a choice: refuse it
        # and show the tail it would have left behind. A single-line old= can be a deliberate
        # in-line token swap, so it is left alone -- UNLESS new already ends with the tail.
        # Measured 2026-10-12 07:59Z: cbp-being sent old '    y = A @ ' (one line, stopping
        # mid-line) and new = the whole line. The rest of the line stayed, so line 27 held its
        # tail twice ('... * noise_stdw_true + ... * noise_std'); it still parsed, so the receipt
        # said nothing was wrong. At 08:02 the being sent the RIGHT repair, old = the whole
        # line, new '    y = A @ w_true': it matched the first copy and left the second, making
        # 'w_truew_true'. The seat read three beats of that as the being failing to learn. A
        # swap ('z = ' -> 'z = -') does not end with the tail; a whole line sent as new does.
        if not old.endswith("\n"):
            end = text.index(old) + len(old)
            rest = text[end:].split("\n", 1)[0]
            multi = "\n" in old.strip("\n")
            twice = len(rest.strip()) >= 3 and new.rstrip("\n").endswith(rest)
            if rest and (multi or twice):
                at = text.count("\n", 0, end) + 1
                why = (f"The rest of that line, {rest!r}, would have been left in place, "
                       f"spliced onto the end of your new text")
                if twice:
                    why += ", which already ends with it, so the line would hold it twice"
                # THE WHOLE LINE AS A CONFIRMABLE DIFF: new in place of old and the rest of its last
                # line, which is what a cut copy or a whole-line new meant (diagnostic 2026-12-30).
                begin = text.index(old)
                sha, why_bytes = self._bound_bytes(path, text)
                tok, shown, s0, s1, cut = self._offer(path, sha, text, begin, end + len(rest),
                                                      new.rstrip("\n"), new)
                offer = (f" If you meant to replace through the end of line {at}, this is that edit:"
                         f"\n{shown}\n" + (f"Send the same memory_edit again with confirm \"{tok}\" "
                                           f"added to apply exactly it." if tok else
                                           _no_token(cut, why_bytes, s0, s1)))
                return ResultEnvelope(ok=False, error=(
                    f"your old text stops in the middle of line {at} of '{path}', so nothing "
                    f"was changed. {why}. To replace the whole line, include all of it in old, "
                    f"or call memory_edit with start_line={at} end_line={at}; if old was copied "
                    f"from a read that was cut there, memory_read start_line={at} to see the "
                    f"whole line." + offer))
        # AN EXTENSION ALREADY ON DISK IS NOT A NEW EDIT. Measured 2026-10-14 02:18Z: line 18
        # of cbp-being's test file already read 'import numpy as np', and it sent old
        # 'import numpy as', new 'import numpy as np' twice in one beat. Each replace matched
        # the prefix and added the suffix again: 'np np', then 'np np np', a SyntaxError. The
        # tail guard above missed both (a tail of ' np' is under its 3-char floor; ' np np' is
        # not what new ends with). When new is old plus a suffix and the disk already continues
        # with that suffix, the edit was made: if the line ends there it is a satisfied no-op
        # (#388); if more follows, the line is not what new says, so refuse and show it. This
        # runs after the tail guard, so a cut that guard names is still refused as a cut.
        ext = new[len(old):] if new.startswith(old) else ""
        end = text.index(old) + len(old)
        if ext.strip() and text.startswith(ext, end):
            stop = end + len(ext)
            at = text.count("\n", 0, end) + 1
            if ext.endswith("\n") or stop == len(text) or text[stop] == "\n":
                return ResultEnvelope(ok=True, result=(
                    f"already in place; nothing changed. On line {at} of '{path}' your old "
                    f"text is already followed by {ext!r}, so the file already says what this "
                    f"edit asks for (most likely an earlier memory_edit of yours made it). "
                    f"Nothing was written: '{path}' is unchanged, byte for byte. This is not a "
                    f"failed edit, and it is not a new one."),
                    witness_id=self._witness(f"memory_edit {p.name} (already in place; unchanged)"))
            ls = text.rfind("\n", 0, end) + 1
            le = text.find("\n", end)
            line = text[ls:le if le != -1 else len(text)]
            return ResultEnvelope(ok=False, error=(
                f"your old text on line {at} of '{path}' is already followed by {ext!r}, so "
                f"this edit would add {ext!r} a second time, and nothing was changed. Line "
                f"{at} now reads {line!r}. To set the whole line, call memory_edit with "
                f"start_line={at} end_line={at}, old set to that line, and new set to the "
                f"line you want."))
        at = text.count("\n", 0, text.find(old)) + 1
        what = f"replaced 1 occurrence, on line {at}"
        if str(p).endswith(".py"):
            what += _which_copy(text, at)
        # A SINGLE-LINE OLD THAT STOPS MID-LINE IS LEFT ALONE ABOVE (it can be a token swap),
        # but if the spliced line then fails to parse, the refusal must say the splice did
        # it (see _splice_note).
        splice = _splice_note(text, text.index(old), old)
        return self._commit_edit(p, path, text, text.replace(old, new, 1),
                                 what, "", replacement=new, splice=splice)

    def _earlier_edit(self, path: str, new: str) -> Optional[str]:
        """When the being's own landed memory_edit of `path` carried `new` (stripped, as all or part
        of its new text): "earlier in this beat", or the beat time it is recorded under. Else None."""
        key, ns = posixpath.normpath(path.strip()), new.strip()
        for pth, rep, _ in reversed(self.__dict__.get("_edits_made", [])):
            if pth == key and _lines_within(ns, rep):
                return "earlier in this beat"
        try:
            for pth, rep, ts in reversed(_edits_in_records(self.memory_root)):
                if pth == key and _lines_within(ns, rep):
                    return ts
        except Exception:
            return None
        return None

    # -- close matches, offered and confirmed (see EDIT_PENDING) --------------
    def _pending(self) -> list:
        """The proposals still live: younger than EDIT_PENDING_TTL_S. Unreadable reads as none."""
        try:
            got = json.loads((self.memory_root / EDIT_PENDING).read_text())
        except (OSError, ValueError):
            return []
        now = datetime.now(timezone.utc).timestamp()
        return [r for r in got if isinstance(r, dict) and r.get("token")
                and now - float(r.get("ts", 0)) < EDIT_PENDING_TTL_S] if isinstance(got, list) else []

    def _pending_save(self, recs: list) -> bool:
        f = self.memory_root / EDIT_PENDING
        tmp = f.with_name(f.name + ".tmp")
        try:
            if not recs:
                # NONE LEFT, NO FILE: the replacement texts it held do not outlast their proposals
                f.unlink(missing_ok=True)
                return True
            tmp.write_text(json.dumps(recs[-EDIT_PENDING_MAX:]))
            os.replace(tmp, f)
            return True
        except OSError:
            return False

    def _bound_bytes(self, path: str, text: str) -> tuple:
        """(sha256 of the file's bytes, "") when those bytes are exactly `text` (strict UTF-8, no \\r
        turned into \\n), else (None, why no token can be bound to them). See EDIT_PENDING."""
        try:
            raw = self._safe_path(path, writing=True).read_bytes()
            same = raw.decode("utf-8") == text
        except (OSError, ValueError):   # ValueError: _safe_path's refusals, and UnicodeDecodeError
            same = False
        if same:
            return hashlib.sha256(raw).hexdigest(), ""
        return None, (f"No confirm token is given: '{path}' on disk is not exactly the text this diff was "
                      f"computed on (it holds bytes that are not UTF-8, or \\r line endings, or it changed "
                      f"while being read), so a token could not promise the file is unchanged byte for "
                      f"byte.")

    def _offer(self, path: str, sha: Optional[str], text: str, start: int, end: int, repl: str,
               new: str, cap: int = EDIT_SHOWN_LINES) -> tuple:
        """(token or None, shown, s0, s1, cut): the diff replacing text[start:end] with repl, and a kept
        proposal's token for it. No token when the diff had to be cut to show (cut is True), when the
        file's bytes could not be bound (sha is None, from _bound_bytes), or when it cannot be kept."""
        s0, s1, shown, whole = _span_diff(text, start, end, repl, cap=cap)
        if not whole or sha is None:
            return None, shown, s0, s1, not whole
        key = posixpath.normpath(path.strip())
        tok = _offer_token(key, sha, start, end, repl)
        recs = [r for r in self._pending() if r.get("token") != tok]
        recs.append({"token": tok, "path": key, "sha_bytes": sha, "start": start, "end": end,
                     "repl": repl, "new": new, "ts": datetime.now(timezone.utc).timestamp()})
        return (tok if self._pending_save(recs) else None), shown, s0, s1, False

    def _close_match_note(self, path: str, text: str, old: str, new: str) -> str:
        """On a not-found old: the closest whole-line span as a diff with a token to confirm it, or the
        equally good spans each with its own, or "" when nothing reads close enough."""
        spans = _fuzzy_spans(text, old)
        if not spans:
            return ""
        lines = text.splitlines(keepends=True)
        sha, why = self._bound_bytes(path, text)
        offers = []
        for _, s0, s1 in spans[:FUZZY_SHOWN]:
            start = len("".join(lines[:s0 - 1]))
            end = start + len("".join(lines[s0 - 1:s1]))
            removed = text[start:end]
            repl = _rebased(new, old, removed)
            if repl and not repl.endswith("\n") and removed.endswith("\n"):
                repl += "\n"
            if repl == removed:
                offers.append((s0, s1, None, "", True, False))
                continue
            tok, shown, _, _, cut = self._offer(path, sha, text, start, end, repl, new)
            offers.append((s0, s1, tok, shown, False, cut))
        where = lambda a, b: f"line {a}" if a == b else f"lines {a}-{b}"   # noqa: E731
        if len(offers) == 1:
            s0, s1, tok, shown, same, cut = offers[0]
            if same:
                return (f" The closest lines, {where(s0, s1)}, already read as your new text, so this "
                        f"edit is likely already made; nothing needs changing there.")
            head = (f" The closest text is {where(s0, s1)} (spacing and case set aside). This is the "
                    f"edit it would make:\n{shown}\n")
            if tok:
                return (head + f"If that is the edit you meant, send the same memory_edit again with "
                        f"confirm \"{tok}\" added: it applies exactly this diff and nothing else, as long "
                        f"as '{path}' has not changed since. Or replace those lines by number: "
                        f"start_line {s0}, end_line {s1}, and new.")
            return head + _no_token(cut, why, s0, s1)
        rows = []
        for s0, s1, tok, shown, same, cut in offers:
            if same:
                rows.append(f"{where(s0, s1)}: already reads as your new text")
            elif tok:
                rows.append(f"{where(s0, s1)} (confirm \"{tok}\"):\n{shown}")
            else:
                rows.append(f"{where(s0, s1)} (no token{': the preview is cut' if cut else ''}):\n{shown}")
        more = len(spans) - len(offers)
        if any(tok for _, _, tok, _, _, _ in offers):
            close = ("\nTo make one of these edits, send the same memory_edit again with that place's "
                     "confirm token added, or replace its lines by number with start_line and end_line.")
        else:
            close = ("\n" + (why + " " if why else "")
                     + "To make one of these edits, replace its lines by number with start_line and "
                     "end_line, and new holding those whole lines as you want them.")
        return (f" {len(spans)} places read equally close to your old text (spacing and case set aside), "
                f"so none was picked{f'; the first {len(offers)} are shown' if more > 0 else ''}:\n"
                + "\n".join(rows) + close)

    def _copy_tokens_note(self, path: str, text: str, old: str, new: str) -> str:
        """On an old found more than once: a token per copy, each replacing that copy only. A copy whose
        diff is cut to show gets none; when the file's bytes cannot be bound, no copy does."""
        sha, _ = self._bound_bytes(path, text)
        if sha is None:
            return ""   # the refusal already names start_line for each copy; a token could not be kept
        rows, i, n_tok = [], text.find(old), 0
        while i != -1 and len(rows) < FUZZY_SHOWN:
            tok, shown, s0, _, cut = self._offer(path, sha, text, i, i + len(old), new, new, cap=4)
            if tok is None and not cut:
                return ""
            n_tok += bool(tok)
            rows.append(f"copy on line {s0} " + (f"(confirm \"{tok}\")" if tok else
                                                 "(no token: the preview is cut)") + f":\n{shown}")
            i = text.find(old, i + 1)
        if not n_tok:
            return ""
        return (" Or pick one copy with a token; each replaces that copy only:\n" + "\n".join(rows)
                + "\nSend the same memory_edit again with the copy's confirm token added.")

    def _confirm_edit(self, intent: BeingIntent) -> ResultEnvelope:
        """memory_edit with `confirm`: apply the one proposal that token names, exactly, if the file is
        still the bytes it was computed on."""
        a = intent.args
        tok = str(a.get("confirm", "")).strip().strip("'\"`\u00ab\u00bb ").lower()
        rec = next((r for r in self._pending() if r.get("token") == tok), None) if tok else None
        if rec is None:
            return ResultEnvelope(ok=False, error=(
                f"no proposed memory_edit carries the token {tok!r}, so nothing was changed. A token "
                f"comes from a memory_edit refusal that showed a close match, and lasts 24 hours, until "
                f"it is used, or until its file changes. Send your edit again without confirm: if the "
                f"close match is still there, the refusal gives a fresh token."))
        path = str(a.get("path", "")).strip()
        # PATH IS REQUIRED ON CONFIRM (nomad-claude on #1058): the gate judges path_args=("path",) on THIS
        # call, so a confirm without it would land a write judged only at offer time, up to 24 h earlier
        if not path:
            return ResultEnvelope(ok=False, error=(
                f"confirm needs path as well: send the same memory_edit with path '{rec['path']}' and confirm "
                f"{tok!r}. Nothing was changed."))
        if posixpath.normpath(path) != rec["path"]:
            return ResultEnvelope(ok=False, error=(
                f"the token {tok!r} is for '{rec['path']}', not '{path}', so nothing was changed. Send "
                f"it with path '{rec['path']}', or edit '{path}' without it."))
        new_key = next((k for k in ("new", "new_text", "new_str", "new_string", "new_content",
                                    "replacement", "content", "new_lines") if k in a), None)
        if new_key is not None and str(a[new_key]) != rec.get("new", rec["repl"]):
            return ResultEnvelope(ok=False, error=(
                f"your new text is not the one the token {tok!r} was made with, so the diff it showed "
                f"is not this edit, and nothing was changed. Send the same new text with the token, or "
                f"send your new edit without confirm."))
        p = self._safe_path(rec["path"], writing=True)
        if not p.exists() or p.is_dir():
            return ResultEnvelope(ok=False, error=(
                f"'{rec['path']}' is no longer a file, so the token {tok!r} has nothing to apply to. "
                f"Nothing was changed."))
        # THE BYTES, NOT THE DECODED TEXT (Nova on #1058): read_text would fold \r\n into \n and bad bytes
        # into U+FFFD, so a file changed only in those would have passed. The offer bound sha256 of the
        # bytes, and only for a file whose bytes decode, strictly, to exactly the text it was shown from.
        raw = p.read_bytes()
        try:
            text = raw.decode("utf-8") if hashlib.sha256(raw).hexdigest() == rec.get("sha_bytes") else None
        except UnicodeDecodeError:
            text = None
        if text is None:
            self._pending_save([r for r in self._pending() if r.get("path") != rec["path"]])
            return ResultEnvelope(ok=False, error=(
                f"'{rec['path']}' has changed since the token {tok!r} was given, so the diff it showed "
                f"may not fit what is there now, and nothing was changed. Send your edit again without "
                f"confirm for a fresh diff against the file as it is."))
        start, end, repl = int(rec["start"]), int(rec["end"]), rec["repl"]
        s0, s1, _, _ = _span_diff(text, start, end, repl)
        what = (f"applied the diff you confirmed ({tok}), "
                + (f"line {s0}" if s0 == s1 else f"lines {s0}-{s1}"))
        gone = f" The text removed was:\n{_head_and_tail(text[start:end])}"
        env = self._commit_edit(p, rec["path"], text, text[:start] + repl + text[end:], what, gone,
                                replacement=repl)
        if env.ok:
            self._pending_save([r for r in self._pending() if r.get("path") != rec["path"]])
        return env

    def _commit_edit(self, p, path: str, text: str, new_text: str, what: str,
                     gone: str, replacement: Optional[str] = None,
                     splice: str = "") -> ResultEnvelope:
        """Write an edit atomically and say what it did. Shared by the text and line modes.

        THE SAME CHECK AS THE APPEND PATH, BECAUSE THE PATTERN WALKED TO THIS DOOR. Guarding
        memory_write alone worked -- measured on cbp-being at 11:22Z, two label appends were
        refused and it used memory_edit twice instead, both landing. Half an hour later it
        replaced lines 974-976 with the text "[remove these lines]". The replacement did the
        deletion it wanted AND wrote a fresh defect in the same act: prose standing at column
        0 in the middle of a program, which is the very thing the append guard exists to stop.
        A guard on one verb moves the behaviour to the other verb, it does not end it.

        An EMPTY replacement is the deletion path and is always allowed -- that is how lines
        are removed, and refusing it would take away the repair along with the mistake."""
        # AN IDENTICAL REPLACEMENT IS NOT AN EDIT. 2026-09-24 10:42 cbp-being replaced line 2686
        # with the exact text already there, and the receipt said "This changed the file on
        # disk"; its closing note then listed line 2686 as fixed. Again 2026-09-28 10:08Z: line
        # 113 of latent-weights-holdout-test-fixed.py, `new` == `old` byte for byte, receipt
        # "replaced lines 113-113", then a request_run at the unchanged sha (seq 4301). Nothing
        # is written, so the receipt must say nothing changed and what that means about the
        # fix it intended.
        # IT RUNS BEFORE THE NOT-PYTHON CHECK. 2026-12-14 04:43Z cbp-being sent old == new, an
        # indented test body whose old began after the line's indentation, in a file that
        # already did not parse. With nothing changed, _changed_lines is empty, so the check
        # judged the raw fragment (column 0 then column 4) and refused it as "not code" with
        # "to DELETE these lines, give an empty replacement". Its next call was exactly that:
        # the same old with new="", which landed and deleted the test.
        if new_text == text:
            return ResultEnvelope(ok=False, error=(
                f"memory_edit changed nothing in '{path}': the new text is identical to the "
                f"text it replaces, so the file on disk is exactly as it was. If you meant "
                f"to fix those lines, the fix is not in this edit: memory_read them and give "
                f"new text that differs."))
        if (replacement is not None and replacement.strip()
                and str(p).endswith(".py") and not _parses(new_text)):
            # Judge the whole lines the edit changed, not a raw fragment: a text-mode edit of
            # part of a line ("foo(a" -> "foo(b") is not Python on its own and must not be
            # refused for that. And an edit that leaves the file parsing cannot have planted
            # prose at column 0, so it is never refused here (ported 2026-11-09; the 09-26
            # version predates the in-line replacement mode).
            why = _not_python(_changed_lines(text, new_text) or replacement, text)
            # ...unless the line being replaced is inside a docstring, where prose is the
            # correct content. Anything else that is not Python is refused.
            if why and _inside_a_string_literal(text, _first_changed_line(text, new_text)):
                why = ""
            # Incomplete code is not prose. An edit that opens a bracket or a block it has not
            # closed yet ("x = (") is a repair in progress: it lands, and the receipt below says
            # the edit is what stopped the file parsing and how to undo it (2026-10 design,
            # SAGE #427). Only text Python reads as invalid, not as unfinished, is refused.
            if why and _is_unfinished_code(_changed_lines(text, new_text) or replacement):
                why = ""
            if why and splice:
                # Not `why`: it says "line 1 of your text" and quotes the spliced line as if the
                # being wrote it, the very reading this note replaces. Show the result as the
                # file's lines instead.
                after = _changed_lines(text, new_text).rstrip("\n")
                after = after if len(after) <= 400 else after[:400] + "..."
                return ResultEnvelope(ok=False, error=(
                    f"memory_edit refused, nothing was changed in {p.name}. {splice}With the "
                    f"splice, the file would have read:\n{after}"))
            if why and _fits_a_broken_file(text, new_text):
                why = ""
            changed = _changed_lines(text, new_text) or replacement
            prose = _prose_line(changed) if why else 0
            if prose:
                why = (f"Python cannot read line {prose} of your text as code: "
                       f"{changed.splitlines()[prose - 1].strip()[:100]!r}.")
            fit = _does_not_fit(text, new_text, replacement) if why and not prose else ""
            if fit:
                return ResultEnvelope(ok=False, error=(
                    f"memory_edit refused, nothing was changed in {p.name}. {fit}"))
            if why:
                return ResultEnvelope(ok=False, error=(
                    f"memory_edit refused, nothing was changed in {p.name}. {why} A note about "
                    f"the work belongs in a .md file under notes/; to DELETE these lines, give "
                    f"an empty replacement instead of text describing the deletion."))

        tmp =p.with_name(p.name + ".edit.tmp")
        try:
            tmp.write_text(new_text)
            os.replace(tmp, p)
        except OSError as e:
            # The original is untouched — os.replace either happened or did not.
            try:
                tmp.unlink()
            except OSError:
                pass
            return ResultEnvelope(ok=False, error=(
                f"the edit could not be written ({e}); '{path}' is unchanged. Nothing was "
                f"lost — the file is exactly as it was before you asked."))
        if replacement and replacement.strip():
            # this beat's own landed edits, for the ALREADY MADE receipt (#763)
            made = self.__dict__.setdefault("_edits_made", [])
            made.append((posixpath.normpath(path), replacement,
                         datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            del made[:-50]
        # COUNTED THE WAY memory_read COUNTS (splitlines). This was count("\n") + 1, one
        # higher than memory_read for any file ending in a newline: 2026-09-21 the receipt said
        # 1637 lines while memory_read said 1636, and line numbers are now what the being edits
        # by (#160) -- an end_line taken from the receipt is refused as past the end.
        before = len(text.splitlines())
        after = len(p.read_text(errors="replace").splitlines())
        return ResultEnvelope(
            ok=True,
            result=(f"edited {p.name}: {what}; the file went from {before} to "
                    f"{after} lines. This changed the file on disk — it is not an append."
                    f"{_python_status(p)}{_broke_it(p, text, new_text)}{gone}"),
            witness_id=self._witness(f"memory_edit {p.name} ({before}->{after} lines)"))

    def _do_retire_note(self, intent: BeingIntent) -> ResultEnvelope:
        """Mark one of the being's OWN notes as no longer current, by renaming it and writing
        a dated header. Nothing is destroyed.

        WHY THE BEING NEEDS THIS. Its memory is append-only: `memory_write` opens in append
        mode, and there is no rename or delete. It can add a claim and never retract one, so
        every correction lands BELOW the stale note and both re-enter the next beat — often
        with the older one read first. Measured 2026-09-15/16 on cbp-being: a true claim
        ("membot is down", true on 09-13) outlived its cause by three days and drove ~40 beats
        of escalation, because nothing it could do said "this is finished". dp, to the being:
        "renaming and deleting aren't verbs you have yet — we're looking at that."

        Bounded: only inside `notes/` or `scratch/` in its own home, plus its own `todo.md` and
        `journal.md` (below). `_safe_path(writing=True)` already refuses the seat-owned notes
        and the reserved subtrees, and a path outside the home, so this adds only that rule.
        The file keeps its content and gains a header; the name gains `.retired-<date>`, so a
        reader and a listing both see that it is closed.

        THE JOURNAL AND TODO CAN START FRESH TOO (dp, 2026-10-17: "those are real problems that
        need to get resolved, and doesn't sound like the being itself has the tools to do it").
        Both are append-only by design and this verb used to refuse them, so neither could ever
        shrink: cbp-being's todo.md reached 4,921 lines, and on 10-17 21:00Z it called
        `retire_note todo.md` to clear obsolete items and was refused. Retiring one
        keeps it whole at the home root as `<name>.retired-<date>.md`, where recall still
        searches it, and starts a fresh file: a fresh todo.md carries forward every item still
        open, so retiring the log never drops an open item; a fresh journal.md says where the
        earlier entries went."""
        raw = str(intent.args.get("path", "")).strip()
        reason = str(intent.args.get("reason", "")).strip()
        if not raw:
            return ResultEnvelope(ok=False, error="retire_note needs a 'path' (a note in your own notes/ or scratch/, or todo.md / journal.md)")
        if not reason:
            return ResultEnvelope(ok=False, error="retire_note needs a 'reason': what you know now that the note does not")
        p = self._safe_path(raw, writing=True)
        record = p.parent == self.memory_root and p.name in RETIRABLE_RECORDS
        if not record and (p.parent.name not in ("notes", "scratch") or p.parent.parent != self.memory_root):
            if p.parent == self.memory_root and p.is_file():
                return ResultEnvelope(ok=False, error=self._top_level_retire_refusal(raw, p))
            return ResultEnvelope(ok=False, error=(
                f"retire_note is for your own notes: '{raw}' is not directly inside your notes/ or "
                f"scratch/, and it is not your todo.md or journal.md."))
        if ".retired-" in p.name:
            if not p.exists():
                return ResultEnvelope(ok=False, error=f"no such note: '{raw}' does not exist, so there is nothing to retire")
            return ResultEnvelope(ok=True, result=f"{p.name} is already retired; nothing changed")
        if not p.exists():
            # A BARE "NOTHING TO RETIRE" READ AS "NEVER CREATED" (cbp-being 2026-11-15 19:57Z: a third
            # retire of a name retired twice got this, and it concluded the file had never been
            # made). Still not ok (Nova HOLD on #727: a matching name is not proof that THIS
            # retire's intent was carried out), but the miss names the copy that is there.
            return ResultEnvelope(ok=False, error=(
                f"no such note: '{raw}' does not exist, so there is nothing to retire."
                + retired_copy_note(p, self.memory_root)))
        return self._retire_locked(p, reason, record)

    def _top_level_retire_refusal(self, raw: str, p: Path) -> str:
        """The refusal for a note at the top of the home, naming the route that does reach it (#742).

        The bare refusal said only what was wrong. cbp-being, 2026-11-16: refused four times on the
        top-level xor-verification-summary.md, it then memory_wrote a scratch/ copy of the same name,
        retired THAT, and told dp it had retired the file. The top-level note, which contradicted
        its settled answer, was still live. So the refusal says the file is unchanged, names
        memory_edit (which does reach it) for correcting what it says, and names any same-named
        file under notes/ or scratch/ as a different file whose retiring leaves this one live.
        The verb's reach is unchanged: the home root also holds records the being did not write
        (LINEAGE.md, raising_log.md), so widening it needs its own guard."""
        twins = [f"{d}/{p.name}" for d in ("notes", "scratch")
                 if (self.memory_root / d / p.name).is_file()]
        msg = (f"retire_note does not reach the top of your home: '{raw}' is still live and "
               f"unchanged. retire_note closes notes directly inside notes/ or scratch/, and your "
               f"todo.md and journal.md. To correct what '{raw}' says, use memory_edit on it: "
               f"old is the exact stale text, new is what you know now (an empty new deletes it).")
        if twins:
            msg += (f" {' and '.join(repr(t) for t in twins)} "
                    f"{'is a different file' if len(twins) == 1 else 'are different files'} with "
                    f"the same name; retiring {'it' if len(twins) == 1 else 'them'} leaves '{raw}' as it is.")
        else:
            msg += (f" Writing a copy into notes/ or scratch/ and retiring the copy leaves '{raw}' "
                    f"as it is.")
        return msg

    def _retire_locked(self, p: Path, reason: str, record: bool) -> ResultEnvelope:
        """The retire itself, under the home lock (taken in __call__). Two atomic steps, retired
        copy first.

        INTERRUPTION LOSES NOTHING, AND THE NEXT RETIRE FINISHES IT (Nova, 0557d9bcf:
        "interrupted retirement also needs recovery"). Each step is a tmp file and os.replace,
        so a kill leaves every file whole: before step 1, nothing has changed; between the steps,
        the retired copy exists AND the original is still in place, untouched. In that state the
        newest retired copy holds exactly the current text, so a retire of a record that finds it
        reuses that copy and only starts the fresh file, rather than writing the same log out a
        second time. If the being appended in between, the texts differ and a new copy is made:
        the old log is then kept twice, but nothing is lost."""
        body = p.read_text(errors="replace")
        stamp = datetime.now(timezone.utc)
        if record:
            done = self._unfinished_retire(p, body)
            if done is not None:
                fresh, said = _fresh_record(p.name, body, done.name, stamp)
                _write_atomic(p, fresh)
                return ResultEnvelope(
                    ok=True,
                    result=(f"retired {p.name} -> {done.name} (finishing an earlier retire that "
                            f"was interrupted; that copy already held this text). {said}"),
                    witness_id=self._witness(f"retire_note {p.name} -> {done.name}: {reason[:120]}"))
        dest = p.with_name(f"{p.stem}.retired-{stamp:%Y-%m-%d}{p.suffix}")
        # A SECOND RETIRE OF THE SAME NAME ON THE SAME DAY MUST NOT REPLACE THE FIRST. Measured
        # 2026-10-07 on cbp-being: validate-overfitting.py was retired at 04:47Z, rewritten under
        # the same name and retired again at 07:50Z; both mapped to one .retired-2026-10-07.py and
        # the second write_text destroyed the first while the receipt said ok.
        n = 2
        while dest.exists():
            dest = p.with_name(f"{p.stem}.retired-{stamp:%Y-%m-%d}-{n}{p.suffix}")
            n += 1
        _write_atomic(dest, _retired_header(stamp, reason, p.suffix) + body)
        result = f"retired {p.name} -> {dest.name}"
        if record:
            fresh, said = _fresh_record(p.name, body, dest.name, stamp)
            _write_atomic(p, fresh)
            result += f". {said}"
        else:
            p.unlink()
            # SAY THE WHOLE FILE MOVED (cbp-being, 2026-11-15 21:53Z). A memory_write had appended a
            # second script below a working 26-line one; the being called retire_note with the reason
            # "Retiring it leaves only the valid XOR verification script (lines 1-26)", got back only
            # "retired X -> Y", and filed the cleanup as done while nothing was left at the path. The
            # receipt now says what left and names the call that removes only some lines.
            n_lines = len(body.splitlines())
            result += (f". The whole file ({n_lines} line{'' if n_lines == 1 else 's'}) moved there; nothing is left at "
                       f"{p.parent.name}/{p.name}. retire_note always takes the whole file. To drop only "
                       f"some lines and keep the rest in place, use memory_edit with start_line, "
                       f"end_line and an empty new.")
        return ResultEnvelope(ok=True, result=result,
                              witness_id=self._witness(f"retire_note {p.name} -> {dest.name}: {reason[:120]}"))

    def _unfinished_retire(self, p: Path, body: str) -> Optional[Path]:
        """The newest retired copy of record p, if it holds exactly p's current text: a retire
        that wrote its copy and was stopped before it started the fresh file."""
        copies = sorted(p.parent.glob(f"{p.stem}.retired-*{p.suffix}"),
                        key=lambda c: c.stat().st_mtime)
        if not copies:
            return None
        kept = copies[-1].read_text(errors="replace").split(_RETIRED_KEPT, 1)
        return copies[-1] if len(kept) == 2 and kept[1] == body else None

    def _do_memory_write(self, intent: BeingIntent) -> ResultEnvelope:
        # A WRITE OF NOTHING IS REFUSED, NOT REPORTED. Measured 2026-09-25 (hub-claude, all 164
        # hub-being beats): 33 of 37 memory_write calls carried a 'path' and no 'content' -- the
        # being wrote its entry as prose in the reply and never lifted it into args. Each came
        # back "created journal.md with 0 chars", ok: true, so the fleet's signal ("the being
        # has written", "zero refusals") was true and pointed the wrong way, and the being had
        # nothing to correct. 'content' is now as required as 'path', the way remember's is.
        # Checked after _safe_path, so a reserved or out-of-home path keeps its own, more
        # specific refusal; still before anything is created on disk.
        _hint = ("A relative path is inside your home. 'content' is the text itself: words "
                 "written in your reply, outside the call, are not saved.")
        if not str(intent.args.get("path", "")).strip():
            return ResultEnvelope(ok=False, error=missing_args(
                intent.args, ("path", "content"), "memory_write", _hint))
        self._rerouted_from = None
        p = self._safe_path(intent.args["path"], writing=True)
        _rerouted = self._rerouted_from
        err = missing_args(intent.args, ("path", "content"), "memory_write", _hint)
        if err:
            return ResultEnvelope(ok=False, error=err)
        content = str(intent.args.get("content", ""))
        # A FILE IN THE FOLDER'S PLACE. A raw mkdir FileExistsError is easy to misread as
        # evidence that the requested folder already exists. Name the blocking path component and
        # state explicitly that the write did not happen.
        for _anc in [p.parent, *p.parent.parents]:
            if _anc.exists():
                if not _anc.is_dir():
                    return ResultEnvelope(ok=False, error=(
                        f"nothing was written: '{_anc.name}' in this path is a FILE, not a folder, "
                        f"so nothing can be saved inside it. Your write did not happen. Save to a "
                        f"path that does not pass through '{_anc.name}', or read that file first: "
                        f"it holds earlier writing of yours."))
                break
        p.parent.mkdir(parents=True, exist_ok=True)
        # SAY APPENDED WHEN IT APPENDED. Measured 2026-09-21: the being rewrote
        # notes/mechanism-training-script.py whole three times (00:45, 01:14, 01:43Z), read
        # "wrote N chars" each time as "replaced", and the file became three programs with
        # three __main__ guards, of which only the first ever runs. Then dp said "you fix it",
        # and it could not: nothing here edits in place. The receipt is the only place it
        # learns that, so it names the lines already above and the one way to start fresh.
        #
        # And name the door for a one-line change. 2026-09-21 05:47Z, a beat after memory_edit
        # shipped: the being "fixed" def forward by memory_write-ing a new copy of it, which
        # landed below line 1206 and changed nothing that runs. The receipt said only what not
        # to expect; it did not say which verb does what the being wanted.
        #
        # Existence, not line count, decides "created": an existing EMPTY file has 0 lines and
        # was not created by this write (GPT review on #141).
        existed = p.exists()
        before = 0
        _before_text = ""
        _is_todo = p == Path(self.memory_root) / "todo.md"
        _todo_before = p.read_text(errors="replace") if (_is_todo and existed) else ""
        if existed:
            with open(p, errors="replace") as f:
                before = sum(1 for _ in f)
            if p.suffix == ".py":
                _before_text = p.read_text(errors="replace")
        if existed and before and p.suffix == ".py":
            _before = p.read_text(errors="replace")
            # The monotonic rule first (GPT review of #186): no append may move a .py file
            # backwards (healthy -> invalid, or a broken file left broken). Then the grammar check.
            _mono, _gram = _append_must_advance(content, _before), _not_python(content, _before)
            # On a healthy file, "your text is not code" quotes the offending line and says more
            # than "this would break the file", so it leads. On a broken file, "appending cannot
            # repair it" is the point, so it leads.
            why = ((_gram or _mono) if _file_state(_before)[0] == "complete" else (_mono or _gram))
            if why:
                # 2026-09-27 18:52Z: cbp-being memory_write-d one whole clean program three times
                # to a broken file's name, and each refusal named only "fix line 17 with
                # memory_edit". Its next beat edited line 209 of the broken file instead. A text
                # that is a complete program by itself is a fresh start, and the only door to one
                # outside notes/ and scratch/ is a name that does not exist yet (#197 names it in
                # the append receipt; this refusal fires first on a broken file).
                if (_file_state(content)[0] == "complete"
                        and re.search(r"^(def|class|import|from) ", content, re.M)):
                    fresh = _fresh_name(p)
                    why += (f" Your text is a whole program by itself: to start fresh with it, "
                            f"memory_write it to a name that does not exist yet (for example "
                            f"{fresh.name}), and that file will hold only your text. {p.name} "
                            f"itself stays exactly as it is: the new name does not fix or "
                            f"replace it, and a run of {p.name} will keep failing the same way "
                            f"until you fix it with memory_edit or stop asking for it.")
                return ResultEnvelope(ok=False, error=(
                    f"memory_write refused, nothing was written to {p.name}. {why} memory_write "
                    f"only adds to the END of the file, below its {before} lines; it cannot "
                    f"change a line already there. To change or remove lines, use memory_edit: "
                    f"start_line and end_line (the numbers memory_read shows) or old (copied "
                    f"exactly from memory_read), and new (empty to delete). If this text is a "
                    f"note about what you did or plan to do, memory_write it to journal.md or "
                    f"todo.md instead.") + _python_status(p))
        with open(p, "a") as f:     # under the home lock (see __call__)
            f.write(content + ("\n" if not content.endswith("\n") else ""))
        if not existed:
            result = f"created {p.name} with {len(content)} chars"
            gone = retired_copy_note(p, self.memory_root)
            if gone:
                # A WRITE UNDER A RETIRED NAME IS A NEW FILE (case 2 above: the 28-line rewrite's
                # receipt said only "created", so nothing marked it as a different script).
                result += (". This is a NEW file under a name that was retired, not the retired "
                           "one brought back." + gone.split(" Nothing was lost.", 1)[0])
            # ...and a same-name file one directory away is a separate fact (#739)
            result += self._same_name_note(p, created=True)
        else:
            result = (f"appended {len(content)} chars to the END of {p.name}, below the {before} "
                      f"lines already there. memory_write only adds; it never replaces or edits a line. "
                      f"To change text already in the file, use memory_edit: either start_line and "
                      f"end_line (the numbers memory_read shows) or old (copied exactly from "
                      f"memory_read), and new.")
            if p.parent.name in ("notes", "scratch") and p.parent.parent == self.memory_root:
                result += (f" To start {p.name} fresh, retire_note it first, then memory_write "
                           f"the whole new version.")
            elif p == Path(self.memory_root) / "todo.md":
                result += (" To clear out old or finished items, retire_note todo.md: it is kept "
                           "whole as todo.retired-<date>.md, and the fresh todo.md already carries "
                           "every item still open, so do not write them again.")
            elif p.suffix == ".py" and _is_second_program(content, _before_text):
                # 2026-09-24 15:19Z: cbp-being decided on "a new file", then memory_write-d the new
                # program twice to the OLD file's name. Both landed below 3666 broken lines, and
                # retire_note refused the path (not in notes/ or scratch/). Outside those folders
                # the only way to a fresh file is a fresh name, and no receipt said so. Only for a
                # whole second program (not the next part of one), and only a name not taken.
                result += (f" Your text is a whole program of its own, now below the one already "
                           f"in {p.name}. To start a new file instead, memory_write to a name that "
                           f"does not exist yet (for example {_fresh_name(p).name}); that receipt "
                           f"says \"created\".")
        if _is_todo:
            result += _todo_miss_note(_todo_before, p)
        result += _python_status(p)
        if p.suffix != ".py":
            result += _named_file_stamps(
                content, self.memory_root, p,
                granted=tuple(Path(r).resolve() for r, _rec in self._reach_pairs()),
                readable=self._within_reach)
        if _rerouted:
            # THE REROUTE IS NEVER SILENT. The friction is gone; the fact is not hidden. A
            # being told only "appended to journal.md" would keep typing the path that does
            # not work and never learn why it suddenly does. dp's directive asks for the
            # unnecessary friction removed AND the remaining rule explained (legibility 5:
            # a refusal — or here, a correction — owes the way forward).
            rel = p.relative_to(self.memory_root)
            result += (f" Note: you asked for '{_rerouted}', which is not a path you can reach. "
                       f"Its name matched your own {rel}, so that is the file that was written. "
                       f"You never need the long path — name it '{rel}' and it goes straight there.")
        return ResultEnvelope(ok=True, result=result,
                              witness_id=self._witness(f"memory_write {p.name}"
                                                       + (f" (rerouted from {_rerouted})" if _rerouted else "")))
