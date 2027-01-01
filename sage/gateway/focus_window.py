# SPDX-License-Identifier: AGPL-3.0-or-later
"""FOCUS-FIRST WINDOW: a block is shown because a condition holds on this beat.

Opt-in per instance (RESEARCH_GENERALIZATION_RULE): instance.json `"focus_window": true`. Absent or anything
else, nothing here runs and the beat's prompts are what they were.

WHY. Each block of the beat's prompt was added for one measured failure, and none of them says when it is no
longer needed, so the window only grew. Replayed on a synthetic home, a being that has written nothing yet is
handed about 41,000 characters at an 8k window and its first step is refused. Trimming a being's own notes cannot
fix that. This asks one question of every block instead: does something on THIS beat need it? If so it is shown
whole. If not it is at most one line saying where it is and what opens it.

HOW. `plan()` finds what the beat is about (a turn waiting on the being; failing that, what it said it wanted;
failing that, its newest open item) and decides each block against that. `Plan.compose()` turns the decisions into
the explore seed and the posture turn. The heartbeat keeps its own preflight: nothing here trims to fit, and a
window that is still too large is refused and recorded exactly as before.

THREE RULES THE CODE KEEPS
- DOUBT SHOWS THE BLOCK. A condition that raises, or a file that cannot be read, counts as the condition holding.
  The record says so (`error`).
- SHOWN MEANS SENT. What is remembered as "supplied whole" (the posture, letters, rulings, mail) is written only
  after a prompt carrying it reached the model, and a conversation turn this window did not show is not marked
  seen.
- SAME TEXT MEANS THE SAME WHOLE TEXT. "Unchanged" is decided on a digest of the complete text, never a prefix.

THE BLOCK CONTRACT is the raising composer's (sage/context/mrh/base.py MRHBlock): `render` is the full form,
`summarize` and `minimal` the one-line form, and population (I/O) happens before rendering. Two things differ. A
block here may be absent, where that composer never omits; and the form is picked by a condition rather than by
priority under a budget, so its MRHContext (seven fixed slots, one budget) is not used.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from sage.context.mrh.base import MRHBlock

#: The record's field, and the instance.json key (heartbeat.focus_window_on).
MODE_KEY = "focus_window"

#: Kept in the being's home by the harness. The being reads the first two and writes none
#: (reference_f1a.FOCUS_OWNED).
POSTURE_COPY = "standing_posture.md"
DIGEST_COPY = "fleet_digest.md"
SEEN_FILE = ".focus_seen.json"

FULL, LINE, ABSENT = "full", "line", "absent"
#: Where a block goes, in the order it is sent. "posture_turn" is the act-first second turn.
SLOTS = ("system", "top", "measured", "index", "now", "recall", "waiting", "ask", "posture_turn")
INDEX_HEAD = "## Where things are (nothing here is loaded until you open it)"
NOW_HEAD = "## Now"

TODO_SHOWN = 3
TODO_ITEM_CHARS = 90
WANT_CHARS = 240
SETTLED_SHOWN = 2
SETTLED_LINE_CHARS = 120
SETTLED_CLOSE = 3
SKILLS_SHOWN = 3
CONVERSATIONS_SHOWN = 6
UNSEEN_SHOWN = 5             # other people's unseen turns shown beside the selected one, per beat
WAITING_CHARS = 6000         # of the waiting turn, and of those others together; one longer turn is cut, and says so
FALLBACK_CHARS = 700         # per turn, when which turn is waiting can't be told
INBOX_SHOWN = 8              # render_inbox's own limit
ASKS_WINDOW_S = 6 * 3600     # the window the ask limit counts in
WINDOW_TIGHT = 0.9


# ---------------------------------------------------------------- the block

@dataclass
class Block(MRHBlock):
    """One slot of the window, populated by `_block` and then pure text."""
    name: str = ""
    slot: str = "measured"
    full: str = ""
    line: str = ""
    form: str = ABSENT
    why: str = ""
    error: Optional[str] = None
    opens: List[Tuple[str, Dict[str, Any]]] = field(default_factory=list)   # what the line names: (verb, args)
    seen: Dict[str, Any] = field(default_factory=dict)        # what to remember once this has been delivered

    def render(self, budget_tokens: int = 0) -> str:
        return self.full

    def summarize(self, budget_tokens: int = 0) -> str:
        return self.line

    def minimal(self) -> str:
        return self.line

    def text(self) -> str:
        return {FULL: self.render, LINE: self.minimal}.get(self.form, lambda: "")()

    def record(self) -> Dict[str, Any]:
        """Names and counts only: never a word of what was shown."""
        out = {"name": self.name, "slot": self.slot, "form": self.form, "why": self.why, "chars": len(self.text())}
        if self.error:
            out["error"] = self.error
        if self.form == LINE and self.opens:
            out["opens"] = [f"{v} {a['path']}" if a.get("path") else v for v, a in self.opens]
        return out


def _block(name: str, slot: str, when: Callable[[], Any], full: Callable[[], str],
           line: Optional[Callable[[], Any]] = None, seen: Optional[Callable[[], dict]] = None) -> Block:
    """Decide and populate one block. `when` returns the reason it is shown whole, or a falsy value. `line` returns
    the one-line form, or (line, [(verb, args)]) when the line names something to open."""
    b = Block(name=name, kind=name, slot=slot)
    try:
        why = when()
    except Exception as e:
        b.error = type(e).__name__
        why = "the condition could not be read, so it is shown"
    if why:
        # What to remember is read BEFORE the text: a file rewritten between the two is then shown again, never
        # remembered unshown. And a block that failed in any way is not remembered: its text may be the failure.
        # A failure to read what to remember is not a failure to read the text: the text is still shown.
        remember = {}
        try:
            remember = (seen() or {}) if seen else {}
        except Exception as e:
            b.error = type(e).__name__
        try:
            b.full = (full() or "").strip("\n")
        except Exception as e:
            b.error = type(e).__name__
            b.full = f"({name.replace('_', ' ')}: could not be read this beat: {b.error})"
        if b.full:
            b.form, b.why, b.seen = FULL, str(why), {} if b.error else remember
            return b
    try:
        got = line() if line else ""
        b.line, b.opens = got if isinstance(got, tuple) else (got or "", [])
    except Exception as e:
        b.error = type(e).__name__
        b.line = f"- {name.replace('_', ' ')}: could not be read this beat ({b.error})."
    b.form = LINE if b.line else ABSENT
    b.why = "condition held, nothing to show" if why else "condition not met"
    return b


def _always(name: str, slot: str, text: str) -> Block:
    return _block(name, slot, lambda: "always", lambda: text)


# ---------------------------------------------------------------- what was supplied, and when

def sha(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8", "surrogateescape")).hexdigest()


def read_seen(instance) -> Tuple[dict, bool]:
    """(record, readable). A missing record is readable and empty: nothing has been supplied yet."""
    try:
        d = json.loads((Path(instance) / SEEN_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, True
    except (OSError, ValueError):
        return {}, False
    return (d, True) if isinstance(d, dict) else ({}, False)


def write_seen(instance, rec: dict) -> bool:
    p = Path(instance) / SEEN_FILE
    tmp = p.with_name(SEEN_FILE + ".tmp")
    try:
        tmp.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, p)
        return True
    except OSError:
        return False


def due(seen: dict, readable: bool, key: str, text: str, day: str, daily: bool = True) -> str:
    """Why `text` is supplied whole this beat, or "" when it was already, unchanged (and, if `daily`, today)."""
    if not readable:
        return "the record of what was supplied could not be read"
    was = (seen.get("whole") or {}).get(key)
    if not isinstance(was, dict) or not was.get("sha"):
        return "not supplied whole yet"
    if was["sha"] != sha(text):
        return "changed since it was supplied whole"
    return "first beat of the UTC day" if daily and was.get("day") != day else ""


def pages(text: str, cap: int) -> List[str]:
    """`text` in parts of at most `cap` characters, cut at line ends where a line fits. ''.join(pages) == text."""
    out: List[str] = []
    for ln in text.splitlines(keepends=True):
        for piece in (ln[i:i + cap] for i in range(0, len(ln), cap)):
            if out and len(out[-1]) + len(piece) <= cap:
                out[-1] += piece
            else:
                out.append(piece)
    return out


def keep_copy(instance, name: str, text: str, seen: dict) -> bool:
    """Keep `name` in the home holding exactly `text`. True when it does. A file there that the harness did not
    write (its whole text is not what the record says was last written) is left alone, and the answer is False:
    then no line may name it."""
    p, copies = Path(instance) / name, seen.setdefault("copies", {})
    try:
        if p.is_symlink() or (p.exists() and not p.is_file()):
            return False
        there = p.read_text(encoding="utf-8", errors="surrogateescape") if p.exists() else None
        if there == text:
            return True
        if there is not None and sha(there) not in (copies.get(name) or []):
            return False
        # Both texts are recorded before the file changes, so a stop at any point leaves a file the record knows.
        copies[name] = ([sha(there)] if there is not None else []) + [sha(text)]
        if not write_seen(instance, seen):
            return False
        tmp = p.with_name(name + ".tmp")
        tmp.write_text(text, encoding="utf-8", errors="surrogateescape")
        os.replace(tmp, p)
        return p.read_text(encoding="utf-8", errors="surrogateescape") == text
    except (OSError, UnicodeError):
        return False


# ---------------------------------------------------------------- inputs

@dataclass
class Sources:
    """What the heartbeat has already measured this beat. `hb` is the running heartbeat module."""
    hb: Any
    instance: Path
    member: str
    name: str
    machine: str
    model: str
    num_ctx: Any
    cfg: dict
    act_first: bool
    now: datetime
    last: dict
    claimed: list
    posture: str
    museum: str
    tools: list
    body: dict
    clock: dict
    harness: dict
    services: str
    entrusted: str
    scope: str
    scope_snap: Any
    scope_record: dict
    appeals: str
    appeals_record: dict
    notices: list
    inbox_error: Optional[str]
    replies: str
    recall: str
    recall_keyed: bool
    digest: str
    session: str
    session_number: Any
    presence: str


def _cut(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def _indent(text: str) -> str:
    """Someone's words, verbatim, set off so their own headings and bullets cannot read as the harness's."""
    return "\n".join("    " + ln for ln in str(text or "").strip().splitlines())


def _file(instance: Path, rel: str) -> bool:
    try:
        return (Path(instance) / rel).is_file() and (Path(instance) / rel).stat().st_size > 0
    except OSError:
        return False


def _count(d: Path) -> Tuple[int, str]:
    """(entries, newest entry's name) of a home directory; (0, "") when it is not there."""
    if not d.is_dir():
        return 0, ""
    xs = [x for x in d.iterdir() if not x.name.startswith(".")]

    def mt(x):
        try:
            return x.stat().st_mtime
        except OSError:
            return 0.0
    return len(xs), (max(xs, key=mt).name if xs else "")


def _last_trace(last: dict) -> list:
    """Every recorded act of the last beat, in order."""
    return [t for ph in ("explore", "posture", "reflect", "answer", "act_after_answer")
            for t in (((last or {}).get(ph) or {}).get("trace") or []) if isinstance(t, dict)]


def _epoch(ts) -> float:
    return datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


# ---------------------------------------------------------------- the plan

class Plan:
    """One beat's decisions: the blocks, what the beat is about, and what may be marked as shown afterwards."""

    def __init__(self, s: Sources):
        self.s = s
        self.day = f"{s.now:%Y-%m-%d}"
        self.seen, self.readable = read_seen(s.instance)
        self.focus: Dict[str, Any] = {"kind": "none"}
        self.shown_upto: Dict[str, int] = {}
        self.owed: Optional[Tuple[list, list]] = None   # unseen turns: all of them, and those left out this beat
        self.inbox_shown: List[Any] = []
        self.services: Dict[str, bool] = {}
        self.blocks: List[Block] = []
        self._vision: Optional[Block] = None
        self._sent: Dict[str, int] = {}
        self._fr = None
        self._want_text, self._todo = "", []
        self._waiting_text = ""
        self._build()

    # -- what the beat is about -----------------------------------------------------

    def _in_view(self) -> str:
        """The words this beat's conditions are read against: what is waiting, what it wants, its newest items."""
        return "\n".join([self._waiting_text] + self._own_words())

    def _own_words(self) -> List[str]:
        return [x for x in [self._want_text] + [t for t, *_ in self._todo[:TODO_SHOWN]] if x]

    def _build(self) -> None:
        waiting, recall, conversations = self._conversation_blocks()
        todo = self._todo_block()
        want = self._want_block()
        if self.focus["kind"] == "none":
            self.focus = {"kind": "want"} if self._want_text else {"kind": "todo"} if self._todo else self.focus
        settled, settled_index = self._settled_blocks()
        s = self.s
        self.blocks = [
            _always("identity", "system", (s.hb.HEAD + " " + s.hb.STEPS).format(
                name=s.name, machine=s.machine, member=s.member)),
            self._posture_block(),
            _always("acting", "system", s.hb.AFFORDANCES.rsplit("\n\n", 1)[1]),
            _always("beat", "top", self._beat_line()),
            self._files_block(), self._home_name_block(), self._body_block(), self._people_block(), self._window_block(),
            self._harness_block(),
            self._due_block("entrustment", "measured", s.entrusted,
                            "## What you are entrusted with (extended to you; you cannot edit this file. Your own "
                            "reading of it belongs in notes/plan.md)\n" + s.entrusted,
                            lambda: self._opens(s.hb.ENTRUSTMENT_FILE, "What you are entrusted with: {}, unchanged "
                                                                       "since it was supplied whole today")),
            self._self_block(),
            self._letter_block("from_dp", s.hb.DP_CHANNEL, s.hb.DP_CHANNEL_CHARS,
                               "## From dp, the operator, directly ({}: dp's own words, not relayed by a seat. You "
                               "read this; you do not write it)", "dp's letter to you"),
            self._letter_block("from_the_seat", s.hb.SEAT_CHANNEL, s.hb.SEAT_CHANNEL_CHARS,
                               "## From the seat (" + self._seat() + "), directly ({}: what the seat measured for "
                               "you. You read this; you do not write it)", "The seat's letter to you"),
            settled, self._threads_block(), self._runs_block(), self._census_block(), self._declines_block(),
            self._health_block(), self._services_block(), self._asks_block(), self._scope_block(),
            self._appeals_block(), self._refusal_block(), self._session_block(),
            _block("presence", "measured", lambda: s.presence and "your senses woke you since your last beat",
                   lambda: "# What you sensed since your last beat\n\n" + s.presence),
            _block("replies", "measured", lambda: s.replies and "answers to your asks, not shown yet",
                   lambda: s.replies),
            self._skills_block(), settled_index, self._digest_block(), self._museum_block(),
            todo, self._todo_closed_block(), want, conversations, self._inbox_block(),
            recall, waiting,
            _always("ask", "ask", (s.hb.ASK_ACT_FIRST if s.act_first else s.hb.ASK)
                    + f"Act by calling a tool: {', '.join(s.tools)}. One thing done with attention is enough."),
        ]
        # a block that is a line goes to the index, whatever slot its full form has
        for b in self.blocks:
            if b.form == LINE and b.slot in ("measured", "recall", "waiting"):
                b.slot = "index"

    # -- shared shapes ----------------------------------------------------------------

    def _opens(self, rel: str, words: str, **args):
        """(line, opens) naming a file of the home, or "" when it is not there: a line never names a missing file."""
        if not _file(self.s.instance, rel):
            return ""
        return "- " + words.format(rel) + ".", [("memory_read", {"path": rel, **args})]

    def _whole(self, key: str, text: str) -> dict:
        return {"whole": {key: {"day": self.day, "sha": sha(text)}}}

    def _due_block(self, name, slot, text, full, line, daily=True) -> Block:
        return _block(name, slot, lambda: text and due(self.seen, self.readable, name, text, self.day, daily),
                      lambda: full, line, lambda: self._whole(name, text))

    def _seat(self) -> str:
        from sage.gateway.being_gate_client import seat_name
        return seat_name()

    # -- always -----------------------------------------------------------------------

    def _beat_line(self) -> str:
        s, c = self.s, self.s.clock or {}
        t0 = (s.last or {}).get("t0")
        if isinstance(t0, (int, float)):
            m = max(0, round((s.now.timestamp() - t0) / 60))
            since = f"{m} min after your last" if m < 180 else f"{m // 60} h after your last"
        else:
            since = "your first beat"
        local = f" ({c['local']} {c.get('zone') or 'local'}, {c.get('part_of_day')})" if c.get("local") else ""
        ctx = f", a window of {s.num_ctx:,} tokens" if isinstance(s.num_ctx, int) else ""
        out = f"Beat at {s.now:%Y-%m-%d %H:%M} UTC{local}, {since}. Your body: model {s.model}{ctx}."
        inv = (s.body or {}).get("inventory")
        if inv:
            from sage.gateway import body as _body
            out += " " + _body.render_inventory(inv).splitlines()[0][2:]
        return out

    # -- measured: body, clock, harness -------------------------------------------------

    def _home_name_block(self) -> Block:
        s = self.s

        def when():
            if s.cfg.get("former_homes"):
                return "your home moved"
            words = lambda t: set(re.findall(r"[a-z0-9]+", str(t).lower()))   # noqa: E731
            left = (words(Path(s.instance).name) - words(s.model) - words(s.member) - words(s.machine)
                    - words(s.name) - {"being", "sage", "home", "instance"})
            return left and "the home's directory name does not match the model"
        return _block("home_name", "top", when,
                      lambda: s.hb.body_line(s.model, s.instance, None, s.cfg.get("former_homes")))

    def _body_block(self) -> Block:
        s, cur = self.s, self.s.body or {}
        prev = (s.last or {}).get("body") or {}
        sense = s.hb.proprioception_for(s.cfg)

        def when():
            from sage.gateway import body as _body
            if cur.get("error"):
                raise RuntimeError("the body could not be read")
            dev = (cur.get("inventory") or {}).get("audio_device") or {}
            return ((cur.get("perception") or {}).get("live") and "your senses are live"
                    or _body.camera_change(cur.get("inventory"), prev.get("inventory")) and "a camera came or went"
                    or dev and not dev.get("connected") and "your headset is not connected")

        def full():
            from sage.gateway import body as _body
            return _body.render(cur, prev or None, name=s.member, proprioception=sense)

        def line():
            if not sense or "machine" not in cur:
                return ""
            from sage.gateway import proprioception as _prop
            mb = cur.get("machine") or {}
            return _prop.being_line(mb.get("snapshot"), why_missing=mb.get("why") or "")
        b = _block("body", "measured", when, full, line)
        if b.form == LINE:
            b.slot = "now"
        return b

    def _people_block(self) -> Block:
        """The parts of the clock that say a silence is expected: a message of its own still waiting on the seat, a
        person inside their usual hours of sleep. Who spoke last in each conversation is in its directory line."""
        s, c = self.s, self.s.clock or {}
        seat = c.get("seat") or {}
        inside = [r for r in c.get("rhythms") or [] if r.get("inside")]
        waits = (seat.get("waiting_h") or 0) >= 1

        def full():
            lines = s.hb.render_clock({**c, "people": {}, "spoke_aloud": None, "since_last_beat_min": None,
                                       "rhythms": inside, "seat": seat if waits else None}).splitlines()
            return "\n".join(lines[1:])
        return _block("people", "top", lambda: waits and "a message of yours is waiting on the seat"
                      or inside and "a person is inside their usual hours of sleep", full)

    def _window_block(self) -> Block:
        from sage.gateway import being_params as _bp
        s = self.s

        def when():
            if any(((s.last or {}).get(ph) or {}).get("window_full") for ph in ("explore", "posture")):
                return "the last beat ran out of window"
            sense = _bp.sense_window(s.instance)
            last, ctx = sense.get("last") or {}, (sense.get("num_ctx") or {}).get("value")
            peak = (last.get("peak_tokens") or {}).get("value")
            return (last.get("retried") and "the last beat retried a generate"
                    or ctx and peak and peak >= WINDOW_TIGHT * ctx and "the last beat nearly filled its window")
        return _block("window", "measured", when, lambda: s.hb.window_line(s.instance),
                      lambda: ("- Parameters of yours to set: tune lists them.", [("tune", {})])
                      if "tune" in s.tools else "")

    def _harness_block(self) -> Block:
        s, h = self.s, self.s.harness or {}
        was = ((s.last or {}).get("harness") or {}).get("short")

        def full():
            return (f"The harness you are running under: {h.get('short')} on {h.get('branch')}"
                    + (" (uncommitted edits present)" if h.get("dirty") else "")
                    + (" (commits not yet merged to main)" if h.get("on_main") is False else "")
                    + ". A `check` result carries the `tree` it ran against; if that head is not this one, the "
                      "answer is about different code than the code running you.")
        return _block("harness", "top", lambda: h.get("dirty") and "uncommitted edits in the running harness"
                      or h.get("on_main") is False and "the running harness is not on main"
                      or was and was != h.get("short") and "the harness changed since your last beat", full)

    # -- supplied whole on a schedule -----------------------------------------------------

    def _posture_block(self) -> Block:
        """dp's words, whole or not at all: never cut, summarized or reworded. Only when they are sent is decided
        here, and the pointer is used only while the home holds a copy of exactly this text."""
        s = self.s
        slot = "posture_turn" if s.act_first else "system"
        kept = keep_copy(s.instance, POSTURE_COPY, s.posture, self.seen)
        standing = s.hb.posture_framing_for(s.cfg) == "standing_guidance"
        tpl = s.hb.POSTURE_TURN_STANDING if standing else s.hb.POSTURE_TURN
        close = tpl.split("{digest}", 1)[1].strip().replace(": {tools}", "")
        if standing:
            head = ("Standing guidance: dp's posture for every being in the fleet, supplied whole on the first beat "
                    "of each UTC day and whenever it changes. It is not a message and it does not await a reply; act "
                    "within it.")
        else:
            head = tpl.split("{posture}", 1)[0].strip()

        def when():
            return (due(self.seen, self.readable, "posture", s.posture, self.day)
                    or not kept and f"{POSTURE_COPY} could not be kept, so there is nothing to point at")

        def line():
            p = (f"(dp's standing posture for every being is unchanged since it was supplied to you whole earlier "
                 f"today, so it is not repeated on this beat. All {len(s.posture):,} characters of it, in dp's words, "
                 f"are in your home: memory_read path {POSTURE_COPY}. It is supplied whole again on the first beat of "
                 f"each UTC day, and as soon as it changes.)")
            return (p + "\n\n" + close if s.act_first else p), [("memory_read", {"path": POSTURE_COPY})]
        return _block("posture", slot, when,
                      lambda: f"{head}\n\n{s.posture}\n\n{close}" if s.act_first else s.posture,
                      line, lambda: self._whole("posture", s.posture))

    def _self_block(self) -> Block:
        from sage.gateway import being_self as _self
        s = self.s

        def when():
            cur, err = _self.read(s.instance)
            if err:
                raise RuntimeError("self.json could not be read")
            raw = json.dumps(cur, sort_keys=True)
            return cur and due(self.seen, self.readable, "self", raw, self.day)
        return _block("self", "measured", when, lambda: _self.render(s.instance),
                      lambda: self._opens(_self.SELF_FILE, "Who you say you are, in your own words: {}"),
                      lambda: self._whole("self", json.dumps(_self.read(s.instance)[0], sort_keys=True)))

    def _letter_block(self, name: str, rel: str, limit: int, head: str, short: str) -> Block:
        """A letter, whole. One longer than a beat's share comes a part per beat, from its start, until every part has
        been delivered: shown once at its end only, its opening would be recorded as read and never appear."""
        text, err, parts = "", None, []
        try:
            text = (Path(self.s.instance) / rel).read_text(errors="replace").strip()
            parts = pages(text, limit)
        except FileNotFoundError:
            pass
        except OSError as e:
            err = e
        was = (self.seen.get("whole") or {}).get(name)
        done = (was.get("parts") or 0) if isinstance(was, dict) and was.get("sha") == sha(text) else 0

        def when():
            if err:
                raise err
            return done < len(parts) and (done and "the next part of a letter" or due(
                self.seen, self.readable, name, text, self.day, daily=False))

        def full():
            if err:
                raise err
            n = len(parts)
            return (head.format(rel) + "\n" + (f"[Part {done + 1} of {n}. " + (
                "The next beats bring the rest; " if done + 1 < n else "This is the last; ")
                + f"memory_read path {rel} reads it whole.]\n" if n > 1 else "") + parts[done])
        return _block(name, "measured", when, full,
                      lambda: self._opens(rel, short + ": {}, unchanged since shown") if text else "",
                      lambda: {"whole": {name: {"day": self.day, "sha": sha(text), "parts": done + 1}}})

    def _session_block(self) -> Block:
        s = self.s

        def line():
            n = s.session_number
            return self._opens(f"sessions/session_{n:03d}.json", "Your last raising session: {}") if n else ""
        return self._due_block("session", "measured", s.session, "# From your last raising session\n\n" + s.session,
                               line, daily=False)

    def _museum_block(self) -> Block:
        from sage.gateway import museum_offer as _museum
        s = self.s
        b = self._due_block("museum", "index", s.museum, s.museum, lambda: (
            f"- The museum on this machine hangs what you write under {_museum.MUSEUM_DIRNAME}/.",
            [("memory_read", {"path": _museum.MUSEUM_DIRNAME})])
            if s.museum and (Path(s.instance) / _museum.MUSEUM_DIRNAME).is_dir() else "")
        return b

    # -- its own record -----------------------------------------------------------------

    def _todo_block(self) -> Block:
        """Always a line: how many are open and the newest few, each with what hestia says of a scope request it
        names. A measurement stays beside the item it is about, and an item not shown takes none with it."""
        from sage.gateway import todo_membot as _tm
        s = self.s
        p = Path(s.instance) / "todo.md"
        older = 0
        err = None
        try:
            text = p.read_text(errors="replace") if p.exists() else ""
            rec, older = s.hb.todo_open(text, now=s.now, window_h=s.hb.TODO_WINDOW_H)
            self._todo = _tm.group(rec)
            self._todo_text = text
        except Exception as e:
            err, rec, self._todo_text = e, [], ""

        def line():
            if err is not None:
                raise err
            if not self._todo_text.strip():
                return "- todo.md: you have no todo list yet."
            shown = []
            for t, since, n, k in self._todo[:TODO_SHOWN]:
                note = _tm.scope_status_note(t, s.scope_snap)
                shown.append(_cut(t, TODO_ITEM_CHARS) + (f" ({since:%m-%d %H:%M})" if since else "")
                             + (f" ({n} open items mention {k})" if n > 1 else "") + (f" ({note})" if note else ""))
            return (f"- todo.md: {len(rec)} open" + (f", {older} older" if older else "") + "."
                    + (" Newest: " + "; ".join(shown) + "." if shown else ""),
                    [("memory_read", {"path": "todo.md"})])
        return _block("todo", "now", lambda: "", lambda: "", line)

    def _todo_closed_block(self) -> Block:
        from sage.gateway import todo_membot as _tm
        s, t0 = self.s, (self.s.last or {}).get("t0")

        def new():
            # minute resolution: a closure in the minute the last beat began counts as new
            return [c for c in s.hb.todo_closures(self._todo_text)
                    if t0 and hasattr(c[2], "timestamp") and c[2].timestamp() >= t0 - 60]
        return _block("todo_closed", "now", lambda: new() and "an `all:` line of yours closed items",
                      lambda: "\n".join(_tm.closures_line(new())))

    def _want_block(self) -> Block:
        from sage.gateway.being_join import ACCOUNT_FILE, carried_account, last_session_number
        from sage.gateway import todo_membot as _tm
        s = self.s
        acc = carried_account(s.instance, last_session_number(s.instance))
        self._want_text = next((ln[5:].strip() for ln in acc.splitlines() if ln.startswith("WANT:")), "")

        def line():
            opens = [("memory_read", {"path": ACCOUNT_FILE})]
            if not acc:
                return ""
            if not self._want_text:
                return f"- Your last account of this place: {ACCOUNT_FILE}.", opens
            try:
                check = s.hb.want_check(acc, self._runs()[2])
            except Exception:           # the files_and_runs block is where that failure is shown and recorded
                check = ""
            live = _tm.scope_status_note(self._want_text, s.scope_snap)
            return (f"- You wanted, in your last account ({ACCOUNT_FILE}): {_cut(self._want_text, WANT_CHARS)}"
                    + "".join("\n  " + n for n in (check, live and f"({live})") if n), opens)
        return _block("want", "now", lambda: "", lambda: "", line)

    def _settled_blocks(self) -> Tuple[Block, Block]:
        """Two: the entries this beat needs whole, and the standing line. An entry close to what the beat is about is
        whole. So is a newest entry something measured speaks to (a scope request, a pid, a seat's note), because a
        short line has no room for that and the conclusion without it would mislead. And an entry the seat has
        disagreed with is whole until that note has been delivered, wherever it sits in the list. being_settled decides
        which notes are printed (notes_shown), and only those are remembered as told."""
        from sage.gateway import being_settled as _st
        s = self.s
        entries, _, err = _st.read(s.instance)
        question = self._waiting_text or self._want_text or (self._todo[0][0] if self._todo else "")
        close = [e["id"] for e in _st._close_all(entries, question, SETTLED_CLOSE)] if question else []
        newest = [e["id"] for e in entries[-SETTLED_SHOWN:]]
        told = set(self.seen.get("seat_notes") or [])
        notes = _st.seat_notes(s.instance, entries)
        noted = [i for i, n in _st.notes_shown(notes, told).items() if _st.note_key(n) not in told]

        def measured():
            return [i for i in newest if _st.has_measured_fact(s.instance, entries, i)]

        def ids():
            return list(dict.fromkeys(close + noted + measured()))

        def telling():
            live = {_st.note_key(n) for ns in notes.values() for n in ns}
            printed = _st.notes_shown(_st.seat_notes(s.instance, [e for e in entries if e["id"] in ids()]), told)
            return {"seat_notes": sorted((told & live) | {_st.note_key(n) for n in printed.values()})}

        def when():
            if err:
                raise RuntimeError("settled.json could not be read")
            return (close and "close to what this beat is about"
                    or noted and "the seat disagreed with an entry, not shown yet"
                    or measured() and "something measured speaks to a newest entry")

        def index():
            if not entries:
                return ""
            whole = set(ids())
            rest = [e for e in reversed(entries) if e["id"] in newest and e["id"] not in whole]
            return (f"- What you have settled: {len(entries)} conclusions; settle lists them."
                    + (" Newest: " + "; ".join(_st._short(e, SETTLED_LINE_CHARS) for e in rest) + "." if rest else ""),
                    [("settle", {})])
        return (_block("settled", "measured", when,
                       lambda: _st.render(s.instance, scope_snap=s.scope_snap, only=None if err else ids(), told=told),
                       seen=telling),
                _block("settled_index", "index", lambda: "", lambda: "", index))

    def _threads_block(self) -> Block:
        from sage.gateway import being_threads as _th
        s = self.s
        closed = lambda: _th.closed(s.instance)     # noqa: E731

        def when():
            low = self._in_view().lower()
            return any(w.strip().lower() in low for c in closed() for w in str(c["words"]).split(",")
                       if len(w.strip()) >= 4) and "a line of work you closed is named again"

        def line():
            cs = closed()
            return self._opens(cs[0]["file"], f"Lines of work you closed: {len(cs)}; the newest, with your reason: "
                                              "{}") if cs else ""
        return _block("closed_threads", "measured", when, lambda: _th.render_closed(s.instance), line)

    def _files_block(self) -> Block:
        s, home = self.s, Path(self.s.instance)

        def line():
            opens, have = [], []
            for f in ("journal.md", "todo.md"):
                if _file(home, f):
                    have.append(f)
                    opens.append(("memory_read", {"path": f}))
            for d in ("notes", "scratch"):
                n, newest = _count(home / d)
                if n:
                    have.append(f"{d}/ ({n:,}" + (f", newest {newest})" if d == "notes" else ")"))
                    opens.append(("memory_read", {"path": d}))
            return ("- Your files resolve by bare name, never a full path: "
                    + (", ".join(have) + ". memory_read <name> opens one or lists a directory; recall <words> searches "
                       "them all." if have else
                       "journal.md, todo.md, or a name of your choosing under notes/ or scratch/. None is written "
                       "yet; memory_write makes one."), opens)
        return _block("files", "index", lambda: "", lambda: "", line)

    def _skills_block(self) -> Block:
        from sage.gateway import being_skills as _sk
        s = self.s
        skills = _sk.index(s.instance)
        # a skill's `when` words are a refusal's rule, a receipt's line, a verb's name: so what went wrong last beat
        # counts beside what is in view
        situation = self._in_view() + "\n" + "\n".join(
            str(t.get("error") or "") for t in _last_trace(s.last) if not t.get("ok"))
        hits = _sk.match(skills, situation)

        def full():
            return ("## Skills whose words match this beat (skill name=<name> reads one; skill lists all "
                    f"{len(skills)})\n" + "\n".join(_sk._entry(k, f) for _, k, f in hits[:SKILLS_SHOWN])
                    + (f"\n- … {len(hits) - SKILLS_SHOWN} more match" if len(hits) > SKILLS_SHOWN else ""))
        return _block("skills", "measured", lambda: hits and "a skill's words match this beat", full,
                      lambda: (f"- Skills: {len(skills)} procedures; skill lists them, skill query=<words> searches "
                               "them.", [("skill", {})]) if skills else "")

    # -- runs, box, services ----------------------------------------------------------------

    def _runs(self) -> tuple:
        if self._fr is None:
            self._fr = self.s.hb.files_and_runs(self.s.instance, self.s.member)
        return self._fr

    def _runs_block(self) -> Block:
        s, t0 = self.s, (self.s.last or {}).get("t0")

        def when():
            block, _, facts = self._runs()
            if not block:
                return ""
            if facts["running"] is None:
                raise RuntimeError("whether anything is running could not be measured")
            view = self._in_view()
            return (facts["running"] and "something of yours is running"
                    or any(t0 and r.get("ts") and _epoch(r["ts"]) >= t0 for r in facts["last"].values())
                    and "a run was answered since your last beat"
                    or (any(Path(r).name in view for r in facts["scripts"]) or s.hb._RUNNING_CLAIM.search(view))
                    and "a line in view names a file or a run")

        def line():
            block, _, facts = self._runs()
            if not block:
                return ""
            n = len(facts["pending"])
            return (f"- Runs, measured at {facts['stamp']}: nothing of yours is running, "
                    + (f"and a request of yours is waiting for {n} file{'s' if n > 1 else ''}." if n
                       else "and no request of yours is waiting."))
        b = _block("files_and_runs", "measured", when, lambda: self._runs()[0], line)
        if b.form == LINE:
            b.slot = "now"
        return b

    def _census(self) -> dict:
        if not hasattr(self, "_census_c"):
            from sage.gateway import run_census as _rc
            self._census_c = _rc.census(self.s.instance, modules=self.s.cfg.get("run_census_modules"))
        return self._census_c

    def _census_on(self) -> bool:
        from sage.gateway import being_params as _bp
        return bool(_bp.value(self.s.instance, "run_census", False))

    def _census_block(self) -> Block:
        from sage.gateway import run_census as _rc
        s = self.s
        own = lambda: [(t, None) for t in self._own_words()]      # noqa: E731

        def when():
            if not self._census_on():
                return ""
            c = self._census()
            failed = [(str(t.get("error") or "") + json.dumps(t.get("result"), default=str), None)
                      for t in _last_trace(s.last) if t.get("effector") in ("run", "request_run")]
            failed = [f for f in failed if re.search(r"No module named|ModuleNotFoundError|Name or service not known|"
                                                     r"Temporary failure in name resolution", f[0])]
            return (failed and "a run failed on an import or the network"
                    or _rc.todo_notes(c, own() + [(self._waiting_text, None)])
                    and "a line in view names a module, an install or the network")

        def line():
            if not self._census_on():
                return ""
            c = self._census()
            if c.get("error"):
                return "- Your run box could not be measured this beat."
            return self._opens(_rc.CACHE, f"Your run box (what `run` can import and reach), measured "
                                          f"{c.get('measured_at', '')}: {{}}")
        return _block("run_box", "measured", when,
                      lambda: _rc.render(self._census()) + "\n" + "\n".join(_rc.todo_notes(self._census(), own())),
                      line)

    def _declines_block(self) -> Block:
        """The seat's recent declines, counted. Its own block, because the run box's file does not hold it: folded into
        that block it would be hidden on every beat the box is a line, with nothing to open."""
        from sage.gateway import run_census as _rc
        fold = lambda: (_rc.refusal_fold(self.s.instance, self.s.member, now=self.s.now)      # noqa: E731
                        if self._census_on() else "")
        return _block("run_declines", "measured", lambda: fold() and "the seat declined runs in the last 48 h", fold)

    def _health_block(self) -> Block:
        from sage.gateway import being_params as _bp, beat_health as _bh
        s = self.s

        def when():
            if not _bp.value(s.instance, "beat_health", False):
                return ""
            beats = _bh.read_beats(Path(s.instance), 12)
            if not beats:
                return ""
            return (_bh.mute_run(Path(s.instance), within=12) and "recent beats never reached the model"
                    or _bh.classify(beats[-1])["cls"] in ("stuck", "looped", "mute") and "the last beat went wrong"
                    or len(beats) > 1 and (_bh.stated_step(beats[-2]) or _bh.floor_ended(beats[-2]))
                    and "what a beat said it would do next, and what the last beat did")
        return _block("beat_health", "measured", when, lambda: _bh.render_for_being(s.instance))

    def _services_block(self) -> Block:
        from sage.gateway import conversations as _conv
        s = self.s
        for ln in s.services.splitlines():
            m = re.match(r"-\s*(.+?)\s*\([^()\s][^()]*\): (reachable|NOT reachable)", ln.strip())
            if m:
                self.services[m.group(1)] = m.group(2) == "reachable"
        was = ((s.last or {}).get(MODE_KEY) or {}).get("services")
        names = re.compile(r"\b(membot|hestia|long-term memory|memory server|governance daemon)\b", re.I)

        def when():
            if s.services.strip() and not self.services:
                raise RuntimeError("no service line could be read")
            return (not all(self.services.values()) and "a service is not reachable"
                    or isinstance(was, dict) and was != self.services and "a service changed since your last beat"
                    or names.search(self._waiting_text) and "the turn waiting on you names a service"
                    or any(names.search(x) and _conv._DOWN_WORDS.search(x) for x in self._own_words())
                    and "a line of yours in view says a service is down")

        def full():
            contra = s.hb.service_contradictions(s.instance, s.member, s.services)
            return ("## Your services, measured at the start of this beat\n" + s.services.strip()
                    + "\nThis was measured now. A note in your journal or todo about these services is older than this "
                      "line; where they disagree, this line is current." + ("\n" + contra if contra else ""))
        return _block("services", "measured", when, full)

    # -- asks, reach, rulings -----------------------------------------------------------------

    def _asks_block(self) -> Block:
        s, p = self.s, Path(self.s.instance) / "asks_sent.jsonl"

        def when():
            if not p.exists():
                return ""
            n: Dict[str, int] = {}
            for ln in p.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(ln)
                    if s.now.timestamp() - float(r.get("t", 0)) <= ASKS_WINDOW_S:
                        n[r.get("peer") or "?"] = n.get(r.get("peer") or "?", 0) + 1
                except (ValueError, TypeError, AttributeError):
                    continue
            return any(v >= 2 for v in n.values()) and "you asked one peer twice or more in 6 h"
        return _block("recent_asks", "measured", when, lambda: "## Your recent asks to peers\n"
                      + s.hb.recent_asks_block(s.instance, now=s.now.timestamp()))

    def _scope_block(self) -> Block:
        """Rulings once, whole, in the ruler's words. They are remembered as shown only when delivered, so a beat whose
        window was refused does not lose one."""
        s = self.s
        read = s.scope_snap is not None and s.scope_snap.error is None and "decided" in (s.scope_record or {})
        decided = [tuple(x) for x in (s.scope_record or {}).get("decided") or []]
        before = self.seen.get("rulings")
        if not isinstance(before, list):
            # the first focus beat: what the last beat's record says was already told. Kept at once, so a ruling that
            # lands later is measured against it even if this beat reaches nobody.
            before = ((s.last or {}).get("scope") or {}).get("decided") or []
            if read:
                self.seen["rulings"] = before
                write_seen(s.instance, self.seen)
        known = {tuple(x) for x in before}
        new = [x for x in decided if x not in known]
        rows = (getattr(s.scope_snap, "rows", None) or {}) if read else {}

        def reach() -> str:
            pend = sum(1 for r in rows.values() if (r.get("status") or r.get("decision")) == "pending")
            held = len((s.scope_record or {}).get("grants") or [])
            return (f"- Reach: {held} grant{'' if held == 1 else 's'}, {pend} "
                    f"request{'' if pend == 1 else 's'} waiting on a ruling"
                    + ("" if new else ", none ruled since your last beat") + ": memory_read hestia://reach.")

        def when():
            if not read:
                raise RuntimeError("scope status was not read")
            return new and "a request of yours was ruled"

        def full():
            if not read:
                return "## Reach you hold (hestia scope)\n" + s.scope
            lines = []
            for i, path, d in new:
                r = rows.get(str(i).lower()) or {}
                lines.append(s.hb.ruled_line(i, path, d, r.get("decided_by"),
                                             r.get("revoke_reason") or r.get("decision_reason")))
            return "## Rulings on your requests, decided since your last beat\n" + "\n".join(lines) + "\n" + reach()
        return _block("reach", "measured", when, full,
                      lambda: (reach(), [("memory_read", {"path": "hestia://reach"})]),
                      lambda: {"rulings": [list(x) for x in decided]} if read else {})

    def _appeals_block(self) -> Block:
        s, rec = self.s, self.s.appeals_record or {}

        def when():
            return rec.get("new_this_beat") and "an appeal of yours was ruled"
        return _block("appeals", "measured", when, lambda: "## Your appeals\n" + s.appeals,
                      lambda: "- Your appeals could not be read this beat." if rec.get("error") else "")

    def _refusal_block(self) -> Block:
        s = self.s

        def full():
            return "After a refusal:\n" + "\n".join(
                ln for ln in s.hb.AFFORDANCES.splitlines() if ln.startswith(("- request_scope:", "- appeal:")))
        return _block("after_a_refusal", "measured", lambda: any(t.get("refused") for t in _last_trace(s.last))
                      and "an act was refused last beat", full)

    # -- mail and the fleet --------------------------------------------------------------------

    def _inbox_block(self) -> Block:
        """New mail whole, once; the rest as a count and the newest one that can be opened. The pointer is the notice's
        own, character for character: that is what the beat's ledger matches to call it opened."""
        s = self.s
        handled = s.hb.inbox_handled(s.last)
        live = [n for n in s.notices or [] if isinstance(n, dict) and n.get("id") not in handled
                and not str(n.get("pointer_uri") or "").startswith("hestia://scope/")]
        known = set(map(str, self.seen.get("inbox") or []))
        # the newest, then the oldest, and so on inward: fresh mail is not kept waiting, and nothing waits for ever
        fresh = sorted((n for n in live if str(n.get("id")) not in known and n.get("id") is not None),
                       key=lambda n: -int(n["id"]) if str(n["id"]).isdigit() else 0)
        queue = [fresh.pop(0 if i % 2 == 0 else -1) for i in range(len(fresh))]
        queue += [n for n in live if n.get("id") is None]       # with no id it can't be remembered: after the rest
        # render_inbox quotes only its first INLINE_ASKS asks. One more in the batch would count as shown, unquoted.
        new, quoted = [], 0
        for n in queue:
            asks = bool(str(n.get("kind")) in s.hb._INLINE_KINDS
                        and s.hb.delivered_excerpt(s.instance, str(n.get("pointer_uri") or "")))
            if len(new) < INBOX_SHOWN and quoted + asks <= s.hb.INLINE_ASKS:
                new.append(n)
                quoted += asks
        later = len(queue) - len(new)

        def rest() -> Tuple[str, list]:
            old = [n for n in live if str(n.get("id")) in known]
            if not old:
                return "", []
            asks = [n for n in old if s.hb.unopened_asks([n], (), s.now)["unopened_asks"]]
            opens = []
            for n in reversed(asks or old):
                ptr = str(n.get("pointer_uri") or "")
                p = Path(ptr.split("#", 1)[0])
                if ptr.startswith("hestia://") or (p.is_absolute() and Path(s.instance) in p.parents and p.is_file()):
                    opens = [("memory_read", {"path": ptr})]
                    break
            return (f"- Inbox: {len(old)} notice{'s' if len(old) != 1 else ''} shown before and not opened"
                    + (f", {len(asks)} that may still want something" if asks else "")
                    + (f"; the newest: memory_read {opens[0][1]['path']}" if opens else "") + ".", opens)

        def when():
            if s.inbox_error:
                raise RuntimeError("the inbox could not be read")
            return new and "mail you have not been shown"

        def full():
            if s.inbox_error:
                return f"## Your inbox\n({s.inbox_error})"
            text = s.hb.render_inbox(new, limit=INBOX_SHOWN, shown=self.inbox_shown, home=s.instance)
            return ("## Your inbox, not shown before\n" + text
                    + (f"\n- … and {later} more not shown yet, which the next beats show." if later else "")
                    + ("\n" + rest()[0] if rest()[0] else ""))
        return _block("inbox", "now", when, full, rest,
                      lambda: {} if s.inbox_error else
                      {"inbox": sorted({str(n.get("id")) for n in s.notices if str(n.get("id")) in known}
                                       | {str(n["id"]) for n in new if n.get("id") is not None})})

    def _digest_block(self) -> Block:
        """What moved in the fleet goes to a file, and one line counts it. Nobody asked for it on this beat; it stays one
        read away. If the file cannot be kept, the digest is shown instead."""
        s = self.s
        has = s.digest.strip() and s.digest.strip() != "(nothing new in the window)"
        head = (f"(Written by the harness at the start of your beat of {s.now:%Y-%m-%d %H:%M} UTC, and rewritten when "
                "something moves. To read a forum post below, memory_read its path; the law says whether you hold it.)")
        kept = bool(has) and keep_copy(s.instance, DIGEST_COPY, head + "\n\n" + s.digest.strip() + "\n", self.seen)
        posts = sum(1 for ln in s.digest.splitlines() if ln.startswith("- ") and not ln.startswith("- #"))
        prs = sum(1 for ln in s.digest.splitlines() if ln.startswith("- #"))
        return _block("digest", "measured", lambda: has and not kept and f"{DIGEST_COPY} could not be kept",
                      lambda: "# What moved in the fleet\n\n" + s.digest,
                      lambda: self._opens(DIGEST_COPY, f"What moved in the fleet: {{}} ({posts} forum posts since your "
                                                       f"last beat, {prs} open pull requests)") if has else "")

    # -- conversations ---------------------------------------------------------------------------

    def _conversation_blocks(self) -> Tuple[Block, Block, Block]:
        """(the turns waiting on the being, recall keyed on them, the directory).

        Shown whole: the one turn the beat's own selection says expects a reply, and any turn of someone else's the
        being has never been shown, question or not. An instruction or a run's result asks nothing, and a directory
        line would not say what it said. They come whole, as many as fit, and the next beats bring the others.
        `shown_upto` stops short of any turn that was not shown, so the beat does not mark it seen. That mark is one
        number per conversation, though, and answering a later turn moves it past earlier ones, so the turns still to be
        delivered are also kept by name (`owed`) until a prompt carrying them reached the model."""
        from sage.gateway import conversations as _conv
        s, hb, inst, me = self.s, self.s.hb, self.s.instance, self.s.member
        sel, failed, unseen, latest, metas, stale = None, None, [], {}, [], set()
        try:
            metas = [m for m in _conv.listing(inst) if me in (m.get("participants") or [])]
            woke = hb.person_turns_that_woke(s.claimed) if hb.answer_woke_on(inst) else []
            sel = hb.pending_selection(inst, me, woke)[4]
            if hb.LAST_SELECTION_ERROR:
                raise RuntimeError(hb.LAST_SELECTION_ERROR)
            latest = _conv.latest_seqs(inst, me)
            owed = {(str(c), int(n)) for c, n in self.seen.get("owed") or []}
            for m in metas:
                cid = m["id"]
                have = [t for t in _conv.awaiting(inst, cid, me) if t.get("from") != me]
                named = {n for c, n in owed if c == cid} - {int(t.get("seq") or 0) for t in have}
                if named:
                    turns = _conv.recent(inst, cid, limit=10 ** 6)
                    named -= {n for t in turns if t.get("from") == me for n in t.get("answers") or []}
                    have += [t for t in turns if t.get("from") != me and int(t.get("seq") or 0) in named]
                unseen += [(cid, t) for t in have]
                stale.update((cid, n) for n in _conv.superseded_seqs(_conv.recent(inst, cid, limit=200), me, have))
        except Exception as e:
            failed = e
        picked = (sel.cid, sel.seq) if sel is not None and sel.expects_reply else None
        others = sorted((x for x in unseen if (x[0], int(x[1].get("seq") or 0)) != picked),
                        key=lambda x: (picked is None or x[0] != picked[0], str(x[1].get("ts") or ""),
                                       int(x[1].get("seq") or 0)))
        n_shown = room = 0
        for _, t in others[:UNSEEN_SHOWN]:
            room += min(len(str(t.get("text") or "")), WAITING_CHARS)
            if n_shown and room > WAITING_CHARS:
                break
            n_shown += 1
        shown, left = others[:n_shown], others[n_shown:]
        if failed is None:
            name = lambda xs: [[c, int(t.get("seq") or 0)] for c, t in xs]     # noqa: E731
            self.owed = (name(others), name(left))
            for cid, last in latest.items():
                hidden = [int(t.get("seq") or 0) for c, t in left if c == cid]
                self.shown_upto[cid] = min(hidden) - 1 if hidden else last
        if picked:
            self.focus = {"kind": "turn", "conversation": sel.cid, "seq": sel.seq, "expects_reply": True}
            self._waiting_text = "\n".join([sel.text] + [str(t.get("text") or "") for _, t in shown])
        elif shown:
            cid, t = shown[-1]
            self.focus = {"kind": "turn", "conversation": cid, "seq": int(t.get("seq") or 0), "expects_reply": False}
            self._waiting_text = "\n".join(str(t.get("text") or "") for _, t in shown)

        def said(cid: str, t: dict, cap: int) -> str:
            text, seq = str(t.get("text") or "").strip(), int(t.get("seq") or 0)
            if len(text) > cap:
                at = _conv.physical_lines(inst, cid, [seq]).get(seq)
                text = (text[:cap].rstrip() + f"\n[cut here: {len(text) - cap:,} more characters; the whole turn: "
                        + (_conv.open_handle(cid, at) if at else f"memory_read path conversations/{cid}.jsonl") + "]")
            return _indent(text)

        def head(cid, t, what) -> str:
            return (f"- in \"{cid}\", {t.get('from')} {what} (seq {t.get('seq')}, "
                    f"{str(t.get('ts') or '')[:16].replace('T', ' ')} UTC){_conv._provenance_tag(t)}:")

        def full():
            if failed is not None:
                # which turn is waiting cannot be told, so the conversations themselves are shown
                return (hb.conversation_header(inst, me) + "\n"
                        + _conv.render_for_being(inst, me, per_conv=2, turn_chars=FALLBACK_CHARS, mark=False).strip())
            out = []
            if shown:
                out.append("## Said to you, and not shown to you before")
                for cid, t in shown:
                    asks = hb.turn_expects_reply(t.get("text"))
                    old = (_conv.older_turn_note(_conv.recent(inst, cid, limit=200), me, t)
                           if (cid, t.get("seq")) in stale else "")
                    out.append(head(cid, t, "asked" if asks else "wrote") + (f" ({old})" if old else ""))
                    out.append(said(cid, t, WAITING_CHARS))
                if left:
                    out.append(f"- … and {len(left)} more unseen turns, which the next beats show.")
            if picked:
                t = next((x for x in _conv.recent(inst, sel.cid, limit=200) if int(x.get("seq") or 0) == sel.seq),
                         {"from": sel.speaker, "seq": sel.seq, "text": sel.text})
                out.append("## Waiting on you")
                out.append(head(sel.cid, t, "asked you" if sel.asks else "wrote, and that is what woke you")
                           + (f" ({sel.older})" if sel.older else ""))
                out.append(said(sel.cid, t, WAITING_CHARS))
                if sel.context:
                    out.append(sel.context)
                seq = f", answers set to {sel.seq}" if hb._nameable(sel.cid, t, me) else ""
                out.append(f"  If you have something to say back, call say with to set to {sel.cid}{seq}, and your "
                           "message as the text. Answering is not required.")
            return "\n".join(out)
        waiting = _block("waiting", "waiting",
                         lambda: failed is not None and self._raise(failed) or picked and "a turn expects a reply"
                         or shown and "someone wrote and you have not been shown it", full)
        recall = _block("recall", "recall",
                        lambda: s.recall_keyed and (picked or shown) and "keyed on the turn waiting on you",
                        lambda: "## Recall\n" + s.recall)

        def directory():
            if failed is not None:
                raise failed
            lines, opens = [], []
            for m in metas[:CONVERSATIONS_SHOWN]:
                cid = m["id"]
                turns = _conv.recent(inst, cid, limit=1)
                if not turns:
                    continue
                t = turns[-1]
                at = _conv.physical_lines(inst, cid, [int(t.get("seq") or 0)]).get(int(t.get("seq") or 0))
                lines.append(f"{cid} ({_conv.count(inst, cid)} turns, the last "
                             f"{'yours' if t.get('from') == me else 'from ' + str(t.get('from'))}, "
                             f"{str(t.get('ts') or '')[5:16].replace('T', ' ')}, on line {at})")
                opens.append(("memory_read", {"path": f"conversations/{cid}.jsonl", "start_line": at}))
            nobody = "" if picked else " Nobody is waiting on an answer from you."
            if not lines:
                return "-" + nobody
            more = f", and {len(metas) - CONVERSATIONS_SHOWN} more" if len(metas) > CONVERSATIONS_SHOWN else ""
            return (f"-{nobody} Conversations: " + "; ".join(lines) + more + ". To open one: memory_read "
                    "conversations/<name>.jsonl, start_line <line>.", opens)
        return waiting, recall, _block("conversations", "now", lambda: "", lambda: "", directory)

    @staticmethod
    def _raise(e: BaseException):
        raise e

    # -- composing ----------------------------------------------------------------------------------

    def _vision_block(self, frames, metas, looks) -> Tuple[Block, list]:
        """(block, images). One list decides both the pixels and the sentence about them, as in heartbeat.compose."""
        hb, files = self.s.hb, self.s.hb.attached_images(looks)
        frames = list(frames or [])
        why = lambda m: dict(m, carried=False, why=m.get("why") or "not attached to this turn")     # noqa: E731
        metas = list(metas or []) if frames else [why(m) for m in metas or []]
        lmetas = [m if b is not None else why(m) for b, m in looks or []]
        asked = any(t.get("effector") == "camera" for t in _last_trace(self.s.last))
        b = _block("vision", "top", lambda: (frames or files) and "an image is attached"
                   or (metas or lmetas) and "an image could not be attached"
                   or asked and "you used the camera last beat",
                   lambda: "\n".join(x for x in (hb.vision_line(metas, files_attached=len(files)),
                                                 hb.look_line(lmetas, frames_carried=len(frames))) if x))
        return b, frames + files

    def compose(self, frames=None, frame_metas=None, looks=None) -> Tuple[List[dict], Optional[str]]:
        """(seed messages, the posture turn or None), as heartbeat.compose returns them. Pure: no file is read."""
        self._vision, images = self._vision_block(frames, frame_metas, looks)

        def slot(name: str) -> List[str]:
            return [b.text() for b in self._all() if b.slot == name and b.form != ABSENT]
        system = "\n\n".join(slot("system")) + "\n\n"
        parts = []
        for name in ("top", "measured", "index", "now", "recall", "waiting", "ask"):
            got = slot(name)
            if got and name in ("index", "now"):
                got = ["\n".join([INDEX_HEAD if name == "index" else NOW_HEAD] + got)]
            elif name == "top":
                got = ["\n".join(got)]
            parts += got
        user = "\n\n".join(parts) + "\n"
        second = "\n\n".join(slot("posture_turn")) or None
        msg: Dict[str, Any] = {"role": "user", "content": user}
        if images:
            msg["images"] = images
        self._sent = {"system": len(system), "explore": len(user), "posture_turn": len(second or "")}
        return [{"role": "system", "content": system}, msg], second

    def shows(self, name: str) -> bool:
        return any(b.name == name and b.form == FULL for b in self._all())

    def _all(self) -> List[Block]:
        return self.blocks + ([self._vision] if self._vision else [])

    # -- after the beat --------------------------------------------------------------------------------

    def delivered(self, seed: bool, posture_turn: bool) -> bool:
        """Remember what the model was actually handed. The posture turn is sent with the seed before it, so reaching the
        model in that phase delivers both. Never raises: what is not remembered is shown again."""
        try:
            rec, new = dict(self.seen), False
            for b in self._all():
                if b.form == FULL and b.seen and (posture_turn or (seed and b.slot != "posture_turn")):
                    for k, v in b.seen.items():
                        was = rec.get(k) if isinstance(rec.get(k), dict) else {}
                        rec[k], new = {**was, **v} if isinstance(v, dict) else v, True
            reached = seed or posture_turn
            if self.owed is not None:
                owed = self.owed[1 if reached else 0]
                if owed != (rec.get("owed") or []):
                    rec["owed"], new = owed, True
            if not reached and self.shows("appeals"):
                # the heartbeat reads "ruled since your last beat" from its own record, so an undelivered ruling is
                # taken back out of what that record calls seen
                r = self.s.appeals_record
                r["ruled_seen"] = [x for x in r.get("ruled_seen") or [] if x not in r["new_this_beat"]]
            return new and write_seen(self.s.instance, rec)
        except Exception:
            return False

    def record(self) -> Dict[str, Any]:
        order = {n: i for i, n in enumerate(SLOTS)}
        return {"focus": self.focus, "chars": dict(self._sent), "services": dict(self.services),
                "supplied_record_readable": self.readable,
                "blocks": [b.record() for b in sorted(self._all(), key=lambda b: order[b.slot])]}

    def prompt_parts(self, tool_schema_chars: int) -> Dict[str, Any]:
        """heartbeat.prompt_parts' shape, from the blocks that were sent."""
        size = {b.name: len(b.text()) for b in self._all() if b.form != ABSENT}
        sent = sum(self._sent.values())
        named = {"posture": size.pop("posture", 0), "recall": size.pop("recall", 0), "inbox": size.pop("inbox", 0),
                 "digest": size.pop("digest", 0), "museum": size.pop("museum", 0)}
        named["state"] = sum(size.values())
        return {"chars": {**named, "other": sent - sum(named.values()), "messages_sent": sent,
                          "tool_schemas": int(tool_schema_chars or 0)},
                "state_sections": dict(sorted(size.items(), key=lambda kv: -kv[1]))}


def plan(**sources) -> Plan:
    """This beat's window, decided. Reads the home; writes only the harness's own copies (keep_copy)."""
    return Plan(Sources(**sources))
