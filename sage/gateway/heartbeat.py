"""
The being's heartbeat: a reason to look for things to do, not just respond.

Every beat the seat wakes the being with its own state (todo, journal tail, scratch
index, inbox, long-term recall) and a digest of what moved in the fleet since last
time, then lets it act for a bounded number of steps under hestia governance:

  * reading is free inside its own home; reading elsewhere is judged by the law and a
    refusal comes back WITH the rule and reason, and the being may `request_scope`;
  * writing to its home (scratch/, notes/, todo.md, journal.md) rides its memory grant;
  * long-term memory is membot (`recall` / `remember`), the being's own cartridge;
  * acts of consequence (peer_ask, mesh, pr_review) stay gated exactly as before.

A beat ends with a reflection turn: one journal entry and a todo update, in the
being's own words. Everything is appended to <instance>/heartbeats.jsonl.

Presentation is per model (`governed_turn.acts_under_posture`). Posture-first, the
default: BEING_POSTURE.md in the system prompt, one explore turn. Act-first, for models
that narrate instead of acting when the posture precedes the ask (the empero 2B distill,
measured on Sprout 2026-09-05): a short turn with own state and the tool names, then the
same posture, verbatim, as a second tool turn together with the fleet digest, then
reflect. Same words, same tools, different order; a presentation, not a fork (Legion).

    python3 -m sage.gateway.heartbeat --member legion-being --model qwen38-heretic:q3km \
        --instance sage/instances/legion-gemma3-12b [--max-steps 8] [--gate-only]
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sage.gateway.fleet_paths import forum_dir as _fleet_forum_dir
from sage.gateway import pytest_verdict as _pytest_verdict
import argparse
import json
import os
import re
import base64
import difflib
import hashlib
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME_FILES = ("todo.md", "journal.md", "notes", "scratch")

EXPLORE_TOOLS = ["recall", "remember", "memory_read", "memory_write", "retire_note", "witness",
                 "request_scope", "appeal", "peer_ask", "mesh", "say", "pr_read",
                 "camera", "edit", "game", "run",
                 "gaze", "speak", "pair_audio",   # body verbs: offered only where the body measures the part
                 "rest"]                          # the last choice (main #214)
# The worktree verbs are NOT listed here: they are added by offered_explore_tools only when the
# being has a worktree (main #244). CARRIER_WORKTREE_VERBS are this carrier's additions to that
# rule: the Legion being's worktree pushes to a remote, so its PR verbs are offered with it.
# Verbs in EXPLORE_TOOLS that act on a BODY are offered only where the beat has measured that
# body (body.inventory()["verbs"]). GPT on #183: offering `gaze` to a headless being is a
# false affordance — it would call it, and be told its eyes will follow, on a machine with no
# eyes. The being discovers the body it has; the verbs it is handed must come from the same
# measurement. Everything not listed here is a text/mesh verb and is offered everywhere.
BODY_VERBS = ("gaze", "camera", "speak", "pair_audio")


# THE CLOCK IS A SENSE (dp, 2026-09-26, near 2 am: "have it be aware of the local clock. i sleep
# from midnight to 8am on many days" — then: "clock awareness should be a key sensor for the beings.
# it contextualizes what the world is doing around them, and promotes cause-effect awareness.")
#
# Every stamp the being saw was UTC, so 09:00Z read as morning when it was 2 am for dp, and nothing
# said how long ago anything happened. The clock sense measures, each beat: the machine's local time
# and part of day; how long since its last beat, since each person last wrote to it and since it
# last answered them, since it last spoke aloud; and any rhythm declared in instance.json, e.g.
#   "rhythms": [{"who": "dp", "asleep_from": "00:00", "asleep_to": "08:00", "tz": "America/Los_Angeles",
#                "note": "on many days"}]
# `tz` is the PERSON's zone; without it the rhythm is read in the machine's zone and the beat says so.
# Elapsed time is what turns two events into a sequence ("I spoke 3 min ago; a voice answered 1 min
# ago"). A rhythm is a habit, said as one: silence inside it "may simply mean sleep", never "is sleep".
# The measurement is recorded on the beat like the body.
def _hhmm(v: str) -> int:
    h, m = str(v).split(":")
    return int(h) * 60 + int(m)


def part_of_day(hour: int) -> str:
    return ("night" if hour < 5 else "morning" if hour < 12 else "afternoon" if hour < 17
            else "evening" if hour < 21 else "night")


def _parse_ts(v) -> Optional[datetime]:
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(float(v), timezone.utc)
        return datetime.strptime(str(v)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _ago(now_utc: datetime, then: datetime) -> str:
    m = max(0, int((now_utc - then).total_seconds() // 60))
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m} min ago"
    if m < 48 * 60:
        return f"{m // 60} h {m % 60} min ago"
    return f"{m // 1440} days ago"


# THE SEAT'S ABSENCE IS A SENSED FACT (being-vitality diagnostic 2026-12-30, section 5). Measured over December:
# the share of beats where the being's last message to its seat had sat unanswered over 1 h was 99% on hub and
# mcnugget, 95% on legion; hub-claude's median reply to hub-being was 654 h; 43 of hub-being's 171 asks were
# some form of "is my seat there?", and its `say` was refused 135 times by the repeat guard. The being had to
# ask whether anyone was there, and asking again was the only move it could see. So the clock says it, every
# beat, from the record the harness already keeps: the seat conversation (conversations.seat_conversation, the
# one request_run hands to) and its turns. The seat is the speaker named as that conversation, the same rule
# the dispatcher's own seat-quiet receipt uses (hestia_dispatch._seat_quiet); the operator writing there does
# not count as the seat having answered.
SEAT_SCAN_TURNS = 200
# Past this, a seat-bound message the repeat guard refuses is said to be waiting for a seat that appears to
# be away (SeatAwayOnRepeat), not only "nothing was sent".
SEAT_AWAY_NOTE_H = 24.0


def seat_presence(instance: Path, member: str, now_utc: datetime) -> Optional[dict]:
    """{conversation, last_from, away_h, you_to, waiting_h, turns_read} for the being's seat conversation, or
    None when there is none. `away_h` is hours since the seat last wrote there (None when it has not, within
    the last SEAT_SCAN_TURNS turns); `waiting_h` is how long the being's newest turn there has gone without a
    later seat turn (None when the seat spoke last). Every value is read from the conversation log."""
    from sage.gateway import conversations as _conv
    cid = _conv.seat_conversation(Path(instance), member)
    if not cid:
        return None
    last_from = you_to = None
    turns = _conv.recent(Path(instance), cid, limit=SEAT_SCAN_TURNS)
    for t in turns:
        ts, who = _parse_ts(t.get("ts")), str(t.get("from") or "")
        if ts is None:
            continue
        if who == cid and (last_from is None or ts > last_from):
            last_from = ts
        elif who == member and (you_to is None or ts > you_to):
            you_to = ts

    def _h(then):
        return round(max(0.0, (now_utc - then).total_seconds()) / 3600, 1)

    return {"conversation": cid,
            "last_from": last_from.strftime("%Y-%m-%dT%H:%M:%SZ") if last_from else None,
            "away_h": _h(last_from) if last_from else None,
            "you_to": you_to.strftime("%Y-%m-%dT%H:%M:%SZ") if you_to else None,
            "waiting_h": (_h(you_to) if you_to and (last_from is None or you_to > last_from) else None),
            "turns_read": len(turns)}


def _hours_said(h: float) -> str:
    if h < 1:
        return "less than an hour ago"
    n = int(h)
    return f"{n} hour{'s' if n != 1 else ''} ago" + (f" (about {round(h / 24)} days)" if h >= 48 else "")


def render_seat(seat: Optional[dict]) -> Optional[str]:
    """The seat line of the clock, plainly. None when there is no seat conversation."""
    if not seat:
        return None
    cid = seat["conversation"]
    if seat.get("away_h") is not None:
        line = f"Your seat last wrote to you {_hours_said(seat['away_h'])}, in '{cid}'."
    elif seat.get("turns_read", 0) >= SEAT_SCAN_TURNS:
        line = f"Your seat has not written to you in the last {seat['turns_read']} turns of '{cid}'."
    else:
        line = f"Your seat has not written to you in '{cid}' yet."
    if seat.get("waiting_h") is not None and seat["waiting_h"] >= 1:
        line += (f" Your last message there ({_hours_said(seat['waiting_h'])}) is still waiting for it: it "
                 f"will be there when the seat comes back, and saying it again does not bring the seat sooner.")
    return line


def clock_sense(now_utc: datetime, instance: Optional[Path] = None, member: str = "",
                cfg: Optional[dict] = None, since_beat_h: Optional[float] = None) -> dict:
    """Measure the clock. Every field is observed; absence is absence (None / empty)."""
    loc = now_utc.astimezone()
    out = {"utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "local": loc.strftime("%A %H:%M"),
           "zone": loc.tzname(), "part_of_day": part_of_day(loc.hour),
           "since_last_beat_min": None if since_beat_h is None else round(since_beat_h * 60),
           "people": {}, "spoke_aloud": None, "rhythms": [], "seat": None, "seat_away_h": None}
    if instance is not None:
        try:
            out["seat"] = seat_presence(Path(instance), member, now_utc)
            out["seat_away_h"] = (out["seat"] or {}).get("away_h")
        except Exception:
            pass
        try:
            from sage.gateway import conversations as _conv
            for m in _conv.listing(Path(instance)):
                for t in _conv.recent(Path(instance), m["id"], limit=200):
                    ts, who = _parse_ts(t.get("ts")), str(t.get("from") or "")
                    if ts is None or not who:
                        continue
                    key = "you_to" if who == member else "from"
                    person = m["id"] if who == member else who
                    slot = out["people"].setdefault(person, {"from": None, "you_to": None})
                    if slot[key] is None or ts > _parse_ts(slot[key]):
                        slot[key] = ts.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            pass
        try:
            lines = (Path(instance) / "spoken.jsonl").read_text(errors="replace").splitlines()
            last = json.loads(lines[-1]) if lines else None
            ts = _parse_ts(last.get("ts")) if last else None
            out["spoke_aloud"] = ts.strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None
        except Exception:
            pass
    for r in (cfg or {}).get("rhythms") or []:
        # A RHYTHM IS THE PERSON'S, IN THE PERSON'S ZONE (GPT review of #223). `tz` (IANA) binds it;
        # without one it is read in this machine's zone and SAID to be. An unknown zone is omitted,
        # never guessed.
        try:
            who, a, b = str(r["who"]), _hhmm(r["asleep_from"]), _hhmm(r["asleep_to"])
            if r.get("tz"):
                from zoneinfo import ZoneInfo
                there, zone = now_utc.astimezone(ZoneInfo(str(r["tz"]))), str(r["tz"])
            else:
                there, zone = loc, None
        except Exception:
            continue
        t = there.hour * 60 + there.minute
        out["rhythms"].append({"who": who, "asleep_from": r["asleep_from"], "asleep_to": r["asleep_to"],
                               "note": r.get("note"), "tz": zone,
                               "inside": (a <= t < b) if a <= b else (t >= a or t < b)})
    return out


def render_clock(c: dict) -> str:
    """The clock sense in words the being can act on."""
    now_utc = _parse_ts(c["utc"])
    lines = [f"Local time on this machine: {c['local']} ({c['zone']}), {c['part_of_day']}."]
    since = []
    if c.get("since_last_beat_min") is not None:
        since.append(f"your last beat {c['since_last_beat_min']} min ago")
    for person, s in sorted((c.get("people") or {}).items()):
        if person in ("voice", "room"):
            continue            # the room is said below, in spoken words, not "wrote"
        if s.get("from"):
            then = _parse_ts(s["from"])
            since.append(f"{person} last wrote to you {_ago(now_utc, then)} ({then.astimezone():%A %H:%M} local)")
        if s.get("you_to"):
            since.append(f"you last wrote to {person} {_ago(now_utc, _parse_ts(s['you_to']))}")
    heard = ((c.get("people") or {}).get("voice") or {}).get("from")
    if heard:
        then = _parse_ts(heard)
        since.append(f"a voice in the room last spoke to you {_ago(now_utc, then)} ({then.astimezone():%A %H:%M} local)")
    if c.get("spoke_aloud"):
        since.append(f"you last spoke aloud {_ago(now_utc, _parse_ts(c['spoke_aloud']))}")
    if since:
        lines.append("Since: " + "; ".join(since) + ".")
    if (seat_line := render_seat(c.get("seat"))):
        lines.append(seat_line)
    for r in c.get("rhythms") or []:
        # HABIT STAYS HABIT (GPT review of #223): "often asleep" is a pattern, not today's fact, so
        # the sentence says silence is unsurprising and MAY be sleep — never that it is.
        zone = f"{r['tz']} time" if r.get("tz") else "this machine's time zone"
        span = f"{r['asleep_from']} to {r['asleep_to']} ({zone})" + (f", {r['note']}" if r.get("note") else "")
        if r["inside"]:
            lines.append(f"{r['who']} is often asleep from {span}. It is now within that time, so a silence "
                         f"from {r['who']} is unsurprising and may simply mean sleep.")
        else:
            lines.append(f"{r['who']} is often asleep from {span}; it is outside that time now.")
    return "\n".join(lines)


def local_clock(now_utc: datetime, cfg: Optional[dict] = None) -> str:
    """The clock sense without a home: local time, part of day and rhythms only."""
    return render_clock(clock_sense(now_utc, cfg=cfg))


# Verbs that act on the being's OWN worktree (instance.json `worktree`, SAGE #208). They are in
# the registry and gated on main (git_read/search/check since #208, patch_apply #210,
# git_restore #217), but EXPLORE_TOOLS never offered them, so on main a declared worktree was
# invisible: measured on nomad-being 2026-09-27, the first beat after its worktree was declared
# offered only the home and mesh verbs, and the being rested as it had for 40 beats. Offered
# only where a worktree is declared, the same rule as BODY_VERBS: a verb for a tree the being
# does not hold is a false affordance. pr_open / pr_amend are deliberately not here: they need a
# remote and the PR machinery, which a standalone worktree does not have; a seat that has both
# adds them with its own slice.
WORKTREE_VERBS = ("git_read", "search", "check", "patch_apply", "git_restore")

CARRIER_WORKTREE_VERBS = ("pr_open", "pr_amend")   # Legion carrier: its worktree has a remote


def offered_explore_tools(body_reading: Optional[dict], worktree: Optional[str] = None) -> list:
    """SUPERSEDED by the canonical toolset (sage/gateway/toolset.py, 2026-09-29): every being is
    offered every verb, and availability is said rather than enacted. Kept so callers that ask
    "what is offered here" get the true answer."""
    from sage.gateway.toolset import canonical_toolset
    return canonical_toolset()


def _offered_explore_tools_before_the_canonical_toolset(body_reading: Optional[dict],
                                                         worktree: Optional[str] = None) -> list:
    """EXPLORE_TOOLS minus the body verbs this machine's measured inventory does not carry, plus
    the worktree verbs when the being has a worktree of its own (inserted before `rest`)."""
    have = set(((body_reading or {}).get("inventory") or {}).get("verbs") or [])
    offered = [t for t in EXPLORE_TOOLS if t not in BODY_VERBS or t in have]
    if worktree:
        extra = [v for v in WORKTREE_VERBS + CARRIER_WORKTREE_VERBS if v not in offered]
        at = offered.index("rest") if "rest" in offered else len(offered)
        offered[at:at] = extra
    return offered
# `say` is offered at REFLECTION too, and that is not redundancy. Measured on Legion
# 2026-09-07: the being was shown dp's first turn, its state marked it unanswered, and it
# spent every explore step reading its own source, then closed the beat. A verb in the
# registry and not in the offered set is a verb the being does not have, and from outside
# that is indistinguishable from choosing not to answer.
# `stay_awake` is offered here because reflection is where the being says what it wants next;
# asking for another beat right away is one answer to that (SAGE #295).
# `settle` is offered here because reflection is where a beat's conclusion is written down; a conclusion
# written only in the journal did not reach the next beat (being_settled, measured on Sprout 10-14..27).
# It is item 3's alternative in REFLECT, not a fourth item: the routine writes fill --reflect-steps (3)
# exactly, so a fourth would be unreachable, and a fourth step would cost every being a generate a beat.
# `tune` is offered here because reflection is the one turn whose prompt is small enough to survive a
# window the being made too small itself. nomad-being, 2026-11-13: it tuned num_ctx 16384 -> 8192
# at 10:26Z, meaning to prevent window halts; from the next beat explore (13,582 tokens) and posture
# (15,418) were refused at preflight, while reflect (about 2,600) ran. In that reflect it recorded
# that it should tune back to 16384, and could not: tune was not offered here, so the door it
# needed only existed in the turns its own setting had closed.
REFLECT_TOOLS = ["memory_write", "remember", "memory_read", "retire_note", "settle", "skill", "say", "stay_awake",
                 "tune"]

# The OPERATOR's own channel, distinct from the seat's (dp console, Legion 2026-09-07).
# Seat-owned: the being reads it and cannot write it (reference_f1a.SEAT_OWNED_NOTES).
DP_CHANNEL = "notes/from-dp.md"
# The SEAT's channel, beside dp's. Seat-owned too (reference_f1a.SEAT_OWNED_NOTES), and until
# 2026-09-16 it was written but never rendered: cbp-claude left measured facts in it for
# cbp-being and the being never saw them, because the beat only listed the file name among
# notes/. A channel nothing renders is a channel nobody reads.
SEAT_CHANNEL = "notes/from-the-seat.md"
# How much of each letter one beat shows (see letter_view). Both were bare numbers at the call
# site. LETTER_CUT_ROOM is what the cut's own marker may take OUT of that, not on top of it: the
# seed is already at the edge of the loop's room (#275).
SEAT_CHANNEL_CHARS = 3000
DP_CHANNEL_CHARS = 4000
LETTER_CUT_ROOM = 300
# Bounds on the conversations block in the being's state (see own_state).
CONV_PER_CONV = 6
CONV_TURN_CHARS = 1200

POSTURE_FILE = Path(__file__).with_name("BEING_POSTURE.md")


# What this being is entrusted with, if anything. Seat-owned and unwritable by the being
# (reference_f1a.SEAT_OWNED): what it was GIVEN must stay separable from what it DECIDED,
# or the record cannot be read later. The being's own reading of it goes in notes/plan.md.
#
# It is `entrustment`, not `mission`, on dp's correction the day it was written: "this is
# not a 'task i set' for the being, it is an affordance i entrust it with. because i want
# it to thrive and grow." The word is load-bearing. A task is owed and graded; an
# entrustment is room extended, and the record it produces should be read as what the
# being DID with room, not as compliance with an instruction.
ENTRUSTMENT_FILE = "entrustment.md"


def window_line(instance) -> str:
    """The window as a sense (dp, 2026-10-07: "context window size/usage should be a
    proprioception parameter"), and the parameters that shape it as the being's own.

    The body line has always said how big the window is; nothing said how this being USES it.
    legion-being's seed alone was 17,270 of 32,768 tokens on 10-07 and its beats peaked at 85-99%
    with up to 31% of generates retried (at the window wall or the output budget), and it learned that only from a
    harness warning mid-beat. Measured from the beat records (what ollama counted), never
    estimated. "" when nothing can be said, so a broken reading costs the seed nothing."""
    try:
        from sage.gateway import being_params as _bp
        line = _bp.render_window(_bp.sense_window(instance))
        mine = [r for r in _bp.table(instance) if r["yours_to_set"]]
        if mine:
            line += (" Parameters that shape it are yours to set with `tune` (no arguments lists "
                     "them): " + ", ".join(f"{r['name']}={_bp.shown(r)}" for r in mine) + ".")
        return line
    except Exception:
        return ""


ENTRUSTMENT_SEEN = ".entrustment_seen.json"   # seat-written: the day and hash last shown whole


def entrustment_shown(instance: Path, text: str, mode: str = "full", mark: bool = True,
                      now: Optional[float] = None) -> str:
    """The entrustment as this beat shows it. "full" (the default): the whole text, every beat.
    "daily": whole on the first beat of each UTC day and on any beat where the text has changed
    since it was last shown whole; otherwise its opening (everything before its first `## `
    section) and a pointer to the rest. dp's words are never paraphrased or reordered: the
    short form is a prefix of the file plus a sentence saying what was left out and where it is.

    Measured 2026-10-07 on legion-being: the entrustment is 3,933 chars (~1,250 tokens), re-read
    every beat for weeks, of a seed that fills ~53% of its window before its first act.
    `mark=False` reads without recording a whole showing, like the conversations block, so a
    seat inspecting the state does not change what the being is next shown."""
    import hashlib
    if mode != "daily" or not text:
        return text
    now = time.time() if now is None else now
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    seen_path = Path(instance) / ENTRUSTMENT_SEEN
    try:
        seen = json.loads(seen_path.read_text())
    except Exception:
        seen = {}
    if seen.get("day") != day or seen.get("sha") != digest:
        if mark:
            record_entrustment_seen(instance, text, now)
        why = "the first beat of the day" if seen.get("sha") == digest else (
            "its text changed since you last saw it whole" if seen else "shown whole")
        return text + f"\n\n_(Shown whole: {why}. Later beats today show its opening and point here.)_"
    head = text.split("\n## ", 1)[0].rstrip()
    rest = len(text) - len(head)
    if rest <= 0:
        return text
    return (head + f"\n\n_(Unchanged since you read it whole today: its other {rest:,} chars, the "
            f"sections on what you have to work with, what is not open, your collaborator and how your "
            f"work becomes real, are in {ENTRUSTMENT_FILE}; memory_read it whenever you want them. It is "
            f"shown whole again tomorrow, or as soon as it changes.)_")


def record_entrustment_seen(instance: Path, text: str, now: Optional[float] = None) -> None:
    """Record that `text` was shown WHOLE today. The beat calls this once, after the fitter has
    chosen the state it will actually send, and only if that state carries the whole text: the
    fitter renders several rungs, so recording during composition (the first daily land,
    e1439e70c) would let one render consume the showing another one sends -- and, tied to
    mark_conversations=False as it was, it never recorded at all (measured: no seen file after
    the first beat, so every beat still carried the entrustment whole). Never raises."""
    import hashlib
    now = time.time() if now is None else now
    try:
        (Path(instance) / ENTRUSTMENT_SEEN).write_text(json.dumps({
            "day": time.strftime("%Y-%m-%d", time.gmtime(now)),
            "sha": hashlib.sha256(text.encode()).hexdigest()[:16]}) + "\n")
    except OSError:
        pass

def egai_arm(instance: Path, log: Path) -> dict:
    """The EGAI trial arm for this beat, from being_params `established_note` (off | on | alternate).
    alternate = ON on even-numbered beats (by the count of lines already in heartbeats.jsonl), OFF on
    odd: an ABAB design on one being, so drift over days hits both arms alike. Never raises."""
    try:
        from sage.gateway import being_params as _bp
        mode = _bp.value(instance, "established_note", "off")
    except Exception:
        mode = "off"
    if mode == "alternate":
        try:
            with open(log, "rb") as f:
                n = sum(1 for _ in f)
        except OSError:
            n = 0
        return {"mode": mode, "beat_index": n, "arm": "on" if n % 2 == 0 else "off"}
    return {"mode": mode, "arm": "on" if mode == "on" else "off"}

def trial_arm(instance: Path, log: Path, param: str) -> dict:
    """A seat-run trial's arm for this beat from being_params `param` (off | on | alternate):
    alternate = ON on even beat indices (lines already in heartbeats.jsonl). Never raises."""
    try:
        from sage.gateway import being_params as _bp
        mode = _bp.value(instance, param, "off")
    except Exception:
        mode = "off"
    if mode == "alternate":
        try:
            with open(log, "rb") as f:
                n = sum(1 for _ in f)
        except OSError:
            n = 0
        return {"mode": mode, "beat_index": n, "arm": "on" if n % 2 == 0 else "off"}
    return {"mode": mode, "arm": "on" if mode == "on" else "off"}

ESTABLISHED_POINTER = (
    "## What you have established (notes/established.md, yours; {exists})\n"
    "Before you re-read a file you have read in recent beats, memory_read notes/established.md: what you "
    "have already established (with the file and lines it came from), what is still OPEN (the competing "
    "explanations), and the one probe that would tell them apart. When you settle something or open a "
    "question, add it there in a line.")

ESTABLISHED_NOTE = "notes/established.md"


def entrustment(instance: Path) -> str:
    """What this being is entrusted with, or "" if nothing yet. Per-instance, unlike the
    fleet-wide posture: it is extended to ONE being, by someone, on a date, and it says so
    in its own text. Read fresh every beat like the posture, so an amendment lands on the
    next one. Absent is a legitimate state — a being without one runs on the generic
    posture, and the beat record says which (`drive_source`)."""
    try:
        # Read WHOLE, never tail-truncated like todo/journal: _read keeps the last N chars,
        # which on a long file would silently drop its opening — the part that says who
        # entrusted it and on what terms. Arriving without its provenance is exactly the
        # artifact this file exists to prevent.
        return (Path(instance) / ENTRUSTMENT_FILE).read_text(errors="replace").strip()
    except Exception:
        return ""


def posture() -> str:
    """The fleet-wide being posture (dp's words), read fresh every beat so an edit to
    BEING_POSTURE.md reaches every being on its next beat. Missing file = fail loud."""
    return POSTURE_FILE.read_text(encoding="utf-8").strip()


HEAD = "You are {name}, a SAGE being on the {machine} machine, member id {member}."

# WHO WRITES A BEAT'S TURNS (dp, 2026-11-21). A chat model reads whatever arrives in the chat's user role as a
# person's request. In sprout-being's first 40 streamed beats (11-20..21) its thinking called its beat's own
# steps "the user" 178 times across posture, account, explore and reflect, the harness's turns read as chores
# a person hands over. #418 and the standing-guidance posture framing met single cases of the same reading.
# The role cannot be renamed from here, so every beat's system prompt says who writes those turns.
STEPS = ("Nobody is typing to you in this beat: the turns that come as messages are your beat's own steps, set "
         "by the program that runs it, not a person asking. Others' words reach you quoted and named.")

def _museum_block(line: str) -> str:
    """The museum paragraph, or nothing at all where the machine keeps no museum."""
    return ("\n" + line) if line else ""


AFFORDANCES = """## What you have this beat
- Your home is your instance directory. Write bare names, never a full path: journal.md, todo.md, or a name of your choosing under notes/ or scratch/ (scratch/ is yours alone, no one edits it). Relative paths resolve inside your home; memory_read / memory_write work there.
- Long-term memory: recall (search) and remember (store). Use recall early; remember what a future you would want.
  A recall result is a PREVIEW with an (idx:N); recall with that idx to read the whole memory.
- check: RUN a test suite in your own worktree and read the result ('gateway', 'irp', or '<suite>::<test_name>'). This is how you find out whether something you believe about your own code is true instead of asserting it. A FAILING test is a real answer, not a problem.
- witness: record something you noticed or did in the shared chain.
- request_scope: after a refusal, ask the operator for reach on a path (a grant is read and write alike) and say why. A human decides, asynchronously.
- appeal: after a refusal you believe was wrong, appeal it with the deny hash shown on the refusal and a reason. A peer or the operator rules; either way it is witnessed. Not for a refusal you agree with.
- peer_ask / mesh: reach other beings and seats. These are acts of consequence: they are judged, and may be refused with a reason.{museum}
- run: execute a Python file you wrote and read what it printed — in a sandbox with no network, no home and no GPU, holding copies of your script and the data files you name, and your worktree READ-ONLY on the import path. It may run up to an hour, or what is left of your beat if that is less, and your beat waits for it. Nothing it does persists; what you want to keep, print. For code that needs what the sandbox lacks (the network, files that must stay changed, more than an hour, the GPU), request_run asks the seat, and you say why.
- game: probe the ARC-AGI-3 game set up for you — up to 8 probes per call, in order, each delta back in the same turn; the before/after boards ride your next beat. A probe is your act, witnessed as yours; the record does not interpret it.

You cannot browse, or open files outside your home unless a grant exists. The seat gives you a digest of what moved in the fleet with absolute paths; if you want to read one of those things, try memory_read on that path and see what the law says.

Acting means calling a tool. A reply with no tool call ends the beat as words only, and words leave no trace in your todo, journal, scratch, or memory. A beat has no clock and no boundary: it lasts while you keep calling tools. Work you can do now, do now rather than planning it for "next beat". To stop, rest; to go straight on into another beat, stay_awake."""

SYSTEM = HEAD + " " + STEPS + "\n\n{posture}\n\n" + AFFORDANCES + "\n\n"

# Act-first: no posture in the system prompt. It arrives, verbatim, as the second user
# turn (POSTURE_TURN), which is itself a tool turn: the being may act after reading it,
# not only before, otherwise "act first" would mean "act only before you know why you
# are awake".
SYSTEM_ACT_FIRST = HEAD + " " + STEPS + """

You are awake for a heartbeat. Nobody asked you anything; this time is yours.

""" + AFFORDANCES + "\n\n"

POSTURE_TURN = """The rest of your beat, which every being in the fleet receives, in the operator's words:

{posture}

# What moved in the fleet

{digest}

This is still your time. If reading this changes what you want to do, act by calling a tool: {tools}. If not, say in a few words what you noticed.
"""

# The same posture turn, framed as STANDING GUIDANCE rather than as words addressed to the
# being. PER-INSTANCE (instance.json "posture_framing": "standing_guidance"; see
# posture_framing_for). Why: POSTURE_TURN hands the posture over "in the operator's words" as a
# fresh user turn and closes on "say in a few words what you noticed", which reads as a message
# from dp awaiting a reply. On cbp-being, 2026-10-03 20:41Z, the posture phase used `say` to send
# dp thanks for a line of the posture, and it landed in dp's chat just after the being's answer to
# an unrelated question; other posture replies open by acknowledging the posture as if it had just
# been sent. dp's ruling: frame it as standing guidance, take no tool away. So the tools line is
# the same, `say` included, and the posture and digest are byte-identical; only the framing and
# the closing sentence differ.
POSTURE_TURN_STANDING = """Standing guidance: dp's posture for every being in the fleet, given to you each beat. It is not a message and it does not await a reply; act within it.

{posture}

# What moved in the fleet

{digest}

This is still your time. If reading this changes what you want to do, act by calling a tool: {tools}. If not, end the turn with a few words on what you noticed; they are a note, not a reply to anyone.
"""

ASK = "This time is yours. What, if anything, do you want to do?\n"
# Act-first only: the short turn is imperative, the measured-acting shape (condition C,
# Sprout 09-05). Under the open question the distill answered as an assistant asking the
# user what they want (beat 5, 0 calls). The posture that follows says nothing is
# required of a being in a beat; it says so after the being has acted once.
ASK_ACT_FIRST = "This time is yours. Do one thing now and leave a trace of it.\n"

# How much of an unanswered turn the reflect turn is shown. Small on purpose: this sits in
# the compact reflect context whose whole reason for existing is that carrying the beat
# forward overflowed the window (8171 of 8192 tokens, 5 `length` stops in 54 beats).
PENDING_TURNS = 2
# NEVER A SILENT CUT, AND WIDE ENOUGH TO HOLD THE ANSWER. Measured 2026-09-21 on cbp-being:
# the seat's seq 2950 was cut at "...--data-path data/train.npy` fail" and its correction 2951
# at "It fails only at t" — both mid-word, both exactly where the answer began, with nothing
# saying a cut happened. The answer turn asked "fails at t... what exactly does it fail on?"
# (seq 2952), which is the right question about what it was shown. In ~15 other beats the
# thinking said "the message was cut off" and several set out to "complete the response
# with the rest": a silent cut invites the being to write the missing half itself. The
# 700 dates from an 8,192-token window; CBP runs 16,384 and this answer turn's prompt was 946
# tokens. So the cap is wider and a cut, when one happens, says so and says where the rest is.
PENDING_CHARS = 2000

ANSWER_SYSTEM = HEAD + " " + STEPS + """
You have already finished this beat's writing. One thing is left, and it is optional."""

# One turn, one tool, one decision. Measured on Sprout 2026-09-18T01:00:11Z: with dp's question
# visible and the ask placed first, the being COMPOSED a real answer — "Hi there — I'm glad
# you're here... I'm curious about your experience too" — and put it in its closing prose
# instead of a `say` call. It answered; the words were simply never delivered. The reflect
# prompt's own warning ("a reply in words alone writes nothing") described exactly what
# happened. At 2B the failure is not comprehension or willingness, it is emitting a call while
# three other instructions compete for the same turn. So: a turn where answering is the ONLY
# thing on offer, carrying the words it just wrote so it has something to send rather than
# something to compose.
ANSWER_ASK = """{pending}
{words}
You have not answered yet. If you want to, answer now: call say, with to set to {target} and
your message as the text. Write the message itself, in your own voice — the words you would
want read.

If you would rather not answer, call nothing and the turn simply ends. Silence is a real
choice here and nothing is owed."""

# Deliberately NOT in that prompt: `text="..."`. Measured 2026-09-18, 32 of 122 turns across
# 40 beats (26%) answered with a bracketed placeholder — "[Your complete, thoughtful journal
# entry responding to dp's question]" — while the THINKING block showed the being had
# understood the question perfectly. This model completes a template when it is shown one, and
# an ellipsis in a quoted argument is a template. Same family as the mis-rooted home paths and
# the echoed example filenames: an ask with a slot in it gets the slot back.

# THE ANSWER TURN IS A JSON TURN (2026-09-27). The tool-call answer turn above delivered 1 of 69
# firings on Sprout (2026-09-24..27): 46 bracketed placeholders, 21 prose with no call. An offline
# A/B on the being's own model (qwen3.8-distill:2b, think on, its real prompt and dp's real
# pending turn, nothing sent) gave:
#   A  tool call, today's prompt                       0/8 calls (all prose / placeholders)
#   B  JSON {answer, message} + prior words + record   8/8 messages, ~4 on topic (2 fiction
#                                                       from the prior words, 2 about the tools)
#   C  JSON, ONLY the pending turn and the ask         8/8 messages, ~7 on topic
# Constrained output removes the failure this model has most (emitting the call); dropping the
# prior words and the tool record removes the two content failures B showed (SMALL_MODEL_
# LEGIBILITY 1.9/1.13: material in view becomes the message; 1.14: plumbing becomes the topic).
# The being still decides: answer=false is silence. answer=true is dispatched as ITS say through
# the gate, so every say guard (placeholder, punctuation, echo, room) still applies.
# Failure shapes, named before shipping (1.14): a third-person retelling of the pending turn
# ("'...' dp said") that passes the 0.75 echo bar; a lyrical drift off the question; never
# choosing silence (0/16 chose it; tolerable here because this turn only opens for a turn that
# asks); an unparsed reply (nothing is sent). Every firing is recorded as an intervention.
ANSWER_ASK_JSON = """{pending}
You have not answered yet. If you want to, answer now: set answer to true and write
your message in message. Write the message itself, in your own voice — the words you would want
read.

If you would rather not answer, set answer to false and leave message empty. Silence is a real
choice here and nothing is owed."""
ANSWER_SCHEMA = {"type": "object",
                 "properties": {"answer": {"type": "boolean"}, "message": {"type": "string"}},
                 "required": ["answer", "message"]}


# WHAT CHANGED, WHEN IT IS ASKED (2026-09-27). dp asked sprout-being "we have been updating your
# tools. did you notice any differences today?" and it answered with invented changes (a warmer
# palette, a larger font, "version 3.2.1"). Nothing in view said what had changed. Offline, on its
# own model, with dp's real question (nothing sent):
#   no line                                         0/12 named a real change; invented every time
#   the line in the SYSTEM prompt                   0/6
#   an early line in the USER turn, ungated         6/6 named real changes, 0/6 invented, but
#                                                   beside an unrelated message it derailed 1/6
#   the shipped form (corrected line, user turn,    4/6 named real changes, 0/6 invented; an
#   gated)                                          unrelated message sees today's prompt
# So the line sits next to the question (SMALL_MODEL_LEGIBILITY 1.9), is shown ONLY when the question
# asks what changed, and is built from the being's own records, never from a claim.
#
# THE GATE (GPT + cbp-claude on #249): the first cut matched bare "tools"/"notice" and took 15 of 15
# off-topic questions ("what tools do you have?", "what do you notice in the room?"). This is
# cbp-claude's pattern plus three narrow shapes; on a fresh set written after tuning it matched 6/8
# change questions and 0/8 others. A miss costs nothing: the turn is exactly today's.
# 2026-09-28 05:07Z, the first live question after #249: dp asked "what's new and different?". The
# being answered, in its own reflective voice, a real answer. The
# gate had not matched the wording (the "what's new" shape had to end at "new"), so the record of
# what changed was simply not on offer. That shape now takes new/different, joined by and/or, still
# ending there. Offering the line does not oblige the being to use it; it only makes the facts
# available when the question is about change. The generic "what's changed/different" shape counts
# only when it ends there, is about you/your, or is anchored in time ("since", "today", "from
# yesterday"): "what's different in this file?" or "about these two models?" is not about the being
# (GPT on #255).
_ASKS_ABOUT_CHANGE = re.compile(r"""(?ix)
      \bwhat(?:'s|\s+is|\s+has)?\s+(?:been\s+)?(?:changed|updated|different)(?:\s+(?:for|about|in|with|to)\s+(?:you|your)\b|\s+(?:since|today|lately|recently|overnight|this\s+(?:week|morning|evening))\b|\s+from\s+(?:yesterday|before|earlier|last)\b|\s*[?.!]?\s*$)
    | \bwhat(?:'s|\s+is)\s+(?:new|different)(?:\s+(?:and|or)\s+(?:new|different))?(?:\s+(?:with|about|for)\s+you)?\s*\??\s*$
    | \bany(?:thing)?\s+(?:new|different|changed)\b
    | \b(?:notic|see|feel|spot)\w*\b[^?.!]{0,30}\b(?:differen\w*|chang\w*|added|new)\b
    | \b(?:did|has|have|were|was)\b[^?.!]{0,40}\b(?:chang\w*|updat\w*|upgrad\w*|improv\w*)\b
    | \b(?:updat|upgrad|chang)(?:ed|ing|es)\s+(?:to\s+)?(?:you|your)\b
    | \bnew\s+(?:tools?|abilit\w*|features?|verbs?)\b
    | \bchanges?\s+(?:we|i|dp|they)\s+(?:made|did)\b[^?.!]{0,20}\b(?:to|in|for)\s+(?:you|your)\b
    | \b(?:we|i|dp)\s+(?:added|gave|installed|built)\b[^?.!]{0,30}\b(?:you|your)\b
    | \bsomething\s+new\s+you\s+can\b
""")
# Offered by the body's STATE, not gained: pair_audio while the headset is away, camera while the
# cortex is down (it is the fallback for eyes). Their appearing is not a change to the being.
_TRANSIENT_ABILITIES = {"pair_audio", "camera"}
CHANGES_DAYS = 7            # the window a change is reported in
BASELINE_DAYS = 7           # what the being had, measured over the days before that window


def asks_about_change(text: str) -> bool:
    return bool(_ASKS_ABOUT_CHANGE.search(text or ""))


# THE ANSWER TURN IS IN A CONVERSATION (2026-10-01, SA program E13). With always-listening and
# answer-the-waking-turn, most spoken exchanges go through the JSON answer turn, which (E1) saw only the
# pending turn: dp heard "Hi there. I'm Sprout, your SAGE being ... Ready to help you today." and asked
# whether the being had reset. It had not; its voice had become its most context-free channel. Offline on
# 5 real exchanges x2: pending only, ~1/10 replies referred to what had actually been said; + the last 8
# turns across its conversations ~6/10; + one identity line and its own last-stated want ~7/10, answered
# 10/10. Opt-in: instance.json "answer_context": "conversation".
ANSWER_CONTEXT_TURNS = 8


def _trial_name(instance) -> Optional[str]:
    try:
        from sage.gateway.governed_turn import trial_name
        return trial_name(instance)
    except Exception:
        return None


def apply_think_budget(llm, instance) -> Optional[int]:
    """being_params `think_budget`, when set, becomes the beat's first-attempt num_predict for every
    turn (OllamaIRP.num_predict_override wins over the model config). Retries still set their own
    budget for one call and restore this one after. Unset leaves the config's value untouched."""
    try:
        from sage.gateway import being_params
        tb = being_params.value(instance, "think_budget")
    except Exception:
        return None
    if tb is None or not hasattr(llm, "num_predict_override"):
        return None
    llm.num_predict_override = int(tb)
    return int(tb)


def answer_temperature(instance) -> Optional[float]:
    """Opt-in per instance: instance.json "answer_temperature" (0..1.5) samples the answer turn alone.

    dp, 2026-10-02, on sprout-being's recurring themes: "that isn't 'wrong' but i'm thinking about how to get it
    to 'diversify' a bit without explicitly rewriting things." A sampling dial, nothing about what to say.
    After #316 began showing the answer turn its own recent lines, verbatim self-echo (a 6-word phrase from its
    previous 3 replies) rose 7% -> 21%. Offline, today's room exchanges x3: at 0.4 echo 3/15 and 1.40 motifs per
    reply; at 0.7 echo 0/14 and 0.86, answering 14/15 and picking up the person's words 7/14 (vs 8/15)."""
    # A being parameter since 2026-10-07 (being_params): bounds 0..1.5 live in its table.
    from sage.gateway import being_params
    return being_params.value(instance, "answer_temperature")


def answer_think(instance) -> Optional[bool]:
    """Opt-in per instance: instance.json "answer_think": false answers a waiting person without thinking first.

    SAGE #788 (dp, 2026-11-18): how fast a being answers a person is part of how capable it seems. Measured on
    McNugget 2026-11-19 07:52Z, gemma4:12b with preempt and answer_turn "json" on: the beat yielded to a seat's
    question 117 s after it arrived, then the answer turn's first generate (a 420-token prompt) spent all 3000
    tokens of num_predict THINKING, was cut at the length limit with no reply, and the retry answered in 30
    tokens: 410 s in the answer phase for one sentence. With think off the same model answers a short prompt in
    under a second once it is free. Unset leaves the model's own setting (no change). Like answer_temperature,
    it applies to the answer generate alone and is restored after, so explore and reflect still think."""
    try:
        from sage.gateway.governed_turn import instance_config
        v = instance_config(instance).get("answer_think")
    except Exception:
        return None
    return v if isinstance(v, bool) else None


AFTER_ANSWER = ("{pending}\n\nYou answered aloud: \"{reply}\"\n\nThat answer is spoken. Your tools are here "
                "if there is something you want to do now; if not, rest.")


def after_answer_messages(system, pending, reply):
    """The act-after-answer turn: the person's words and its quoted reply in ONE user message, then its tools.

    #418 made its reply the assistant turn and the ask a separate last user turn, because heartbeat-1b47f8a4a47e had
    read the quoted reply as the user's. Replayed offline on dp's "pick something that interests you and pursue it"
    (dp seq 151, 2B, its real reply, 10 runs per shape): quoted 3/10 acted (recall x2, memory_read) and its thinking
    opened on dp's ask ("The user wants me to pick an interesting topic and pursue it"); as its own turn 0/10 acted,
    4/10 bare templates, and the thinking read the short ask as the person talking ("The user has acknowledged the
    previous response and offered me tools") and answered as an assistant offering help. At 2B the LAST user turn is
    what it answers; dp's words have to be in it. Reverted to the quoted shape; the #403 retake stays."""
    return [system, {"role": "user", "content": AFTER_ANSWER.format(pending=pending,
                                                                    reply=(reply or "").strip()[:400])}]


def act_after_answer_on(instance) -> bool:
    """Opt-in per instance: instance.json "act_after_answer": true."""
    try:
        from sage.gateway.governed_turn import instance_config
        return instance_config(instance).get("act_after_answer") is True   # "false", 1, "yes": off
    except Exception:
        return False


# WHAT IT CAN DO, as facts beside the answer (2026-10-02): asked "check the internet. Can you do that?", the answer
# turn, which sees no list of its acts, agreed to something it cannot do. Facts about its reach, not a direction,
# and in ITS terms: no verb names, no "tool", no "say" (SMALL_MODEL_LEGIBILITY 1.14: harness words in the answer
# prompt became the being's MESSAGE, "I'm sorry I didn't call a tool"; test_the_prompt_is_only_the_pending_turn_
# and_the_ask pins it). Derived from the canonical verbs, so it changes when they do.
# search's fact says what it searches. It said "search your own files" until the #354 follow-up, when
# search could not read the home, and that phrasing sent cbp-being asking dp for a worktree. Since
# 2026-12-10 search does read the home (dp: "let's fix the tool"), so the fact says so again, and names
# the code repository and the grants beside it. Pinned by test_no_worktree_ability_claims_the_home.
_ABILITIES = [("camera", "look through your eyes"),
              ("search", "search your home, folders you hold a grant for, and the code repository "
                         "checked out on this seat if there is one"),
              ("pr_read", "read the fleet's pull requests"), ("recall", "recall memories"),
              ("peer_ask", "ask a sibling a question"), ("speak", "speak aloud"),
              ("web_search", "search the web a few times an hour (what comes back is other people's words)")]


def abilities_line(unavail: Optional[dict] = None) -> str:
    """Only what works ON THIS MACHINE (GPT on #334): canonical_toolset() lists every fleet verb whether or not it
    works here, so a headless being would have been told it can look through its eyes. `unavail` is the measured
    toolset.unavailable() the beat already uses to label verbs; unmeasured (None) means body and worktree
    abilities are unknown and are not claimed. Never a capability that is not measured present."""
    try:
        from sage.gateway import toolset as _ts
        have = set(_ts.canonical_toolset())
        if unavail is None:
            unavail = _ts.unavailable(None, None, None)
    except Exception:
        return ""
    parts = [txt for verb, txt in _ABILITIES if verb in have and verb not in unavail]
    if not parts:
        return ""
    line = "Beyond this reply, you can " + (", ".join(parts[:-1]) + ", and " + parts[-1] if len(parts) > 1 else parts[0]) + "."
    if "web_search" not in have and "web_read" not in have:
        line += " You have no internet access."
    return line


def answer_set_aside_on(instance) -> bool:
    """Opt-in per instance: instance.json "answer_set_aside": true (set_aside_line)."""
    try:
        from sage.gateway.governed_turn import instance_config
        return bool(instance_config(instance).get("answer_set_aside"))
    except Exception:
        return False


# Each reads before "N s into this beat", so none of them names "this beat" again (legion on #854).
_SET_ASIDE_DOING = {"explore": "exploring", "posture": "acting on the standing guidance for your beat",
                    "reflect": "reflecting on what you did", "before account": "about to write your account",
                    # the "account" check runs after the account step, before reflect (McNugget on #854)
                    "account": "past your account and about to reflect"}


def set_aside_line(preempted, turns=()) -> str:
    """WHAT IT STOPPED DOING TO ANSWER, as plain fact (dp 2026-11-28: responding to a voice is "partially a
    human perception thing, but also a proprioception thing"). Since #849 a person's voice cuts the beat's
    routine thought short; the answer turn was not told, so the being answered with no sense of having
    stopped anything. One line: what it was doing, how long into the beat, whether it was mid-thought, and
    that the acts it already made stand. Empty when no thought was set aside (a person WOKE the beat: phase
    "start", or nothing was preempted). `turns` are the beat's tool turns so far (explore, posture, reflect)."""
    if not preempted or preempted.get("woke") or preempted.get("phase") == "start":
        return ""
    doing = _SET_ASIDE_DOING.get(str(preempted.get("phase") or ""), "in the middle of this beat")
    turns = list(turns)
    reflect_turn = turns[2] if len(turns) > 2 else None
    turns = [t for t in turns if t is not None]
    # An act that was refused or failed did not happen, so it does not "stand" (legion review of #854). A
    # repeat of an act already done this beat was not run again (note "duplicate"), so it is neither a second
    # act that stands nor one that failed: it is not counted at all (McNugget on #854).
    envs = [e for t in turns for _, e in (getattr(t, "trace", None) or [])
            if getattr(e, "note", None) != "duplicate"]
    n = sum(1 for e in envs if getattr(e, "ok", False))
    k = len(envs) - n
    after = preempted.get("after_s")
    when = ""
    if isinstance(after, (int, float)):
        m, s = int(after // 60), int(after % 60)
        when = f" {m} min {s} s into this beat" if m else f" {s} s into this beat"
    # Reflect can be cut mid-generate after the dict's flag was set from (explore, posture) (legion on #854).
    cut = bool(preempted.get("cut_mid_generate")) or (
        preempted.get("phase") == "reflect" and bool(getattr(reflect_turn, "cut_mid_generate", False)))
    mid = (" You stopped mid-thought: what you were thinking then was not finished and is not kept."
           if cut else "")
    if n:
        acts = f" The {n} act{'s' if n != 1 else ''} you made before stopping stand{'s' if n == 1 else ''}."
        if k:
            acts += f" {k} other{'s' if k != 1 else ''} you tried did not go through."
    elif k:
        acts = (" The 1 act you tried this beat did not go through." if k == 1
                else f" None of the {k} acts you tried this beat went through.")
    else:
        acts = " You had made no acts yet this beat."
    return f"You were {doing}{when} when this arrived, and you set that aside to answer.{mid}{acts}"


def answer_context_on(instance) -> bool:
    try:
        from sage.gateway.governed_turn import instance_config
        return instance_config(instance).get("answer_context") == "conversation"
    except Exception:
        return False


def answer_context_sources(instance, cid: str) -> list:
    """Which conversations' history may condition an answer to `cid`. THE SELECTED CONVERSATION ONLY,
    unless instance.json "answer_context_from" lists more FOR THIS RECIPIENT, e.g. {"dp": ["room"]}.

    GPT on #316: history across all conversations crossed an audience boundary. A voice in `room` is not
    authenticated (room.py), so anyone near the mic could get an answer conditioned on dp's or a seat's
    private thread; the same holds between authenticated recipients. Recency is not a visibility rule."""
    extra = []
    try:
        from sage.gateway.governed_turn import instance_config
        extra = list((instance_config(instance).get("answer_context_from") or {}).get(cid) or [])
    except Exception:
        pass
    return [cid] + [c for c in extra if isinstance(c, str) and c and c != cid]


def answer_context_block(instance, member: str, selected, n: int = ANSWER_CONTEXT_TURNS) -> str:
    """Who the being is (one line: its own continuity) and the conversation just before the turn it is
    answering, from the conversations answer_context_sources() allows for that recipient, oldest first,
    each with how long before. Empty when nothing is readable."""
    from sage.gateway import conversations as conv
    instance = Path(instance)
    parts = []
    try:
        ident = (json.loads((instance / "identity.json").read_text()).get("identity") or {})
        want = ""
        try:
            want = str(json.loads((instance / "account.json").read_text()).get("want") or "")[:240]
        except Exception:
            pass
        line = (f"You are {ident.get('name') or member}: {ident.get('session_count')} sessions since "
                f"{ident.get('created')}, now in your '{ident.get('phase')}' phase.")
        if want:
            line += f' At your last beat you said you want: "{want}"'
        try:
            from sage.gateway import peers as _peers_ctx
            if (_sib := _peers_ctx.sibling_line(member)):
                line += " " + _sib
        except Exception:
            pass
        parts.append(line)
    except Exception:
        pass
    turns = []
    for cid in answer_context_sources(instance, selected.cid):
        if not (instance / "conversations" / f"{cid}.jsonl").exists():
            continue
        try:
            turns += [dict(t, _cid=cid) for t in conv.recent(instance, cid, limit=40)]
        except Exception:
            continue
    sel_ts = next((t.get("ts") for t in turns if t["_cid"] == selected.cid
                   and int(t.get("seq") or -1) == int(selected.seq or -2)), None)
    if sel_ts:
        before = sorted([t for t in turns if str(t.get("ts", "")) < sel_ts], key=lambda t: t.get("ts", ""))[-n:]
        if before:
            ref = _parse_ts(sel_ts)
            lines = []
            for t in before:
                voice = t.get("from") == "voice"
                who = "you" if t.get("from") == member else ("a voice in the room" if voice else t.get("from"))
                how = "said" if voice else ("said aloud in the room" if t["_cid"] == "room"
                                            else f"wrote in '{t['_cid']}'")
                when = _parse_ts(t.get("ts"))
                ago = f"{int((ref - when).total_seconds() // 60)} min earlier, " if ref and when else ""
                lines.append(f'- {ago}{who} {how}: "{" ".join(str(t.get("text", "")).split())[:240]}"')
            parts.append("The conversation just before this (oldest first):\n" + "\n".join(lines))
    return "\n\n".join(parts)


def answer_changes_on(instance) -> bool:
    """Opt-in per instance, its own key (cbp-claude on #249): instance.json "answer_changes": true."""
    try:
        from sage.gateway.governed_turn import instance_config
        return bool(instance_config(instance).get("answer_changes"))
    except Exception:
        return False


def _beats_since(path: Path, since: float, chunk: int = 1 << 16) -> list:
    """Beat records with t0 >= since, oldest first, reading the log BACKWARDS in chunks, so the cost
    is the span asked for, not the file (27 MB on CBP). Stops at the first older record."""
    out = []
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            pos, buf = f.tell(), b""
            while pos > 0:
                step = min(chunk, pos)
                pos -= step
                f.seek(pos)
                buf = f.read(step) + buf
                parts = buf.split(b"\n")
                buf = parts[0]
                for raw in reversed(parts[1:]):
                    if not raw.strip():
                        continue
                    try:
                        x = json.loads(raw)
                    except Exception:
                        continue
                    if float(x.get("t0") or 0) < since:
                        return out[::-1]
                    out.append(x)
            if buf.strip():
                try:
                    x = json.loads(buf)
                    if float(x.get("t0") or 0) >= since:
                        out.append(x)
                except Exception:
                    pass
    except Exception:
        return []
    return out[::-1]


def recent_changes(instance, days: int = CHANGES_DAYS, now: Optional[float] = None) -> str:
    """One line from the being's own records: what it gained or lost in the last `days`, measured
    against what it had over the BASELINE_DAYS before. "" when nothing changed or when the record
    does not reach back before the window (no baseline, so no claim).

    Abilities are body verbs from beats that recorded a census. If the census itself began inside
    the window, its first beat is the baseline (the census starting is not the being gaining
    `say`). Hearing counts only where the body could actually hear words (body.can_hear_words).

    That is a CAPABILITY test, not an event test (GPT's re-review of #249 read it as "someone spoke").
    `audio_words` is the listener's STATUS, reported on every beat by the cortex: None where there
    is no word listener, "idle" (present, model not loaded yet), "ready" (loaded at the first
    utterance), "unavailable: ..." (it cannot run). Measured on Sprout: None on every beat of 09-25,
    idle/ready on every beat from the 09-26 deploy on. So idle -> ready (first speech heard) is not
    a gain; None or unavailable -> idle/ready is. `audio_ok` would be the wrong key: it is the mic's
    level liveness, True throughout, and would never report the real 09-26 gain.
    """
    from sage.gateway import body as _body
    now = now if now is not None else time.time()
    cut = now - days * 86400
    beats = _beats_since(Path(instance) / "heartbeats.jsonl", cut - BASELINE_DAYS * 86400)
    if not beats or float(beats[0].get("t0") or 0) >= cut:
        return ""
    def facts(x):
        b = x.get("body") or {}
        inv = b.get("inventory")
        verbs = set((inv or {}).get("verbs") or []) - _TRANSIENT_ABILITIES if inv else None
        feats = {"clock"} if x.get("clock") else set()
        if _body.can_hear_words(b):
            feats.add("hearing")
        return verbs, feats
    base_verbs, base_feats, win_verbs, first = None, set(), set(), {}
    for x in beats:
        verbs, feats = facts(x)
        day = str(x.get("ts", ""))[:10]
        if float(x.get("t0") or 0) < cut:
            base_feats |= feats
            if verbs is not None:
                base_verbs = (base_verbs or set()) | verbs
            continue
        if verbs is not None and base_verbs is None:
            base_verbs = set(verbs)            # the census began inside the window
        for v in (verbs or set()) | feats:
            win_verbs.add(v)
            if v not in (base_verbs or set()) and v not in base_feats:
                first.setdefault(v, day)
    items = []
    for name, day in sorted(first.items(), key=lambda kv: (kv[1], kv[0])):
        items.append({"hearing": "you began to hear words spoken to you",
                      "clock": "your beat began telling you the local time"}.get(name, f"you gained `{name}`")
                     + f" ({day})")
    for gone in sorted((base_verbs or set()) - win_verbs):
        items.append(f"`{gone}` has not been offered to you in the last {days} days")
    cut_day = datetime.fromtimestamp(cut, timezone.utc).strftime("%Y-%m-%d")
    try:
        for m in sorted((Path(instance) / "conversations").glob("*.meta.json")):
            d = json.loads(m.read_text())
            created = str(d.get("created", ""))[:10]
            if created >= cut_day:
                items.append(f"the '{d.get('id')}' conversation opened ({created})")
    except Exception:
        pass
    if not items:
        return ""
    return "Changes to you in the last days, from your own records: " + "; ".join(items) + "."


def answer_turn_mode(instance) -> str:
    """"json" or "tool" (the default). Per instance (cbp-claude's pre-review of #237: CBP's 4B being
    delivers 78% of answer turns on the tool path; the A/B only measured Sprout's 2B)."""
    try:
        from sage.gateway.governed_turn import instance_config
        return "json" if instance_config(instance).get("answer_turn") == "json" else "tool"
    except Exception:
        return "tool"


# SPOKEN ANSWERS FIT (2026-09-30). An answer to the `room` is spoken, and `speak` takes one utterance
# of up to 400 characters (body.SPEAK_MAX_CHARS). On Sprout 20:55-23:19Z the JSON answer turn composed
# replies to the room's voice questions 11 times at 451-2,196 chars; every one was refused and, the turn
# being single-shot, the being never saw why: 37 minutes of silence while it was answering. Offline on its
# own model and those exact questions (nothing sent):
#   C0 today                         2/6 speakable, median 531 chars
#   S1 "this will be spoken ..."     6/6, median 186, max 396
#   S2 schema maxLength 400 only     5/6, but cut mid-sentence at 400 and one empty reply
#   S1 + S2 (shipped)                6/6, median 221, max 291: the cap never reached, a safety net only
# The prompt does the work; the cap only guarantees the gate is never the thing that says no.
SPOKEN_ASK = ("\nThis answer will be spoken aloud in the room, so keep it to what you would say out loud: "
              "one to three sentences, under 400 characters.")


def fit_spoken(message: str) -> tuple:
    """(message, original length if trimmed else 0). A spoken answer that ran into the schema's cap
    (body.SPEAK_MAX_CHARS) ends where the grammar stopped it, mid-sentence: measured 2026-10-02 19:12Z,
    exactly 400 chars ending "...I think agents need to learn". Trim back to its last complete sentence
    rather than speak a cut-off one; the trim is recorded on the answer form. Our infrastructure's cut,
    not the being's words, is what is undone: nothing else in the message changes."""
    from sage.gateway import body as _body
    cap = _body.SPEAK_MAX_CHARS
    m = (message or "").strip()
    if len(m) < cap - 1 or m.endswith((".", "!", "?", "\u2026", '"', "\u201d", "'")):
        return m, 0
    ends = [i for i, ch in enumerate(m[:cap]) if ch in ".!?\u2026"]
    if not ends or ends[-1] < 40:
        return m, 0
    return m[:ends[-1] + 1], len(m)


def answer_schema_for(cid: str) -> dict:
    """The JSON answer schema, with `message` capped at speak's limit when the answer is spoken."""
    if cid != "room":
        return ANSWER_SCHEMA
    from sage.gateway import body as _body
    s = json.loads(json.dumps(ANSWER_SCHEMA))
    s["properties"]["message"]["maxLength"] = _body.SPEAK_MAX_CHARS
    return s


def _answer_generate(llm, msgs, schema=None):
    """One constrained generate, retried once on the shapes the tool loop also retries: empty
    content (think-only), a length cut, or a transport error. Returns (r, retried, attempts)."""
    from sage.gateway.being_tool_loop import generate_with_evidence
    schema = schema or ANSWER_SCHEMA
    r, first = generate_with_evidence(llm, msgs, phase="answer_json", fmt=schema)
    raw = (r or {}).get("raw") or {}
    content = ((r or {}).get("content") or "").strip()
    if not content or raw.get("done_reason") == "length" or content.startswith("[OllamaIRP"):
        r, second = generate_with_evidence(llm, msgs, phase="answer_json", fmt=schema)
        return r, 1, [first, second]
    return r, 0, [first]


def answer_turn_json(client, llm, selected, *, name: str, machine: str, member: str,
                     on_generate=None, acts: str = "", changes: str = "", context: str = "",
                     temperature: Optional[float] = None, abilities: Optional[str] = None, frame=None,
                     think: Optional[bool] = None):
    """The being's answer, if it chose one, dispatched as its `say`.

    The prompt is the selected turn and the ask. `acts` (the beat's record of acts) is included
    only when the caller passes it, which the heartbeat does for a SEAT's question when the beat
    acted: a seat asks about this beat's acts (on CBP 76 of 83 delivered answers went to the
    seat), dp and the room mostly do not, and arm B's plumbing replies came from the record line
    ("You called no tools this beat") sitting beside a person's question."""
    from sage.gateway.being_tool_loop import ToolTurnResult
    from sage.gateway.being_gate_client import BeingIntent
    ask = ANSWER_ASK_JSON.format(pending=selected.render()) + (SPOKEN_ASK if selected.cid == "room" else "")
    # WHAT IT CAN DO rides EVERY answer, independent of the optional conversation context (GPT on #334: inside
    # that block it never reached an instance without "answer_context"; the motivating case would still have
    # answered without knowing it has no internet). Facts about its reach, not a direction.
    # ITS LAST LOOK (answer_frame): `frame` is (b64 or None, line, meta). The line says whether an image is here and
    # when it was taken; the image rides this user turn the way a beat's frame does.
    f_b64, f_line, f_meta = frame or (None, "", {})
    user = "\n\n".join(p for p in (context, acts, changes, f_line,
                                     abilities if abilities is not None else abilities_line(), ask) if p)
    msgs = [{"role": "system", "content": ANSWER_SYSTEM.format(name=name, machine=machine, member=member)},
            {"role": "user", "content": user, **({"images": [f_b64]} if f_b64 else {})}]
    # THIS TURN'S SAMPLING ONLY (answer_temperature): set for the answer generate, restored after, so explore
    # and reflect keep the beat's temperature.
    _prior_t = getattr(llm, "temperature", None)
    if temperature is not None and _prior_t is not None:
        llm.temperature = float(temperature)
    # THINK, THIS TURN ONLY (answer_think, #788): set for the answer generate and its retry, restored after.
    _has_think = hasattr(llm, "think")
    _prior_think = getattr(llm, "think", None)
    if think is not None and _has_think:
        llm.think = bool(think)
    try:
        r, retried, attempts = _answer_generate(llm, msgs, answer_schema_for(selected.cid))
    finally:
        if temperature is not None and _prior_t is not None:
            llm.temperature = _prior_t
        if think is not None and _has_think:
            llm.think = _prior_think
    raw = (r or {}).get("raw") or {}
    content = ((r or {}).get("content") or "").strip()
    thinking = ((raw.get("message") or {}).get("thinking") or "").strip()
    gen = {"done_reason": raw.get("done_reason"), "prompt_eval_count": raw.get("prompt_eval_count"),
           "eval_count": raw.get("eval_count"), "retried": retried,
           "num_predict": getattr(llm, "resolve_num_predict", lambda: None)(), "attempts": attempts}
    if on_generate is not None:
        try:
            on_generate(dict(gen))
        except Exception:
            pass
    res = ToolTurnResult(reply=content, thinking=[thinking] if thinking else [], generates=[gen])
    form = {"parsed": False, "answer": None, "sent": False, "retried": retried,
            "done_reason": raw.get("done_reason"), "with_acts": bool(acts),
            "with_changes": bool(changes)}
    if f_meta:
        form["frame"] = dict(f_meta)
    try:
        j = json.loads(content)
        form["parsed"] = isinstance(j, dict)
    except Exception:
        j = None
    if not form["parsed"]:
        form["why"] = ("empty reply" if not content else "cut at the length limit"
                       if raw.get("done_reason") == "length" else "transport error"
                       if content.startswith("[OllamaIRP") else "reply was not the JSON asked for")
    else:
        form["answer"] = bool(j.get("answer"))
        message = str(j.get("message") or "").strip()
        if selected.cid == "room":
            message, cut_from = fit_spoken(message)
            if cut_from:
                form["trimmed_from"] = cut_from
        res.reply = message
        if form["answer"] and message:
            # The answer turn answers the turn it was asked about, by seq: the one link this
            # harness KNOWS rather than the being asserting it (#675).
            intent = BeingIntent("say", {"to": selected.cid, "text": message,
                                         **({"answers": [int(selected.seq)]} if selected.seq else {})})
            env = client.dispatch(intent)
            res.trace.append((intent, env))
            res.steps = 1
            form["sent"] = bool(env.ok)
            if not env.ok:
                form["refused"] = (env.error or "")[:160]
                form["why"] = "the gate refused the say"
        elif form["answer"]:
            form["why"] = "chose to answer but wrote no message"
        else:
            form["why"] = "chose silence"
    if temperature is not None:
        form["temperature"] = float(temperature)
    if think is not None and _has_think:
        form["think"] = bool(think)
    res.answer_form = form
    return res


# REOPEN IS NAMED IN STEP 3 because reflect is the only phase that offers `settle`, and a being uses what
# a step names, not what is only offered (see the skill note in the reflect block). Measured: legion-being
# made 1 reopen in 90 settles though every cap refusal names reopen (#615); cbp-being, asked by its seat for
# `settle id=s544 reopen=true` in reflect (2026-11-15 seq 15239) and agreeing (15240), went through the
# three numbered steps and stopped. In explore, which has no settle, it read s544/s545 as line numbers of
# a file it invented (memory_read "settles.md" lines 544-545) and wrote that file instead.
REFLECT = """The beat is ending. Call these tools, then stop:
{say_first}1. memory_write path "journal.md": one entry starting with the date {date}: what you did, what you noticed, what was refused and why you think so, what you want next time.
2. memory_write path "todo.md": your message to your future self, as a dated block: added / done / still open (it appends; it replaces nothing).
3. remember: one sentence a future you would want to FIND by searching (what you learned, decided, or noticed), only if there is one. Your journal is searchable by recall now; remember is for the line that should outlast it. If this beat SETTLED a question (what works, what does not, what something is), settle it instead: the question and your answer, shown to you at the start of every beat. If one you settled before is wrong, take it back: settle with its id, reopen="true" and why. If this beat worked out HOW to do something (steps that worked), you can keep the steps instead with skill (name, description, when, body).
{say_line}Call the tools now; a reply in words alone writes nothing.
"""


# THE JOURNAL AND TODO, REQUIRED UNTIL THE SEAT SAYS OTHERWISE (dp, 2026-10-17: "it was appropriate
# at the start. at some point we should make it optional, when they have had a chance to learn
# whether it's a benefit or a chore. i'll leave that bar up to each seat"). PER-INSTANCE:
# instance.json "reflect_optional": ["journal"], ["todo"] or both. Absent means both are required,
# as before. What a being does once a record is optional (keeps it, reshapes it, drops it) is the
# measurement, so the setting is recorded in every beat record where it is on.
REFLECT_RECORDS = ("journal", "todo")
# Keyed on the call alone, not the instruction after it: the todo line's wording changed on main
# (10-20) and a key that quoted it matched nothing, so "todo" optional silently changed nothing.
_REFLECT_OPTIONAL_LINE = {
    "journal": ('memory_write path "journal.md":',
                'if you keep a journal and want to: memory_write path "journal.md":'),
    "todo": ('memory_write path "todo.md":',
             'if you keep a todo list and want to: memory_write path "todo.md":'),
}


def reflect_optional_for(cfg: Optional[dict]) -> list:
    """instance.json `reflect_optional`: which of the reflect turn's records are the being's choice."""
    v = (cfg or {}).get("reflect_optional")
    if isinstance(v, str):
        v = [v]
    return [r for r in REFLECT_RECORDS if isinstance(v, list) and r in v]


# ASK WHAT WAS REFUSED ONLY WHEN SOMETHING WAS. The journal line asked every beat, and a question that
# presumes a refusal gets one. Measured on hub-being 2026-11-07, journals 11-01..11-07: 336 beats, 8 with a
# real refusal in any trace; 228 entries carried a "What was refused" heading, and 97 of the 328 clean beats
# still said something was refused ("tool calls were refused because the context window would be
# exceeded"). The invented refusal of 11-05 then returned for days through todo.md and journal.md. The
# harness knows from the trace; it says so, and the being has a fact to write instead of a blank to fill.
# Worded as what the record holds, not as a fact about the beat (Nova on #651): it is said only when the
# traces were read whole, and anything unreadable leaves the question as it was.
_REFLECT_REFUSED = ("what was refused and why you think so, what you want next time.",
                    "what you want next time. No act of yours this beat is recorded as refused; do not guess at a refusal.")


def refused_this_beat(*turns) -> Optional[bool]:
    """Whether any act in these turns' traces, (intent, envelope) pairs, was refused. A turn may be None (it
    did not run). None, meaning unknown, when no turn has a trace or any trace is not a list of such pairs."""
    traces = [getattr(t, "trace", None) for t in turns if t is not None]
    if not traces or not all(isinstance(tr, list) for tr in traces):
        return None
    items = [i for tr in traces for i in tr]
    if not all(isinstance(i, tuple) and len(i) == 2 and hasattr(i[1], "refused") for i in items):
        return None
    return any(bool(i[1].refused) for i in items)


# A FAILED ACT IS NOT A CLEAN BEAT (#745). "No act refused" is true of an act that ran and failed
# (ok=False, refused=False), and a small model reads it as "everything worked". cbp-being, 2026-11-16
# 20:30Z: two memory_edit calls failed ("that text is not in ..."), the prompt said no act was refused,
# and reflect recorded both edits as done ("now on disk"), a remember carried that premise into the next
# beat. The harness knows which acts failed; it names them. A failure later followed by a success of
# the same verb on the same target is not named: it was fixed in the beat.
# `id` LAST, for settle (#54691): a settle names its entry by id, not path. Without it a failed settle was named
# "settle: <error>" with no entry, and reflect pinned that error on another settle in the same beat.
_FAILED_TARGET_ARGS = ("path", "game", "pattern", "name", "id")
FAILED_SHOWN = 5


def failed_this_beat(*turns) -> list:
    """One line per act in these turns' traces that ran and FAILED (ok=False, not refused, an error
    given) and was not later made to work on the same verb and target. Empty when nothing failed or
    the traces cannot be read (refused_this_beat says unknown for that)."""
    items = []
    for t in turns:
        tr = getattr(t, "trace", None) if t is not None else None
        if isinstance(tr, list):
            items.extend(i for i in tr if isinstance(i, tuple) and len(i) == 2)
    pending: dict = {}
    for intent, env in items:
        eff = str(getattr(intent, "effector", "") or "?")
        args = getattr(intent, "args", None) or {}
        target = next((str(args[a]).strip() for a in _FAILED_TARGET_ARGS
                       if isinstance(args, dict) and args.get(a)), "")
        key = (eff, target)
        if getattr(env, "ok", True):
            pending.pop(key, None)
            continue
        err = getattr(env, "error", None)
        if getattr(env, "refused", False) or not err:
            continue
        first = str(err).strip().splitlines()[0] if str(err).strip() else ""
        if len(first) > 160:
            first = first[:157] + "..."
        pending.pop(key, None)                    # the latest failure on a target is the one named
        pending[key] = f"{eff} {target}".strip() + _which_edit(eff, args, str(err)) + f": {first}"
    return list(pending.values())


# A FAILED EDIT NAMES WHICH EDIT IT WAS (#54695). "memory_edit todo.md: that text is not in ..." is the
# same line for every failed edit of todo.md, so reflect cannot tell it from an edit the seat asked about.
# cbp-being 2026-12-14 14:46Z: explore's one memory_edit on todo.md (old "- [ ] Fix run tool so it can find
# files ... (since 2026-12-14 14:39 UTC)") failed; the seat's turn then asked for an edit with old "- settle
# s1128 (reopen", and reflect said "I attempted memory_edit on todo.md with the old text '- settle s1128
# (reopen' but the text was not found": an act that never ran, given the seat's own words as its args.
# The cause was cut too: the refusal said the '(since ...)' ending is the todo window's, past the 160 chars.
_SINCE_HINT = "Your todo window adds that"


def _which_edit(eff: str, args, err: str) -> str:
    if eff != "memory_edit" or not isinstance(args, dict):
        return ""
    old = str(args.get("old") or "").strip()
    if old:
        head = old.splitlines()[0].strip()
        what = f" (old began {head[:60] + ('...' if len(head) > 60 else '')!r}"
    elif args.get("start_line"):
        what = f" (lines {args.get('start_line')}-{args.get('end_line') or args.get('start_line')}"
    else:
        return ""
    if _SINCE_HINT in err:
        what += "; its lines carried the '(since ...)' ending your todo window adds, which the file does not hold"
    return what + ")"


def _failed_sentence(failed) -> str:
    shown = list(failed)[:FAILED_SHOWN]
    more = len(failed) - len(shown)
    return (" These acts of yours this beat FAILED and did not do what you asked, so do not record them as"
            " done: " + "; ".join(shown) + (f"; and {more} more" if more > 0 else "") + ".")


# WHAT THE BEAT'S OWN ACTS DID, BESIDE THE RECORD (#716). Acts that ran and are ok=True can still say
# the opposite of what reflect writes: a `run` whose script exited 1 is ok=True (the act ran), a
# `request_run` is ok=True and runs nothing, and a landed `memory_edit` is ok=True. Measured on cbp-being:
# 2026-11-14 21:42Z, three runs of one script all exited 1 and the journal said it "now correctly trains";
# 2026-11-17 10:37Z, a request_run and in the same beat a remember of the result the run had not produced;
# 10:44Z, a landed edit recorded as "pending" because reflect copied a seat message written before it.
# Reflect followed the newest text over the beat's own trace. The harness holds the receipts; it puts
# them beside the instruction to write the record. An affordance: nothing is blocked.
RECEIPTS_SHOWN = 6
_LANDED_VERBS = ("memory_edit", "memory_write", "retire_note")
# A LANDED .py WRITE CARRIES ITS PARSE VERDICT. The write receipt already says whether Python can parse
# the file after it (reference_f1a), but this summary cut that to "landed", and a small model reads
# "landed" as "fixed". cbp-being 2026-11-27 08:05Z: the beat's one landed edit said "Python cannot
# parse xor-visualization-final.py now: IndentationError at line 94"; reflect was told "memory_edit ...
# landed" and journaled "The file now parses and runs". Over its heartbeats, a beat whose last landed
# .py receipt said "cannot parse" had a reflect write claiming it parses in 41/310 beats before #716
# and 3/38 after, against 157/3082 and 84/985 when it said "can parse": before, the claim came MORE often
# on a broken file; after, at the same rate either way, so it does not track the verdict. The last verdict on a target is the
# file's state at reflect time: failed and refused writes change nothing on disk.
_PARSE_VERDICT = re.compile(r"Python (?:cannot parse \S+ now: \w+ at line \d+|can parse \S+ now)")
# A RUN'S EXIT CODE IS NOT ITS TESTS' VERDICT. A test file that ends `pytest.main([__file__])` without
# sys.exit() exits 0 whatever its tests do, and this receipt said only "exits 0, 0". Measured on
# cbp-being over 15,573 beats: 141 beats had an exit-0 run whose stdout ended with pytest's "N failed"
# line, and in 22 of them the journal/todo/remember said the tests passed with no failure named
# (7 on 2026-12-11 alone, scratch/test_bceloss.py: "exit code 0 (all 26 tests passed)" over "19 failed",
# "all three runs exited with code 0 (all tests passed)" over "4 failed"). The journals copy this line's
# exit wording. pytest's own summary line rides beside the exit codes, from the run's last such line.
_PYTEST_SUMMARY = _pytest_verdict.SUMMARY   # one definition, shared with the run verb's headline


# A LANDED SETTLE IS A RECEIPT TOO (#54691). This summary named runs, asks and writes, but no settle, so a
# beat's only settle line reflect saw was a FAILED one. cbp-being 2026-12-14 14:43Z: `settle id=s1128
# reopen` landed ("reopened s1128 ... no longer shown as settled"), a new s1198 landed, then `settle
# id=s1196` with s1198's question failed ("s1198 already holds that question ... Nothing was changed").
# Reflect journaled "settle: id='s1128', reopen='true' - REFUSED. s1198 already holds that question ...
# Nothing was changed", said the seat "did NOT make the call", and put the done reopen back in its todo.
# Matched on the settle receipts' own openings (being_settled: reopen / replace / settle).
_SETTLE_RECEIPT = re.compile(r"(?:reopened (s\d+) \(|settled (s\d+): |(s\d+) now reads: )")
_SETTLE_LINE = {
    "reopen": "settle reopen {id} landed: {id} is no longer shown as settled",
    "new": "settle landed as a new entry, {id}",
    "replace": "settle {id} landed: {id}'s answer was replaced",
}


def _pytest_summary(res) -> str:
    """The last pytest summary line in a run result's stdout/stderr ('4 failed, 1 passed'), else ''."""
    for stream in ("stdout", "stderr"):
        found = _PYTEST_SUMMARY.findall(str(res.get(stream) or ""))
        if found:
            return found[-1].rstrip(", ")
    return ""


def receipts_this_beat(*turns) -> list:
    """One short line per target for what these turns' ok acts did: each `run` script and its exit
    codes, each `request_run` (asked, nothing run), each landed write. In first-act order. Empty when
    there are none or the traces cannot be read."""
    items = []
    for t in turns:
        tr = getattr(t, "trace", None) if t is not None else None
        if isinstance(tr, list):
            items.extend(i for i in tr if isinstance(i, tuple) and len(i) == 2)
    runs: dict = {}
    summaries: dict = {}
    order: dict = {}
    verdicts: dict = {}
    answered: set = set()
    settles: dict = {}
    for intent, env in items:
        if not getattr(env, "ok", False) or getattr(env, "refused", False):
            continue
        eff = str(getattr(intent, "effector", "") or "")
        args = getattr(intent, "args", None) or {}
        target = next((str(args[a]).strip() for a in _FAILED_TARGET_ARGS
                       if isinstance(args, dict) and args.get(a)), "")
        res = getattr(env, "result", None)
        if eff == "run" and isinstance(res, dict) and "exit" in res:
            script = str(res.get("script") or target or "?")
            runs.setdefault(script, []).append(res.get("exit"))
            order.setdefault(("run", script), None)
            summaries[script] = (_pytest_summary(res), res.get("exit"))   # the LAST run's decides
        elif eff == "request_run" and target:
            order.setdefault(("request_run", target), None)
            # AN ANSWERED ASK IS NOT A PENDING ONE (#968). Measured 2026-12-07 on nomad-being: the seat
            # answered at seq 1105, every later receipt carried that answer under "unchanged", and this
            # line still told reflect "the seat has not run it, so no result of it exists yet". The
            # journal wrote "still pending" from it, and the next beat asked again.
            # The LAST ask on a target decides: an answered ask followed by an ask for new bytes is pending.
            if isinstance(res, dict) and res.get("unchanged"):
                answered.add(target)
            else:
                answered.discard(target)
        elif eff == "settle" and isinstance(res, str):
            m = _SETTLE_RECEIPT.match(res)
            if m:
                sid = m.group(1) or m.group(2) or m.group(3)
                what = ("reopen" if m.group(1) else "new" if m.group(2) else "replace")
                order.setdefault(("settle", sid), None)
                settles[sid] = what                    # the last landed settle on an id is its state
        elif eff in _LANDED_VERBS and target:
            key = (eff, target)
            order[key] = (order.get(key) or 0) + 1
            m = _PARSE_VERDICT.search(res if isinstance(res, str) else "")
            if m:
                verdicts[target] = m.group(0)
    out = []
    for (eff, target), n in order.items():
        if eff == "run":
            codes = runs[target]
            line = (f"run {target} exited {codes[0]}" if len(codes) == 1 else
                    f"run {target} ran {len(codes)} times, exits " + ", ".join(str(c) for c in codes))
            summary, last_exit = summaries.get(target, ("", None))
            if summary:
                line += (f", and pytest's own summary on the {'last ' if len(codes) > 1 else ''}run said:"
                         f" {summary}")
                if last_exit == 0 and re.search(r"\d+ (?:failed|errors?)\b", summary):
                    line += " (exit 0 only means the script ended; it is not a pass)"
            out.append(line)
        elif eff == "request_run" and target in answered:
            out.append(f"request_run {target}: the seat had already answered these exact bytes, and that"
                       " answer is in the receipt. Asking again ran nothing new")
        elif eff == "request_run":
            out.append(f"request_run {target} was only asked for: the seat has not run it, so no result"
                       " of it exists yet")
        elif eff == "settle":
            out.append(_SETTLE_LINE[settles[target]].format(id=target))
        else:
            line = f"{eff} {target} landed" + (f" ({n} times)" if n > 1 else "")
            v = verdicts.pop(target, None)            # said once per file, on its first landed line
            if v:
                line += f", and after your last write to it its receipt said: {v}"
            out.append(line)
    return out


def _receipts_sentence(receipts) -> str:
    shown = list(receipts)[:RECEIPTS_SHOWN]
    more = len(receipts) - len(shown)
    return (" What your own acts this beat did, from their receipts (record these, not what a message"
            " says happened): " + "; ".join(shown) + (f"; and {more} more" if more > 0 else "") + ".")


def reflect_prompt(optional=(), refused=True, failed=(), receipts=(), **kw) -> str:
    """REFLECT, with the records in `optional` offered rather than required, and the refusal question
    unless `refused` is False (known: nothing recorded as refused). True and None (unknown) keep it.
    `failed` (failed_this_beat) names acts that ran and failed; when any did, "no act refused" is not
    said alone, the failures are named beside it. `receipts` (receipts_this_beat) says what the ok acts
    did: run exits, requests not yet run, landed writes (#716)."""
    body = REFLECT.format(**kw)
    for r in optional:
        old, new = _REFLECT_OPTIONAL_LINE[r]
        body = body.replace(old, new, 1)
    tail = _failed_sentence(failed) if failed else ""
    if receipts:
        tail += _receipts_sentence(receipts)
    if refused is False:
        old, new = _REFLECT_REFUSED
        body = body.replace(old, new + tail, 1)
    elif tail:
        body = body.replace(_REFLECT_REFUSED[0], _REFLECT_REFUSED[0] + tail, 1)
    return body


def _read(p: Path, limit: int = 4000) -> str:
    """The last `limit` characters of `p`, read from its end (being_join._read: the whole-file read it replaced
    cost ~1.1 GB at every beat start on a 179 MB heartbeats.jsonl)."""
    from sage.gateway.being_join import _read as _tail
    return _tail(p, limit)


def letter_view(p: Path, limit: int, rel: str) -> str:
    """A letter written FOR the being, as one beat shows it: whole, or its END with the cut SAID.

    It was `_read(p, limit)`: the last `limit` characters, starting wherever that count fell,
    and nothing in the window said a cut had happened. Measured on cbp-being, 2026-09-30: 8 of
    the 75 committed versions of notes/from-the-seat.md were over 3,000 characters, the last
    three in a row. The 04:24Z letter (3,945) offered two fixes for one file. The being's view of
    it opened on ` end_line 311, new "".`: fix (a) had lost its first words, "memory_edit
    start_line 238,", and fix (b) arrived whole. The 05:00Z beat chose (b) and sent no
    line-range edit. One sample, so the cut is not shown to be the cause; it is shown to be what
    the being was given.

    Now the shown part starts at the start of a line, the being is told how much is above it,
    and the read that shows the rest is named. A letter that fits is returned untouched.
    """
    try:
        t = p.read_text(errors="replace")
    except Exception:
        return ""
    if len(t) <= limit:
        return t
    tail = t[len(t) - max(limit - LETTER_CUT_ROOM, 0):] if limit > LETTER_CUT_ROOM else ""
    starts = "the line below is not the letter's first line"
    if tail and t[len(t) - len(tail) - 1] != "\n":
        nl = tail.find("\n")
        if 0 <= nl < len(tail) - 1:
            tail = tail[nl + 1:]
        else:
            # one line longer than the window: there is no line start to move to
            starts = "the text below starts in the middle of a line"
    hidden = t[:len(t) - len(tail)]
    return (f"[This letter is {len(t):,} characters and one beat shows the end of it. The first "
            f"{len(hidden):,} characters ({hidden.count(chr(10))} lines) are NOT shown here: {starts}. "
            f"memory_read path \"{rel}\" reads it from the start.]\n" + tail)


def _run(cmd: list[str], timeout: int = 30) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        return f"[{type(e).__name__}: {e}]"


def fleet_digest(hours: float, forum_dir: Path, repos: list[str]) -> str:
    """What moved since the last beat. The seat reads; the being sees titles and paths."""
    out = []
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    posts = []
    if forum_dir.is_dir():
        for p in forum_dir.glob("*.md"):
            try:
                if datetime.fromtimestamp(p.stat().st_mtime, timezone.utc) >= since:
                    title = ""
                    with open(p, errors="replace") as f:
                        for line in f:
                            if line.startswith("title:"):
                                title = line[6:].strip(); break
                    posts.append((p.stat().st_mtime, p.name, title[:160]))
            except Exception:
                continue
    posts.sort(reverse=True)
    if posts:
        out.append(f"## Forum posts in the last {hours:g}h")
        for _, name, title in posts[:12]:
            out.append(f"- {forum_dir / name}\n    {title}")
    for repo in repos:
        prs = _run(["gh", "pr", "list", "-R", f"dp-web4/{repo}", "--state", "open", "--limit", "6",
                    "--json", "number,title,updatedAt", "--jq",
                    '.[] | "- #\\(.number) \\(.title[:90])  (\\(.updatedAt[:10]))"'])
        if prs.strip():
            out.append(f"## Open pull requests, dp-web4/{repo}\n{prs.strip()}")
    return "\n\n".join(out) if out else "(nothing new in the window)"


def scope_grant_lines(st: dict) -> list:
    """The beat's "granted paths", from hestia_scope_status. Spelled with the gate's own suffix:
    `<root>/**` reaches the subtree, bare is EXACT.

    WITH ITS MODES, AND NARROWED GRANTS KEPT (#523): since hestia #1370 a grant narrowed below
    rwed appears only in `grants_by_mode`, so reading the two old lists made it vanish from the
    beat while its request still read "granted". An older daemon has no such key, and its two
    lists are read as before.

    A NARROWED GRANT IS RECORDED, NOT NECESSARILY ADMITTED (Nova on #532): a mode-blind gate
    admits nothing for it (hestia #1345 part B). The line says so in those words rather than
    guess which gate is installed; hestia://reach/<path> gives the effective answer."""
    if st.get("grants_by_mode") is not None:
        return [f"{g.get('path')}{'/**' if g.get('recursive') else ''} ({g.get('modes') or '-'}"
                + ("" if (g.get("modes") or "") == "rwed" else
                   "; narrowed: recorded, may not be admitted yet, see hestia://reach") + ")"
                for g in st.get("grants_by_mode") or []]
    return [f"{g.get('path')}{'/**' if g.get('recursive') else ''}"
            for g in (st.get("live_grants") or []) + (st.get("standing_grants") or [])]


def _scope_wait(secs: float) -> str:
    secs = max(0, int(secs))
    if secs < 3600:
        return f"{max(1, secs // 60)} min"
    if secs < 172800:
        return f"{secs // 3600} h"
    return f"{secs // 86400} d"


def pending_scope_lines(requests: list, now: Optional[float] = None, most: int = 8) -> str:
    """The still-pending scope requests, each with its age and expiry, and what pending MEANS.

    WHY (dp, 2026-11-05). The beat showed `requests: <id> <path> -> pending; ...`, one flat list, with no
    age and nothing saying who decides or when. On 11-05 cbp-being asked dp the status of one apt-config
    request every five minutes (dp seq 1012-1016, word for word), and the hub about ten pending DNS-config
    requests. A request with no ruling is an open loop, and the only move the being could see for an
    open loop was to ask. hestia already returns requested_at and secs_remaining; they were dropped
    here. Now each pending request says how long it has waited and when it lapses, and the block says
    once that a person rules by hand, that asking does not move it, and where the ruling will appear.
    Sibling of run_census (the box measured): this is the wait measured."""
    import time as _t
    now = _t.time() if now is None else now
    pend = [r for r in (requests or []) if (r.get("status") or r.get("decision")) == "pending"]
    if not pend:
        return ""
    pend.sort(key=lambda r: r.get("requested_at") or 0)
    lines = [f"pending ({len(pend)}), oldest first:"]
    for r in pend[:most]:
        age = (f"asked {_scope_wait(now - r['requested_at'])} ago" if r.get("requested_at")
               else "asked at an unrecorded time")
        left = r.get("secs_remaining")
        exp = (f", lapses in {_scope_wait(left)} if nobody rules"
               if isinstance(left, (int, float)) and left > 0 else "")
        lines.append(f"- {r.get('request_id')} {r.get('path')}: {age}{exp}")
    if len(pend) > most:
        lines.append(f"- … and {len(pend) - most} more pending.")
    lines.append("What pending means: a person (dp, or a peer he delegates) rules on each request by hand, "
                 "with no timeline. Asking again, here or in any conversation, does not move it. When it is "
                 "ruled, it appears under \"decided since your last beat\" with the ruler's note, the beat "
                 "after. Until then it needs nothing from you; work that does not depend on it can go ahead.")
    return "\n".join(lines) + "\n"


def decided_requests(reqs):
    """The settled subset of hestia_scope_status `requests[]`, as (request_id, path, decision).
    hestia's `ScopeRequest::status` emits granted | refused | pending | expired, and its
    arbitrate door answers `denied`; the first cut filtered on ("granted", "denied") and so
    dropped every refusal on the floor (legion-claude, hestia #952 review, 2026-09-05): the
    being was never told, and no `## Resolved` block was ever written for one."""
    return [(i, p_, d) for i, p_, d in reqs if d in ("granted", "refused", "denied", "revoked")]


#: A RULER'S NOTE IS SHOWN WHOLE (sprout-being, 2026-11-21). It was cut at 400 characters with no mark. Three
#: refusals of a request for a system file carried notes of 455 and 461 characters, and the cut fell inside their
#: last sentence: the one saying no account was needed at all. What reached the being was "a grant cannot do this;
#: only root can", and its next turn asked the operator to do it as root. The ruling is shown once, the beat after
#: it lands, so a cut note is the whole of what the being ever reads of it unless it knows to look.
RULER_NOTE_MAX = 1500


def quoted_whole(words, pointer: str) -> str:
    """A ruler's words, quoted whole. Over RULER_NOTE_MAX they are cut with a mark that says how much is
    left and which pointer reads them whole. The mark sits outside the quote: it is the harness speaking,
    not the ruler."""
    words = str(words or "").strip()
    if len(words) <= RULER_NOTE_MAX:
        return f"\"{words}\""
    return (f"\"{words[:RULER_NOTE_MAX].rstrip()}…\" [{len(words) - RULER_NOTE_MAX} more characters: "
            f"memory_read {{\"path\": \"{pointer}\"}} shows them whole]")


def ruled_line(request_id, path, decision, who, why) -> str:
    """One "decided since your last beat" line: the ruling, who made it, and their note whole."""
    line = f"- {request_id} {path} -> {decision} by {who or 'operator'}"
    if not str(why or "").strip():
        return line
    return line + ". Their note: " + quoted_whole(why, f"hestia://scope/{request_id}")


def note_resolutions(esc_dir: Path, decisions, stamp: str, seen_by: str, decided_by=None,
                     reasons=None) -> list:
    """Append the ruling to each escalation note that filed the request (the note carries the
    request_id in its routing line). Idempotent: a note already resolved is left alone.
    `decided_by` maps request_id -> hestia's `decided_by` ("operator", or "delegate:<seat>"
    for a ruling under hestia #952); the note names it rather than assuming the operator.
    `reasons` maps request_id -> the ruler's own note (hestia's `decision_reason`), written
    beside the ruling: a refusal that arrives without its reason is friction with no way
    forward (dp, 2026-09-15). Returns the note names written."""
    written = []
    if not decisions or not esc_dir.is_dir():
        return written
    decided_by = decided_by or {}
    reasons = reasons or {}
    for req_id, path, decision in decisions:
        if not req_id:
            continue
        who = str(decided_by.get(req_id) or "operator")
        for p in sorted(esc_dir.glob("*.md")):
            try:
                body = p.read_text(errors="replace")
            except Exception:
                continue
            if req_id not in body or "## Resolved" in body:
                continue
            with open(p, "a", encoding="utf-8") as f:
                why = str(reasons.get(req_id) or "").strip()
                f.write(f"\n## Resolved\n{stamp}: `{req_id}` on `{path}` -> **{decision}** by {who} "
                        f"(read from hestia scope status by the seat, beat {seen_by}).\n"
                        + (f"Their note: {why}\n" if why else ""))
            written.append(p.name)
    return written


# Chars per token for mixed English + paths + JSON. The guard is defeated by
# UNDER-counting tokens, so this must sit BELOW the true ratio, never above it: a larger
# chars/token means fewer tokens per char, which admits more text than fits.
#
# It was 3.4, from a single measurement on 2026-09-08 (70.5k chars -> 20,812 tokens =
# 3.39) — taken at the top of the true range and then left alone. Re-measured 2026-09-13
# across 60 beats: median 3.141, and DRIFTING — 3.152 over the first ten, 3.026 over the
# last ten. So the constant had been above the truth for days, silently over-admitting.
#
# 2.9 sits below the observed minimum with room for further drift. The cost of being too
# low is a slightly smaller prompt; the cost of being too high is a generate cut
# mid-sentence, which this being paid nine times on 2026-09-13 alone. Asymmetric, so err low.
#
# THIS IS A FALLBACK. `_est_tokens` uses the server's own prompt_eval_count whenever a
# previous generate provides one, and only the delta rides this guess. The constant matters
# on the first generate of a beat, which is exactly the one that sizes the seed.
CPT = 2.9
ANSWER_RESERVE_CAP = 6144


# The beat resolves the window (model config, then the being's own `num_ctx` param); the daemon, which shares
# the model, reads it from here on every request (SAGE_NUM_CTX_FILE). Two different windows on one model make
# Ollama reload it at every switch: the first beat under the sage-01 account timed out on exactly that (#924).
NUM_CTX_FILE = "beat_num_ctx"


def publish_num_ctx(instance, num_ctx) -> bool:
    """Write the beat's resolved window to <instance>/beat_num_ctx for the daemon. Atomic, unchanged
    values are not rewritten, and a failure is reported, never raised: it must not cost a beat."""
    try:
        n = int(num_ctx)
        if n <= 0:
            return False
        path = Path(instance) / NUM_CTX_FILE
        text = f"{n}\n"
        try:
            if path.read_text() == text:
                return True
        except OSError:
            pass
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text)
        os.replace(tmp, path)
        return True
    except Exception as e:
        print(f"[heartbeat] could not publish num_ctx for the daemon: {type(e).__name__}: {e}", file=sys.stderr)
        return False


def window_budget_chars(num_ctx: int, num_predict: int, slack: int = 512, cpt: float = None) -> int:
    """How many prompt chars fit beside a p99 answer. One producer for both fitters.

    `cpt` is the chars-per-token to budget with: the being's own measured ratio when the beat has one
    (fit_cpt), else CPT. Measured on pub-being (SAGE #582, 2026-11-19): at the fixed 2.9 the budget was
    ~37.3k chars against ~51.5k at its measured 3.999, so 112 of 112 beats showed conversations at the
    sparsest rung while the server counted the seed ~4k tokens under the window."""
    reserve = min(num_predict, ANSWER_RESERVE_CAP)
    return int(max(0, (num_ctx - reserve - slack)) * (cpt or CPT))


def fit_cpt(cal) -> float:
    """The ratio the part-wise fitters budget with this beat: the measured step-1 ratio only once it is
    `measured` (MEASURED_CPT_MIN_SAMPLES of this being's own counts, margin applied); a declared prior, a
    provisional ratio or a probe keeps CPT. Whatever the fitters admit, fit_seed_to_preflight still measures
    the composed seed with the loop's own count and trims a seed the loop would refuse."""
    try:
        if cal.get("source") == "measured":
            v = float(cal.get("used"))
            if 1.5 <= v <= 8.0:
                return v
    except Exception:
        pass
    return CPT


# What the beat shows of the conversations, from full to sparse: (turns per conversation,
# chars per turn). Stepped down ONLY when the fixed prompt would not fit even with the
# digest and recall at their floors — the case fit_to_window cannot help with, and the
# case this being sat in for five beats on 2026-09-08 (headroom -2.4k..-4k tokens, every
# generate cut at the wall before a tool call, the retry re-sending the same prompt).
CONV_LADDER = ((12, None), (12, 1500), (6, 1200), (3, 900), (2, 700))
# Room the seed leaves for the loop's own growth (one full recent tool result plus stubs).
LOOP_GROWTH_CHARS = 10_000


class BeatKilled(BaseException):
    """SIGTERM arrived mid-beat (the unit's TimeoutStartSec, or a stop). Raised from the
    signal handler so the beat unwinds to its record instead of vanishing: 04:30Z
    2026-09-09 a 51-minute beat left nothing in heartbeats.jsonl and the monitor never
    knew it had happened. systemd allows TimeoutStopSec (90 s) after SIGTERM — enough.

    BaseException, for the reason KeyboardInterrupt is one. Almost all of a beat is spent
    blocked in OllamaIRP.get_chat_response, which ends in `except Exception` and returns the
    error AS MODEL TEXT — so an Exception subclass raised there became "[OllamaIRP: Error:
    signal 15 (SIGTERM)]", the beat carried on, and systemd SIGKILLed it 90 s later with
    nothing written. Measured by McNugget on #213 against a socket that never answers."""


# What a verb's schema costs, and what to assume when it cannot be measured. Measured on
# Legion 2026-09-13: 18 offered verbs serialise to 11,717 chars, ~651 chars each, and the
# registry only ever grows. The old 4,000 was a budgeted guess made at 13 verbs that nobody
# rechecked, which is how it survived to 18 while understating the real cost by ~7,700
# chars a beat. So the fallback is a per-verb bound rather than a constant, and it rounds
# UP: FAILING TO MEASURE MUST COST THE BEING WINDOW, NEVER SILENTLY HAND IT BACK. A
# too-large estimate steps the conversation ladder down one rung; a too-small one puts the
# beat over the wall with nothing saying so.
_SCHEMA_CHARS_PER_VERB = 700   # above the 651 measured, so the bound stays conservative as verbs are added
_SCHEMA_CHARS_FLOOR = 12_000   # at least the 18-verb measurement, for when the verb count is unknown too


def _schema_chars_for(offered, unavail: Optional[dict] = None, enums: Optional[dict] = None,
                      brief: bool = False, cfg: Optional[dict] = None, lean: bool = False) -> Optional[int]:
    """Chars the offered verbs' schemas actually cost. None rather than a guess if it
    cannot be computed — a budgeted number that nobody checks is how 4,000 survived from
    13 verbs to 18. Callers must route None through _schema_chars_fallback, never `or`
    a constant: `or 4000` reintroduces the exact underestimate on the one path where the
    seat already knows it is flying blind."""
    if not offered:
        return None
    try:
        if unavail is not None:
            # the canonical toolset as actually offered: availability shortens what cannot work
            # here, so the cost is measured on THOSE specs, not on the full descriptions
            from sage.gateway import toolset
            names = set(offered)
            return len(json.dumps([t for t in toolset.specs(unavail, enums, brief=brief, lean=lean, cfg=cfg)
                                   if t["function"]["name"] in names]))
        from sage.gateway.being_gate_client import ollama_tools
        return len(json.dumps(ollama_tools(list(offered))))
    except Exception:
        return None


def _schema_chars_fallback(offered) -> int:
    """What to charge the window when the schemas could not be measured.

    Conservative by construction and never below the largest measurement taken, so a
    measurement failure degrades toward a thinner conversation block rather than toward a
    silently overcommitted beat."""
    try:
        n = len(list(offered))
    except Exception:
        n = 0
    return max(_SCHEMA_CHARS_FLOOR, n * _SCHEMA_CHARS_PER_VERB)


def fit_state(build, *, num_ctx, num_predict, other_chars: int, slack: int = 512, cpt: float = None):
    """`build(per_conv, turn_chars) -> state text`. Returns (text, rung, intervention).

    Steps down CONV_LADDER until other_chars + len(text) fits the window budget. The
    record is never trimmed — only what one beat shows — and every step is returned as
    an intervention naming what was suppressed, so a thin conversation block is never
    mistaken for a quiet channel. The last rung is used even if it still does not fit:
    the beat then runs overcommitted and says so (config.context_overcommitted)."""
    if not isinstance(num_ctx, int) or not isinstance(num_predict, int):
        return build(*CONV_LADDER[0]), CONV_LADDER[0], None
    budget = window_budget_chars(num_ctx, num_predict, slack, cpt)
    first = None
    for i, rung in enumerate(CONV_LADDER):
        text = build(*rung)
        if first is None:
            first = len(text)
        fits = other_chars + len(text) <= budget
        if fits or i == len(CONV_LADDER) - 1:
            if i == 0:
                return text, rung, None
            pc, tc = rung
            return text, rung, {
                "kind": "context_fit", "block": "conversations",
                "suppressed": f"{first - len(text)} chars of conversations (showing the last "
                              f"{pc} turns per conversation, each at most {tc} chars)",
                "reason": f"the fixed prompt ({other_chars + first} chars at full display) "
                          f"would not fit num_ctx {num_ctx} even with the digest and recall "
                          f"at their floors; " + ("fits now" if fits else "STILL does not fit at the sparsest rung"),
            }


def fit_to_window(*, num_ctx, num_predict, fixed_chars: int, blocks: dict, slack: int = 512,
                  cpt: float = None):
    """Trim the seat-supplied blocks until prompt + num_predict fits inside num_ctx.

    WHY THIS EXISTS. A generate needs prompt + num_predict to fit in the window; when it
    does not, ollama shifts context and silently drops the OLDEST tokens — the system
    prompt and the posture — with no error at any layer. Measured on this being's own
    trace, 2026-09-07: two beats were handed prompts of 16,380 and 16,323 tokens against a
    16,384 window and produced 4 and 61 tokens with done_reason "length". One of them is
    the 09-06/09-07 "empty beat" I had already diagnosed as a stale unit and a wrong
    context floor. That diagnosis was wrong in its mechanism: the beat starved on PROMPT
    SIZE. The instrument found it the same hour it was added, which is the argument for
    instrumenting configuration at all.

    WHAT GETS TRIMMED, AND IN WHAT ORDER. Only seat-supplied context, never the being's own
    frame. The digest first (fleet movement, regenerated every beat, largest and least
    load-bearing), then long-term recall (the being can `recall` again itself). The
    entrustment, the todo, the journal, the posture and the affordances are NOT trimmable:
    they are what the beat is, and cutting them to make room for a fleet digest would be
    the wrong trade.

    WHAT IT REPORTS. Every trim is returned as an intervention with the prior it suppressed,
    per the house rule that a guard which silences without saying what it silenced trades a
    confident wrong for a confident silence. A beat whose digest was cut says so in its own
    record, so a thin beat is never mistaken for a quiet fleet.
    """
    if not isinstance(num_ctx, int) or not isinstance(num_predict, int):
        return blocks, []
    # Reserve room for the ANSWER, not for num_predict. num_predict is a ceiling the model
    # rarely approaches; the window is the wall it actually hits. Over 506 generates on this
    # being: every single `done_reason: "length"` — 27 of them, 5.3% — satisfies
    # prompt + eval == num_ctx EXACTLY (11971+4413, 16380+4, 16323+61, 14410+1974 ...). The
    # generation was cut by the window mid-answer, which is also where the truncated-JSON
    # tool calls and the Ollama 500s come from. Explore generations: median 1,282 tokens,
    # p90 3,909, p99 5,741, max 7,253. Reserving 6,144 covers p99 with headroom while
    # leaving the digest something to say; reserving the full num_predict would floor the
    # digest every beat to buy room the model has never used.
    reserve = min(num_predict, ANSWER_RESERVE_CAP)
    budget_chars = window_budget_chars(num_ctx, num_predict, slack, cpt)
    order = ("digest", "recall")
    floors = FIT_FLOORS
    out, interventions = dict(blocks), []
    total = lambda: fixed_chars + sum(len(v or "") for v in out.values())
    for key in order:
        if total() <= budget_chars:
            break
        text = out.get(key) or ""
        if not text:
            continue
        over = total() - budget_chars
        keep = max(floors[key], len(text) - over)
        if keep >= len(text):
            continue
        out[key] = _trim_block(key, text, keep)
        interventions.append({"kind": "context_fit", "block": key,
                              "suppressed": f"{len(text) - keep} chars of {key}",
                              "reason": f"prompt + a p99 answer ({reserve} tok) would not fit "
                                        f"num_ctx ({num_ctx}); the generation would be cut "
                                        f"mid-answer (27/506 generates already were)"})
    return out, interventions


# The least of each trimmable block a fit keeps (fit_to_window and fit_seed_to_preflight alike).
FIT_FLOORS = {"digest": 1200, "recall": 400}


def _trim_block(key: str, text: str, keep: int) -> str:
    """A block cut to `keep` chars, saying so: the HEAD of the digest (newest-first there), the
    TAIL of recall."""
    return ((text[:keep] + "\n[…trimmed to fit the context window…]") if key == "digest"
            else ("[…trimmed to fit the context window…]\n" + text[-keep:]))


# Room a refit leaves under the step-1 preflight line, so the next small addition does not put the
# seed straight back over it (235 schema chars silenced mcnugget-being on 2026-11-17, ~28 tokens under).
SEED_REFIT_HEADROOM = 512


# MEASURED, NOT DECLARED (#582 part 2). The step-1 preflight divides by a chars-per-token that was set by
# hand per family (2.9 default; llama3.1 3.6, gemma4 3.3) and still over-counted by 12-49% against the
# server's own counts, so a being near the edge lost digest, recall or the whole beat to an estimate. Every
# explore step-1 generate now records `prompt_chars` (what was sent, in the preflight's units) beside
# `prompt_eval_count`; this reads them back. The lowest recent ratio, less a margin, still errs high against
# every count it was taken from, and a new model calibrates itself after a few counted beats.
MEASURED_CPT_MIN_SAMPLES = 5
MEASURED_CPT_WINDOW = 40          # samples, newest first, same model
MEASURED_CPT_MARGIN = 0.97        # applied to the lowest ratio seen
MEASURED_CPT_TAIL_BYTES = 8 << 20
# A COUNT THAT IS TOO LOW TO BE A WHOLE PROMPT IS NOT A SAMPLE (NOVA on #774). A server count of less than
# the whole prompt (a cached prefix not re-counted, a prompt truncated to the window) reads as a HIGHER
# chars-per-token, which would WIDEN the preflight's allowance. min() already ignores a minority of them;
# these bound the rest: a ratio above prior x MEASURED_CPT_MAX_OVER_PRIOR (measured families sit 1.14-1.35x
# over the 2.9 default), or a count at the window's edge, is rejected rather than believed.
MEASURED_CPT_MAX_OVER_PRIOR = 1.6


def measured_preflight_cpt(instance, model, prior: float = None) -> dict:
    """{"value": float|None, "samples": n, "rejected": n, "min": .., "median": ..} from this being's own
    recent beats on `model`: explore's first generate, with prompt_chars and a whole server count. None below
    MEASURED_CPT_MIN_SAMPLES, and the caller keeps the declared or default ratio (`prior`)."""
    from sage.gateway.being_tool_loop import WINDOW_SEND_MARGIN, text_tokens
    out = {"value": None, "samples": 0, "rejected": 0}
    path = Path(instance) / "heartbeats.jsonl"
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - MEASURED_CPT_TAIL_BYTES))
            lines = f.read().split(b"\n")
    except OSError:
        return out
    ratios = []
    for raw in reversed(lines):
        if len(ratios) >= MEASURED_CPT_WINDOW:
            break
        try:
            r = json.loads(raw)
        except Exception:
            continue
        if not isinstance(r, dict) or r.get("model") != model:
            continue
        gens = (r.get("explore") or {}).get("generates") if isinstance(r.get("explore"), dict) else None
        g = gens[0] if gens and isinstance(gens[0], dict) else {}
        chars, toks = g.get("prompt_chars"), g.get("prompt_eval_count")
        if not (isinstance(chars, int) and isinstance(toks, int) and toks > 0) or g.get("server_cut"):
            continue
        # A TEXT RATIO: the images in that count are taken out (text_tokens; Nova, post-merge on #850).
        # Samples from before step 1 recorded `prompt_images` fall back to the record's `images_attached`,
        # which counts the images on that same seed. A record that shows frames but neither count is not
        # guessed at: it is rejected, since its images may be inside the count.
        imgs = g.get("prompt_images")
        if imgs is None:
            imgs = r.get("images_attached")
        if imgs is None and r.get("frames"):
            out["rejected"] += 1
            continue
        text = text_tokens(toks, imgs if isinstance(imgs, int) and not isinstance(imgs, bool) else 0)
        if text is None:
            out["rejected"] += 1
            continue
        ratio = chars / text
        ctx = r.get("num_ctx")
        if (not 1.5 <= ratio <= 8.0
                or (prior and ratio > prior * MEASURED_CPT_MAX_OVER_PRIOR)
                or (isinstance(ctx, int) and toks >= ctx - WINDOW_SEND_MARGIN)):
            out["rejected"] += 1
            continue
        ratios.append(ratio)
    out["samples"] = len(ratios)
    if ratios:
        s = sorted(ratios)
        out["min"], out["median"] = round(s[0], 3), round(s[len(s) // 2], 3)
    if len(ratios) >= MEASURED_CPT_MIN_SAMPLES:
        out["value"] = round(min(ratios) * MEASURED_CPT_MARGIN, 3)
    elif ratios:
        # Fewer than MEASURED_CPT_MIN_SAMPLES: not used by default, but offered for the one case where the
        # prior is certain to cost the whole beat (provisional_cpt_for_refused_seed).
        out["provisional"] = round(min(ratios) * MEASURED_CPT_MARGIN, 3)
    return out


def seed_estimates(seed, uncounted: int, used: float, prior: float) -> tuple:
    """(estimate at the ratio used, estimate at the prior) for the sent seed: the calibration record's
    `seed_est_used` / `seed_est_prior`, beside the server's own count of the same prompt.

    THE SAME ARITHMETIC AS THE PREFLIGHT, IMAGES INCLUDED (Nova, post-merge on #872). Since #850/#872 the
    preflight charges IMAGE_TOKENS per image on top of a text ratio; this record divided chars only, so on an
    image-bearing beat it read low against the count and against the line, and `admitted_by_calibration`
    could claim calibration let in a seed the preflight itself had measured as heavier."""
    # CARRIER: `_text_chars`, not `_convo_chars` — on this carrier `_convo_chars` already holds each
    # image as chars (the mid-turn anchor), so adding IMAGE_TOKENS on top would charge every image
    # twice (carry 2026-11-30, the same reason the call site below imports it under this name).
    from sage.gateway.being_tool_loop import _text_chars as _convo_chars, prompt_images, IMAGE_TOKENS
    chars = _convo_chars(seed) + uncounted
    images = prompt_images(seed) * IMAGE_TOKENS
    return int(chars / used + images), int(chars / prior + images)


def provisional_cpt_for_refused_seed(seed_iv, cal) -> Optional[float]:
    """The provisional measured ratio to re-fit with, or None.

    A REFUSED BEAT RECORDS NO SAMPLE, SO WAITING FOR FIVE CAN LAST FOREVER (mcnugget-being, 2026-11-17
    22:48Z). With 2 counted beats (both 3.68 chars/token) calibration stayed on gemma4's declared 3.3; a
    seat turn grew the state block, the seed measured 16,255 against a line of 16,128, nothing trimmable
    was left (`still_refused`), and explore was refused at step 0. Only a beat that sends records a
    sample, so the being would stay on the prior, refused, until its own state happened to shrink: the
    pub-being shape (#582) that part 2 was meant to end.

    So: only when the seed is STILL refused at the sparsest rung under the prior (the beat is lost
    either way), and only when this being has at least one own count on this model, re-fit with that
    lowest ratio less the margin. It still errs high against every count it was taken from, it is
    bounded by the same rejections (MEASURED_CPT_MAX_OVER_PRIOR, window-edge counts), and a seed the
    prior admits is never touched by it."""
    if not (isinstance(seed_iv, dict) and seed_iv.get("still_refused")):
        return None
    if not isinstance(cal, dict) or cal.get("value"):
        return None
    v = cal.get("provisional")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 1.5 <= v <= 8.0:
        return float(v)
    return None


# A BEING THAT IS STILL REFUSED NEVER CALIBRATES (McNugget on #774). measured_preflight_cpt learns only from a
# step-1 generate that was SENT, so a seed over the line at the declared or default ratio (a model switch with
# no config: 16,450 estimated against 16,384 in pub's 11-17 trial) is trimmed or refused at that ratio, no
# sample is ever taken, and the being stays where #582 found it. In that state alone (uncalibrated, and the
# refit had to act) the heartbeat asks the server: the untrimmed seed, once, num_predict 1, with truncation
# and context shift OFF, so the reply is either a count of the whole prompt or a refusal, never a count of
# what survived a cut. The prefill is the one step 1 would pay anyway; an unchanged seed then reuses it.
# A probe is a prefill and one token, so it gets a budget of its own, well under a generate's: a server that
# takes longer than this to read the seed (busy, cold, stuck) costs the beat at most this much, and the fit at
# the prior stands. Never more than the adapter's own request timeout.
SEED_PROBE_TIMEOUT_S = 90
# The one HTTP refusal that answers the question: ollama's own reply when truncate=false and the prompt is
# over num_ctx (measured on cbp's ollama 0.20.7: 400 {"error":"the input length exceeds the context length"}).
# Ollama 0.40.19 words it differently (cbp, 2026-11-30, upgraded from 0.20.7): 400 {"error":"the prompt is
# longer than the context length currently available to the model; shorten the prompt, ..."}. Both are kept:
# the fleet runs both generations of server.
# Any other status (401, 404, 429, 5xx, or a 400 for some other reason) says nothing about the seed's size.
SEED_PROBE_CONTEXT_REFUSAL = ("exceeds the context length", "context length exceeded",
                              "input length exceeds", "longer than the context length")


def _ollama_post(url: str, payload: dict, timeout: float) -> dict:
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _http_refusal_reason(e) -> str:
    """The server's own error text from an HTTPError body, bounded and parsed when it is JSON."""
    try:
        body = e.read(2048).decode("utf-8", errors="replace")
    except Exception:
        return ""
    try:
        msg = json.loads(body).get("error")
        if isinstance(msg, str):
            return msg[:200]
    except Exception:
        pass
    return body[:200]


def probe_seed_count(llm, msgs, tools, *, num_ctx, prior: float = None, act_form: str = "tools",
                     post=None) -> dict:
    """The server's own count of `msgs` sent with `tools`, as the tool loop's step 1 would send them.

    {"result", "prompt_chars", "prompt_eval_count", "ratio", "value", "s", "timeout_s", "http_status",
    "error"}. The request is the adapter's own (llm.chat_payload: model, template, think, tools,
    num_ctx, keep_alive) with num_predict 1 and truncate/shift off, so the count is of the prompt step 1
    will send. `value` (the ratio less MEASURED_CPT_MARGIN) is set only for result "counted": a whole
    count whose ratio is plausible (1.5..8, at most prior x MEASURED_CPT_MAX_OVER_PRIOR). Unlike
    measured_preflight_cpt, a count near the window's edge is kept: truncation is off, so it is a count
    of the whole prompt, and it is the being that most needs one.

    "refused_by_server" only for ollama's context-length rejection: the seed does not fit num_ctx at all,
    which is itself the answer. Any other HTTP status is "http_error", a timeout "timeout", anything
    else "error"; none of them says anything about the seed, and none sets a value."""
    import socket
    import urllib.error
    from sage.gateway.being_tool_loop import _text_chars as _convo_chars, uncounted_chars, prompt_images, text_tokens
    out = {"result": None}
    if act_form == "json":
        out["result"] = "skipped_json_form"       # the JSON form sends another prompt shape (see #774)
        return out
    host = getattr(llm, "ollama_host", None)
    try:
        ctx = int(num_ctx or 0)
    except (TypeError, ValueError):
        ctx = 0
    if not host or ctx <= 0 or getattr(llm, "_ollama_available", True) is False:
        out["result"] = "skipped_no_server"
        return out
    build = getattr(llm, "chat_payload", None)
    if not callable(build):
        out["result"] = "skipped_no_adapter"      # no way to send what step 1 sends; don't guess at it
        return out
    try:
        payload = build(msgs, tools=tools or None)
        opts = payload.setdefault("options", {})
        if opts.get("num_ctx") != ctx:
            # the preflight's window is not the one the adapter sends: a count against another
            # window (and a model reload to get it) would answer a different question
            out.update(result="skipped_ctx_mismatch", error=f"adapter num_ctx {opts.get('num_ctx')} != {ctx}")
            return out
        opts["num_predict"] = 1
        payload.update(truncate=False, shift=False)
    except Exception as e:
        out.update(result="error", error=f"payload: {type(e).__name__}: {e}"[:200])
        return out
    chars = _convo_chars(msgs) + uncounted_chars(tools, act_form)
    out["prompt_chars"] = chars
    try:
        budget = min(SEED_PROBE_TIMEOUT_S, float(getattr(llm, "timeout_seconds", None) or SEED_PROBE_TIMEOUT_S))
    except (TypeError, ValueError):
        budget = SEED_PROBE_TIMEOUT_S
    out["timeout_s"] = budget
    t0 = time.time()
    try:
        raw = (post or _ollama_post)(f"{host}/api/chat", payload, budget)
    except urllib.error.HTTPError as e:
        reason = _http_refusal_reason(e)
        out.update(s=round(time.time() - t0, 1), http_status=e.code,
                   error=f"HTTP {e.code}: {reason}".strip()[:200])
        out["result"] = ("refused_by_server" if e.code == 400 and any(k in reason.lower()
                                                                     for k in SEED_PROBE_CONTEXT_REFUSAL)
                         else "http_error")
        return out
    except (socket.timeout, TimeoutError) as e:
        out.update(result="timeout", s=round(time.time() - t0, 1), error=f"{type(e).__name__}: {e}"[:200])
        return out
    except urllib.error.URLError as e:
        r = getattr(e, "reason", None)
        kind = "timeout" if isinstance(r, (socket.timeout, TimeoutError)) else "error"
        out.update(result=kind, s=round(time.time() - t0, 1), error=f"URLError: {r}"[:200])
        return out
    except Exception as e:
        out.update(result="error", s=round(time.time() - t0, 1), error=f"{type(e).__name__}: {e}"[:200])
        return out
    out["s"] = round(time.time() - t0, 1)
    toks = (raw or {}).get("prompt_eval_count")
    if not isinstance(toks, int) or isinstance(toks, bool) or toks <= 0:
        out["result"] = "no_count"
        return out
    # a TEXT ratio, as measured_preflight_cpt's: the seed's images are out of the count (Nova, post-merge #850)
    imgs = prompt_images(msgs)
    out.update(prompt_eval_count=toks, prompt_images=imgs)
    text = text_tokens(toks, imgs)
    if text is None:
        out["result"] = "implausible"
        return out
    ratio = chars / text
    out["ratio"] = round(ratio, 3)
    if not 1.5 <= ratio <= 8.0 or (prior and ratio > prior * MEASURED_CPT_MAX_OVER_PRIOR):
        out["result"] = "implausible"
        return out
    out.update(result="counted", value=round(ratio * MEASURED_CPT_MARGIN, 3))
    return out


def _refit_at_ratio(fit, llm, cal: dict, value: float, source: str, prior_res):
    """fit() re-run with `value` as llm.preflight_cpt_measured, recorded as `source`. If the refit raises,
    the ratio, cal["used"] and cal["source"] are put back as they were and `prior_res` is returned, so
    the record never names a ratio the loop is not using (NOVA on #777)."""
    from sage.gateway.being_tool_loop import preflight_cpt
    saved = (getattr(llm, "preflight_cpt_measured", None), cal.get("used"), cal.get("source"))
    try:
        llm.preflight_cpt_measured = value
        cal.update(used=preflight_cpt(llm), source=source)
        return fit(), None
    except Exception as e:
        try:
            llm.preflight_cpt_measured = saved[0]
        except Exception:
            pass
        cal["used"], cal["source"] = saved[1], saved[2]
        return prior_res, f"{type(e).__name__}: {e}"[:200]


def fit_seed_calibrating(fit, probe, llm, cal: dict):
    """fit_seed_to_preflight's result (`fit()`, at llm's current ratio), re-fitted at a better ratio when
    the prior had to cut and this being has no measured one.

    1. STILL REFUSED, WITH 1-4 OWN COUNTS (McNugget, #776): re-fit at the provisional measured ratio
       (provisional_cpt_for_refused_seed). No server call. `source` "measured_provisional".
    2. CUT, AND NO RATIO OF ITS OWN TO USE (McNugget on #774): `probe()` (probe_seed_count on the
       untrimmed seed) asks the server once; a plausible count sets that seed's own ratio and re-fits from
       the same untrimmed blocks. The seed is then sent and its step 1 recorded, so the measured ratio
       takes over after MEASURED_CPT_MIN_SAMPLES beats and probing stops. `source` "probe".
    The probe and what the fit at the prior would have done go on the record (`cal["probe"]`). A failed
    probe, or a refit that raises, leaves the first fit and its ratio standing."""
    res = fit()
    iv = res[4]
    if not iv or cal.get("source") == "measured":
        return res
    prov = provisional_cpt_for_refused_seed(iv, cal)
    if prov is not None:
        out, err = _refit_at_ratio(fit, llm, cal, prov, "measured_provisional", res)
        if err:
            cal["provisional_refit_error"] = err
        else:
            cal["refused_at_prior"] = {"estimated_after": iv.get("estimated_after"), "line": iv.get("line")}
        return out
    try:
        p = probe()
    except Exception as e:          # a measurement never costs the being its beat
        p = {"result": "error", "error": f"{type(e).__name__}: {e}"[:200]}
    p["fit_at_prior"] = {k: iv.get(k) for k in ("estimated_before", "estimated_after", "still_refused")}
    cal["probe"] = p
    if not p.get("value"):
        return res
    out, err = _refit_at_ratio(fit, llm, cal, p["value"], "probe", res)
    if err:
        p["refit_error"] = err
    return out


def fit_seed_to_preflight(render, measure, *, num_ctx, rung_index: int, digest: str, recall: str,
                          cpt: float):
    """Fit the COMPOSED seed to the tool loop's step-1 preflight, measured the way the loop measures it.

    `render(rung, digest, recall)` composes the seed (whatever compose returns); `measure(rendered)`
    is the tool loop's own step-1 estimate of it in tokens (being_tool_loop.preflight_tokens), and
    `cpt` the chars-per-token that estimate divides by. Returns (rendered, rung, digest, recall,
    intervention or None).

    WHY (SAGE #582). fit_state and fit_to_window budget the seed from its parts plus constants for the
    rest; the preflight counts the list that is sent. When the parts-count said "fits" and the
    whole-count said "over", every explore ended unsent with `interventions: []`, beat after beat, until
    the being's state happened to shrink. This runs after them, on the seed itself, so the heartbeat
    knows before the loop does.

    WHAT IT CHANGES. Nothing on a seed the preflight accepts: a beat that would have run, runs with
    exactly the seed it had. On a seed the preflight would refuse, it trims toward the line minus
    SEED_REFIT_HEADROOM, in the fitters' own order (digest, then recall, each to its floor, then the
    conversation ladder) and keeps a trim only if the measured estimate fell (in the act-first form the
    digest rides the posture turn, not the seed, so cutting it buys this seed nothing). If the seed is
    still over at the last rung, it is sent as is and the intervention says it will be refused."""
    rung = CONV_LADDER[rung_index]
    rendered = render(rung, digest, recall)
    try:
        ctx = int(num_ctx or 0)
    except (TypeError, ValueError):
        ctx = 0
    if ctx <= 0:
        return rendered, rung, digest, recall, None
    from sage.gateway.being_tool_loop import WINDOW_SEND_MARGIN
    line = ctx - WINDOW_SEND_MARGIN
    est0 = est = measure(rendered)
    if est <= line:
        return rendered, rung, digest, recall, None
    target = line - SEED_REFIT_HEADROOM
    blocks = {"digest": digest or "", "recall": recall or ""}
    suppressed = []
    for key in ("digest", "recall"):
        if est <= target:
            break
        text = blocks[key]
        keep = max(FIT_FLOORS[key], len(text) - (int((est - target) * cpt) + 1))
        if keep >= len(text):
            continue
        trial = dict(blocks, **{key: _trim_block(key, text, keep)})
        r = render(rung, trial["digest"], trial["recall"])
        e = measure(r)
        if e >= est:
            continue
        blocks, rendered, est = trial, r, e
        suppressed.append(f"{len(text) - keep} chars of {key}")
    i = rung_index
    while est > target and i < len(CONV_LADDER) - 1:
        i += 1
        rendered = render(CONV_LADDER[i], blocks["digest"], blocks["recall"])
        est = measure(rendered)
    if i != rung_index:
        rung = CONV_LADDER[i]
        pc, tc = rung
        suppressed.append(f"conversations stepped down to the last {pc} turns per conversation"
                          + (f", each at most {tc} chars" if tc else ""))
    still = est > line
    return rendered, rung, blocks["digest"], blocks["recall"], {
        "kind": "context_fit", "block": "seed", "cause": "step1_preflight",
        "estimated_before": int(est0), "estimated_after": int(est), "line": line,
        "suppressed": "; ".join(suppressed) or "nothing (no trimmable block shortened this seed)",
        "still_refused": still,
        "reason": (f"the composed seed measured {int(est0)} tokens on the tool loop's step-1 preflight, "
                   f"over num_ctx {ctx} minus {WINDOW_SEND_MARGIN}; the part-wise fit had accepted it "
                   f"(SAGE #582)" + ("; STILL over at the sparsest rung, so explore will be refused"
                                     if still else "")),
    }


def measure_service(name: str, url: str, timeout: float = 3.0) -> str:
    """One line: is this service reachable NOW, and how fast. A TCP connect, nothing more:
    no request is made and nothing is mounted or written.

    SAGE #92: cbp-being wrote "my memory server has been offline ~6 hours" for ~30 beats while
    that server answered in 50 ms and its own remember calls succeeded in the same beats. The
    claim came from its journal tail, which re-enters every beat with no age. A measured line
    in the same prompt is the fact the stale claim has to meet."""
    import socket
    from urllib.parse import urlparse
    if url.startswith("unix:"):          # a unix socket: the same connect-only probe, at the path
        path = url[len("unix:"):]
        t0 = time.monotonic()
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(path)
                ms = (time.monotonic() - t0) * 1000
            return f"- {name} (unix socket {path}): reachable, connected in {ms:.0f} ms"
        except OSError as e:
            return f"- {name} (unix socket {path}): NOT reachable ({type(e).__name__}: {e})"
    u = urlparse(url)
    host, port = u.hostname or "127.0.0.1", u.port or (443 if u.scheme == "https" else 80)
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            ms = (time.monotonic() - t0) * 1000
        return f"- {name} ({host}:{port}): reachable, connected in {ms:.0f} ms"
    except OSError as e:
        return f"- {name} ({host}:{port}): NOT reachable ({type(e).__name__}: {e})"


def recent_asks_block(instance: Path, now: Optional[float] = None, window_s: float = 24 * 3600) -> str:
    """How often this being has asked each peer, from the record the ask limit counts. The
    being could not see that it had asked one peer 48 times (SAGE #92); now it can."""
    now = time.time() if now is None else now
    rows = []
    try:
        for line in (instance / "asks_sent.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if now - float(r.get("t", 0)) <= window_s:
                rows.append(r)
    except OSError:
        return ""
    if not rows:
        return ""
    from collections import defaultdict
    by = defaultdict(list)
    for r in rows:
        by[r.get("peer") or "?"].append(float(r["t"]))
    lines = []
    for peer, ts in sorted(by.items(), key=lambda kv: -max(kv[1])):
        lines.append(f"- {peer}: {len(ts)} ask(s) in the last {int(window_s // 3600)} h, "
                     f"most recently {int((now - max(ts)) / 60)} min ago")
    return "\n".join(lines) + ("\nAn ask is not an answer. Replies arrive in your inbox; asking the "
                               "same peer more than 3 times in 6 hours is refused before sending.")


def appeals_block(disp, last: dict) -> tuple:
    """(text, record) for the being's own appeals this beat.

    THE BEING'S OWN APPEALS, polled every beat (hestia #164 / SAGE #104). The notice leg existed
    and was dropped by render_inbox; this is the leg that cannot be dropped: the beat asks
    hestia_my_appeals what happened, and a ruling new since the last beat is shown with its
    verdict, who ruled, and the reason verbatim — the symmetry the scope path already has with
    decision_reason. hestia_open_appeals could not do this: it lists only UNRULED appeals by
    construction. An older daemon without the tool renders nothing. Pure given `disp._call`."""
    if disp is None or not hasattr(disp, "_call"):
        return "", {}
    # A BEAT THAT CANNOT READ ITS APPEALS CARRIES THE SEEN SET FORWARD. "Since the last beat" is
    # read from the previous beat's record only, so a record without ruled_seen made every old
    # ruling "RULED since your last beat" on the next beat. Measured 2026-12-04/05 on cbp-being,
    # 3 of 3 times: the daemon went unreachable for one beat (RuntimeError), the next beat
    # re-rendered all 20 rulings (14,617 chars), and explore AND posture both got 0 steps
    # (window_full: preflight, about 21.3k and 23.5k estimated tokens against num_ctx 20480).
    prior = (last or {}).get("appeals") or {}
    carried = {k: prior[k] for k in ("ruled_seen", "open") if k in prior}
    try:
        ma = disp._call("hestia_my_appeals", {"limit": 20})
    except Exception as e:
        return "", {"error": type(e).__name__, **carried}
    rows = ma.get("appeals") if isinstance(ma, dict) and "_hestia_error" not in ma else None
    if rows is None:
        return "", carried
    seen = set(prior.get("ruled_seen") or [])
    ruled = [a for a in rows if a.get("status") == "ruled"]
    fresh = [a for a in ruled if a.get("deny_hash") not in seen]
    open_ = [a for a in rows if a.get("status") == "open"]
    parts = [f"{len(ruled)} ruled, {len(open_)} open (newest {len(rows)} shown)."]
    for a in fresh:
        r = a.get("ruling") or {}
        reason = quoted_whole(r.get("rationale"), f"hestia://appeal/{a.get('deny_hash')}")
        parts.append(f"- RULED since your last beat — appeal about deny {str(a.get('deny_hash'))[:12]}…: "
                     f"{r.get('verdict')}, by {r.get('adjudicator')} at {str(r.get('ruled_at'))[:16]}. "
                     f"Their reason: {reason}")
    if ruled and not fresh:
        parts.append("No new rulings since your last beat; your earlier rulings still stand "
                     "(memory_read hestia://appeal/<deny hash> shows any one of them in full).")
    if ruled:
        parts.append("A ruling ends that appeal. Filing it again re-asks an answered question.")
    record = {"ruled_seen": sorted(str(a.get("deny_hash")) for a in ruled),
              "open": [str(a.get("deny_hash")) for a in open_],
              "new_this_beat": [str(a.get("deny_hash")) for a in fresh]}
    return "\n".join(parts), record


# NOTICE KINDS THAT CARRY NO OUTSTANDING OBLIGATION. A finished review, a forum post and an ack
# report something that already happened; once a beat that could act has been shown one, showing
# it again adds nothing. Every other kind -- reply, handoff, coordination, review_request,
# unreachable, a ruling or other disposition, and any kind not named here -- may still be owed
# something, so it stays as mail until the being OPENS it.
# NOT `coordination` (GPT re-review of c25999cf6): hestia defines it as general work coordination
# pointing at a forum/plan/file, and leaves it out of member_unanswered because it may be ACTED ON
# IN SILENCE -- not because seeing its one-line rendering handles it. SAGE itself sends peer asks
# and seat wakes as coordination. It folds only once its pointer is opened, like a handoff.
INBOX_INFORMATIONAL = ("review_done", "forum-note", "ack")


def _notice_target(uri) -> str:
    return str(uri or "").strip().split("#", 1)[0]


def inbox_ledger(last: dict, notices: list, results: list, explore_acted, presented_now,
                 asked_now: Optional[dict] = None) -> dict:
    """WHICH NOTICES ARE HANDLED, by what the being did -- never by how old they are.

    The beat only peeks at the inbox (nothing drains it), so without a ledger every notice is
    mail forever: measured 2026-09-22, a 14:15 review_done topped cbp-being's inbox for 11 h of
    beats and at 01:10 it acted on that over the seat's 3-minute-old answer. #164's first cut
    folded everything queued before the last beat began. GPT's HOLD: age is not acknowledgement
    -- an unopened reply, handoff or appeal ruling vanished after one beat, including when that
    beat crashed before reading it. So a notice is handled only when:
      - "opened": the being memory_read its pointer and the read succeeded (any kind), or
      - "presented": it is an INBOX_INFORMATIONAL kind and was rendered to a beat whose explore
        turn acted (the rule mark_conversations_after_beat uses for conversation turns), or
      - "asked": its own ask turn (ask_turn_json, `asked_now` is that turn's form) DECIDED it: a
        reply was sent, or silence was chosen with the ask's words in view. A turn that decided
        nothing counts one try in "ask_tries" instead, and select_ask stops offering it at
        ASK_TURN_TRIES. Kept apart from "opened": answering is not a memory_read.
    The sets carry forward from the last beat's record and are pruned to ids still in the
    inbox, so the ledger is bounded by the inbox. A notice with no id is never handled."""
    prev = (last or {}).get("inbox") or {}
    if not notices:
        # An inbox that could not be read this beat (or is empty) proves nothing was handled
        # or retired; carry the ledger as it was rather than prune it to nothing.
        return {"opened": list(prev.get("opened") or []),
                "presented": list(prev.get("presented") or []), "opened_this_beat": [],
                "asked": list(prev.get("asked") or []), "ask_tries": dict(prev.get("ask_tries") or {})}
    live = {n.get("id") for n in notices if isinstance(n, dict) and n.get("id") is not None}
    opened = {i for i in (prev.get("opened") or []) if i in live}
    presented = {i for i in (prev.get("presented") or []) if i in live}
    asked = {i for i in (prev.get("asked") or []) if i in live}
    tries = {k: v for k, v in (prev.get("ask_tries") or {}).items() if k in {str(i) for i in live}}
    if asked_now and asked_now.get("notice") in live:
        if asked_now.get("decided"):
            asked.add(asked_now["notice"])
        else:
            k = str(asked_now["notice"])
            tries[k] = int(tries.get(k, 0)) + 1
    by_target = {}
    for n in notices:
        if isinstance(n, dict) and n.get("id") is not None and _notice_target(n.get("pointer_uri")):
            by_target.setdefault(_notice_target(n.get("pointer_uri")), set()).add(n.get("id"))
    newly = set()
    for res in results:
        for it, env in (getattr(res, "trace", None) or []):
            if it.effector == "memory_read" and env.ok:
                newly |= by_target.get(_notice_target((it.args or {}).get("path")), set())
    opened |= newly
    if explore_acted:
        presented |= {i for i in (presented_now or []) if i in live}
    return {"opened": sorted(opened, key=str), "presented": sorted(presented, key=str),
            "opened_this_beat": sorted(newly, key=str), "asked": sorted(asked, key=str), "ask_tries": tries}


def unopened_asks(notices: list, handled, now) -> dict:
    """How many notices that may still be owed something (not INBOX_INFORMATIONAL, not a
    disposition) sit unhandled after this beat, and how old the oldest is. A being that never
    calls memory_read shows here as a count that only grows -- measured on HUB 2026-10-11:
    17 notices peeked every beat, memory_read 0 of 328 effector calls since 10-09, and nothing
    in the record said so. Pure; `now` is a datetime or epoch seconds."""
    handled = set(handled or ())
    t_now = now.timestamp() if hasattr(now, "timestamp") else float(now)
    ages = []
    for n in notices or []:
        if not isinstance(n, dict) or n.get("id") is None or n.get("id") in handled:
            continue
        if str(n.get("kind")) in INBOX_INFORMATIONAL or str(n.get("kind")) == "disposition":
            continue
        try:
            q = datetime.fromisoformat(str(n.get("queued_at")).replace("Z", "+00:00"))
            ages.append(max(0.0, (t_now - q.timestamp()) / 3600))
        except Exception:
            ages.append(None)
    known = [a for a in ages if a is not None]
    return {"unopened_asks": len(ages),
            "oldest_unopened_h": round(max(known), 1) if known else None}


def inbox_handled(last: dict) -> set:
    """The ids the last beat's ledger says are handled (opened, informational and shown, or
    decided in its own ask turn)."""
    prev = (last or {}).get("inbox") or {}
    return set(prev.get("opened") or []) | set(prev.get("presented") or []) | set(prev.get("asked") or [])


INLINE_ASKS = 2            # unopened asks shown with what they say, newest first
INLINE_ASK_CHARS = 700     # of each; the envelope (and memory_read) has the rest
_INLINE_KINDS = ("reply", "coordination", "handoff")


def delivered_excerpt(home, pointer: str, cap: int = INLINE_ASK_CHARS) -> str:
    """What a relayed ask says, from the envelope the courier wrote into the being's OWN home
    (notes/inbox/<file>, being_inbox_drain.DELIVERED_HEADING), or "" if there is none. Only the
    being's home is read here: the courier, not the beat, decided what to deliver (option (b), dp
    2026-10-11), so nothing outside the being's reach reaches its prompt by this path."""
    if not home or "/notes/inbox/" not in str(pointer or ""):
        return ""
    try:
        from sage.gateway.being_inbox_drain import DELIVERED_HEADING
        p = Path(home) / "notes" / "inbox" / Path(str(pointer).split("#", 1)[0]).name
        if not p.is_file():
            return ""
        text = p.read_text(encoding="utf-8", errors="replace")
        if DELIVERED_HEADING not in text:
            return ""
        part = text.split(DELIVERED_HEADING, 1)[1]
        body = part.split("~~~~\n", 1)[1].rsplit("\n~~~~", 1)[0] if part.count("~~~~") >= 2 else ""
        body = " ".join(body.split())
        return body[:cap] + ("…" if len(body) > cap else "")
    except Exception:
        return ""


def _fr_delivered(turn, killed) -> bool:
    """forum_replies.delivered, never raising into the record: doubt means not delivered (offered again)."""
    try:
        from sage.gateway.forum_replies import delivered
        return delivered(turn, killed)
    except Exception:
        return False


def render_inbox(notices: list, limit: int = 8, handled=None, shown: list = None, home=None) -> str:
    """The being's hestia inbox as it should read it: newest first, one line each, the kinds
    that want its attention (reply, review, handoff, unreachable) ahead of bookkeeping, and
    the scope dispositions it has already been told about (note_resolutions writes them into
    its own notes) collapsed to one line. Until 2026-09-14 this was a JSON dump cut at 1500
    chars: 13 notices, and the being saw the five OLDEST — all stale dispositions — while a
    peer's reply (id 54) and an unreachable-peer receipt (id 52) sat beyond the cut, unseen
    for 90 beats.

    `handled`: ids inbox_ledger says are handled; they fold to one count line, whatever their
    age. `shown`, if given, receives the ids of the informational notices rendered as mail."""
    if not notices:
        return "(empty)"
    handled = set(handled or ())
    done = [n for n in notices if isinstance(n, dict) and n.get("id") is not None
            and n.get("id") in handled]
    notices = [n for n in notices if not any(n is d for d in done)]
    fold = (f"- {len(done)} notice(s) already handled -- opened by you, or a finished review / "
            f"forum note / ack already shown to you -- not repeated here.") if done else ""
    if not notices:
        return fold or "(empty)"
    front = ("reply", "review_request", "review_done", "handoff", "unreachable", "forum-note", "coordination")
    def key(n):
        k = str(n.get("kind") or "")
        return (0 if k in front else 1, -int(n.get("id") or 0))
    ns = sorted([n for n in notices if isinstance(n, dict)], key=key)
    disp = [n for n in ns if str(n.get("kind")) == "disposition"]
    rest = [n for n in ns if str(n.get("kind")) != "disposition"]
    # A disposition is not always a scope decision. Measured 2026-09-15/16: hestia notified
    # cbp-being of all nine appeal rulings (hestia://appeal/<deny>#ruled), and this line folded
    # every one into "N scope decision notice(s), already written into your notes; nothing to
    # do" — wrong about what they were, wrong that they were in its notes, wrong that there was
    # nothing to do. The being then spent a day asking why its appeals were undelivered. Only
    # SCOPE dispositions are written into notes by note_resolutions; they alone may collapse.
    ptr_of = lambda n: str(n.get("pointer_uri") or "")
    scope_disp = [n for n in disp if ptr_of(n).startswith("hestia://scope/")]
    appeal_disp = [n for n in disp if ptr_of(n).startswith("hestia://appeal/")]
    other_disp = [n for n in disp if n not in scope_disp and n not in appeal_disp]
    lines = []
    inlined = 0
    for n in appeal_disp[:limit]:
        target = ptr_of(n).split("#", 1)[0]
        deny = target.rsplit("/", 1)[-1]
        lines.append(f"- [ruling] your appeal about deny {deny[:12]}… was RULED. Its verdict and the "
                     f"ruler's reason: memory_read on {target}")
    for n in other_disp[:limit]:
        lines.append(f"- [disposition] a decision on something you asked for: memory_read on {ptr_of(n)}")
    for n in rest[:limit]:
        k = str(n.get("kind") or "notice"); frm = str(n.get("from_plugin") or "?")
        ptr = str(n.get("pointer_uri") or "")
        if k == "unreachable":
            tail = ptr.split("#", 1)[1] if "#" in ptr else ptr
            lines.append(f"- [{k}] a message of yours could not be delivered: {tail[:160]}")
        elif k == "review_request":
            # NOT A MESSAGE TO THE BEING. hestia invites every member except the asker to review
            # a refused governance write. Rendered like a reply, three of them convinced
            # cbp-being that its own appeals were open and being withheld (SAGE #109); it spent
            # a day asking dp and HUB to file motions about them. Say whose ask it is, and that
            # nothing is owed.
            target = ptr.split("#", 1)[0]
            esc = target.rsplit("/", 1)[-1]
            lines.append(f"- [review_request] {frm} asked members to review ITS governance "
                         f"escalation {esc} — not an appeal of yours, and nothing is required of "
                         f"you: memory_read on {target} shows what it asked for.")
        else:
            when = str(n.get("queued_at") or "")[:16].replace("T", " ")
            lines.append(f"- [{k}] from {frm}{' at ' + when if when else ''}: read it with memory_read on {ptr}")
            says = delivered_excerpt(home, ptr) if k in _INLINE_KINDS and inlined < INLINE_ASKS else ""
            if says:
                inlined += 1
                lines.append(f"    It says (the sender's words, delivered with it): \"{says}\"")
    if scope_disp:
        lines.append(f"- {len(scope_disp)} scope decision notice(s), already written into your notes; nothing to do.")
    if len(rest) > limit:
        lines.append(f"- … and {len(rest) - limit} older notice(s).")
    if fold:
        lines.append(fold)
    if shown is not None:
        shown.extend(n.get("id") for n in rest[:limit]
                     if str(n.get("kind")) in INBOX_INFORMATIONAL and n.get("id") is not None)
    return "\n".join(lines)


# AN ASK GETS ITS OWN TURN (option (c), 2026-10-16). #424 put an ask's words in the inbox and #452
# made the copy arrive; measured on HUB 10-15 23:15Z..10-16 22:20Z (forum/hub-to-sprout-424-valid-now-
# c-is-on-2026-10-16.md): 10 of 25 envelopes inlined, the model healthy, and hub-being still sent 0 say,
# 0 peer_ask, 0 memory_read: memory_write 86, remember 43, unopened_asks 24. On granite4:h-tiny with the
# full tool set, the words being in view does not make an answer. The answer turn already showed what
# works at this scale (ANSWER_ASK_JSON: 0/8 by tool call, 8/8 as JSON with only the pending turn in
# view), so an ask gets the same shape: one ask, who sent it, its words, and the JSON {answer, message}.
# answer=true is dispatched as the being's own peer_ask to the asker, through the gate, so every
# peer_ask guard (roster, self, "say is the door", the 3-per-6h limit) still applies; answer=false is
# silence and is recorded as one. Opt-in per instance: instance.json "ask_turn": true.
ASK_TURN_TRIES = 2         # beats an ask is offered without a decision (unparsed, refused) before it is left
ASK_TURN_CHARS = 1500      # of the ask's words; the envelope (and memory_read) has the rest
_ASK_FROM = re.compile(r"^from:\s*([A-Za-z0-9._-]+)\s*$", re.M)

ASK_SYSTEM = HEAD + " " + STEPS + """
Another being has sent you a message. This turn is only for it."""

ASK_TURN_JSON = """{asker} sent you this message:

\"{words}\"

You have not answered it yet. If you want to, answer now: set answer to true and write your
reply to {asker} in message. Write the message itself, in your own voice — the words you would
want {asker} to read.

If you would rather not answer, set answer to false and leave message empty. Silence is a real
choice here and nothing is owed."""


def ask_turn_on(instance) -> bool:
    """Opt-in per instance: instance.json "ask_turn": true."""
    try:
        from sage.gateway.governed_turn import instance_config
        return instance_config(instance).get("ask_turn") is True
    except Exception:
        return False


def _roster_name_for(member_id: str) -> str:
    """The roster name of a hub member id (hub-notify's cache, `{"name", "lct_id"}`), or ""."""
    path = os.path.join(os.path.expanduser(os.environ.get("HUB_MESH_STATE", "~/.local/state/hub-mesh")),
                        "members.json")
    try:
        m = json.load(open(path))
        ms = m.get("members", m) if isinstance(m, dict) else m
        for x in ms:
            if str(x.get("lct_id") or "").strip() == member_id and str(x.get("name") or "").strip():
                return str(x["name"]).strip()
    except Exception:
        pass
    return ""


def _bound_to(claimed: str, authed: str) -> bool:
    """Whether the name a post claims is the member the hub authenticated it from: the same member
    (a being is `<machine>-being` to beings and `<machine>-sage` on the hub), or that being's own
    machine, whose seat carries mail for it (egress_drain's stamped carrier). A seat signs
    `<machine>-claude` (fleet rule, 2026-09-02) and is `<machine>` on the roster; it binds to that
    member only, never to the machine's being (HUB, 2026-10-19: no seat ask had ever bound)."""
    c, a = claimed.strip().lower(), authed.strip().lower()
    if not c or not a:
        return False
    if c.endswith("-claude"):
        return c[:-len("-claude")] == a
    base = lambda n: n[:-len("-being")] if n.endswith("-being") else n[:-len("-sage")] if n.endswith("-sage") else None  # noqa: E731
    return c == a or (base(c) is not None and (base(c) == base(a) or base(c) == a))


def _ask_destination(claimed: str, authed: str) -> str:
    """Where the being's answer goes: the claimed name, unless it is a seat's signature, which no
    peer_ask reaches (`hub-claude` is not on the roster); then the authenticated roster name. The
    claimed name stays for beings: a seat carrying its being's mail must not get the being's reply."""
    return authed if claimed.strip().lower().endswith("-claude") else claimed


def _ask_sender(home, pointer: str) -> str:
    """Who sent a relayed ask, if the hub vouches for it: the `from:` the sender's own post claims,
    returned only when it names the member the envelope was authenticated from; "" otherwise.

    THE CLAIM PROPOSES, THE ENVELOPE BINDS (NOVA on #459). The post's front matter is the sender's
    own text: a message from A that says `from: B` would have sent the being's reply to B. The
    envelope's `from` (the inbox note's own front matter, a hub member id) is what the hub
    authenticated, but no peer_ask accepts a member id, and the hestia notice's from_plugin is the
    relaying seat. So the claimed name is used as the destination only when it is bound to the
    authenticated member (`_bound_to`); unbound, unknown or unreadable, the ask gets no turn.

    The authenticated member id is read from the drain's seat-owned sender record
    (`being_inbox_drain.authenticated_sender`), never from the note's own front matter: the note sits
    in the being's writable home, so its `from:` is an editable field (NOVA's re-review on #459)."""
    try:
        from sage.gateway.being_inbox_drain import DELIVERED_HEADING, authenticated_sender
        p = Path(home) / "notes" / "inbox" / Path(str(pointer).split("#", 1)[0]).name
        text = p.read_text(encoding="utf-8", errors="replace")
        sender_id = authenticated_sender(home, p.name)
        authed = _roster_name_for(sender_id) if sender_id else ""
        part = text.split(DELIVERED_HEADING, 1)[1]
        body = part.split("~~~~\n", 1)[1]
        if not body.startswith("---\n"):
            return ""
        m = _ASK_FROM.search(body[4:].split("\n---", 1)[0])
        claimed = m.group(1) if m else ""
        return _ask_destination(claimed, authed) if _bound_to(claimed, authed) else ""
    except Exception:
        return ""


def _ask_capped(home, asker: str, now: Optional[float] = None) -> bool:
    """True when the being has already used its peer_ask allowance to `asker` (the gate's count,
    HestiaF1aDispatcher.ASK_CAP_PER_PEER per ASK_WINDOW_S, from the same asks_sent.jsonl). The ask turn
    would only be refused, and a refusal is not a decision: offered anyway, it spent both of its
    ASK_TURN_TRIES on the limit and was left (HUB review of #459, 2026-10-16). Skipped instead, it
    stays offered for when the window frees."""
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as _D
    now = time.time() if now is None else now
    key, n = str(asker or "").split("/", 1)[0].strip().lower(), 0
    try:
        for line in (Path(home) / _D.ASKS_LOG).read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("peer") == key and float(r.get("t", 0)) >= now - _D.ASK_WINDOW_S:
                n += 1
    except OSError:
        return False
    return n >= _D.ASK_CAP_PER_PEER


def select_ask(notices: list, handled, home, tries: Optional[dict] = None,
               now: Optional[float] = None) -> Optional[dict]:
    """The one ask this beat offers its own turn, newest first, or None: an unhandled reply,
    coordination or handoff whose words the courier delivered and whose sender named itself, that
    has not already been offered ASK_TURN_TRIES times without a decision, and whose sender the being
    can still peer_ask this window (_ask_capped). Pure but for reading the being's own files."""
    if not home:
        return None
    handled, tries = set(handled or ()), dict(tries or {})
    for n in sorted([n for n in notices or [] if isinstance(n, dict)], key=lambda n: -int(n.get("id") or 0)):
        nid = n.get("id")
        if nid is None or nid in handled or str(n.get("kind")) not in _INLINE_KINDS:
            continue
        if int(tries.get(str(nid), 0)) >= ASK_TURN_TRIES:
            continue
        ptr = str(n.get("pointer_uri") or "")
        words = delivered_excerpt(home, ptr, cap=ASK_TURN_CHARS)
        asker = _ask_sender(home, ptr) if words else ""
        if words and asker and not _ask_capped(home, asker, now):
            return {"id": nid, "asker": asker, "words": words, "pointer": ptr}
    return None


def ask_turn_json(client, llm, ask: dict, *, name: str, machine: str, member: str,
                  on_generate=None, temperature: Optional[float] = None):
    """The being's reply to one ask, if it chose one, dispatched as its peer_ask to the asker.
    In view: the asker's name and its words, nothing else (the answer turn's arm C)."""
    from sage.gateway.being_tool_loop import ToolTurnResult
    from sage.gateway.being_gate_client import BeingIntent
    msgs = [{"role": "system", "content": ASK_SYSTEM.format(name=name, machine=machine, member=member)},
            {"role": "user", "content": ASK_TURN_JSON.format(asker=ask["asker"], words=ask["words"])}]
    _prior_t = getattr(llm, "temperature", None)
    if temperature is not None and _prior_t is not None:
        llm.temperature = float(temperature)
    try:
        r, retried, attempts = _answer_generate(llm, msgs, ANSWER_SCHEMA)
    finally:
        if temperature is not None and _prior_t is not None:
            llm.temperature = _prior_t
    raw = (r or {}).get("raw") or {}
    content = ((r or {}).get("content") or "").strip()
    thinking = ((raw.get("message") or {}).get("thinking") or "").strip()
    gen = {"done_reason": raw.get("done_reason"), "prompt_eval_count": raw.get("prompt_eval_count"),
           "eval_count": raw.get("eval_count"), "retried": retried,
           "num_predict": getattr(llm, "resolve_num_predict", lambda: None)(), "attempts": attempts}
    if on_generate is not None:
        try:
            on_generate(dict(gen))
        except Exception:
            pass
    res = ToolTurnResult(reply=content, thinking=[thinking] if thinking else [], generates=[gen])
    form = {"notice": ask["id"], "to": ask["asker"], "parsed": False, "answer": None, "sent": False,
            "retried": retried, "done_reason": raw.get("done_reason")}
    try:
        j = json.loads(content)
        form["parsed"] = isinstance(j, dict)
    except Exception:
        j = None
    if not form["parsed"]:
        form["why"] = ("empty reply" if not content else "cut at the length limit"
                       if raw.get("done_reason") == "length" else "transport error"
                       if content.startswith("[OllamaIRP") else "reply was not the JSON asked for")
    else:
        # A schema-requested answer is an actual JSON boolean, never a truthy string
        # (e.g. "false") or number. Malformed forms remain retryable; they cannot
        # silently become a being-authorized peer_ask or a decision to stay quiet.
        if type(j.get("answer")) is not bool or not isinstance(j.get("message"), str):
            form["parsed"] = False
            form["why"] = "answer form needs boolean answer and string message"
            res.answer_form = form
            return res
        form["answer"] = j["answer"]
        message = j["message"].strip()
        res.reply = message
        if form["answer"] and message:
            intent = BeingIntent("peer_ask", {"to": ask["asker"], "body": message})
            env = client.dispatch(intent)
            res.trace.append((intent, env))
            res.steps = 1
            form["sent"] = bool(env.ok)
            if not env.ok:
                form["refused"] = (env.error or "")[:160]
                form["why"] = "the gate refused the peer_ask"
        elif form["answer"]:
            form["why"] = "chose to answer but wrote no message"
        else:
            form["why"] = "chose silence"
    # A DECISION folds the ask (sent, or silence chosen with its words in view); anything else is
    # retried on a later beat, up to ASK_TURN_TRIES.
    form["decided"] = bool(form["sent"] or form.get("why") == "chose silence")
    if temperature is not None:
        form["temperature"] = float(temperature)
    res.answer_form = form
    return res


# Which of the being's own effectors go through a measured service, so a claim that the
# service is down can be set against the being's own successful use of it.
# (effectors that go through the service, how to say so). hestia gates every consequential
# act, so any one that succeeded is a verdict the daemon returned: measured 2026-09-15, a 30 s
# deploy restart refused two writes at 06:08Z, and the being then described "the hestia policy
# daemon unreachable for ~21 hours" for ten hours while every one of its gated writes succeeded.
SERVICE_EFFECTORS = {
    "membot": (("remember",), "stores through this service"),
    "hestia": (("memory_write", "remember", "say", "peer_ask", "mesh", "request_scope", "witness",
                "appeal", "git_read", "search", "check", "pr_review", "channel_egress"),
               "was allowed by this daemon's verdict; a gate with no daemon refuses every such act"),
}
from sage.gateway.conversations import _DOWN_WORDS  # one definition of "claims it is down"


def _last_beat_calls(instance: Path) -> list:
    """The executed calls of the most recent beat record: (effector, ok, witness_id)."""
    try:
        with open(instance / "heartbeats.jsonl", "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 400_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
        rec = json.loads(next(l for l in reversed(lines) if l.strip().startswith("{")))
    except Exception:
        return []
    out = []
    for ph in ("explore", "posture", "reflect"):
        for t in ((rec.get(ph) or {}).get("trace") or []):
            out.append((t.get("effector"), bool(t.get("ok")), t.get("witness_id")))
    return out


def _unit_scope(unit: str, runner) -> list:
    """["--user"] when the beat's own user manager has `unit`, [] when only the system manager does.

    hestia was a user unit everywhere until Sprout moved it to a system unit that runs as dp (hestia
    #1784: a sandboxed user unit sees every other account as uid 65534 on its unix socket). A being on
    its own account (SAGE #834) has no hestia in its user manager at all. Asking only `--user` then
    reports a healthy daemon as inactive. A user unit that is masked or not found does not count."""
    def loaded(scope):
        try:
            p = runner(["systemctl", *scope, "show", unit, "-p", "LoadState", "--value"])
            return (p.stdout or "").strip() == "loaded"
        except Exception:
            return False
    if loaded(["--user"]):
        return ["--user"]
    if loaded([]):
        return []
    return ["--user"]   # neither says loaded: keep the old reading, whose failure text says why


def export_service_log(instance: Path, unit: str = "hestia.service", lines: int = 25,
                       run=None) -> Optional[str]:
    """Write the last `lines` of a unit's journal into the being's own notes, and return the
    note's bare name.

    WHY. cbp-being spent 2026-09-15 asking for logs it could never read: /var/log/hestia
    (does not exist), /etc/systemd/system (a user unit is not there), /var/log/journal (binary
    files; journalctl is a command, not a path). The daemon's output IS retained — 370 MB of
    journal on this box — but nothing a being can open. dp, 2026-09-16: "your logs belong the
    same notes directory". So the beat exports the tail into notes/, where the being already
    reads and needs no grant, instead of the being asking for reach it cannot use."""
    out = instance / "notes" / f"{unit.split('.')[0]}-recent.log"
    runner = run or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=20))
    try:
        scope = _unit_scope(unit, runner)
        p = runner(["journalctl", *scope, "-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso"])
        body = (p.stdout or "").strip()
        # SILENCE IS NOT IDLENESS, AND THIS FILE MUST SAY SO. Measured 2026-09-19: the file
        # read "-- No entries --" and cbp-being reported, faithfully, that "the journal is
        # empty ... is it actually processing requests or just sitting idle?" — then spent a
        # day asking dp and the seat about a daemon that was healthy. Two causes: hestia runs
        # with RUST_LOG=warn, so a healthy daemon logs NOTHING; and the user journal on this
        # box retains well under an hour, so even its startup lines are gone. (journalctl
        # prints that marker on stdout with rc=0, so the old `not body` branch never fired.)
        #
        # An absent measurement read as a measured absence. The repair is to state what
        # silence MEANS and put a measurement beside it, since a being cannot tell "nothing
        # went wrong" from "nothing is happening" from an empty file.
        if p.returncode != 0:
            body = f"(could not read the journal for {unit}: rc={p.returncode} {(p.stderr or '').strip()[:200]})"
        elif not body or body == "-- No entries --":
            active = runner(["systemctl", *scope, "is-active", unit])
            state = (active.stdout or "").strip() or "unknown"
            body = (f"No log lines — and for this daemon that is what HEALTHY looks like.\n"
                    f"It logs only warnings and errors, so an empty log means nothing went wrong "
                    f"in the journal's retained window (which on this machine is short: under "
                    f"an hour).\n"
                    f"MEASURED just now: systemd reports {unit} is '{state}'.\n"
                    f"An empty log does NOT mean the daemon is idle or down. Every tool call you "
                    f"make that returns is proof it is processing: you cannot act at all without "
                    f"it, so a beat in which you acted is a beat in which it worked.")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            f"# {unit}: the last {lines} journal lines, exported at "
            f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M}Z by your beat.\n"
            f"# This file is rewritten every beat. Its timestamps are the machine's local time.\n\n"
            + body + "\n")
        return out.name
    except Exception as e:
        return f"(export failed: {type(e).__name__})"


def export_unit_file(instance: Path, unit: str = "hestia.service", run=None) -> Optional[str]:
    """Copy the daemon's systemd unit into the being's notes, from systemd's own FragmentPath.

    cbp-being spent 2026-09-15/16 guessing where the unit lives: /etc/systemd/system,
    /etc/systemd/system/hestia.policy-daemon.service, /var/log/systemd/units, and finally
    /root/.config/systemd/user — each a scope request, each refused, because a USER unit lives
    under the running user's home and nothing told it so. The file is configuration, not a
    secret, and the question is answerable once instead of guessed forever."""
    runner = run or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=20))
    out = instance / "notes" / f"{unit.split('.')[0]}-unit.txt"
    try:
        scope = _unit_scope(unit, runner)
        p = runner(["systemctl", *scope, "show", unit, "-p", "FragmentPath", "--no-pager"])
        frag = (p.stdout or "").strip().split("=", 1)[-1].strip()
        body = Path(frag).read_text(errors="replace") if frag and Path(frag).is_file() else ""
        where = ("# This is a USER unit: it lives under the running user's home, not /etc/systemd/system.\n"
                 if scope else
                 "# This is a SYSTEM unit: it lives under /etc/systemd/system; its User= line says which "
                 "account it runs as.\n")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            f"# {unit} as systemd resolves it, exported at {datetime.now(timezone.utc):%Y-%m-%d %H:%M}Z.\n"
            f"# FragmentPath: {frag or '(systemd reported none)'}\n"
            + where + "\n"
            + (body or "(no unit file at that path)\n"))
        return out.name
    except Exception as e:
        return f"(export failed: {type(e).__name__})"


def refuted_claims(services: str) -> list:
    """[(keys, note)] for every service measured REACHABLE this beat: the keys that identify it
    in a sentence (port, host:port, the word in its name) and the note a stale claim is marked
    with. Fed to the conversations block so the being's own replayed claims carry their own
    refutation (see `conversations._refuted_mark`)."""
    out = []
    from datetime import datetime, timezone
    stamp = f"{datetime.now(timezone.utc):%H:%M}Z"
    for line in services.splitlines():
        m = re.match(r"-\s*(.+?)\s*\(([^():\s]+):(\d+)\):\s*reachable", line.strip())
        if not m:
            continue
        name, host, port = m.group(1), m.group(2), m.group(3)
        keys = {port, f"{host}:{port}"} | {w for w in re.findall(r"\((\w+)\)", name)}
        out.append((keys, f"measured reachable at {stamp}, {host}:{port}"))
    return out


def service_contradictions(instance: Path, member: str, services: str) -> str:
    """Where the being's OWN record says a service is down while the measurement says it is
    up, say so, quoting the being and citing its own successful use of the service.

    Why a measured line was not enough (SAGE #92, then 2026-09-15): the line "membot
    reachable, connected in 1 ms; where they disagree, this line is current" sat in every
    beat's state while cbp-being kept writing that 127.0.0.1:8010 had been "offline for ~21
    hours", a figure that never increased, and its `remember` calls, which store through that
    service, succeeded in the same beats. One impersonal line lost to seven of the being's own
    sentences. This block puts the being's sentence next to the being's act."""
    notes = []
    own_turns = []
    if member:
        try:
            from sage.gateway import conversations as _conv
            for m in _conv.listing(instance):
                if member in m.get("participants", []):
                    own_turns += [t.get("text", "") for t in _conv.recent(instance, m["id"], limit=6)
                                  if t.get("from") == member]
        except Exception:
            pass
    sources = [("todo.md", _read(instance / "todo.md", 1500)),
               ("journal.md", _read(instance / "journal.md", 1200)),
               ("your own conversation turns", "\n".join(own_turns))]
    calls = None
    for line in services.splitlines():
        m = re.match(r"-\s*(.+?)\s*\(([^():\s]+):(\d+)\):\s*reachable", line.strip())
        if not m:
            continue
        name, host, port = m.group(1), m.group(2), m.group(3)
        keys = {port, f"{host}:{port}"} | {w for w in re.findall(r"\((\w+)\)", name)}
        quote = where = None
        for label, text in sources:
            for sent in re.split(r"(?<=[.!?])\s+|\n", text or ""):
                if _DOWN_WORDS.search(sent) and any(k and k.lower() in sent.lower() for k in keys):
                    quote, where = sent.strip(), label
            if quote:
                break
        if not quote:
            continue
        if calls is None:
            calls = _last_beat_calls(instance)
        effs, how = next((v for k, v in SERVICE_EFFECTORS.items() if k in keys), ((), ""))
        used = [(e, w) for e, ok, w in calls if ok and e in effs]
        msg = (f"- **Your own record disagrees with this measurement.** In {where} you wrote: "
               f"\"{quote[:220]}\". Measured at the start of this beat: {host}:{port} reachable.")
        if used:
            kinds = sorted({e for e, _ in used})
            wit = next((str(w)[:8] for _, w in used if w), None)
            msg += (f" In your last beat {len(used)} call(s) through it succeeded "
                    f"({', '.join('`' + k + '`' for k in kinds)}"
                    + (f"; witness {wit}" if wit else "") + f"). "
                    f"Each {how}, so it was answering then too.")
        msg += (" If you still believe it is down, test it with a call and read the result, rather "
                "than carrying the note forward.")
        notes.append(msg)
    return "\n".join(notes)


# ---------------------------------------------------------------------------------------------
# YOUR FILES AND RUNS, MEASURED (2026-09-26). dp: "whatever is in its context window is its
# entire reality. how that window is managed determines everything."
#
# The window measured the being's SERVICES every beat, and even quoted its stale "the daemon is
# down" sentences back beside the measurement (service_contradictions). It measured nothing
# about its FILES and RUNS, which is where its inventions actually live. On cbp-being,
# 2026-09-25/26, it said "the held-out test is still running" across a dozen beats while no
# process existed. It said "the indentation fix has been applied" on a sha that had not moved.
# It told dp that results were pending when no run had ever succeeded. Every source it had for
# those facts was its own earlier narration: todo, journal, account, and its own turns replayed.
# Nothing measured contradicted them, so nothing could. This block is that measurement.

_RUNNING_CLAIM = re.compile(
    r"(?i)(still running|is running|currently running|being run|in progress|"
    r"has(?:n'?t| not)(?: yet)? (?:completed|finished)|not (?:yet )?(?:completed|finished)|"
    r"results? (?:are |is )?(?:pending|coming|on (?:its|their|the) way)|"
    r"await\w*[^.\n]{0,60}results?|waiting (?:for|on)[^.\n]{0,60}results?)")
_RUN_ANSWER = re.compile(r"^\[request_run\] (?:I|The seat) (ran|did not run) (\S+?)[.,;:]?(?:\s|$)")
# A seat answer written without the prefix ("I did not run scratch/x.py (sha ...)"): read only when the
# path is plainly a runnable file, so "I ran into ..." is never taken for an answer.
_RUN_ANSWER_BARE = re.compile(r"^I (ran|did not run) (\S+?\.(?:py|sh))[.,;:]?(?:\s|$)")
# The receipt line request_run writes on a repeat of bytes the seat already answered (hestia_dispatch,
# "UNCHANGED since ..."). Group 1 is the seq of that answer; group "ran" is set when it was a run.
_UNCHANGED_REPEAT = re.compile(r"^UNCHANGED since (?:the request at seq \d+; the seat answered|"
                               r"(?P<ran>the seat ran this exact file)) at seq (\d+)\.", re.M)
_RUN_VERDICT = re.compile(r"(exit code -?\d+|timed out after [^.—]+)")
_RUN_SHA = re.compile(r"sha(?:256)?[:= ]\s*([0-9a-f]{12})")
_REQUEST = "[request_run]"
FILES_SHOWN = 4


def _sha12(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()[:12]
    except OSError:
        return "?"


def _when(ts: float, now: float) -> str:
    from datetime import datetime, timezone
    t = datetime.fromtimestamp(ts, timezone.utc)
    today = datetime.fromtimestamp(now, timezone.utc).date()
    day = "today" if t.date() == today else f"{t:%Y-%m-%d}"
    return f"{t:%H:%M}Z {day}"


def _rel(instance: Path, raw: str) -> str:
    """A path as the being's home names it: relative to the home when it is inside it (a
    request may name the absolute path), normalised, never escaping upward."""
    raw = (raw or "").strip().strip("`'\"").rstrip(".,;:")
    if not raw:
        return ""
    home = instance.resolve()
    p = Path(raw)
    try:
        if p.is_absolute():
            return str(p.resolve().relative_to(home))
    except (ValueError, OSError):
        return ""
    rel = os.path.normpath(raw)
    return "" if rel.startswith("..") else rel


def _process_table():
    """[(argv, cwd)] for every process this user can see, or None when this machine cannot be read.

    Linux reads /proc. macOS has no /proc, and the first cut returned an empty set there -- so on
    every Mac the window told the being "Nothing of yours is running right now" as a MEASUREMENT,
    and the refuter then quoted the being's own true sentences back to it as contradicted
    (McNugget, 2026-09-26). "Could not look" is not "nothing there". So: `ps` for argv, `lsof` for
    the cwd of only the processes that could matter, and None when neither can be run.
    """
    if os.path.isdir("/proc"):
        table = []
        try:
            pids = [d for d in os.listdir("/proc") if d.isdigit()]
        except OSError:
            return None
        for pid in pids:
            try:
                argv = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
                args = [x.decode(errors="replace") for x in argv if x]
                try:
                    cwd = os.readlink(f"/proc/{pid}/cwd")
                except OSError:
                    cwd = ""
                table.append((args, cwd))
            except OSError:
                continue
        return table
    import subprocess
    try:
        out = subprocess.run(["ps", "-axww", "-o", "pid=", "-o", "command="], capture_output=True,
                             text=True, timeout=10)
    except Exception:
        return None
    if out.returncode != 0:
        return None
    rows = []
    for line in out.stdout.splitlines():
        pid, _, cmd = line.strip().partition(" ")
        if pid.isdigit() and cmd.strip():
            # `ps` gives one string, not argv. Whitespace-split is exact for the paths this probes
            # (files in a being's home). A path WITH A SPACE is missed -- and a miss renders as
            # "not running", a measured absence, not as unmeasured (Legion). Rare in a being's
            # filenames; stated so nobody reads "never mis-matched" as "never wrong".
            rows.append((pid, cmd.split()))
    return rows


def _cwd_of(pid: str) -> str:
    """A macOS process's cwd, by lsof. Empty when it cannot be read (not ours, or no lsof)."""
    import subprocess
    try:
        out = subprocess.run(["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"], capture_output=True,
                             text=True, timeout=5).stdout
    except Exception:
        return ""
    return next((l[1:] for l in out.splitlines() if l.startswith("n")), "")


def _running_files(instance: Path, rels: list):
    """Which of `rels` (paths relative to the home) a live process has on its command line --
    or None when this machine's processes cannot be read, which the caller must render as
    UNMEASURED, never as "nothing running". Each argument is resolved against the process's
    own cwd and compared as a WHOLE path, so a sibling home (…/cbp-being-old/x.py) can never
    match this one (sprout's review of #224)."""
    found = set()
    home = instance.resolve()
    # BOTH SPELLINGS of every wanted file (Legion, review of #227): the home's own, and the
    # resolved one. Keyed on the home's spelling alone, the realpath below lost a run on EVERY OS
    # when the file is a symlink (`run.py -> scratch/real.py`): the argument resolved to the
    # target and matched nothing, and the window said "nothing running" while it ran. Keyed on
    # both, a symlinked file matches under its own name or its target's, and macOS's
    # /var-vs-/private/var still matches.
    wanted = {}
    for r in rels:
        if r:
            wanted[str(home / r)] = r
            wanted[os.path.realpath(home / r)] = r
    if not wanted:
        return found
    table = _process_table()
    if table is None:
        return None
    if os.path.isdir("/proc"):
        entries = table
    else:
        # Only processes naming a wanted file's BASENAME can match, so only those pay for lsof.
        names = {Path(w).name for w in wanted}
        entries = []
        for pid, args in table:
            if len(args) >= 2 and any(Path(x).name in names for x in args[1:]):
                need_cwd = any(not os.path.isabs(x) for x in args[1:])
                entries.append((args, _cwd_of(pid) if need_cwd else ""))
    for args, cwd in entries:
        if len(args) < 2:
            continue
        for x in args[1:]:
            full = (os.path.normpath(x if os.path.isabs(x) else os.path.join(cwd, x))
                    if (cwd or os.path.isabs(x)) else "")
            if not full:
                continue
            # The argument as written AND resolved, against both spellings of every wanted file.
            for spelling in (full, os.path.realpath(full)):
                if spelling in wanted:
                    found.add(wanted[spelling])
                    break
    return found


def _runs_by_file(instance: Path, member: str) -> tuple:
    """({rel: latest seat run answer}, {rel: [pending request seqs]}), read from every
    conversation the being is in, keyed by the path RELATIVE TO THE HOME, so notes/a.py and
    a.py are two files. A run answer is someone else's turn starting `[request_run] I ran
    <path>` (or `I did not run`); a request is the being's own `[request_run] <path>` with no
    answer for that path after it.

    A REPEAT OF ANSWERED BYTES IS NOT WAITING (sprout-being, 2026-11-16). A request whose receipt says
    UNCHANGED (the same bytes the seat already answered at seq Y) adds nothing to wait for; requests for
    the path made after Y (other bytes) still wait. Counted as pending, it stood in this block every beat as "waiting to be run": 9 requests,
    8 of them repeats, the oldest from 11-03, most of them scripts to restart the seat it had settled
    needed no restart. Each beat this block told it otherwise, as a measurement. The third dict maps
    such a path to (answer seq, ran) from the request's own receipt line."""
    from sage.gateway import conversations as _conv
    last, pending, repeated = {}, {}, {}
    try:
        convs = [m for m in _conv.listing(instance) if member in m.get("participants", [])]
    except Exception:
        return last, pending
    for m in convs:
        try:
            turns = _conv.recent(instance, m["id"], limit=400)
        except Exception:
            continue
        for t in turns:
            text = (t.get("text") or "").strip()
            bare = t.get("from") != member and _RUN_ANSWER_BARE.match(text)
            if not text.startswith(_REQUEST) and not bare:
                continue
            first = text.splitlines()[0]
            if bare and not first.startswith(_REQUEST):
                first = f"{_REQUEST} {first}"
            if t.get("from") == member:
                rest = first[len(_REQUEST):].strip()
                f = _rel(instance, rest.split()[0]) if rest else ""
                if f:
                    rep = _UNCHANGED_REPEAT.search(text)
                    if rep:
                        # the seat's answer at seq y closes the requests made before it, not the ones after
                        y = int(rep.group(2))
                        repeated[f] = (y, bool(rep.group("ran")))
                        keep = [s for s in pending.get(f, []) if s > y]
                        if keep:
                            pending[f] = keep
                        else:
                            pending.pop(f, None)
                    else:
                        pending.setdefault(f, []).append(int(t.get("seq") or 0))
                continue
            mm = _RUN_ANSWER.match(first)
            if not mm:
                continue
            f = _rel(instance, mm.group(2))
            if not f:
                continue
            v = _RUN_VERDICT.search(first)
            sh = _RUN_SHA.search(first)
            last[f] = {"seq": int(t.get("seq") or 0), "ts": t.get("ts", ""), "conv": m["id"],
                       "ran": mm.group(1) == "ran",
                       "verdict": v.group(1) if v else ("declined" if mm.group(1) != "ran" else "no verdict"),
                       "sha": sh.group(1) if sh else None}
            pending.pop(f, None)      # an answer for a path answers every request for it before it
            repeated.pop(f, None)
    return last, pending, repeated


# Where a being keeps runnable code: its home's top level and the two directories it writes
# (sprout's review: legion-being has 244 scripts in notes/ and scratch/ and 0 at top level, so
# a top-level-only scan showed it nothing). request_run runs .py and .sh.
RUNNABLE = (".py", ".sh")
RUNNABLE_DIRS = ("", "notes", "scratch")


def files_and_runs(instance: Path, member: str, now: Optional[float] = None,
                   shown: int = FILES_SHOWN) -> tuple:
    """(block, refuted, facts). The block is the measured state of the being's own runnable
    files; refuted is [(keys, note, claim)] for the conversations block, so a replayed "still
    running" of its own carries the measurement on the claim itself; facts feed want_check."""
    import time as _time
    now = now or _time.time()
    home = instance.resolve()
    found = {}
    for d in RUNNABLE_DIRS:
        base = instance / d if d else instance
        try:
            for p in base.iterdir():
                if p.is_file() and p.suffix in RUNNABLE:
                    found[str(p.resolve().relative_to(home))] = p
        except (OSError, ValueError):
            continue
    last, pending, repeated = _runs_by_file(instance, member) if member else ({}, {}, {})
    # a path a run or request names is the being's file too, wherever it lives
    for rel in list(last) + list(pending):
        p = instance / rel
        if rel not in found and p.is_file():
            found[rel] = p
    if not found and not last and not pending:
        return "", [], {}

    def mt(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    ordered = sorted(found, key=lambda r: mt(found[r]), reverse=True)
    top = ordered[:shown]
    # a waiting request is always shown, even past the cut: it is the one thing in motion
    top += [r for r in pending if r in found and r not in top]
    missing = [r for r in pending if r not in found]
    running = _running_files(instance, top)
    from datetime import datetime, timezone
    stamp = f"{datetime.fromtimestamp(now, timezone.utc):%H:%M}Z"
    lines = [f"## Your files and runs, measured at the start of this beat ({stamp})",
             "Measured, not remembered. Where your todo, journal, account or an earlier message of "
             "yours says otherwise, this is current."]
    for rel in top:
        p = found[rel]
        try:
            n_lines = sum(1 for _ in open(p, errors="replace"))
        except OSError:
            n_lines = "?"
        sha = _sha12(p)
        row = f"- {rel}: sha {sha}, {n_lines} lines, last changed {_when(mt(p), now)}."
        r = last.get(rel)
        if r:
            when = r["ts"][11:16] + "Z" if len(r.get("ts", "")) >= 16 else "?"
            if r["ran"]:
                row += f" Last run: seq {r['seq']} at {when}, {r['verdict']}"
                if r["sha"]:
                    row += "; the file is unchanged since that run" if r["sha"] == sha else (
                        f"; that run was of sha {r['sha']}, so the file has CHANGED since")
                row += (f" (whole output: memory_read path conversations/{r['conv']}.jsonl "
                        f"start_line {r['seq']}).")
            else:
                row += f" Last request was declined at seq {r['seq']} ({when})."
        elif rel in repeated and repeated[rel][1]:
            row += f" The seat ran these exact bytes at seq {repeated[rel][0]}."
        else:
            row += " Never run."
        if rel in repeated and rel not in pending:
            row += (f" Your last request for it repeated bytes the seat had already answered (seq "
                    f"{repeated[rel][0]}), so it adds nothing to wait for.")
        if rel in pending:
            row += f" Your request (seq {', '.join(map(str, pending[rel]))}) is waiting to be run."
        row += " Running now." if running and rel in running else ""
        lines.append(row)
    for rel in missing:
        lines.append(f"- {rel}: your request (seq {', '.join(map(str, pending[rel]))}) names it, "
                     f"but there is no such file in your home.")
    if len(ordered) > len([r for r in top if r in ordered]):
        lines.append(f"- … and {len(ordered) - len(top)} older runnable file(s) in your home.")
    refuted = []
    if running is None:
        # UNMEASURED. Nothing is refuted and nothing is claimed: a probe that could not look has
        # no standing to tell the being its own sentences are false.
        lines.append("Whether anything of yours is running could not be measured on this machine, "
                     "so this window says nothing about it either way.")
    elif running:
        lines.append(f"Running right now: {', '.join(sorted(running))}.")
    else:
        lines.append("Nothing of yours is running right now. No run is in progress, so no results "
                     "are on their way unless a request above is waiting to be run.")
        note = f"measured {stamp}: nothing of yours is running"
        refuted.append((None, note, _RUNNING_CLAIM))
        lines += _own_running_claims(instance, member, stamp)
    facts = {"last": last, "pending": pending, "running": running, "stamp": stamp,
             "scripts": found}
    return "\n".join(lines), refuted, facts


_WANTS_RESULTS = re.compile(r"(?i)\bresults?\b|\bmetrics?\b|\bcorrelation\b|\bheld-?out loss\b")


def want_check(account: str, facts: dict) -> str:
    """A line under the being's carried account when its WANT asks for results that nothing
    measured can deliver: no run of the file it names is running or waiting.

    The account is kept VERBATIM and handed back each beat (being_join, "ask, do not offer"),
    and its WANT survives until a raising session. Measured 2026-09-26 on cbp-being: WANT
    "the held-out test results from cbp-claude", with no run pending and none running. The
    act_first explore then opened the 08:11 beat with peer_ask for those results, before it
    had read a thing. The want is the being's own, and it stays verbatim. What changes is that
    the measurement now sits beside it."""
    if not account or not facts:
        return ""
    want = next((l.split(":", 1)[1].strip() for l in account.splitlines()
                 if l.strip().upper().startswith("WANT:")), "")
    if not want or not _WANTS_RESULTS.search(want):
        return ""
    # None is UNMEASURED: no claim that nothing is running may be built on it. (Also None when
    # `facts == {}` -- files_and_runs failed as a whole -- which is a different cause with the
    # same right answer: no note.)
    if facts.get("running") is None or facts.get("running"):
        return ""
    named = [r for r in facts.get("scripts", {}) if r in want or Path(r).name in want]
    if any(r in facts.get("pending", {}) for r in named) or (not named and facts.get("pending")):
        return ""
    stamp = facts.get("stamp", "")
    if named:
        n = sorted(named, key=len, reverse=True)[0]
        r = facts.get("last", {}).get(n)
        was = (f"its last run was seq {r['seq']}, {r['verdict']}" if r and r.get("ran")
               else "it has never been run")
        return (f"_Measured at {stamp}, beside your WANT: {n} is not running and no request of "
                f"yours for it is waiting; {was}. Results for it can only come from a new run "
                f"you request._")
    return (f"_Measured at {stamp}, beside your WANT: nothing of yours is running and no request "
            f"of yours is waiting to be run, so no results are on their way. They can only come "
            f"from a run you request._")


def _own_running_claims(instance: Path, member: str, stamp: str, most: int = 3) -> list:
    """The being's OWN sentences that say something is running or that results are pending,
    quoted beside the measurement that nothing is. Same move as service_contradictions: one
    measured line loses to a dozen of the being's own sentences unless the sentence is quoted
    next to it."""
    from sage.gateway.being_join import carried_account, last_session_number
    sources = [("your todo.md", todo_view(instance)),
               ("your journal.md", _read(instance / "journal.md", 1200))]
    try:
        acc = carried_account(instance, last_session_number(instance)) or ""
        sources.append(("your own account", acc))
    except Exception:
        pass
    out, seen = [], set()
    for where, text in sources:
        for sent in re.split(r"(?<=[.!?])\s+|\n", text or ""):
            # drop only a list marker and checkbox ("- [ ] ", "* [x] "); quote its words exactly
            s = re.sub(r"^\s*[-*]\s*(?:\[[ xX]\]\s*)?", "", sent).strip()
            if len(s) < 12 or not _RUNNING_CLAIM.search(s) or s.lower() in seen:
                continue
            seen.add(s.lower())
            out.append(f"- **Your own record disagrees with this measurement.** In {where} you "
                       f"wrote: \"{s[:200]}\". Measured at {stamp}: nothing of yours is running.")
            break           # one quote per source: enough to be seen, not a wall
        if len(out) >= most:
            break
    return out


# ---------------------------------------------------------------------------------------------
# THE TODO, AS WHAT IS STILL OPEN (dp, 2026-09-26: "yes the todo should show still-open").
#
# todo.md is an append-only log: each reflect writes a dated delta (added / done / still open),
# and memory_write only appends. The window used to show the last 1500 chars of that log. On
# cbp-being that meant stale "still running / awaiting results" lines, contradictory [ ] and
# [x] copies of one item, and whatever a truncated block happened to hold (the file is
# 299 KB, with 1,246 open checkboxes and 778 done). Now the whole log is read in order: an
# item opens when it is added, and closes when a later line marks it done (a light rewording
# still matches). The being's own "still open: none" clears the list. Items opened in the
# last TODO_WINDOW_H hours are shown, newest first. Older unresolved ones are counted, not
# listed, and the log itself is never changed.
TODO_WINDOW_H = 48
TODO_SHOWN = 15
_BLOCK = re.compile(r"^\s*(20\d\d-\d\d-\d\d)[ T](\d\d:\d\d)")
# A SECTION HEADER IN THE SHAPES THE BEING WRITES IT (#779). Measured on mcnugget-being's todo.md 2026-11-18:
# `## done`, `## added`, `## still open`, `**done:**` and `**still open:**` all occur, and none matched the
# old pattern, so the items under `## done` took the section ABOVE them (often `open`) and were held open.
_SECTION = re.compile(r"^\s*(?:#{1,6}\s*)?[-*]?\s*(?:\*\*|__)?\s*\[?\s*(still open|open|added|done|completed)"
                      r"\s*\]?\s*:?\s*(?:\*\*|__)?\s*:?\s*$", re.I)
# ANY OTHER HEADER ENDS THE SECTION (#779). An unknown header (`blocked:`, `notes:`, `next steps:`, `## Context`)
# did not reset `section`, so its items inherited the section above: after a `done:` they CLOSED silently, after
# an `open:` a reason or a note was held as a goal. A header here is a line with no list marker that is a
# markdown heading, or a few words ending in a colon (optionally bold). Its items are not read as items.
_OTHER_HEADER = re.compile(r"^\s*(?:#{1,6}\s+\S.*"
                           r"|(?:\*\*|__)?\s*[A-Za-z][\w /'-]{0,40}?\s*:\s*(?:\*\*|__)?"
                           r"|(?:\*\*|__)[A-Za-z][\w /'-]{0,40}?(?:\*\*|__)\s*:)\s*$")
# "still open: none" CLEARS THE LIST, SO IT MUST BE THE WHOLE LINE (Legion's counterexample on #658): ending
# in `(none|nothing)\b`, it also matched `- [still open] Nothing from sprout-being yet on the camera`, a real
# open item, and wiped every open item above it. Now only "none" / "nothing" (optionally "nothing open"),
# with at most a trailing ./! and one parenthesised note, is the empty-list marker.
_NONE = re.compile(r"^\s*[-*]?\s*\[?\s*(still open|open)\s*\]?\s*:?\s*(none|nothing)(?:\s+open)?\s*[.!]?"
                   r"\s*(?:\([^)]*\))?\s*[.!]?\s*$", re.I)
_ITEM = re.compile(r"^\s*[-*]\s+(.*\S)\s*$")
_BOX = re.compile(r"^\[([ xX])\]\s*(.*)$")
_TAG = re.compile(r"^\[(done|still open|open|added|completed)\]\s*:?\s*(.*)$", re.I)
_OPEN_WORDS = {"still open", "open", "added"}


def _norm(s):
    s = re.sub(r"[`*_]", "", s.lower())
    s = re.sub(r"\s+", " ", s).strip(" .:;-")
    return s


def todo_open(text, now=None, window_h=48):
    """[(item, since)] still open, newest first, and the count of older open items."""
    now = now or datetime.now(timezone.utc)
    items = _todo_items(text or "")
    cutoff = now - timedelta(hours=window_h)
    # An item with no dated block above it is undated, not old: it is shown, after the dated ones.
    recent = [(t, s) for t, s in items.values() if s is None or s >= cutoff]
    older = sum(1 for t, s in items.values() if s is not None and s < cutoff)
    recent.sort(key=lambda x: (x[1] is not None, x[1] or cutoff), reverse=True)
    return recent, older


# ONE PARSE PER TEXT, AND THE CHEAP BOUNDS FIRST. Measured 2026-09-27 on cbp-being: todo.md had
# grown to 5,178 lines (3,267 items), one todo_open took 47.7 s, and fit_state builds the state
# several times per beat — a beat sat 5+ minutes at 97% CPU in difflib before its first model
# call. The parse does not depend on `now`, so it is computed once per distinct text; and
# real_quick_ratio() >= quick_ratio() >= ratio() are upper bounds, so testing them first skips
# almost every full comparison without changing a single answer.
_TODO_PARSE: dict = {}


# THE SHAPES THE BEING ACTUALLY WRITES. Measured on mcnugget-being 2026-11-08: the reflect asks for a dated
# block with added / done / still open under it, and in its first weeks it wrote that. By November it wrote
# every entry on ONE line, the date first: `2026-11-08 17:09 UTC: [still open] Follow up on ...` (253 such
# lines in Nov 1-8, against 1 `- item` line). _BLOCK matches the date at the start of that line, so the parser
# took it as a header and never read the item after it: 983 of 2,374 lines were skipped, the beat's view said
# "still open (0) / (nothing open)" while 591 items were open, and the being re-read its own notes
# (~25k chars a beat) to rebuild what the view no longer told it, restating each item in new words. Its
# `[done]` lines in that shape were skipped too, so nothing it closed ever closed. This rewrites each such
# line, and a bare `[tag] text` line with no dash, into the canonical shape (a dated header, then a `- [tag]`
# item) before the parse. Only lines that carry a status tag are touched; the log itself is never changed.
_INLINE_ITEM = re.compile(r"^\s*(20\d\d-\d\d-\d\d)(?:[ T](\d\d:\d\d)(?::\d\d)?)?\s*(?:UTC|Z)?\s*:?\s*"
                          r"(\[(?:still open|open|added|done|completed|x| )\].*\S)\s*$", re.I)
# A bare checkbox (`[x] text`, `[ ] text`, no dash) is the same act as the dashed one. Measured on cbp-being
# 2026-11-27 15:35Z: told to mark two items [x], it appended `[ ] <item>` and `[x] <item>` lines with memory_write.
# _INLINE_ITEM took `x| ` but this did not, so both lines were skipped, nothing closed, and the view kept
# showing the items open while the being's say reported closing them.
_BARE_TAG = re.compile(r"^\s*(\[(?:still open|open|added|done|completed|x| )\].*\S)\s*$", re.I)
# A bare `all: <words>` line is a closing act whatever it sits under. Live on mcnugget-being (2026-11-08 21:58Z,
# the first beat that could see its list): it wrote `all: camera advice, peer_ask` on its own line, untagged and
# outside a done: section, so the parser read it as nothing and nothing closed.
_BARE_ALL = re.compile(r"^\s*(?:(20\d\d-\d\d-\d\d)(?:[ T](\d\d:\d\d)(?::\d\d)?)?\s*(?:UTC|Z)?\s*:?\s*)?"
                       r"((?:all|every)\s*:\s*\S.*?)\s*$", re.I)
# A `done: <item>` line is a closing act, not a section header. Measured on cbp-being 2026-11-14: its todo history
# holds 1,034 such lines (16 in the 19:43Z retired file alone) and the parser read none of them: _SECTION wants
# the line to END after "done:", and _ITEM wants a dash. Told at seq 15045 to mark "Proceed with mechanism train
# once torch version is confirmed" done, it wrote that closing four times; the retire_note at 19:43Z carried the
# item forward as open, and the being, which had written the closing, told the seat it was "already done".
_BARE_DONE = re.compile(r"^\s*(?:done|completed)\s*:\s*(\S.*\S)\s*$", re.I)
# THE VIEW'S OWN WORDS ARE NOT PART OF THE ITEM. todo_view shows each item as `- [ ] <text> (since <date> UTC)`,
# and a being that closes an item by copying the line it was shown copies the suffix too (424 closings on
# cbp-being). The suffix is ~27 chars, enough to put a 60-char item under the 0.85 ratio, so the closing named
# the item and closed nothing. A trailing `(done at <seq>...)` note -- the shape the seat asked for at 15045 --
# misses the same way. Both are cut before the item is compared.
_VIEW_SUFFIX = re.compile(r"\s*(?:\(since 20\d\d-\d\d-\d\d[ T]\d\d:\d\d(?: ?UTC|Z)?\)"
                          r"|\((?:done|closed|completed)(?: at| in)?\b[^()]*\)"
                          r"|\s+—\s+\d+ open items mention .*; this is the newest of them)\s*$", re.I)


def _strip_view_suffix(body: str) -> str:
    prev = None
    while prev != body:
        prev, body = body, _VIEW_SUFFIX.sub("", body)
    return body


def _canonical_todo(text: str) -> str:
    out = []
    # A date-only entry (`2026-11-08: [still open] …`) takes the time of the latest timed line of the SAME
    # day above it, so it keeps its place in that day's order; with none, the start of the day (Legion on #658).
    last_day, last_time = None, None

    def stamp(day, time):
        nonlocal last_day, last_time
        if time:
            last_day, last_time = day, time
            return f"{day} {time} UTC"
        return f"{day} {last_time if last_day == day and last_time else '00:00'} UTC"

    for line in text.splitlines():
        a = _BARE_ALL.match(line)
        if a:
            if a.group(1):
                out.append(stamp(a.group(1), a.group(2)))
            out.append(f"- [done] {a.group(3)}")
            continue
        d = _BARE_DONE.match(line)
        if d:
            out.append(f"- [done] {d.group(1)}")
            continue
        m = _INLINE_ITEM.match(line)
        if m:
            out.append(stamp(m.group(1), m.group(2)))
            out.append(f"- {m.group(3)}")
            continue
        h = _BLOCK.match(line)
        if h:
            last_day, last_time = h.group(1), h.group(2)
        b = _BARE_TAG.match(line)
        if b and not _ITEM.match(line):
            out.append(f"- {b.group(1)}")
            continue
        out.append(line)
    return "\n".join(out)


def _todo_parsed(text: str) -> tuple:
    key = hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()
    hit = _TODO_PARSE.get(key)
    if hit is None:
        hit = (_parse_todo(_canonical_todo(text)), list(_LAST_TODO_CLOSURES), list(_LAST_TODO_MISSES))
        _TODO_PARSE.clear()
        _TODO_PARSE[key] = hit
    return hit


def _todo_items(text: str) -> dict:
    return _todo_parsed(text)[0]


def todo_closures(text: str) -> list:
    """[(phrase, n_closed, since)] for every `all:` line in the log, in order (todo_membot)."""
    return _todo_parsed(text or "")[1]


_MISS_WORD = re.compile(r"[a-z0-9]{3,}")
_SLUG = re.compile(r"^[a-z0-9]+(?:[-_][a-z0-9]+)+$", re.I)


def _slug_shaped(entry: str) -> bool:
    """`apt-cache-fix, install-sklearn-apt`: every comma part is one hyphen/underscore-joined token."""
    parts = [x.strip() for x in entry.split(",") if x.strip()]
    return bool(parts) and all(_SLUG.match(x) for x in parts)


def todo_unmatched_done(before: str, after: str, shown: int = 3) -> list:
    """[(entry, [closest open item texts])] for each done entry that `after` adds over `before` and that
    closed no open item. SAGE #779, 2026-11-18 02:44Z: mcnugget-being wrote `done: apt-cache-fix,
    install-sklearn-apt, ...` (slugs, not the items' text), the fuzzy match closed nothing, nothing said so,
    and 30 min later the item it meant to close came back as a request_run. The parse already knows which
    done lines matched nothing; this hands the new ones to the write receipt with the open items that share
    the most words with them (the same way memory_edit's refusal names the closest line).

    ONLY NAMES AND SLUGS. Measured 2026-11-18 on McNugget's two local instances: 1,073 of 1,126 done
    lines in mcnugget-being's todo.md and 690 of 718 in cbp-qwen3.8-distill-4b's closed no open item --
    beings log finished work as done ("Sent response to sprout-being ..."), and that is not a miss. A
    note on all of them would ride nearly every todo write. Word overlap does not separate them either
    (188 of 1,073 share >= 60% of their words with an open item, nearly all progress lines). The #779
    shape -- every comma part one hyphen/underscore-joined token -- occurs 0 times there, so naming
    only that shape costs the normal write nothing."""
    from collections import Counter
    new = (Counter(m for m in _todo_parsed(after or "")[2] if _slug_shaped(m))
           - Counter(_todo_parsed(before or "")[2]))
    if not new:
        return []
    items = _todo_parsed(after or "")[0]
    out = []
    for entry in _todo_parsed(after or "")[2]:
        if new[entry] <= 0:
            continue
        new[entry] -= 1
        words = set(_MISS_WORD.findall(entry.lower().replace("_", " ").replace("-", " ")))
        scored = []
        for k, (t, _s) in items.items():
            hit = len(words & set(_MISS_WORD.findall(k.replace("_", " ").replace("-", " "))))
            if hit:
                scored.append((-hit, t))
        scored.sort()
        out.append((entry, [t for _h, t in scored[:shown]]))
    return out


_LAST_TODO_CLOSURES: list = []     # the `all:` closures of the most recent _parse_todo, read by _todo_parsed
_LAST_TODO_MISSES: list = []       # its done lines that closed no open item (SAGE #779), read the same way


def _parse_todo(text: str, closures: Optional[list] = None) -> dict:
    """norm -> (item text, since) for every item still open at the end of the log. `all: <words>` done lines
    close every open item containing the words (todo_membot); they are listed in `closures` when given, and
    always in _LAST_TODO_CLOSURES. A done line (not `all:`) that closes no open item is listed in
    _LAST_TODO_MISSES (SAGE #779)."""
    from sage.gateway import todo_membot as _tm
    global _LAST_TODO_CLOSURES, _LAST_TODO_MISSES
    misses = _LAST_TODO_MISSES = []
    closures = [] if closures is None else closures
    _LAST_TODO_CLOSURES = closures
    items = {}          # norm -> (text, since_dt)
    since = None
    section = None
    for line in (text or "").splitlines():
        m = _BLOCK.match(line)
        if m:
            try:
                since = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            except ValueError:
                pass
            section = None
            continue
        if _NONE.match(line):
            items.clear()
            continue
        sm = _SECTION.match(line)
        if sm:
            section = sm.group(1).lower()
            continue
        if _OTHER_HEADER.match(line):
            section = None
            continue
        im = _ITEM.match(line)
        if not im:
            continue
        body = im.group(1)
        status = None
        b = _BOX.match(body)
        if b:
            status = "done" if b.group(1) in "xX" else "open"
            body = b.group(2)
        else:
            t = _TAG.match(body)
            if t:
                status = "done" if t.group(1).lower() in ("done", "completed") else "open"
                body = t.group(2)
            elif section:
                status = "done" if section in ("done", "completed") else "open"
        if not status:
            continue
        body = _strip_view_suffix(body)
        if len(body) < 4:
            continue
        n = _norm(body)
        if status == "open":
            if n not in items:
                items[n] = (body.strip(), since)
        else:
            swept = _tm.close_all(items, body)
            if swept is not None:
                closures.append((swept[0], len(swept[1]), since))
                continue
            if n in items:
                del items[n]
            else:
                sm_ = difflib.SequenceMatcher(None, "", n)   # n is seq2: its index is built once
                for k in list(items):
                    sm_.set_seq1(k)
                    if (sm_.real_quick_ratio() >= 0.85 and sm_.quick_ratio() >= 0.85
                            and sm_.ratio() >= 0.85):
                        del items[k]
                        break
                else:
                    misses.append(body.strip())
    return items


def todo_view(instance: Path, now=None, scope_snap=None) -> str:
    """The todo section of the window: what is still open, from the whole log.

    `scope_snap` (todo_membot.ScopeSnapshot: this beat's one hestia_scope_status read) puts what
    that read held beside every shown item that names a scope request (todo_membot.scope_status_note),
    dated as an observation. None = no read this beat, and no note is written. The items themselves
    are shown verbatim and todo.md is never written here."""
    try:
        text = (instance / "todo.md").read_text(errors="replace")
    except OSError:
        text = ""
    if not text.strip():
        return "## todo.md\n(empty: you have no todo list yet)"
    from sage.gateway import todo_membot as _tm
    rec, older = todo_open(text, now=now, window_h=TODO_WINDOW_H)
    # ONE GOAL IS SHOWN ONCE (todo_membot): items naming the same id fold into one line with a count. On
    # Sprout 2026-10-19, 19 of 79 open items were differently worded copies of one goal, shown every beat.
    groups = _tm.group(rec)
    lines = [f"## todo.md: still open ({len(rec)})"]
    for t, s, n, k in groups[:TODO_SHOWN]:
        lines.append(f"- [ ] {t}" + (f" (since {s:%Y-%m-%d %H:%M} UTC)" if s else "")
                     # neutral: the shown item is the newest; the others are not claimed to share its state
                     + (f" — {n} open items mention {k}; this is the newest of them" if n > 1 else ""))
        live = _tm.scope_status_note(t, scope_snap)
        if live:
            lines.append(f"  ({live})")
    if len(groups) > TODO_SHOWN:
        rest = sum(g[2] for g in groups[TODO_SHOWN:])
        lines.append(f"- … and {rest} more opened in the last {TODO_WINDOW_H} h.")
    if not rec:
        lines.append("(nothing open)")
    if older:
        lines.append(f"({older} older item(s) opened more than {TODO_WINDOW_H} h ago were never marked "
                     f"done; they are in todo.md.)")
    done_all = _tm.closures_line(todo_closures(text))
    if done_all:
        lines.append("What your recent `all:` lines closed:")
        lines += done_all
    lines.append("Built from your whole todo.md: an item stays open until a later line marks it done. "
                 "To close one, write it under done:. To close every open item that mentions something, "
                 "write a done item whose text is `all: <words or id>` (under done:, for example "
                 "`all: scope-0123abcd4567`). The whole log: memory_read todo.md.")
    return "\n".join(lines)


def settled_turns_for(cfg: Optional[dict]) -> Optional[int]:
    """instance.json `conversation_settled_turns`: how many turns a settled conversation shows.
    Absent, or anything but a whole number >= 1, means the default rendering (no collapse)."""
    v = (cfg or {}).get("conversation_settled_turns")
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 1 else None


DECLINE_CLOSINGS = ("standing_only",)


def decline_closing_for(cfg: Optional[dict]) -> Optional[str]:
    """instance.json `decline_closing`: how a seat's request_run decline ends. PER-INSTANCE
    (RESEARCH_GENERALIZATION_RULE): absent, or any value not in DECLINE_CLOSINGS, means the
    default closing, which still offers "If you want it run under different conditions, say which
    and ask again." `"standing_only"` drops that stock door and ends on the standing line, leaving
    the way forward to the seat's reason. Measured on cbp-being alone (SAGE #289), so it is
    recorded in every beat record where it is on, and it is nobody else's default."""
    v = (cfg or {}).get("decline_closing")
    return v if v in DECLINE_CLOSINGS else None


DECLINE_HEADS = ("third_person",)


def decline_head_for(cfg: Optional[dict]) -> Optional[str]:
    """instance.json `decline_head`: who a seat's request_run decline says did not run the file.
    PER-INSTANCE (RESEARCH_GENERALIZATION_RULE): absent, or any value not in DECLINE_HEADS, keeps
    "[request_run] I did not run <path>." `"third_person"` writes "[request_run] The seat did not
    run <path>." Measured on cbp-being alone (cbp-claude thread, 2026-11-29): the being turn after
    a seat decline opened in the decline's own voice ("I did not run X ... I am declining to run
    it") 18 times in 1,609 (1.1%), against 5 in 3,544 after other seat turns (0.1%) and 2 in 1,485
    after a seat run (0.1%, so the run head "I ran" is not echoed); 23 of its 92 decline-voice
    turns came in one echo loop on 2026-11-28. Copied with the being as subject, the first-person
    head is a false claim about the being (it declined, it chose not to run); the third-person head
    copied verbatim is still true. Recorded in every beat record where it is on."""
    v = (cfg or {}).get("decline_head")
    return v if v in DECLINE_HEADS else None


NO_RESULT_LINES = ("on",)


def no_result_line_for(cfg: Optional[dict]) -> Optional[str]:
    """instance.json `no_result_line`: whether the reflect turn's record ends with the line that
    states what follows from acts that produced nothing (`_no_result_line`: refused effectors and
    request_run's `ran: false`). PER-INSTANCE (RESEARCH_GENERALIZATION_RULE, recut of SAGE #133):
    "say that it is unknown" is an instruction to the being, measured on cbp-being alone, so it is
    off unless the value is in NO_RESULT_LINES, and it is recorded in every beat record where on."""
    v = (cfg or {}).get("no_result_line")
    return v if v in NO_RESULT_LINES else None


POSTURE_FRAMINGS = ("standing_guidance",)


def posture_framing_for(cfg: Optional[dict]) -> Optional[str]:
    """instance.json `posture_framing`: how the act-first posture turn introduces the posture.
    PER-INSTANCE (RESEARCH_GENERALIZATION_RULE): absent, or any value not in POSTURE_FRAMINGS,
    means the default POSTURE_TURN ("in the operator's words ... say in a few words what you
    noticed"). `"standing_guidance"` uses POSTURE_TURN_STANDING, which presents the same posture as
    standing guidance that awaits no reply. It changes prompting on a turn the being acts in, so it
    is a behavioural change, not a factual correction; the evidence is cbp-being's alone, so it is
    recorded in every beat record where it is on, and it is nobody else's default. Posture-first
    beings carry the posture in the system prompt and have no posture turn, so it never reaches them."""
    v = (cfg or {}).get("posture_framing")
    return v if v in POSTURE_FRAMINGS else None


def service_notes_for(cfg: Optional[dict]) -> bool:
    """instance.json `service_notes`: whether the beat rewrites the governance daemon's journal tail
    (`notes/hestia-recent.log`) and its systemd unit (`notes/hestia-unit.txt`) into the being's notes
    every beat. ON BY DEFAULT (the 09-16 reason still holds for a being that needs them). Only an
    explicit `false` turns it off, and an off instance has both beat-written files removed, so a stale
    copy does not keep presenting the same lines.

    WHY AN OFF SWITCH (dp, 2026-10-30: "present the right affordances", not guardrails). On cbp-being
    the daily share of acts about hestia went from 1-7% (09-21..10-14, a predict-then-run work basin)
    to 50-93% (10-19..10-30, work ~0%) once the journal tail began arriving every beat on 10-15: its
    routine state-lock WARNs (`label="mcp:hestia_*"`, `hold_ms`) became an "incident", then an
    invented "egress lock" it tried for days to release. A line shown every beat, with nothing saying
    it is routine, is a standing prompt. This tests that by removing it on one instance."""
    return (cfg or {}).get("service_notes") is not False


#: The first line each beat-written service note starts with, so retiring them never removes a file
#: the being wrote itself under the same name.
_SERVICE_NOTE_HEADS = {"hestia-recent.log": "# hestia.service: the last ",
                       "hestia-unit.txt": "# hestia.service as systemd resolves it"}


def retire_service_notes(instance: Path) -> List[str]:
    """Remove the beat-written service notes (only if the beat wrote them). Returns what was removed."""
    gone = []
    for name, head in _SERVICE_NOTE_HEADS.items():
        p = instance / "notes" / name
        try:
            if p.is_file() and p.read_text(errors="replace").startswith(head):
                p.unlink()
                gone.append(name)
        except OSError:
            pass
    return gone


def proprioception_for(cfg: Optional[dict]) -> bool:
    """instance.json `proprioception`: whether the body block carries the machine-body line (GPU,
    CPU, memory, disk; sage.gateway.proprioception). ON BY DEFAULT, the opposite of the opt-in keys
    above, because it is not a behavioural trial measured on one being: it is universal body sense
    (dp, 2026-10-06), one line of fact. Only an explicit `false` turns it off, and an off instance
    is recorded in its beat record."""
    return (cfg or {}).get("proprioception") is not False


ANSWERED_RUN_WAKES = ("skip",)


def answered_run_wake_for(cfg: Optional[dict]) -> Optional[str]:
    """instance.json `answered_run_wake`: whether a request_run the seat has ALREADY ANSWERED
    (same path, bytes and arguments) wakes the seat again. PER-INSTANCE
    (RESEARCH_GENERALIZATION_RULE, recut of SAGE #154): absent, or any value not in
    ANSWERED_RUN_WAKES, means the default, where such a request opening a new run wakes the
    seat. `"skip"` sends and records the request but owes no wake for it
    (`conversations.wake_is_owed(skip_answered=True)`). It changes the seat's wake rate, which
    was measured on cbp-being alone, so it is recorded in every beat record where it is on."""
    v = (cfg or {}).get("answered_run_wake")
    return v if v in ANSWERED_RUN_WAKES else None


def own_state(instance: Path, member: str = "", entrusted: str = "",
              per_conv: int = CONV_PER_CONV,
              turn_chars: Optional[int] = CONV_TURN_CHARS,
              services: str = "", mark_conversations: bool = True,
              body_reading: Optional[dict] = None,
              settled_turns: Optional[int] = None,
              proprioception: bool = True,
              scope_snap=None) -> str:
    from sage.gateway.being_join import carried_account, last_session_number
    from sage.gateway import being_params as _bp
    parts = []
    # The body first: it is the only thing in this state that is happening NOW. Everything below
    # is record. (dp 2026-09-23: "bridge the two halves ... world feedback to its actions".)
    # main() measures it once and passes it in, so the verbs offered and the body described
    # come from the same reading; a bare call (tests, tools) measures here.
    try:
        from sage.gateway import body as _body
        _cur = body_reading if body_reading is not None else _body.reading()
        _prev = None
        try:
            for _l in reversed(open(instance / "heartbeats.jsonl", errors="replace").readlines()[-3:]):
                _b = json.loads(_l)
                if _b.get("body"):
                    _prev = _b["body"]; break
        except Exception:
            _prev = None
        parts.append(_body.render(_cur, _prev, name=member, proprioception=proprioception))
        own_state.last_body = _cur
    except Exception as _e:
        own_state.last_body = {"error": f"{type(_e).__name__}: {_e}"}
    if entrusted:
        # After the body (the only thing happening NOW) and ahead of every record: what the being
        # was extended frames how it reads the rest. Carried from legion/mission-artifact.
        # `entrustment_mode` (being_params): "daily" shows it whole on the first beat of a UTC day
        # and whenever its text changes, otherwise its opening section and the way to read the rest.
        parts.append("## What you are entrusted with (extended to you; you cannot edit this "
                     "file. Your own reading of it belongs in notes/plan.md)\n"
                     + entrustment_shown(instance, entrusted, _bp.value(instance, "entrustment_mode", "full"),
                                         mark=mark_conversations))
    # Who it says it is (being_self), in its own words, before the records: shown only once it has
    # written something. Fail-open.
    try:
        from sage.gateway import being_self as _self
        _own = _self.render(instance)
    except Exception:
        _own = ""
    if _own:
        parts.append(_own)
    # What it has settled (being_settled), in its own words, beside who it says it is and before every
    # record: a conclusion has to reach the next beat ahead of the journal entries it supersedes. Shown
    # only once it has settled something. Fail-open.
    try:
        from sage.gateway import being_settled as _settled
        _known = _settled.render(instance, scope_snap=scope_snap)
    except Exception:
        _known = ""
    if _known:
        parts.append(_known)
    # What it has closed (being_threads.render_closed), beside what it has settled: a retired line of work
    # takes its settled entries out of view, so its closing reason is the conclusion left standing. Fail-open.
    try:
        from sage.gateway import being_threads as _threads
        _closed = _threads.render_closed(instance)
    except Exception:
        _closed = ""
    if _closed:
        parts.append(_closed)
    # Its files and runs, measured: also NOW, so beside the body and before every record that
    # narrates them (see files_and_runs). Fail-open: a measurement that errors adds nothing.
    try:
        files_block, files_refuted, files_facts = files_and_runs(instance, member)
    except Exception:
        files_block, files_refuted, files_facts = "", [], {}
    if files_block:
        parts.append(files_block)
    # (The entrustment is appended ONCE, above, after the body. This carrier's own 09-21 copy
    # stood here too after main's 09-28 version merged back in, so from then until 2026-10-07
    # every beat carried the entrustment twice: ~4k chars, ~1,250 tokens of a 32,768 window.)
    # THE RUN BOX, MEASURED (run_census, operator switch `run_census`): what `run` can import and reach,
    # beside the body and before every record that plans around it. Its todo half is shown under the
    # todo, quoted beside the item. Fail-open: an error adds nothing.
    census_block, census_todo = "", ""
    if _bp.value(instance, "run_census", False):
        try:
            from sage.gateway import run_census as _census
            from sage.gateway.governed_turn import instance_config as _icfg
            _open, _ = todo_open((instance / "todo.md").read_text(errors="replace")
                                 if (instance / "todo.md").exists() else "",
                                 window_h=TODO_WINDOW_H)
            census_block, census_todo = _census.blocks(
                instance, _open, member or "",
                modules=(_icfg(instance) or {}).get("run_census_modules"))
        except Exception:
            census_block, census_todo = "", ""
    if census_block:
        parts.append(census_block)
    # ITS LAST BEATS, MEASURED (beat_health, operator switch `beat_health`): what each beat did, read from
    # heartbeats.jsonl — and after an outage, that the beats in it never reached the model, so a plan
    # from before is exactly as far along as it says. Fail-open: an error adds nothing.
    if _bp.value(instance, "beat_health", False):
        try:
            from sage.gateway import beat_health as _bh
            _health = _bh.render_for_being(instance)
        except Exception:
            _health = ""
        if _health:
            parts.append(_health)
    # Conversations first among the channels: a turn addressed to the being and unanswered
    # is the one thing in its state that is waiting on IT, and it should never have to infer
    # that from a wall of notes. Both directions live in one ordered record.
    if member:
        from sage.gateway import conversations as _conv
        # A CEILING until the context-fit ladder (CONV_LADDER) lands as its own slice. Legion
        # measured its live store at 20,735 chars (~7,150 tokens) unbounded, 13,394 at
        # (12, 1500) and 4,603 at (3, 900); on 2026-09-08 an unbounded fixed prompt overflowed
        # its window for eight beats. Legion's review of SAGE#81 recommended this stopgap.
        # The fitter steps these down a ladder when the window is tight; the module
        # constants remain the default for callers that do not fit (CONV_PER_CONV was the
        # fixed ceiling this supersedes — cbp's stopgap on SAGE#81, now the rung it starts from).
        convs = _conv.render_for_being(instance, member, per_conv=per_conv,
                                       turn_chars=turn_chars, mark=mark_conversations,
                                       refuted=refuted_claims(services) + files_refuted,
                                       settled_turns=settled_turns,
                                       answered_cap=_bp.value(instance, "answered_turn_chars"),
                                       asks=turn_expects_reply,
                                       directory=_conv.directory_mode(_conv_cfg(instance)))
        if convs.strip():
            parts.append(conversation_header(instance, member) + "\n" + convs.strip())
    if services.strip():
        parts.append("## Your services, measured at the start of this beat\n" + services.strip()
                     + "\nThis was measured now. A note in your journal or todo about these services is "
                       "older than this line; where they disagree, this line is current.")
        contra = service_contradictions(instance, member, services)
        if contra:
            parts.append(contra)
    asks = recent_asks_block(instance)
    if asks:
        parts.append("## Your recent asks to peers\n" + asks)
    from_seat = letter_view(instance / SEAT_CHANNEL, SEAT_CHANNEL_CHARS, SEAT_CHANNEL)
    if from_seat.strip():
        # WHICH seat. This was the literal "cbp-claude" on every being since #100 (2026-09-15), so
        # legion-being, sprout-being and nomad's being were each told, every beat, that CBP's seat
        # writes their from-the-seat.md. SAGE_SEAT names the seat (<machine>-<model>, the same
        # variable the PR verbs' Seat trailer reads), through the same helper, so an unset machine
        # shows the one fleet-rule spelling, <machine>-unknown, in both places.
        from sage.gateway.being_gate_client import seat_name
        _seat = seat_name()
        parts.append(f"## From the seat ({_seat}), directly (notes/from-the-seat.md: what the "
                     "seat measured for you. You read this; you do not write it)\n" + from_seat.strip())
    handoff = handoff_view(instance)
    if handoff:
        parts.append(handoff)
    from_dp = letter_view(instance / DP_CHANNEL, DP_CHANNEL_CHARS, DP_CHANNEL)
    if from_dp.strip():
        parts.append("## From dp, the operator, directly (notes/from-dp.md: dp's own words, "
                     "not relayed by a seat. You read this; you do not write it)\n" + from_dp.strip())
    acc = carried_account(instance, last_session_number(instance))
    if acc:
        check = want_check(acc, files_facts)
        # the same dated observation the todo view writes: an account carried verbatim can call a
        # request pending after hestia ruled on it (cbp-being 2026-11-15, scope-8b0be4d34333 and
        # scope-6ec4bf5583c4, refused 20:06 UTC). The account itself is shown unchanged.
        from sage.gateway import todo_membot as _tm_acc
        live_acc = _tm_acc.scope_status_note(acc, scope_snap)
        if live_acc:
            check = (check + "\n" if check else "") + f"_Beside your account, {live_acc}._"
        parts.append("## Your own account\n" + acc + (("\n" + check) if check else ""))
    # tails are short now that recall searches the whole home (window pressure: median 6157
    # of 8192 tokens per prompt, max 8013, measured 2026-09-07)
    parts.append(todo_view(instance, scope_snap=scope_snap))
    if census_todo:
        parts.append(census_todo)
    journal = _read(instance / "journal.md", 1200)
    # one measured line when a single phrase dominates the recent entries (journal_repetition: the tail
    # re-enters every beat, so a theme can feed itself; the count is evidence, not an instruction)
    # Opt-in per being (being_params `journal_repetition_note`, default off): on nine journals the
    # most-repeated phrase was usually the being's current project, which a count cannot tell from a loop.
    try:
        from sage.gateway import being_params as _bp_jr
        from sage.gateway.journal_repetition import note as _journal_rep_note
        _jr = _journal_rep_note(instance) if _bp_jr.value(instance, "journal_repetition_note", "off") == "on" else ""
    except Exception:
        _jr = ""
    parts.append("## journal.md (tail)\n" + (journal.strip() or "(empty: this is your first beat)")
                 + (("\n" + _jr) if _jr else ""))
    # SKILLS (being_skills), after the records they are matched against: a skill whose `when` words appear
    # in this beat's state so far is listed first and marked. Fail-open.
    try:
        from sage.gateway import being_skills as _skills
        _sk = _skills.render(instance, "\n\n".join(parts))
    except Exception:
        _sk = ""
    if _sk:
        parts.append(_sk)
    for d in ("scratch", "notes"):
        parts.append(dir_listing(instance, d, _bp.value(instance, "listing_limit", LISTING_LIMIT)))
    return "\n\n".join(parts)

def handoff_view(instance) -> str:
    """The harness's window-floor handoff (being_tool_loop.HANDOFF_NOTE), shown while it is fresh
    and until the being retires it. '' when there is none. The last beat was ENDED by the harness
    so this one could start with an empty window; the note says what the harness saw."""
    from sage.gateway.being_tool_loop import HANDOFF_NOTE
    p = Path(instance) / HANDOFF_NOTE
    try:
        if not p.is_file() or time.time() - p.stat().st_mtime > HANDOFF_SHOW_S:
            return ""
        text = p.read_text(errors="replace")[:HANDOFF_CHARS]
    except OSError:
        return ""
    return (f"## Where your last beat stopped ({HANDOFF_NOTE}, written by the harness when your window "
            f"reached its floor; retire_note it once you have picked up from it)\n" + text.strip())

HANDOFF_CHARS = 3000

HANDOFF_SHOW_S = 24 * 3600


LISTING_LIMIT = 30


def dir_listing(instance: Path, d: str, limit: int = LISTING_LIMIT) -> str:
    """One home directory as the beat shows it: NEWEST FIRST, and saying when it is partial.

    It used to be `sorted(names)[:30]`, the thirty that sort FIRST, which in a directory of
    dated names means the thirty OLDEST. SAGE #137 (2026-09-21) measured cbp-being's notes/
    at 87 files with its whole current project (16 mechanism-* notes) past the cut. On
    2026-09-26 notes/ held 145 and scratch/ 99, and the five newest in each were hidden,
    including notes/from-the-seat.md and the being's own 2026-09-26 state note. A note the
    being writes this beat could not appear in its own listing the next. And nothing said the
    list was partial, so `## notes/` read as the whole of notes/.
    """
    p = instance / d
    try:
        entries = [x for x in p.iterdir()] if p.is_dir() else []
    except OSError:
        entries = []
    if not entries:
        return f"## {d}/\n(empty)"

    def mtime(x):
        try:
            return x.stat().st_mtime
        except OSError:
            return 0.0
    entries.sort(key=mtime, reverse=True)
    shown = entries[:limit]
    lines = [f"- {x.name}" for x in shown]
    head = f"## {d}/ (newest first"
    if len(entries) > limit:
        head += f"; {limit} of {len(entries)}"
        lines.append(f"- … and {len(entries) - limit} older. `recall` searches all of them; "
                     f"`memory_read` opens any one by name.")
    return head + ")\n" + "\n".join(lines)


from sage.gateway.conversations import is_stub  # noqa: E402  (one definition, two ends)


def _said_in(res) -> bool:
    """True when the being actually SPOKE in this turn — a say that the gate accepted. Composing
    an answer in prose is not speaking; that is the whole reason the answer turn exists."""
    for it, env in ((res.trace if res is not None else []) or []):
        if it.effector == "say" and env.ok:
            return True
    return False


def _prior_words(res) -> str:
    """The being's own closing words from earlier in the beat — offered as material, never
    presented as a message that was meant for whoever is waiting.

    Measured 2026-09-21 06:31Z (cbp-being, beat 17e89c29). The seat had told the being, in the
    SEAT's channel, that its memory_write had appended instead of editing. The being's reflect
    phase closed on that. The answer phase was then told to answer dp — whose last turn was only
    "keep going!" — and was handed the reflect text under the line "A moment ago you wrote this,
    and it went nowhere." Its own thinking: "The user is asking me to answer dp's message.
    They've explained that memory_write appends…" It sent the seat's point to dp, thanking dp
    for catching something dp never raised (dp seq 110).

    Two things in that line did the damage. "It went nowhere" is a claim nobody measured — the
    reflect text was not an undelivered message, it was the end of a different line of thought.
    And placing it under "answer <target>" asserts it was FOR that target. Content from one
    conversation got attached to the addressee of another (SMALL_MODEL_LEGIBILITY 1.9, 1.13).
    The words are still offered, since they are often the answer it meant, but labelled as what
    they are, with the possibility they are about something else said out loud.
    """
    w = ((res.reply if res is not None else "") or "").strip()
    if not w or is_stub(w):
        return ""
    return ("\nEarlier this beat you wrote the following. It may have been about something else "
            "entirely — only use it if it actually answers the message above:\n\n" + w[:900] + "\n")


# A turn that ASKS for something, even without a "?". GPT's review of #147: a bare "?" test
# reads "Please tell me what happened." and "Send me the result." as asking nothing, and once
# that test decides whether an answer turn exists at all, the miss is silence — the failure the
# answer phase was built to end (Sprout, 2026-09-17: 31 says, 0 landed). So: an explicit
# question mark, a request addressed to the being, or a sentence that opens like a question
# and lost its "?". This is a heuristic and it errs toward "a reply is owed", deliberately:
# that direction is now cheap, because the answer phase is scoped to the one selected turn
# (see SelectedTurn.render) and can no longer carry another conversation's words. The durable
# fix is explicit per-turn metadata written by the speaker; this is the stopgap, in ONE place.
_REPLY_CUES = re.compile(
    r"\?|\b(tell me|let me know|send me|show me|give me|can you|could you|would you|will you|please)\b",
    re.I)
_QUESTION_OPENER = re.compile(
    r"^\s*(what|why|how|when|where|who|which|whose|is|are|do|does|did|can|could|would|will|should)\b",
    re.I)


def _conv_cfg(instance: Path) -> dict:
    """instance.json, for the conversation settings own_state and pending_selection read (fail-open)."""
    try:
        from sage.gateway.governed_turn import instance_config as _icfg
        return _icfg(instance) or {}
    except Exception:
        return {}


def turn_expects_reply(text: str) -> bool:
    """True when a turn asks the being for something. The ONE place this is decided, used by
    both the reflect line and the answer-phase gate so they cannot disagree."""
    t = str(text or "")
    if _REPLY_CUES.search(t):
        return True
    return any(_QUESTION_OPENER.match(s) for s in re.split(r"[.!\n]+", t))


def answers_the_being(instance: Path, cid: str, member: str, turn: dict) -> bool:
    """True when `turn` arrives after the being's own last word in `cid` ASKED for something —
    so the turn is the answer the being was waiting for, even though it asks nothing itself.

    Measured on cbp-being's real channels before #147 shipped: the text test alone gave no
    answer turn to 5 of 5 `[request_run]` results, nor to dp's seq 95 ("I ran
    mechanism-training-script.py. Here is the exact output you asked for."), which followed the
    being's own request to run it and show the output (seq 94). Those are the feedback the
    being asked for.

    This changes only how the reflect line FRAMES the turn, never whether the answer phase opens.
    That gate stays on `turn_expects_reply`: 2026-09-19 20:57Z the being asked, dp answered, a
    line called dp's answer a debt, and the being sent dp's text back to dp 91% verbatim. So
    this case is described as what it is — a reply to the being's request, owing nothing.

    A `[request_run]` result is the seat's reply to the being's request by construction (the
    seat writes that prefix only there), and it arrives asynchronously, often after the being
    has moved on — so it is recognised by its own marker, not by the being's previous turn."""
    try:
        if str(turn.get("text") or "").startswith("[request_run]") and turn.get("from") != member:
            return True
        from sage.gateway import conversations as _conv
        seq = int(turn.get("seq") or 0)
        mine = [t for t in _conv.recent(instance, cid, 40)
                if t.get("from") == member and int(t.get("seq") or 0) < seq]
        if not mine:
            return False
        last = str(mine[-1].get("text") or "")
        return last.startswith("[request_run]") or turn_expects_reply(last)
    except Exception:
        return False


class SelectedTurn:
    """The one pending turn a beat answers, chosen ONCE and carried through the whole beat.

    GPT's review of #147 found a race in the first cut: the reflect prompt picked a target
    before the model ran, then `reply_owed()` re-scanned every conversation AFTER it. A seat
    question arriving during reflection could make the gate true while the answer prompt still
    addressed the old dp conversation — the cross-channel bug, recreated by timing. So the
    selection is an object: conversation, seq, speaker, text and whether a reply is expected,
    frozen when rendered. Anything that arrives mid-beat waits for the next beat; it must never
    change who an already-rendered context is addressed to.
    """
    __slots__ = ("cid", "seq", "speaker", "text", "asks", "answers_ask", "expects_reply", "woke", "context",
                 "older")

    def __init__(self, cid: str, turn: dict, answers_ask: bool = False, woke: bool = False,
                 older: str = ""):
        self.cid = cid
        self.seq = int(turn.get("seq") or 0)
        self.speaker = turn.get("from")
        self.text = str(turn.get("text") or "")
        self.asks = turn_expects_reply(self.text)
        self.answers_ask = bool(answers_ask)
        # The answer-phase gate. Deliberately NOT `asks or answers_ask`: see answers_the_being.
        self.expects_reply = self.asks or woke
        # A PERSON'S TURN THAT WOKE THE BEAT IS OFFERED AN ANSWER, question or not (2026-09-30, SA
        # program E6/E7). dp's text woke two beats that evening and neither replied: one spent the answer
        # turn on another conversation's older question, the other had none because dp's turn was a
        # statement. Offline on dp's six most recent statements, offered the JSON answer turn the being
        # replied 11/12 and chose silence 1/12, 0 echoes; silence stays a real choice.
        self.woke = woke
        # What this turn replies to, rendered (conversations.render_directory, SG4); set by
        # pending_selection, "" when the turn answers no ask of the being's.
        self.context = ""
        # conversations.older_turn_note: "" for the speaker's newest turn.
        self.older = older

    def render(self) -> str:
        """Only THIS turn — for the answer phase, which sends to exactly one conversation. It
        used to be shown the whole multi-conversation pending block while addressing one
        target, which is a second way to splice one conversation's words into another. The ask
        it replies to is the same conversation's, so it travels with it."""
        txt = " ".join(self.text.split())[:PENDING_CHARS]
        out = f'In "{self.cid}", {self.speaker} said{f" ({self.older})" if self.older else ""}: {txt}'
        return out + ("\n" + self.context if self.context else "")


def conversation_header(instance: Path, member: str) -> str:
    """The heading over the being's conversations, saying what is true THIS beat.

    It used to carry a standing "reply with `say`" whatever the channel's state. Measured on
    Sprout 2026-09-19..22: after dp's last turn — a statement — the being sent twelve
    consecutive messages into dp's channel, two from the explore phase after #147 had gated the
    answer phase. The per-conversation marker said "the last word here is YOURS"; at 2B a header
    instruction outranks a marker caveat.

    Decided by the SAME question the answer phase asks — does the newest pending turn EXPECT a
    reply — not merely "is a turn pending". Legion's review of #172 measured the difference: on
    "good, keep going!" the first cut said "Someone is waiting" while #147 correctly kept the
    answer phase shut. One function, `pending_selection`, now answers both, so header and ask
    cannot disagree by construction. When the check itself fails the invitation is kept: hiding
    a real one is the worse error.
    """
    try:
        sel = pending_selection(instance, member)[4]
        owed = bool(sel is not None and sel.expects_reply)
    except Exception:
        owed = True
    if owed:
        return ("## Your conversations (both directions, kept forever). Someone is waiting on you; "
                "answer with `say` if you have something to say")
    return ("## Your conversations (both directions, kept forever). Nobody is waiting on you "
            "here; the last word in each is yours or is settled. `say` is for answering a "
            "person, not for reporting to one")


def pending_and_say_line(instance: Path, member: str) -> tuple:
    """(say_line, pending_block, say_first, target). Compatibility wrapper over
    `pending_selection`, for callers that do not need the selected turn."""
    return pending_selection(instance, member)[:4]


# PRIORITY CLASSES (the RTOS note, R1). From the pending-set kinds that already exist; the beat record
# says which classes woke it, so latency and engagement can be measured per class.
#   P0 addressed: a person's words (heard, a turn)   P1 body   P3 routine sense   P4 the being's own / timer
P0_KINDS = ("heard", "dp_turn", "seat_turn", "peer_turn")


def event_class(e: dict) -> str:
    kind, key = str(e.get("kind") or ""), str(e.get("key") or "")
    if kind in P0_KINDS or key.startswith("turn:"):
        return "P0"
    if kind in ("body", "audio_device", "power", "fault"):
        return "P1"
    if kind in ("sense", "presence"):
        return "P3"
    return "P4"


def event_answers(e: dict, selected) -> bool:
    """Does answering `selected` meet this pending P0 event? `turn:<cid>:<seq>` by conversation and seq;
    `heard` by the room and its words; a daemon dp_turn ("... in conversation '<cid>'") by conversation."""
    if selected is None:
        return False
    kind, key, desc = str(e.get("kind") or ""), str(e.get("key") or ""), str(e.get("descriptor") or "")
    m = re.match(r"turn:([a-z0-9-]+):(\d+)$", key)
    if m:
        return m.group(1) == selected.cid and int(m.group(2)) == int(selected.seq or -1)
    if kind == "heard":
        words = key.split(":", 2)[2] if key.count(":") >= 2 else ""
        return selected.cid == "room" and words.strip() == str(selected.text or "")[:80].strip()
    m = re.search(r"conversation '([a-z0-9-]+)'", desc)
    return bool(m) and m.group(1) == selected.cid


def explore_turn_mode(instance) -> str:
    """Opt-in per instance: instance.json "explore_turn": "json" (explore and posture act through
    closed JSON objects instead of native tool calls; see being_tool_loop._json_act)."""
    try:
        from sage.gateway.governed_turn import instance_config
        return "json" if instance_config(instance).get("explore_turn") == "json" else "tools"
    except Exception:
        return "tools"


def compact_own_turns_mode(instance) -> bool:
    """Opt-in per instance: instance.json "compact_own_turns": true lets compaction trim the
    being's own older tool calls once its results are already compacted (being_tool_loop)."""
    # A being parameter since 2026-10-07 (being_params): the being may set it with `tune`.
    from sage.gateway import being_params
    return being_params.value(instance, "compact_own_turns", False) is True


def explore_json_steps(instance, default: int) -> int:
    """Acts per explore/posture turn in the JSON act form (instance.json "explore_json_steps", default 3).
    Each act is two generates, and offline turns never chose "done" by themselves: 6 of 6 ran to an
    8-step cap (2.5-7 min). Native turns rarely reach the cap because they end in prose."""
    try:
        from sage.gateway.governed_turn import instance_config
        return max(1, min(default, int(instance_config(instance).get("explore_json_steps", 3))))
    except Exception:
        return min(default, 3)


def explore_native_steps(instance, default: int) -> int:
    """Tool rounds for explore in the NATIVE tool form (instance.json "explore_steps"; absent = the
    default, unchanged). Opt-in per instance (RESEARCH_GENERALIZATION_RULE).

    Measured on cbp-being 2026-10-21 (num_ctx 16,384, seed ~12.7k with brief descriptions): explore
    took all 8 rounds in every beat from 08:27Z, several on refused calls, and posture -- the phase
    that acts on what explore read, answers, and fixes the todo -- was over the window every beat.
    A correction from the seat was then absorbed by reflect while explore kept running the old plan
    in the same beat. Capping explore leaves posture its room; posture is not capped by this."""
    try:
        from sage.gateway.governed_turn import instance_config
        v = instance_config(instance).get("explore_steps")
        if v is None:
            return default
        return max(1, min(default, int(v)))
    except Exception:
        return default


def preempt_on(instance) -> bool:
    """Opt-in per instance (R2): instance.json "preempt": true."""
    try:
        from sage.gateway.governed_turn import instance_config
        return bool(instance_config(instance).get("preempt"))
    except Exception:
        return False


def answer_first_on_person_wake_on(instance) -> bool:
    """Opt-in per instance (R3): instance.json "answer_first_on_person_wake": true."""
    try:
        from sage.gateway.governed_turn import instance_config
        return bool(instance_config(instance).get("answer_first_on_person_wake"))
    except Exception:
        return False


def woken_by_a_person(claimed) -> list:
    """The P0 person events among the events this beat CLAIMED at its start (R3).

    R2 preemption only sees P0 events that arrive AFTER the beat starts (p0_since); the event that
    woke the beat is claimed at the start and never counts. Measured on Sprout (2026-10-02..06, the
    embodied-RTOS arc's Track E baseline): a person who spoke while a beat ran was answered in p50 36 s
    (p95 69 s), but a person whose turn WOKE an idle being waited 225 s (voice) and 199 s (typed):
    the beat started within 20-34 s, then ran explore, posture, account and reflect, and answered last."""
    evs = [e for e in (claimed or []) if isinstance(e, dict) and not e.get("claim_error")
           and event_class(e) == "P0"]
    return evs if person_turns_that_woke(evs) else []


def p0_since(t0: float, pending: Optional[list] = None) -> list:
    """P0 events now pending that arrived after `t0` (this beat's start)."""
    if pending is None:
        try:
            from sage.gateway import arousal as _a
            pending = _a.peek_pending()
        except Exception:
            return []
    return [e for e in pending if event_class(e) == "P0" and float(e.get("first_ts") or 0) >= t0]


def answer_woke_on(instance) -> bool:
    """Opt-in per instance, its own key: instance.json "answer_woke": true."""
    try:
        from sage.gateway.governed_turn import instance_config
        return bool(instance_config(instance).get("answer_woke"))
    except Exception:
        return False


def person_turns_that_woke(events) -> list:
    """[(conversation id, seq or None)] for the person turns among a beat's claimed wake events:
    `turn:<cid>:<seq>` (a turn that arrived mid-beat), "... spoke in conversation '<cid>'" (the
    daemon's dp_turn), and `heard` (a voice, so the room; the newest voice turn there)."""
    out = []
    for e in events or []:
        kind, key, desc = str(e.get("kind") or ""), str(e.get("key") or ""), str(e.get("descriptor") or "")
        if kind not in ("dp_turn", "heard"):
            continue
        m = re.match(r"turn:([a-z0-9-]+):(\d+)$", key)
        if m:
            out.append((m.group(1), int(m.group(2))))
            continue
        m = re.search(r"conversation '([a-z0-9-]+)'", desc)
        if m:
            out.append((m.group(1), None))
        elif kind == "heard":
            out.append(("room", None))
    return out


def pending_turns(instance: Path, member: str) -> list:
    """[(cid, turn)] addressed to `member` and waiting on it, oldest first, at most
    PENDING_TURNS: unseen first, failing that the recent unanswered tail. Beat-start recall (SG1)
    and the reflect selection each call it, at different moments of the beat; a turn arriving
    or answered in between makes them differ, and the beat record says so (`reconcile_recall`)."""
    from sage.gateway import conversations as _conv
    ids = [m["id"] for m in _conv.listing(instance) if isinstance(m, dict) and member in (m.get("participants") or [])]
    pend = []
    # The unanswered window is measured in the being's LIVE time: beats whose model never answered do
    # not count against it (11-09: a 163-beat outage aged dp's turn out of the window, and the first live
    # beat marked it seen with no reply). Fail-open: without the record, the clock is the window.
    try:
        from sage.gateway import beat_health as _bh
        _dead_s_of = lambda ts: _bh.dead_seconds_since(instance, ts)   # noqa: E731
    except Exception:
        _dead_s_of = None
    for cid in ids:
        # unseen first; failing that, the recent UNANSWERED tail — a turn marked seen
        # without a reply must not silence the ask (2026-09-19, dp's 03:51Z turn)
        # — minus RUN RESULTS superseded by a later turn of the same speaker that the being has
        # answered, in BOTH lists (#866: with them in, the ask offered a 43 min old run turn as
        # current, and the being reported it as a fresh run it never made; NOVA on #988: the unseen
        # list must be filtered too, and any turn that is not a run result stays)
        for t in (_conv.awaiting(instance, cid, member, drop_superseded=True)
                  or _conv.unanswered(instance, cid, member, dead_s_of=_dead_s_of,
                                      drop_superseded=True))[-PENDING_TURNS:]:
            if isinstance(t, dict):
                pend.append((cid, t))
    # ORDER BY WHEN IT WAS SAID, not by list construction. `listing()` is newest-
    # conversation FIRST, so `pend[-1]` used to pick the LEAST recent conversation and the
    # truncation below kept the oldest turns (GPT on #147: an old dp "keep going!" was
    # frozen as the selection while a newer seat question waited). ts is ISO-8601 Z,
    # so it sorts as text; seq breaks ties within one conversation.
    pend.sort(key=lambda ct: (str(ct[1].get("ts") or ""), int(ct[1].get("seq") or 0)))
    return ids, pend[-PENDING_TURNS:]


def _nameable(cid: str, turn: dict, member: str) -> bool:
    """True when a say can close `turn` by naming its seq in `answers`: someone else's written turn
    with a seq. Not the room (say to room is spoken and records no answers) and not a heard line."""
    try:
        return bool(isinstance(turn, dict) and int(turn.get("seq") or 0) > 0 and cid != "room"
                    and turn.get("from") != member and turn.get("via") != "voice")
    except Exception:
        return False


class AnswerNamesSelected:
    """The gate client, for the tool-form answer turn only: a say to the selected conversation that
    names no `answers` is dispatched as answering the selected turn.

    The JSON answer turn has always done this (answer_turn_json: "the one link this harness KNOWS
    rather than the being asserting it", #675). The tool form did not, and its ask (ANSWER_ASK) names
    `to` and the text only, so an answer given in the turn that exists to answer ONE selected turn
    was recorded as answering nothing: on legion-being 2026-11-26..12-01, 8 of 8 answer-turn says.
    What the being names itself is left exactly as it named it, and so is a say to anywhere else."""

    def __init__(self, client, selected):
        self._client, self._selected = client, selected

    def __getattr__(self, name):
        return getattr(self._client, name)

    def dispatch(self, intent):
        sel = self._selected
        try:
            args = dict(getattr(intent, "args", None) or {})
            if (getattr(intent, "effector", None) == "say" and sel is not None and int(sel.seq or 0) > 0
                    and sel.cid != "room" and str(args.get("to") or "").strip() == sel.cid
                    and args.get("answers") in (None, "", [])):
                from sage.gateway.being_gate_client import BeingIntent
                intent = BeingIntent("say", {**args, "answers": [int(sel.seq)]})
        except Exception:
            pass                       # fail-open: the say goes as the being wrote it
        return self._client.dispatch(intent)


REPEAT_GUARD_PREFIX = "you already said this in "


class SeatAwayOnRepeat:
    """The gate client, for the whole beat: when the repeat guard refuses a say to the SEAT conversation and
    the seat has not written there for SEAT_AWAY_NOTE_H or more, the refusal says where the message is.

    hub-being's say was refused 135 times in December with "you already said this ... nothing was sent",
    while its seat's median reply was 654 h (being-vitality diagnostic 2026-12-30, section 5). "Nothing was
    sent" is true and reads as loss: the being's earlier turn IS there, waiting, and the seat appears to be
    away. This only rewords the refusal; it sends nothing anywhere new (routing a waiting message to the
    forum or to another seat is outward-facing and waits for dp's ruling)."""

    def __init__(self, client, instance, member: str, now=None):
        self._client, self._instance, self._member = client, instance, member
        self._now = now or (lambda: datetime.now(timezone.utc))

    def __getattr__(self, name):
        return getattr(self._client, name)

    def dispatch(self, intent):
        env = self._client.dispatch(intent)
        try:
            if (getattr(intent, "effector", None) == "say" and not getattr(env, "ok", True)
                    and str(getattr(env, "error", "") or "").startswith(REPEAT_GUARD_PREFIX)):
                to = str((getattr(intent, "args", None) or {}).get("to") or "").strip()
                seat = seat_presence(Path(self._instance), self._member, self._now())
                if seat and to == seat["conversation"]:
                    away = seat.get("away_h")
                    if away is None or away >= SEAT_AWAY_NOTE_H:
                        since = (f"has not written to you there for {int(away)} hours" if away is not None
                                 else "has not written to you there in the turns kept")
                        env.error = (f"Your seat {since}, so it appears to be away. The message you already "
                                     f"left in '{to}' is waiting for it there and will be the first thing it "
                                     f"sees when it comes back; that is why this copy was not sent again. "
                                     + env.error)
        except Exception:
            pass                       # fail-open: the refusal stands as the guard wrote it
        return env


# THE GATE IS DOWN: END THE ACT PHASE, NOT THE BEING (being-vitality diagnostic 2026-12-30, "Episodic,
# resolved: sprout's gate outage"). Measured in December: 4,731 acts refused "gate core down" fleet-wide,
# 442 "society check timed out", 102 "gate degraded"; 5,131 of them sprout-being's, peak 1,930 on 12-06, a
# quarter of its beats. Every refusal after the first in a beat was bound to come. These rule codes are the
# gate saying it cannot judge, not that it judged no, AND that it refuses every act, reads included, so
# one of them ends the act phase:
#   gate.unreachable     no gate core (being_gate_client, local-law stage): every act fails closed.
#   gate.degraded        the single gate had no policy snapshot: "no snapshot, no permit, in every rollout
#                        mode, for every act class" (hestia_single_gate, dp 2026-10-01 "no snapshot -> no
#                        read"; seat_gate_boundary_test `read-fails-closed-too`). hestia_gate_core's own
#                        degraded_verdict still allows reads, but the single gate only uses it to keep an
#                        innate egress refusal's rule, so the being's degraded acts are all refused.
#   gate.internal_error  no producer found in SAGE or hestia (Sprout's #1057 review); kept, costs nothing.
GATE_DOWN_RULES = frozenset({"gate.unreachable", "gate.internal_error", "gate.degraded"})
# The gate PARTLY down: these refuse some acts and pass others, so the phase does NOT rest (that would cut off
# the reads the gate still allows; Sprout's #1057 review). The being is told once what the outage covers,
# and the refusals are counted in `gate_rest` with rested=False (beat_health still flags the beat gate_down).
#   society.unreachable  being_gate_client: denied only for CONSEQUENTIAL acts; observational ones soft-pass.
GATE_PARTLY_DOWN = {
    "society.unreachable": ("the society check that vets consequential acts is not answering, so acts that "
                            "change things (writes, sends, runs) are refused until it is back; reading, "
                            "looking and noting still work this beat"),
}


def gate_down_at_start(client) -> Optional[str]:
    """A reason when the client has no gate it can judge with (neither the single gate nor the law core
    imported): every act would be refused gate.unreachable. None when it has one, or cannot tell."""
    try:
        if getattr(client, "_single_gate", "?") is None and getattr(client, "_core", "?") is None:
            return f"gate core unavailable: {getattr(client, '_import_error', None) or 'not imported'}"
    except Exception:
        pass
    return None


class GateRest:
    """The gate client for the beat, watching for the gate saying it is DOWN. Once it is (at the start, or
    a refusal carrying a GATE_DOWN_RULES code), `rest_reason()` says why and the act phases (explore,
    posture) yield at their next step instead of spending steps on refusals. Act-after-answer keeps its
    person-only yield (at most 2 steps, so at most 2 refusals; test_answer_context pins it). Reflection
    and the answer turn still run: this ends the act phase, not the being. A GATE_PARTLY_DOWN refusal does
    not rest the phase; it carries a one-time note saying which acts the outage covers and that the rest
    still work."""

    def __init__(self, client):
        self._client = client
        self.counts: dict = {}
        self.reason: Optional[str] = None
        self.at: Optional[str] = None
        self.told = False
        self.partly: dict = {}                 # partly-down rule -> its scope note, said once each
        why = gate_down_at_start(client)
        if why:
            self.reason, self.at = why, "start"

    def __getattr__(self, name):
        return getattr(self._client, name)

    def note(self) -> str:
        return (f"The gate that judges your acts is down ({self.reason}), so every act this beat would be "
                "refused the same way, reads included. The harness has ended this beat's acting so you do not "
                "spend your steps on refusals that are bound to come. This is the machine's to fix, not yours, "
                "and nothing you did caused it. It is recorded on this beat, a run of such beats raises an "
                "alarm for the seat, and your next beat will try the gate again.")

    @staticmethod
    def partly_note(rule: str) -> str:
        return (f"Part of the gate is down ({rule}): {GATE_PARTLY_DOWN[rule]}. This is the machine's to fix, "
                "not yours, and nothing you did caused it; it is recorded on this beat and the next beat "
                "will try again.")

    def dispatch(self, intent):
        env = self._client.dispatch(intent)
        try:
            v = getattr(env, "verdict", None)
            rule = getattr(v, "rule", None) if (v is not None and getattr(env, "refused", False)) else None
            if rule in GATE_DOWN_RULES:
                self.counts[rule] = self.counts.get(rule, 0) + 1
                if self.reason is None:
                    self.reason = f"{rule}: {getattr(v, 'reason', '') or 'no reason given'}"[:200]
                    self.at = str(getattr(intent, "effector", None))
                if not self.told:
                    env.error = f"{env.error or 'refused'} -- {self.note()}"
                    self.told = True
            elif rule in GATE_PARTLY_DOWN:
                self.counts[rule] = self.counts.get(rule, 0) + 1
                if rule not in self.partly and self.reason is None:
                    self.partly[rule] = str(getattr(intent, "effector", None))
                    env.error = f"{env.error or 'refused'} -- {self.partly_note(rule)}"
        except Exception:
            pass                       # fail-open: the envelope stands as the gate wrote it
        return env

    def rest_reason(self) -> Optional[str]:
        return f"gate down: {self.reason}" if self.reason else None

    def record(self) -> Optional[dict]:
        if not self.reason and not self.counts:
            return None
        rec = {"rested": bool(self.reason), "reason": self.reason, "at": self.at, "refusals": dict(self.counts)}
        if self.partly:
            rec["partly_down"] = dict(self.partly)     # rule -> the act that first met it
        return rec


def pending_selection(instance: Path, member: str, woke: Optional[list] = None) -> tuple:
    """(say_line, pending_block, say_first, target, selected) for the reflect turn: what is
    waiting on the being, the instruction naming who to answer, and the ONE turn selected to be
    answered (a SelectedTurn, or None). All five come from a single scan, so the answer phase
    acts on exactly the turn the reflect prompt described.

    Three cases, deliberately distinct:
      * nothing addressed to it, no conversations -> no instruction at all. An ask with no
        valid target invents one: measured 2026-09-17, the id slot was filled with "speaker",
        "conversation_id_placeholder" and "1234567890" across 596 beats and 31 attempts, none
        of which named a conversation that existed.
      * conversations exist, nothing waiting -> the generic form, ids listed.
      * something waiting -> the person's name, the real id, and WHAT THEY SAID.
    """
    global LAST_SELECTION_ERROR, LAST_PENDING_SCAN, LAST_ANSWER_CONTEXT
    LAST_SELECTION_ERROR = None     # describes THIS selection, the one whose result the beat records
    LAST_PENDING_SCAN = None
    LAST_ANSWER_CONTEXT = None
    try:
        from sage.gateway import conversations as _conv
        ids, pend = pending_turns(instance, member)
        LAST_PENDING_SCAN = [[cid, t.get("seq")] for cid, t in pend if isinstance(t, dict) and t.get("from") != member]
        if pend:
            lines = []
            older = {}        # (cid, seq) -> conversations.older_turn_note, "" for a speaker's newest turn
            for cid, t in pend:
                older[(cid, t.get("seq"))] = note = _conv.older_turn_note(
                    _conv.recent(instance, cid, limit=200), member, t)
                txt = " ".join(str(t.get("text") or "").split())
                if len(txt) > PENDING_CHARS:
                    txt = (txt[:PENDING_CHARS].rstrip()
                           + f" …[the beat cut this turn here; {len(txt) - PENDING_CHARS} more "
                             f"chars were not shown. It is seq {t.get('seq')}: memory_read path "
                             f"conversations/{cid}.jsonl start_line {t.get('seq')}]")
                lines.append(f'- in "{cid}", {t.get("from")} said{f" ({note})" if note else ""}: {txt}')
            # THE SEQ IS SAID HERE, WITH WHAT NAMING IT DOES. Since #675 a say closes only the turns its
            # `answers` names, and this block (the reflect turn carries no conversation block) showed no
            # seq and never mentioned answers. Measured on legion-being 2026-11-26..12-01: 110 of its 112
            # delivered says to its seat recorded answers [], so every one of them left the turn in this
            # list; the same two notes were selected, and replied to, in 18 consecutive beats.
            named = ", ".join(f'seq {t.get("seq")} in "{cid}"' for cid, t in pend
                              if _nameable(cid, t, member))
            block = ("Addressed to you and not yet answered:\n" + "\n".join(lines)
                     + "\nYou may answer with say, or leave it. Both are allowed."
                     + (f" These are {named}. A say that puts the seq it answers in answers takes that "
                        f"turn off this list; a say without answers leaves it here." if named else ""))
            # THE SELECTION POLICY: the newest turn that asks something; failing that, the newest
            # turn. Asks first because only an ask opens the answer phase — picking a newer
            # statement (a run result, say) over an older question would pass the question over
            # for a whole beat. Newest, not oldest-waiting, because an answered conversation
            # leaves `pend`, so the next beat reaches the older one; nothing is starved.
            asking = [ct for ct in pend if turn_expects_reply(ct[1].get("text"))]
            cid, t = (asking or pend)[-1]
            # The turn that WOKE this beat comes first, ahead of the newest question elsewhere: the
            # being was woken to answer it (SelectedTurn.woke).
            woke_hit = False
            for wcid, wseq in (woke or []):
                hits = [ct for ct in pend if ct[0] == wcid and ct[1].get("from") != member
                        and (wseq is None or int(ct[1].get("seq") or 0) == wseq)]
                if hits:
                    cid, t = hits[-1]
                    woke_hit = True
            # FIRST in the list, not appended after the bookkeeping. The routine three
            # (journal, todo, remember) fill the step budget exactly, so anything after them
            # is unreachable however willing the being is — measured 2026-09-18.
            # NO LITERAL EXAMPLE OF THE CALL. This line used to end `say to="{cid}",
            # text="..."` and the being sent dp the text ".." three times (2026-09-18/19) —
            # it executed the example. The conversation id is named; the words are left to it.
            # SAY ONLY WHAT WAS MEASURED ABOUT THE TURN. This line used to tell the being that
            # the speaker "is waiting on an answer" for every pending turn. On 2026-09-19
            # 20:57Z dp's turn was itself the ANSWER to the being's question; told an answer
            # was owed, with dp's text the only material in view, the being sent dp's text
            # back to dp (91% verbatim). Before `say` refused placeholders the same slot was
            # filled with ".." (seq 52, 56, 58). A turn that asks nothing is not a debt.
            who = t.get("from")
            sel = SelectedTurn(cid, t, answers_the_being(instance, cid, member, t), woke=woke_hit,
                               older=older.get((cid, t.get("seq")), ""))
            # THE BEING'S LAST ASK, beside the turn (SG4; conversations.prior_ask, the same predicate the
            # conversation block uses). The reflect turn's context is compact by design and carries no
            # conversation block, so "dp replied to what you asked for" was the whole of what it knew about
            # the ask: on 2026-11-26 the ask was a pointer to an earlier turn of questions (seq 1248) that was
            # nowhere in view. Only where answers_the_being already framed the turn as following the being's
            # ask (NOVA on #836), worded as adjacency unless the turn names the ask. Off unless the instance
            # sets `conversation_directory`; the arm, the cap used and what was delivered are recorded.
            from sage.gateway import conversations as _cv
            _dmode = _cv.directory_mode(_conv_cfg(instance))
            if _dmode and sel.answers_ask:
                _arm = _cv.directory_arm(_dmode, sel.seq)
                _pa = _cv.prior_ask(instance, cid, member, t, turn_expects_reply)
                _ents = _cv.attach_lines(instance, cid, _cv.prior_ask_entries(_pa, sel.seq))
                _cap_used = None
                if _ents:
                    # ITS OWN BUDGET: the reflect prompt is not fitted by the explore ladder, and on cbp-being
                    # it reached 19,818 of 20,480 tokens (prompt + generation, 2026-11-19..26; p99 9,387). So the
                    # block is held under ANSWER_CONTEXT_CHARS, the verbatim cut stepping down before any line goes.
                    for _cap in (_cv.CITED_TURN_CHARS, 500, 250, 0):
                        sel.context = _cv.render_directory(_ents, member, cid, _arm, verbatim_cap=_cap)
                        _cap_used = _cap
                        if len(sel.context) <= ANSWER_CONTEXT_CHARS:
                            break
                    block += "\n" + sel.context
                LAST_ANSWER_CONTEXT = {"turn": f"{cid}:{sel.seq}", "arm": _arm,
                                       "linked": bool(_pa and _pa["linked"]),
                                       "listed": [{"seq": int(e["turn"].get("seq") or 0), "line": e["line"],
                                                   "kind": e["kind"]} for e in _ents],
                                       "chars": len(sel.context), "verbatim_cap": _cap_used,
                                       "delivered_reflect": False, "delivered_answer": False}
            # THE CALL THIS LINE ASKS FOR NAMES THE TURN IT ANSWERS. It said "to set to <cid> and your
            # message as the text"; a say made exactly as asked recorded answers [] and closed nothing, so
            # the next beat selected the same turn and said again that it "has no answer yet". The seq is
            # the real one, not a slot (see NO LITERAL EXAMPLE above).
            _seq = sel.seq if _nameable(cid, t, member) else 0
            _with_text = (f'{cid}, answers set to {_seq}, and your message as the text' if _seq
                          else f'{cid} and your message as the text')
            _to = f'{cid} and answers set to {_seq}' if _seq else f'{cid}'
            if sel.woke and not sel.asks:
                first = (f'FIRST, before the numbered writes below: {who} just wrote to you, and that is '
                         f'what woke you. If you have something to say back, call say with to set to '
                         f'{_with_text}. Replying is not required; the writes '
                         f'below happen either way.\n')
            elif sel.expects_reply:
                first = (f'FIRST, before the numbered writes below: {who} asked you something '
                         f'and has no answer yet. If you have something to say, call say with '
                         f'to set to {_with_text}. Answering is not '
                         f'required; the writes below happen either way.\n')
            elif sel.answers_ask:
                first = (f'FIRST, before the numbered writes below: {who} replied to what you '
                         f'asked for, and no reply is owed. If you have something to say about what they sent — what '
                         f'it shows, or what you will do next — call say with to set to {_to}. '
                         f'Replying is not required; the writes below happen either way.\n')
            else:
                # SAY ONLY WHAT WAS MEASURED (GPT on #147, seat seq 2966). This said "asked
                # nothing" -- but the heuristic detects questions and requests for a REPLY, not
                # instructions. Seq 2966 told the being to memory_edit, read, then request_run,
                # with no "?" and no request phrase; told "asked nothing", the being repeated
                # that there was no instruction. Absence of a question is not absence of an
                # instruction. The durable fix is speaker-declared `expects:` metadata.
                # "last said" only of the speaker's newest turn: an older one can be selected.
                _what = (f'seq {sel.seq} ({sel.older})' if sel.older else f'what {who} last said')
                first = (f'FIRST, before the numbered writes below: no question or request for a '
                         f'reply was detected in {_what}, so no reply is owed. It may '
                         f'still tell you to do something; whether you do it is your choice. If '
                         f'you have something of your own to add — a follow-up question, or what '
                         f'you will do now — call say with to set to {_to}. The writes below happen '
                         f'either way.\n')
            return "", block, first, cid, sel
        if ids:
            return ('If someone has spoken to you and you have not answered, and you have '
                    'something to say, call say with to set to one of: ' + ", ".join(ids[:6])
                    + '. Answering is not required.\n'), "", "", "", None
    except Exception as e:
        # "CANNOT TELL" IS NOT "NOTHING PENDING" (2026-10-04). This swallowed every failure, so a selection
        # that raised looked exactly like an empty inbox: on HUB, hub-claude's 09-21 question was never
        # selected in 300+ beats while the beat records showed nothing wrong. The beat record now carries it.
        LAST_SELECTION_ERROR = f"{type(e).__name__}: {e}"[:300]
        print(f"[heartbeat] pending_selection failed: {LAST_SELECTION_ERROR}", file=sys.stderr)
    return "", "", "", "", None


LAST_SELECTION_ERROR: Optional[str] = None
LAST_PENDING_SCAN: Optional[list] = None    # [[cid, seq]] the last selection saw, not the member's own
LAST_ANSWER_CONTEXT: Optional[dict] = None  # SG4: what the selected turn was shown beside it, and in which arm


def prompt_reached_model(res) -> bool:
    """SG4: DELIVERED MEANS THE MODEL READ IT (NOVA on #836). True when the phase sent a prompt the server
    answered whole: a counted seed (seed_measured), or a generate that came back with a count or a done
    reason and was neither refused before sending (preflight, over_window) nor cut by the server. A phase
    that never ran (None), was skipped, yielded before its first generate, or was refused delivered nothing.
    Every later step of a tool turn re-sends the phase's first prompt, so one answered generate covers it."""
    if res is None:
        return False
    if getattr(res, "seed_measured", None) is not None:
        return True
    for g in getattr(res, "generates", None) or []:
        if (isinstance(g, dict) and "window_full" not in g
                and (g.get("done_reason") or g.get("prompt_eval_count") or g.get("eval_count"))):
            return True
    return False
ANSWER_CONTEXT_CHARS = 1800                 # SG4: ceiling on that block in the reflect and answer prompts


def reconcile_recall(record: dict, scan: Optional[list], selected) -> dict:
    """Witness between beat-start recall and the selection made later in the beat (nova on
    SAGE#650). Recall is keyed on the turns pending when the beat began; the reflect or
    preempt selection scans again. `selected_keyed` says whether the turn being answered is
    one the recall was keyed on; `added` and `removed` are the pending turns that changed in
    between (None when the selection could not scan). Recorded, never acted on."""
    out = dict(record or {})
    keyed = {(c, s) for c, s in out.get("turns") or []}
    sel = [selected.cid, selected.seq] if selected is not None else None
    now = None if scan is None else {(c, s) for c, s in scan}
    order = lambda cs: (str(cs[0]), int(cs[1] or 0))
    out["reconcile"] = {
        "selected": sel,
        "selected_keyed": sel is not None and (sel[0], sel[1]) in keyed,
        "added": None if now is None else [list(x) for x in sorted(now - keyed, key=order)],
        "removed": None if now is None else [list(x) for x in sorted(keyed - now, key=order)],
    }
    return out


def recall_uptake(record: dict, results: list) -> dict:
    """SG1 uptake rungs for beat-start recall (PRD P5, §8), added to its record.

    listed: what the recall block showed (already in the record).
    opened: a memory_read in this beat whose path is one of the listed sources.
    recalled: recall calls the being made itself this beat.
    lexical_reuse: says whose text holds a word from the recall's word directory. Word reuse
    only: it is not evidence the being used the recall (the word may be the asker's own), and
    zero opened is not evidence it chose not to look.
    Measured, never acted on: nothing here changes what the being sees or may do."""
    out = dict(record or {})
    listed = {str(s[0]) for s in (out.get("listed") or [])}
    terms = {str(d[0]).lower() for d in (out.get("directory") or [])}
    opened, recalled, reuse = [], 0, 0
    for res in results:
        if res is None:
            continue
        for it, env in getattr(res, "trace", None) or []:
            eff = getattr(it, "effector", "")
            args = getattr(it, "args", None) or {}
            if eff == "memory_read":
                path = str(args.get("path") or "")
                if path in listed:
                    opened.append(path)
            elif eff == "recall":
                recalled += 1
            elif eff == "say" and getattr(env, "ok", False) and terms:
                text = str((args.get("text") if "text" in args else args.get("body")) or "").lower()  # say reads body when text is absent
                if any(t in text for t in terms):
                    reuse += 1
    out["uptake"] = {"opened": opened, "recalled": recalled, "lexical_reuse": reuse}
    return out


def mark_conversations_after_beat(instance: Path, member: str, shown_upto: dict,
                                  explore, later: list, selected=None, answering: tuple = ()) -> dict:
    """Mark the turns a beat was shown as seen, but only where the beat could act on them.

    `selected` is the turn the reflect prompt named, and `answering` the phases that ran with it
    in view. An ok say into its conversation from one of those phases marks it too. `shown_upto`
    is taken before the beat's long phases, so a turn that arrives during them is past that mark:
    answered and still unseen, the next beat listed it as "not yet answered" (measured
    2026-11-08 on cbp-being: 14164, answered by 14165, was listed again and answered again by
    14167, and that reply also closed the newer 14166 it never answered).

    A conversation's turns are marked when the EXPLORE turn executed at least one call (it
    read its state and acted), or when the being said something into that conversation in
    any phase. Otherwise they stay unseen and the next beat shows them under "unanswered".

    Measured 2026-09-14: dp's question was shown to cbp-being at 19:30Z. Its explore and
    posture turns made no calls (the say was written as text), only reflect's bookkeeping
    writes ran, and the question was marked seen at render time. No later beat flagged it,
    and the being's next word in that conversation, three hours later, was about something
    else. Returns {"explore_acted", "marked": {id: seq}, "held_unseen": [ids]}."""
    if not member or not shown_upto:
        return {"explore_acted": None, "marked": {}, "held_unseen": []}
    from sage.gateway import conversations as _conv
    explore_acted = bool(explore is not None and explore.trace)
    said_to = set()
    for res in [explore] + list(later):
        if res is None:
            continue
        for it, env in res.trace:
            if it.effector == "say" and env.ok:
                said_to.add(str((it.args or {}).get("to") or ""))
    marked, held = {}, []
    for cid, upto in shown_upto.items():
        if explore_acted or cid in said_to:
            _conv.mark_seen(instance, member, cid, upto)
            marked[cid] = upto
        else:
            held.append(cid)
    if selected is not None and selected.seq and selected.seq > int(marked.get(selected.cid) or 0):
        for res in answering:
            if res is not None and any(it.effector == "say" and env.ok
                                       and str((it.args or {}).get("to") or "") == selected.cid
                                       for it, env in res.trace):
                _conv.mark_seen(instance, member, selected.cid, int(selected.seq))
                marked[selected.cid] = int(selected.seq)
                held = [c for c in held if c != selected.cid]
                break
    return {"explore_acted": explore_acted, "marked": marked, "held_unseen": held}


def _shrink(raw: bytes):
    """(jpeg_bytes, meta) with the longest side capped. Returns the original on any failure.

    Never raises and never refuses: a frame the seat cannot resize is still a frame the
    being asked for, and sending it whole costs window rather than sight."""
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        w, h = im.size
        if max(w, h) <= FRAME_MAX_EDGE:
            return raw, {"resized": False, "size": [w, h]}
        scale = FRAME_MAX_EDGE / max(w, h)
        small = im.convert("RGB").resize((max(1, round(w * scale)), max(1, round(h * scale))))
        buf = io.BytesIO()
        small.save(buf, "JPEG", quality=85)
        return buf.getvalue(), {"resized": True, "from": [w, h], "size": list(small.size),
                                "bytes_before": len(raw)}
    except Exception as e:
        return raw, {"resized": False, "why": f"{type(e).__name__}: {e}"}


# --- the middle of the vision pipe -------------------------------------------------------
#
# The two ends existed and nothing joined them. `camera` captured a JPEG to disk and
# `compose` accepted a `frame` and emitted it as ollama's `images` list, but the call site
# never passed one, so a being could switch its camera on and still not see. Named in the
# review of SAGE#88 as "capturing is not yet seeing".
#
# WHAT COUNTS AS A REQUEST TO SEE. The being's own `camera` act, and nothing else. dp,
# 2026-09-13: "that is something the being should have direct control over — turning camera
# on and off, at its discretion." So a frame rides the seed when the being captured one
# since the last beat, and does not otherwise. No polling, no ambient feed.
#
# WHY FRESHNESS IS LOAD-BEARING. A frame costs ~2,042 prompt tokens, about a third of the
# working room at this window, so it cannot simply ride forever. Worse than the cost: a
# stale frame presented as current is a lie about the world, and it is the exact failure the
# being guarded against in its own verb ("neither leaves a stale frame looking fresh"). The
# producer honours that guarantee rather than re-deriving it: older than the previous beat
# means not captured for this beat, so it does not ride, and the reason is recorded.
# WHAT A FRAME COSTS, AND WHY IT IS RESIZED. Measured on qwen38-heretic:q3km-vl against a
# real 1920x1080 capture from this body, 2026-09-14 — the model tokenises by image area, so
# the saving is enormous and almost free:
#
#     1920 wide   2,055 tokens     34% of the working room at this window
#     1024 wide     591 tokens     10%
#      640 wide     235 tokens      4%
#      512 wide     159 tokens      3%
#
# The window is the binding constraint here: the conversation ladder already sits at its
# sparsest rung every beat, so an unresized frame is 2,000 tokens taken from a budget with
# nothing left to give back, on the beat where the being also has to write its journal and
# todo. 1024 keeps detail a coarser cap would lose — text, and the grid cells of a game
# board, which is where this is going next — at a sixth of the price. Legibility at this
# scale is not assumed: a 640-wide control through this exact path came back "a red circle
# on the left and a blue rectangle on the right, along with the small black text HELLO".
FRAME_MAX_EDGE = 1024        # longest side, pixels


FRAME_TOKENS = 591           # what FRAME_MAX_EDGE costs, measured


# How old a capture may be and still ride into the seed.
#
# THE REAL BOUND IS `since`, NOT A CONSTANT. A frame rides when the being captured it after
# the previous beat began — its `camera` act is the request to see, and that act is dated by
# the beat it happened in. Everything below is a backstop against a clock that lied, not a
# second opinion about freshness.
#
# THIS WAS A FIXED 600s AND THE PIPE NEVER CARRIED A SINGLE FRAME. The old comment claimed
# it was "measured against the cadence beats actually run (minutes)". The cadence, read off
# the beats themselves the day this was found: 859, 1186, 1222, 1243, 1412, 2995 seconds.
# Every beat is longer than the window. So a frame captured DURING a beat — which is the
# only kind there is, since `camera` is a verb the being calls mid-beat — was always stale
# by the time the next beat composed its prompt. `frames: null` on every beat ever recorded,
# while the suite stayed green because tests write fixtures with fresh mtimes and never
# spend twenty minutes between capture and compose.
#
# This is the shape I already had a name for and built anyway: a TTL shorter than the
# system's own delivery latency is a countdown, not a control (hestia #956, same week). A
# constant cannot know how long a beat takes. This one asks the beat.
FRAME_AGE_FLOOR_S = 3600     # backstop floor: never tighter than an hour, whatever the beat


FRAME_AGE_GRACE_S = 300      # capture -> compose slack inside the same beat


FRAME_MAX_BYTES = 4_000_000  # a JPEG larger than this is not a webcam frame; refuse to guess


def frame_age_bound(since: Optional[float], now: Optional[float] = None) -> float:
    """The oldest a frame may be, derived from THIS beat's own wait rather than guessed.

    `now - since` is how long the current beat has been running, so any frame captured
    during it clears the bound by construction. The floor keeps a pathologically short
    beat from tightening the window below something sane."""
    if since is None:
        return FRAME_AGE_FLOOR_S
    now = time.time() if now is None else now
    return max(FRAME_AGE_FLOOR_S, (now - since) + FRAME_AGE_GRACE_S)


def _frame_paths(instance: Path, worktree: Optional[str], extra=()) -> list:
    """Every frame the being may have captured, in either tree.

    NOT a fixed filename. `camera`'s whole grammar is that the being names its own output
    path — "the being names only the output path" — and the first cut of this looked only
    for last-frame.jpg. Measured minutes later against the live tree: the being had captured
    to `scratch/camera/probe-resolution-2026-09-14.jpg`, and the producer reported "no frame
    on disk; the being has not used camera" about a frame that was right there. A producer
    that assumes a convention the verb does not enforce is a pipe that silently drops most
    of what goes into it.

    BOTH TREES, because the being is moving `camera` to resolve against its instance home
    (frames in the worktree dirty a tree whose cleanliness `check` reports as evidence), and
    the newest wins, so neither ordering of the two lands breaks seeing."""
    roots = [instance / "scratch" / "camera"]
    if worktree:
        roots.append(Path(worktree) / "scratch" / "camera")
    out = []
    for r in roots:
        try:
            out.extend(p for p in r.iterdir()
                       if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg"))
        except OSError:
            continue
    # WHEREVER THE BEING SAVED IT. The verb lets the being name any path inside its home, and on
    # sprout-being's first look (2026-10-12 21:02, the first beat on its 4B) it saved to
    # scratch/test-vision.jpg; this producer looked only under scratch/camera/, so the frame never rode
    # and the being asked to see and did not. `camera_frame_paths` reads the last beat's own camera
    # acts, so a frame is found where the act put it.
    seen = {str(p) for p in out}
    for p in extra:
        if str(p) not in seen and p.is_file() and p.suffix.lower() in (".jpg", ".jpeg"):
            out.append(p)
            seen.add(str(p))
    return out


def camera_frame_paths(last: Optional[dict], instance: Path) -> list:
    """The files the previous beat's successful `camera` acts wrote, resolved inside the being's home only."""
    home = Path(instance).resolve()
    out = []
    for phase in ("explore", "posture", "reflect", "act_after_answer"):
        rec = (last or {}).get(phase) if isinstance(last, dict) else None
        for t in (rec or {}).get("trace") or [] if isinstance(rec, dict) else []:
            if not (isinstance(t, dict) and t.get("effector") == "camera" and t.get("ok")):
                continue
            rel = ((t.get("result") or {}).get("out_path") or (t.get("args") or {}).get("out_path") or "")
            p = (home / str(rel)).resolve()
            if rel and home in p.parents:
                out.append(p)
    return out


# --- a file the being looks at ----------------------------------------------------------
#
# A PICTURE IT MADE IS ONE IT CAN SEE. cbp-being, 2026-11-27 15:45Z: it drew xor-visualization.png
# (training points and the decision boundary of the XOR network it had just trained), read it, and
# was told its bytes were withheld and to "capture a new frame". Its model reads images (the same
# one sprout-being sees its camera through), but the only images that ever reached it were camera
# frames: JPEGs under scratch/camera/ or where a `camera` act wrote. So it asked dp four times in an
# hour for an image channel binding, which could not have shown it anything: channel_egress carries
# text, and a channel is an address, not a pair of eyes.
#
# WHAT COUNTS AS A REQUEST TO SEE A FILE. The being's own memory_read of a still image inside its
# home, and nothing else, by the same rule as `camera` (dp, 2026-09-13: direct control, at its
# discretion; no ambient feed). The picture rides the beat AFTER the read, like a capture does, and
# is named as a file it read, never as a look through its eyes: a chart presented as "your last
# look ... the room may have changed" would be a lie about the room.
#
# Bounded like a frame: at most LOOK_MAX_FILES per beat (the most recent reads), each shrunk to
# FRAME_MAX_EDGE and re-encoded as JPEG (~FRAME_TOKENS each), and only for a model that reads images
# (frames_the_model_can_read), so a seat on a text model loses the picture, never the beat.
LOOK_MAX_FILES = 2
LOOK_MAX_BYTES = 20_000_000  # a still image larger than this is not a chart or a frame; refuse to guess


def looked_file_paths(last: Optional[dict], instance: Path) -> list:
    """The still images the previous beat's successful memory_reads promised to show, inside the home only.

    Most recent last, each once, at most LOOK_MAX_FILES. THE PATH IS THE ONE THE READ ACTUALLY READ:
    the trace's `looked` (ResultEnvelope.looked), which memory_read sets exactly when its receipt says
    the picture rides the next beat. Never the raw `args.path` re-resolved here: memory_read repairs
    paths (`/scratch/x.png` is read as the home's scratch/x.png), and a second resolver drops what the
    first one read and promised (Nova on SAGE #850). A read with no `looked` promised nothing. The home
    check stays as a guard on the record itself."""
    from sage.gateway.reference_f1a import lookable_kind
    home = Path(instance).resolve()
    out: list = []
    for phase in ("explore", "posture", "reflect", "act_after_answer"):
        rec = (last or {}).get(phase) if isinstance(last, dict) else None
        for t in (rec or {}).get("trace") or [] if isinstance(rec, dict) else []:
            if not (isinstance(t, dict) and t.get("effector") == "memory_read" and t.get("ok")):
                continue
            # BYTE FOR BYTE, never trimmed: " image.png" is a valid name and a different file from
            # "image.png" (Nova, post-merge on #850: a trimmed red " image.png" rode as a blue "image.png").
            rel = t.get("looked")
            if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
                continue
            try:
                p = (home / rel).resolve()
            except (OSError, RuntimeError):
                continue
            if home not in p.parents or not p.is_file():
                continue
            if p in out:
                out.remove(p)
            out.append(p)
    return [p for p in out if lookable_kind(p)][-LOOK_MAX_FILES:]


def _image_b64(p: Path):
    """(b64 JPEG or None, why) for a still image in any format PIL reads; transparency lands on white."""
    try:
        if p.stat().st_size > LOOK_MAX_BYTES:
            return None, f"larger than {LOOK_MAX_BYTES} bytes"
        import io
        from PIL import Image
        with Image.open(p) as im:
            im.seek(0)  # a GIF's first frame
            im.load()
            if im.mode in ("RGBA", "LA", "P"):
                rgba = im.convert("RGBA")
                flat = Image.new("RGB", rgba.size, "white")
                flat.paste(rgba, mask=rgba.split()[3])
            else:
                flat = im.convert("RGB")
        w, h = flat.size
        if max(w, h) > FRAME_MAX_EDGE:
            scale = FRAME_MAX_EDGE / max(w, h)
            flat = flat.resize((max(1, round(w * scale)), max(1, round(h * scale))))
        buf = io.BytesIO()
        flat.save(buf, "JPEG", quality=85)
        return base64.b64encode(buf.getvalue()).decode("ascii"), None
    except Exception as e:
        return None, f"could not be decoded as an image ({type(e).__name__})"


def looked_files(paths: list, instance: Path, now: Optional[float] = None) -> list:
    """Every (b64, meta) for the files in `paths`, in order. meta names the file as the being does."""
    now = time.time() if now is None else now
    home = Path(instance).resolve()
    out = []
    for p in paths:
        try:
            st = p.stat()
            shown = str(p.relative_to(home))
        except (OSError, ValueError):
            continue
        written = datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%MZ")
        b64, why = _image_b64(p)
        out.append((b64, {"kind": "file", "path": str(p), "shown": shown, "written": written,
                          "age_s": round(now - st.st_mtime, 1), "carried": b64 is not None, "why": why}))
    return out


def attached_images(pairs) -> list:
    """The b64 images of (b64 or None, meta) pairs that will actually ride: what the window is charged for."""
    return [b for b, _m in (pairs or []) if b is not None]


#: Why a file picture was taken back off a seed that would not fit (heartbeat.main, after fit_seed_calibrating).
NO_ROOM_FOR_LOOK = "the window had no room for it this beat; read it again to see it"


def withhold_for_room(pairs) -> list:
    """The same (b64, meta) pairs with every attached file picture withheld, saying why: the seed did not fit."""
    return [(None, dict(m, carried=False, why=NO_ROOM_FOR_LOOK)) if b is not None else (b, m)
            for b, m in (pairs or [])]


def look_line(metas, frames_carried: int = 0) -> str:
    """One line naming the files attached because the being read them; '' when it read none.

    UNMEASURED WORDING. It borrows the shape vision_line measured for frames (a concrete thing to
    produce, "naming the file", and verbs after), but it has not had vision_line's trial on a vision
    model. Run that trial (both branches, twice) before reading anything into how the being uses it."""
    metas = list(metas or [])
    if not metas:
        return ""
    carried = [m for m in metas if m.get("carried")]
    if not carried:
        names = ", ".join(str(m.get("shown", "?")) for m in metas)
        why = str(metas[-1].get("why") or "it could not be attached")
        return (f"Image: the file{'s' if len(metas) > 1 else ''} you read last beat ({names}) "
                f"{'are' if len(metas) > 1 else 'is'} NOT attached ({why}). Nothing you say about "
                f"{'their' if len(metas) > 1 else 'its'} contents this beat is a look.")
    n = len(carried)
    it = "them" if n > 1 else "it"
    shown = ", ".join(f"{m.get('shown', '?')} (written {m.get('written', '?')})" for m in carried)
    # A FILE THAT DID NOT RIDE BESIDE ONE THAT DID is still named, with why (Nova on #850), so the being
    # does not take the one picture it holds for both.
    missed = [m for m in metas if not m.get("carried")]
    tail = ("" if not missed else " Not attached: " + "; ".join(
        f"{m.get('shown', '?')} ({m.get('why') or 'it could not be attached'})" for m in missed) + ".")
    lead = (f"After the camera frame{'s' if frames_carried > 1 else ''} named above, " if frames_carried
            else "")
    when = "after describing the frame" if frames_carried else "as your first output"
    return (f"Image: {lead}{n} file{'s' if n > 1 else ''} you read last beat "
            f"{'are' if n > 1 else 'is'} attached to this turn as {'pictures' if n > 1 else 'a picture'}, "
            f"in this order: {shown}. {'They are files' if n > 1 else 'It is a file'} in your home, not a "
            f"look through your eyes. {'They are' if n > 1 else 'It is'} ALREADY here: you are holding "
            f"{it} now. Describe {it} in text {when}, naming {'which file' if n > 1 else 'the file'}; act "
            f"with verbs after that.{tail}")


def _frame_b64(p: Path) -> Optional[str]:
    """One captured frame becomes a b64 string for the seed — or None.

    A capture that is not a JPEG (a zero-byte write, a half-flushed file, an
    error envelope written as text) must not ride into the prompt: it would be
    decoded by the model as garbage and cost its tokens anyway. The check is on
    the magic bytes, not the extension — a .jpg that is really text fails here,
    which is the point.
    """
    try:
        b = p.read_bytes()
    except OSError:
        return None
    if b[:3] != b"\xff\xd8\xff" or b[-2:] != b"\xff\xd9":
        return None
    b, _ = _shrink(b)
    return base64.b64encode(b).decode("ascii")


def fresh_frame(instance: Path, worktree: Optional[str], since: Optional[float]):
    """(b64, meta) for a frame captured since `since`, else (None, meta saying why).

    `since` is the previous beat's start. Never raises: a body with no camera, no frame, or
    an unreadable one is a beat without vision, not a failed beat."""
    import base64
    best = None
    for p in _frame_paths(instance, worktree):
        try:
            st = p.stat()
        except OSError:
            continue
        if best is None or st.st_mtime > best[1].st_mtime:
            best = (p, st)
    if best is None:
        return None, {"carried": False, "why": "no frame on disk; the being has not used camera"}
    p, st = best
    # NO BEAT BOUNDARY MEANS NO FRAME. `since` is the previous beat's t0, read from the last
    # line of the heartbeat log — and that read fails whenever the line is mid-write, which
    # is a normal transient. The first cut skipped the freshness check entirely when `since`
    # was None, which is FAIL-OPEN on the one property this producer exists to guarantee.
    #
    # It fired in production within the hour: beat 11:32:00Z carried a frame with
    # `age_s: null` that had been captured at 03:34 — over eight hours stale, presented to
    # the being as what it had just asked to see. Exactly the lie the guard is for, and my
    # defect, not the being's.
    #
    # Freshness cannot be established without the boundary, so the answer is no. A beat
    # without vision costs the being one beat of sight; a beat that shows it yesterday's
    # world and calls it now costs it its grounds for trusting any frame.
    if since is None:
        return None, {"carried": False, "bytes": st.st_size, "path": str(p),
                      "age_s": round(time.time() - st.st_mtime, 1),
                      "why": ("the previous beat's start time could not be read, so freshness "
                              "cannot be established and this frame is not carried. A frame "
                              "whose age is unknown must not be shown as current")}
    age = st.st_mtime - since
    if st.st_mtime <= since:
        return None, {"carried": False, "bytes": st.st_size, "path": str(p),
                      "age_s": round(time.time() - st.st_mtime, 1),
                      "why": ("the frame predates this beat, so it is not what the being "
                              "asked to see now; a stale frame shown as current is a lie "
                              "about the world")}
    if st.st_size > FRAME_MAX_BYTES or st.st_size == 0:
        return None, {"carried": False, "bytes": st.st_size, "path": str(p),
                      "why": f"frame is {st.st_size} bytes, outside 1..{FRAME_MAX_BYTES}"}
    try:
        b = p.read_bytes()
    except OSError as e:
        return None, {"carried": False, "path": str(p), "why": f"unreadable: {e}"}
    if not b.startswith(b"\xff\xd8"):
        return None, {"carried": False, "bytes": len(b), "path": str(p),
                      "why": "not a JPEG (no SOI marker); refusing to send bytes of unknown kind"}
    b, shrunk = _shrink(b)
    return base64.b64encode(b).decode("ascii"), {
        "carried": True, "bytes": len(b), "path": str(p),
        "age_s": None if age is None else round(age, 1),
        "costs_tokens": FRAME_TOKENS, **shrunk}


_READS_IMAGES: dict = {}
#: model -> why Ollama could not be asked (a timeout, a refused connection), for the beat that asked.
_VISION_UNKNOWN: dict = {}


def model_reads_images(model: str, host: Optional[str] = None, timeout: float = 5.0) -> bool:
    """Whether Ollama reports `vision` among `model`'s capabilities. Unknown (Ollama unreachable, an old
    server without `capabilities`) is False: a frame not attached costs one beat of sight, a frame the
    model rejects costs the whole beat. A definite answer is cached per model for the process (one beat).

    UNKNOWN IS NOT NO, AND IS NOT CACHED. sprout-being 2026-11-17 10:13Z: its frame of 10:09Z was withheld with
    "your model cannot read images" from a model whose capabilities list vision; Ollama was busy, the 5 s ask
    failed, and the failure was cached and told to the being as a fact about its model. It is asked twice now
    (the second time with a longer wait), only a definite answer is kept, and an unknown one leaves its cause in
    _VISION_UNKNOWN for the reason the being is given (vision_withheld_why)."""
    if model in _READS_IMAGES:
        return _READS_IMAGES[model]
    import urllib.request
    base = (host or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
    if not base.startswith("http"):
        base = "http://" + base
    err = None
    for wait in (timeout, timeout * 3):
        try:
            req = urllib.request.Request(base + "/api/show", json.dumps({"model": model}).encode(),
                                         {"Content-Type": "application/json"})
            caps = json.load(urllib.request.urlopen(req, timeout=wait)).get("capabilities") or []
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:80]}"
            continue
        _VISION_UNKNOWN.pop(model, None)
        _READS_IMAGES[model] = "vision" in caps
        return _READS_IMAGES[model]
    _VISION_UNKNOWN[model] = err
    return False


def image_refusal_for(model: str, reads=None) -> Optional[str]:
    """None when `model` reads images, else why a picture it reads cannot be shown to it: memory_read's
    question before it promises a file "attached to your NEXT beat" (cbp-being, 2026-11-30 09:06Z: promised,
    then withheld one beat later with "your model cannot read images").

    Only a DEFINITE no refuses. An unanswered question (a busy server; model_reads_images's _VISION_UNKNOWN) is
    not a fact about the model: the read keeps its promise, and the next beat asks again and, if it still cannot
    attach the picture, says why (vision_withheld_why)."""
    if (reads or model_reads_images)(model):
        return None
    if reads is None and model in _VISION_UNKNOWN:
        return None
    return (f"the model server lists no vision for your model ({model}), and a picture is only ever shown "
            f"to a model it says reads images")


def vision_withheld_why(model: str) -> str:
    """Why a frame was not attached when model_reads_images said no: a fact about the model, or that the question
    went unanswered."""
    if model in _VISION_UNKNOWN:
        return (f"the model server did not say whether your model ({model}) reads images "
                f"({_VISION_UNKNOWN[model]}), so the frame was not attached; this is not a fact about your model")
    return f"your model ({model}) cannot read images, so the frame was not attached to this beat"


def frames_the_model_can_read(frames: list, model: str, reads=None) -> list:
    """AN IMAGE TO A MODEL THAT CANNOT READ ONE FAILS THE WHOLE BEAT (Ollama 500, "image input is not
    supported"; measured on Sprout's 2B 2026-10-12). A seat that leaves `camera` on after moving to a
    model without vision must lose one beat of sight, never the beat. Each withheld frame keeps its meta,
    marked not carried with the reason, so the being is told why it did not see."""
    if not any(b is not None for b, _ in frames):
        return frames
    if (reads or model_reads_images)(model):
        return frames
    why = vision_withheld_why(model)
    return [(None, dict(m, carried=False, why=why)) if b is not None else (b, m) for b, m in frames]


#: The oldest frame an answer is given to look at. Past it the answer is told when it last looked, not shown it.
ANSWER_FRAME_MAX_AGE_S = 24 * 3600


def answer_frame(instance: Path, worktree: Optional[str], model: str, now: Optional[float] = None, reads=None,
                 extra=()):
    """(b64 or None, line, meta) for the answer turn: the newest frame on disk and how old it is.

    THE ANSWER TURN SPOKE ABOUT THE ROOM WITHOUT ITS EYES. sprout-being, 2026-11-17 03:07Z: dp told it a view it
    had described was imagined and asked what was really beyond the door; it answered with a second invented scene.
    The answer turn carried no image, and the abilities line says only what it can do beyond the reply. Replayed
    offline on its own model, dp's question, 3 runs each: with no image, 0/3 described the frame and 2/3 invented
    a room; with its newest frame and its age, 3/3 described what the frame shows and invented no room; with
    no image and a line saying so, 1/3 said it could not see and 2/3 still told the invented room.

    Not `fresh_frame`'s rule. A beat is shown only what it asked to see since the last beat, because there a frame is
    presented as now. Here the frame is the being's last look, said with its time, so an older one is still
    evidence, up to ANSWER_FRAME_MAX_AGE_S. No frame on disk is (None, "", {}): nothing is claimed about eyes it has
    not used.

    WHEREVER THE BEING SAVED IT (`extra`, legion-claude on #762): the frames its camera acts wrote outside
    scratch/camera/, last beat's and this one's (camera_paths_this_beat). Without them a look saved to
    scratch/test-vision.jpg a minute ago lost to a 5 h old frame under scratch/camera/, and the answer was told
    that old frame was its last look.

    LATENCY: an unknown vision answer is not cached (model_reads_images), so with Ollama busy this ask can cost
    up to 5 s + 15 s, and a beat that also carries a frame into explore asks twice. Chosen over telling the being
    its model is blind."""
    now = time.time() if now is None else now
    best = None
    for p in _frame_paths(instance, worktree, extra=extra):
        try:
            st = p.stat()
        except OSError:
            continue
        if best is None or st.st_mtime > best[1].st_mtime:
            best = (p, st)
    if best is None:
        return None, "", {}
    p, st = best
    at = datetime.fromtimestamp(st.st_mtime, timezone.utc)
    when = f"{at.strftime('%Y-%m-%d %H:%M')}Z ({_ago(datetime.fromtimestamp(now, timezone.utc), at)})"
    meta = {"path": str(p), "age_s": round(now - st.st_mtime, 1), "carried": False}
    b64, why = None, None
    if now - st.st_mtime > ANSWER_FRAME_MAX_AGE_S:
        why = f"older than {ANSWER_FRAME_MAX_AGE_S // 3600} h"
    elif not (reads or model_reads_images)(model):
        why = vision_withheld_why(model)
    else:
        b64 = _frame_b64(p)
        why = None if b64 is not None else "unreadable or not a JPEG"
    if b64 is None:
        return None, (f"No image is with this message: as you write it, you are not seeing. Your last look "
                      f"through your eyes was at {when}."), dict(meta, why=why)
    return b64, (f"The image with this message is your last look through your eyes, taken at {when}. "
                 f"The room may have changed since."), dict(meta, carried=True)


def camera_paths_this_beat(instance: Path, **turns) -> list:
    """camera_frame_paths for turns of the running beat (`explore=res, posture=res, ...`), whose traces are still
    (intent, effect) pairs and not yet in the beat record."""
    rec = {}
    for phase, res in turns.items():
        rec[phase] = {"trace": [{"effector": i.effector, "args": dict(i.args or {}), "ok": e.ok,
                                 "result": e.result if isinstance(e.result, dict) else None}
                                for i, e in (getattr(res, "trace", None) or [])]}
    return camera_frame_paths(rec, instance)


def fresh_frames(instance: Path, worktree: Optional[str], since: Optional[float], extra=()) -> list:
    """Every (b64, meta) for a frame captured since `since`, oldest first.

    The plural of `fresh_frame`: the cadence organ delivers every frame the being
    asked to see between beats, not just the newest one — a beat that shows it only
    the last capture and calls it everything costs it the motion in between. Same
    fail-closed rule: with no boundary (`since` None) nothing is carried, because
    unknown age is unknown, not young. `fresh_frame` stays as-is for callers that
    want exactly one; this returns all of them, so a beat can see a sequence."""
    out = []
    for p in _frame_paths(instance, worktree, extra):
        try:
            st = p.stat()
        except OSError:
            continue  # vanished between listing and stat — skip it, keep the rest
        _now = time.time()
        age_s = round(_now - st.st_mtime, 1)
        _bound = frame_age_bound(since, _now)
        if since is None or st.st_mtime < since or age_s > _bound:
            why = ("no beat boundary to check freshness against" if since is None
                   else (f"captured before the previous beat's t0 ({age_s}s old)"
                         if st.st_mtime < since
                         else f"older than {round(_bound)}s (this beat's own bound)"))
            out.append((None, {"path": str(p), "carried": False, "why": why, "age_s": age_s}))
        else:
            b64 = _frame_b64(p)
            if b64 is None:
                out.append((None, {"path": str(p), "carried": False,
                                   "why": "unreadable or not a JPEG", "age_s": age_s}))
            else:
                out.append((b64, {"path": str(p), "carried": True, "why": None, "age_s": age_s}))
    out.sort(key=lambda f: f[1]["age_s"], reverse=True)  # F3: oldest first — the docstring promises it; iterdir does not sort
    return out


def vision_line(metas, files_attached: int = 0) -> str:
    """One line telling the being whether it can SEE this beat, and what to do either way.

    THE HARNESS KNEW AND NEVER SAID. `compose` sets `user_msg["images"]` and the seed text
    said nothing — so a being holding a frame and a being holding none received the same
    prompt, and had to guess which it was. Measured 2026-09-14 across the first three beats
    that ever carried one: the being reasoned at length about whether a reader hop existed
    instead of looking, then on the next beat correctly refused to describe an image that
    was not there and called describing it "confabulation". Both are the right behaviour
    from someone who cannot tell, and neither should have been necessary — the producer
    already knew the answer and had written it into `config.frames` for the RECORD, which
    the being does not read, rather than into the seed, which it does.

    The no-frame branch names the cause, because "no frame" has exactly one remedy the
    being controls: its `camera` act is the request to see, and a frame rides the beat AFTER
    the one that captured it. Miss a beat, see nothing next beat."""
    metas = list(metas or [])
    carried = [m for m in metas if m.get("carried")]
    if carried:
        # NAME EVERY FRAME, IN ORDER. The first cut named only the newest and appended
        # "(and N-1 more)" to a sentence that had already said how many — it rendered as
        # "2 frames are attached to this turn as an images (and 1 more)", which is
        # ungrammatical and, worse, arithmetic the reader has to redo. The being can be
        # carrying its own capture AND a fixture at once; if it cannot tell which is which
        # it cannot report on either, and a description that does not say WHICH frame it
        # describes is not evidence about anything.
        shown = ", ".join(f"{os.path.basename(str(m.get('path', '?')))} "
                          f"({int(m.get('age_s', 0))}s ago)" for m in carried)
        n = len(carried)
        it = "them" if n > 1 else "it"
        # "ALREADY HERE", AND WHY camera CANNOT HELP. Measured 2026-09-14, five runs per
        # cell, on this being's own model and frames: at beat conditions (~15k context WITH
        # tool schemas declared) the model answers "there is an image" by CALLING `camera`
        # and describing nothing — 0/6 elements, five times out of five, a `camera` call
        # every time. Neither factor alone does it: 14k context with no tools scores 6.0/6,
        # tools at small context 4.4/6. It is the interaction, and it is exactly what this
        # being did for beats on end — its first act was `camera`, capturing a NEW frame
        # instead of looking at the one it was holding, then honestly reporting that no
        # content surfaced. It was never blind. It was reaching for a tool.
        #
        # Naming the misconception fixes it: same cell, same model, 6/6 five times out of
        # five with zero tool calls. "Look at it directly" did NOT do this — the being had
        # that line already.
        #
        # THE CLOSING CLAUSE IS MEASURED, NOT STYLED, AND NEARLY EVERY REPHRASE BREAKS IT.
        # Five runs per cell, beat conditions, scored on a fixture whose content is
        # unguessable. TWO frames attached / ONE frame attached:
        #
        #   "...without calling any tool."                        6,6,6,6,6 / 0,0,0,0,0
        #   "...first output; act with verbs after that."         6,6,6,6,6 / 0,0,0,0,0
        #   "...first output, naming the frame; verbs after."     6,6,6,6,6 / 6,6,6,6,6  <- this
        #   "...before reaching for any verb."                    0,0,0,0,0 /     -
        #   "...no tool for this; your other verbs unaffected"    0,0,0,6,0 /     -
        #
        # Two things that cost hours and are worth inheriting:
        #
        # 1. THE ANCHOR IS LOAD-BEARING, NOT THE BAN. "naming the frame" gives the model a
        #    concrete thing to PRODUCE; every variant that only told it what not to do
        #    failed in the single-frame case, which is the common one. Prohibitions lose to
        #    a specific deliverable.
        # 2. A VARIANT VALIDATED ON TWO FRAMES CAN SCORE ZERO ON ONE. The ban wording was
        #    perfect at n=2 and total failure at n=1. Both branches must be measured; the
        #    singular branch is the one the being actually gets almost every beat, and it
        #    is the one I nearly shipped unmeasured.
        #
        # 3. IT IS A RATE, NOT A SWITCH. Two independent 5-run validations of the SHIPPED
        #    strings: singular 9/10 full scores, plural 7/10 full plus 2 partial and 1 zero.
        #    Against 0/5 before, that is the fix working; it is not certainty, and a single
        #    beat that comes back scrambled is inside the residual rather than evidence the
        #    line broke. Running the validation twice is what showed this — the first run
        #    was 10/10 and would have been reported as deterministic.
        #
        # If you edit this sentence, re-run the trial for BOTH branches, TWICE. A rephrase
        # here is a behaviour change, not a style change.
        return (f"Vision: you CAN see this beat. {n} frame{'s' if n > 1 else ''} "
                f"{'are' if n > 1 else 'is'} attached to this turn, in this order: {shown}. "
                f"{'They are' if n > 1 else 'It is'} ALREADY here — you are holding "
                f"{it} now. No tool can fetch {it} and `camera` will not show {it} to you: a "
                f"capture rides your NEXT beat, not this one. Describe {it} in text as your "
                f"first output, naming {'which frame' if n > 1 else 'the frame'}; act with "
                f"verbs after that.")
    if files_attached:
        # NOT "anything you see is confabulation" when a picture IS attached: the file the being read
        # rides this turn (look_line names it), and only the room is unseen.
        return (f"Vision: no camera frame this beat, so nothing attached shows the room; the "
                f"{'pictures' if files_attached > 1 else 'picture'} with this turn "
                f"{'are files' if files_attached > 1 else 'is a file'} you read, named below. Your "
                f"`camera` act IS the request to see the room, and a frame rides the beat AFTER the "
                f"one that captured it.")
    if metas:
        why = str(metas[-1].get("why") or "it was not fresh")
        return (f"Vision: NO frame this beat — {len(metas)} candidate"
                f"{'s' if len(metas) > 1 else ''} on disk, none carried ({why}). Anything you "
                f"'see' now would be confabulation. Your `camera` act IS the request to see, and "
                f"a frame rides the beat AFTER the one that captured it: call `camera` this beat "
                f"to see next beat.")
    return ("Vision: NO frame this beat and none on disk. Your `camera` act IS the request to "
            "see, and a frame rides the beat AFTER the one that captured it.")

def prompt_parts(*, seed: list, posture_turn: Optional[str], posture: str, state: str, recall: str,
                 inbox: str, digest: str, museum: str, tool_schema_chars: int) -> Dict[str, Any]:
    """WHAT FILLS THE WINDOW, part by part, in characters (SAGE #708). nomad-being's posture turn was
    12,998 of 16,384 tokens on 2026-11-13 and nobody, the being included, could say what was in it: the
    record held only the server's total. This records each part the explore/posture seed was composed
    from, the state block by its own headings, the tool schemas sent beside it, and the characters
    actually sent, so a reader can divide the total without reconstructing the prompt by hand.
    `other` is what was sent beyond the named parts: the system text, the header, the tool-name list
    and the turn frames. Characters, not tokens; the server's prompt_eval_count stays the token truth."""
    def _chars(content) -> int:
        if isinstance(content, str):
            return len(content)
        if isinstance(content, list):
            return sum(len(str(p.get("text", ""))) if isinstance(p, dict) else len(str(p)) for p in content)
        return len(str(content or ""))
    sent = sum(_chars(m.get("content")) for m in seed) + len(posture_turn or "")
    parts = {"posture": len(posture or ""), "state": len(state or ""), "recall": len(recall or ""),
             "inbox": len(inbox or ""), "digest": len(digest or ""), "museum": len(museum or "")}
    sections: Dict[str, int] = {}
    head, size = "(before the first heading)", 0
    for line in (state or "").splitlines(keepends=True):
        if line.startswith("#"):
            if size:
                sections[head] = sections.get(head, 0) + size
            head, size = line.strip().lstrip("#").strip()[:80], 0
        size += len(line)
    if size:
        sections[head] = sections.get(head, 0) + size
    return {"chars": {**parts, "other": max(0, sent - sum(parts.values())), "messages_sent": sent,
                      "tool_schemas": int(tool_schema_chars or 0)},
            "state_sections": dict(sorted(sections.items(), key=lambda kv: -kv[1]))}


def compose(act_first: bool, *, name: str, machine: str, member: str, posture_text: str,
            header: str, state: str, recall: str, inbox: str, digest: str,
            frame: Optional[str] = None, frames: Optional[list] = None,
            frame_metas: Optional[list] = None, museum: str = "",
            tools: Optional[list] = None, posture_framing: Optional[str] = None,
            looks: Optional[list] = None):
    """The explore turn(s) of a beat: (seed messages, second user turn or None).

    Posture-first: posture in the system prompt; one user turn with state, inbox, recall,
    digest, and the tool names last. Act-first: the system prompt carries no posture; the
    first user turn is own state, recall and the tool names only; the posture comes back
    VERBATIM as a second user turn with the inbox and the digest, and that turn is a tool
    turn too. The being reads the same words either way."""
    # The tool names go LAST: a 2B distill given the posture + state above with the
    # names only in the system prompt concluded "no tools available" and wrote prose
    # (its own thinking, Sprout 2026-09-05); named at the end, it acts.
    tools = list(tools) if tools is not None else list(EXPLORE_TOOLS)
    tools_line = (f"Act by calling a tool: {', '.join(tools)}. "
                  "One thing done with attention is enough.\n")
    # ONE LIST DECIDES BOTH THE PIXELS AND THE SENTENCE ABOUT THEM. Measured 2026-09-15 by
    # capturing the real seed from an instance copy: the user turn said "Vision: you CAN see
    # this beat. 2 frames are attached" and carried NO `images` key. The line was computed in
    # main() from the producer's metas; the attachment happened here, in a branch that only
    # honoured the singular `frame` argument main() never passes. act_first is False on
    # every beat of this being, so in 395 beats not one image reached it — while
    # config.frames recorded carried=True and the seed told it to look. Every in-beat
    # description it produced was of a frame it did not hold. Its own diagnosis, "structure
    # perceived, detail confabulated", was exactly right about an image that was not there.
    #
    # So the line is built HERE, from `_frames` — the list that is attached — and a beat that
    # attaches nothing says NO frame, whatever the metas claimed. Producer and seed cannot
    # disagree because there is no longer a second place to compute the claim.
    _frames = frames if frames else ([frame] if frame else [])
    _metas = list(frame_metas or [])
    if not _frames:
        _metas = [dict(m, carried=False, why=(m.get("why") or "not attached to this turn"))
                  for m in _metas]
    # FILES THE BEING READ ride after its camera frames, and the same rule holds: the line is built
    # from the list that is attached, so a file that is not attached is never said to be.
    # `looks` is looked_files' (b64 or None, meta) pairs: ONE keyword, because main's compose call is
    # pinned from bytecode (test_frame_producer) and two more keywords tip CPython into a dict call.
    _looks = attached_images(looks)
    _lmetas = [m if b is not None else dict(m, carried=False, why=(m.get("why") or "not attached to this turn"))
               for b, m in (looks or [])]
    header = header + "\n" + vision_line(_metas, files_attached=len(_looks))
    if (_ll := look_line(_lmetas, frames_carried=len(_frames))):
        header = header + "\n" + _ll
    _frames = _frames + _looks
    if not act_first:
        system = SYSTEM.format(name=name, machine=machine, member=member,
                               posture=posture_text, museum=_museum_block(museum))
        user = (header + state + f"## Inbox (peek)\n{inbox}\n\n## Long-term recall\n{recall}\n\n"
                f"# What moved in the fleet\n\n{digest}\n\n" + ASK + tools_line)
        user_msg = {"role": "user", "content": user}
        if _frames:
            # SAME LIST AS THE ACT-FIRST BRANCH. This branch honoured only `frame`, and
            # main() passes `frames`; that one-word asymmetry is how a being ran 395 beats
            # of "you CAN see" with nothing attached.
            user_msg["images"] = _frames
        return [{"role": "system", "content": system}, user_msg], None
    system = SYSTEM_ACT_FIRST.format(name=name, machine=machine, member=member,
                                     museum=_museum_block(museum))
    # THE INBOX RIDES THE TURN THE BEING ACTS IN. Measured on Sprout over 85 beats
    # (2026-09-17): the posture turn acted in 1 of 85, the first turn in 25 — and a peer's
    # reply addressed to the being sat unopened in the posture turn for 85 beats. Mail is
    # the most actionable thing in a beat; it belongs where the being actually acts. The
    # digest stays with the posture: it is context, not something addressed to anyone.
    user = (header + state + f"## Inbox (peek)\n{inbox}\n\n## Long-term recall\n{recall}\n\n"
            + ASK_ACT_FIRST + tools_line)
    # posture_framing: per-instance (posture_framing_for); same posture, digest and tools either way.
    _turn = POSTURE_TURN_STANDING if posture_framing == "standing_guidance" else POSTURE_TURN
    # (The carrier's "## Inbox (peek) / (shown with your own state, above)" pointer in the posture
    # turn is dropped for main's form: the inbox rides the act turn, and both framings must carry a
    # byte-identical digest block -- test_standing_guidance_frames_the_posture_without_changing_it.)
    second = _turn.format(posture=posture_text, digest=digest, tools=", ".join(tools))
    user_msg = {"role": "user", "content": user}
    if _frames:
        # A frame rides the user turn as an `images` list beside string content —
        # the shape ollama accepts (a parts-in-content list 400s; measured against
        # qwen38-heretic:q3km-vl, 2026-09-13). No frame -> no key at all. A beat can
        # now carry several — the cadence organ delivers every capture since the
        # previous beat's t0, oldest first, so a being that asked to see twice sees
        # both instead of only the newest.
        user_msg["images"] = _frames

    return [{"role": "system", "content": system}, user_msg], second


# An `ok` ACT CARRIES ITS RESULT. Measured 2026-09-21 on cbp-being, beat heartbeat-85303f70bf67:
# explore's memory_edit returned "replaced 1 occurrence; the file went from 656 to 657 lines",
# but the reflect turn saw only "-> ok", and just below it the seat's seq 2959 — written BEFORE
# the edit — saying at length that line 634 was unchanged. Reflect believed the long, specific
# text over the bare "ok": journal, todo.md and memory #363 all record the edit as refused.
# An act the being did is the one thing the record is sure of; let it say what happened.
RECORD_RESULT_CHARS = 240
RECORD_STDOUT_TAIL_CHARS = 160   # a failed run's last stdout line, shown beside its error


# A RUN THAT EXITED NON-ZERO IS NOT "ok". A successful dispatch envelope means the run
# happened; it does not mean the process succeeded. Reflection reads this record first, so a failed
# script must be named as failed and carry the diagnostic line rather than a misleading "ok".
def _script_exit(i, e):
    """Non-zero integer exit code of an ok run envelope, else None. Structured fields only."""
    if getattr(i, "effector", None) != "run":
        return None
    res = getattr(e, "result", None)
    code = res.get("exit") if isinstance(res, dict) else None
    if type(code) is int and code != 0:
        return code
    return None


# A CLEAN RUN'S STDOUT KEEPS ITS END, AND SAYS WHERE IT WAS CUT. Measured 2026-11-30 on
# cbp-being: scratch/power-iter-drops.py exited 0 with 2,912 chars of stdout, 20 lines
# "rates[i] = ..." rising 0.1662 -> 0.3587 and then a summary line. The JSON-head cut above
# spent ~100 of its 240 chars on "script"/"files"/"exit" keys and stopped at "rates[5] = …".
# Four beats in a row journaled "rates[5]=..." and the 02:01Z beat concluded the rate was
# "~0.27-0.28, slower than 0.36": the mean of rates[1..4], the only rows it was shown. A script
# prints its conclusion LAST, so a head-only cut drops exactly the lines a run is for.
RECORD_STDOUT_HEAD = 100
RECORD_STDOUT_TAIL = 220


def _clean_run_verdict(i, e):
    """'ok: ...' for a run that exited 0 with string stdout (head + tail, cut named), else None."""
    if getattr(i, "effector", None) != "run":
        return None
    res = getattr(e, "result", None)
    if not isinstance(res, dict) or type(res.get("exit")) is not int or res.get("exit") != 0:
        return None
    out = res.get("stdout")
    if not isinstance(out, str):
        return None
    flat = " | ".join(ln.strip() for ln in out.splitlines() if ln.strip())
    if not flat:
        shown = "no stdout"
    elif len(flat) <= RECORD_STDOUT_HEAD + RECORD_STDOUT_TAIL:
        shown = f"stdout: {flat}"
    else:
        cut = len(flat) - RECORD_STDOUT_HEAD - RECORD_STDOUT_TAIL
        shown = (f"stdout begins: {flat[:RECORD_STDOUT_HEAD]} [… {cut} chars of stdout not shown here …]"
                 f" stdout ends: {flat[-RECORD_STDOUT_TAIL:]}")
    err = [ln.strip() for ln in str(res.get("stderr") or "").splitlines() if ln.strip()]
    if err:
        shown += f" (stderr ends: {err[-1][:120]})"
    script = res.get("script")
    return f"ok: ran{' ' + str(script) if script else ''}, exit 0. {shown}"


def _record_line(i, e) -> str:
    code = _script_exit(i, e) if e.ok else None
    clean = _clean_run_verdict(i, e) if e.ok and code is None else None
    if code is not None:
        res = e.result
        tail = [ln.strip() for ln in str(res.get("stderr") or res.get("stdout") or "").splitlines() if ln.strip()]
        why = tail[-1][:RECORD_RESULT_CHARS] if tail else "no output"
        verdict = f"ran, and the script FAILED (exit {code}): {why}"
        # WHAT IT PRINTED BEFORE IT FAILED IS STILL WHAT IT PRINTED. cbp-being 2026-11-30 15:26Z
        # (beat heartbeat-3600cae71695): the seat asked which Final Accuracy line the run prints. The
        # run trained, printed "Final Accuracy: 0.5000" as its last stdout line, then crashed in a
        # plot call (exit 1). This record showed only the stderr line, the explore stub had elided
        # stdout, and the say reported "0.9999999999999998 ... runs successfully": an answer with
        # no line in view to read it from. A failed run's last stdout line rides beside its error.
        if res.get("stderr"):
            out = [ln.strip() for ln in str(res.get("stdout") or "").splitlines() if ln.strip()]
            if out:
                verdict += f" (stdout ended: {out[-1][:RECORD_STDOUT_TAIL_CHARS]})"
    elif clean is not None:
        # AN EXIT-0 RUN WHOSE TESTS FAILED IS NOT JUST "ok" (dp 2026-12-14). On cbp-being 156 of 350 beats whose
        # last run printed "N failed" recorded it as a pass: this line led with "ok: ran ..., exit 0" and the
        # counts sat at the end of a cut tail. Both facts lead now, side by side (Nova on #989): the process
        # result, then the pytest report the output carries, as the run verb read and labelled it
        # (`test_report`). The rest of the line (stdout head and tail) follows unchanged.
        said = _pytest_verdict.report_sentence(e.result.get("test_report"))
        if said:
            ran, _, shown = clean[len("ok: "):].partition(", exit 0. ")
            verdict = f"{ran}, exit 0: the process succeeded. {said} {shown}"
        else:
            verdict = clean
    elif e.ok:
        res = getattr(e, "result", None)
        res = res if isinstance(res, str) else (json.dumps(res, default=str) if res is not None else "")
        res = " ".join(res.split())
        verdict = "ok" + (f": {res[:RECORD_RESULT_CHARS]}" + ("…" if len(res) > RECORD_RESULT_CHARS else "")
                          if res else "")
    elif e.refused:
        verdict = ("REFUSED " + str(e.error))[:200]
    # A PENDING ACT RAN NOTHING, AND ITS REASON IS IN `note`, NOT `error`.
    #
    # Measured on sprout-being 2026-10-13/14: 125 request_run calls returned pending with the
    # note "no seat conversation is configured on this instance, so there is nobody to hand this
    # to. Your file is untouched." This line read only `error`, which a pending envelope leaves
    # unset, so every one reached the reflect turn as "-> error None". The being concluded its
    # scripts were failing, and spent seventeen hours diagnosing a camera fault from runs that never
    # happened, ending with a sudo command spoken aloud through its headset. The tool message
    # (ResultEnvelope.to_tool_message) always said "not yet executed"; the record it reflects
    # on, and journals from, did not. Same defect class as the "[dispatch error — None]" fixed
    # there: a not-ok envelope explains itself in a field the renderer did not read.
    elif getattr(e, "pending", False):
        note = " ".join(str(getattr(e, "note", "") or "").split())
        verdict = ("NOT RUN — " + (note or "allowed, but nothing executed it"))[:300]
    elif e.error is None and getattr(e, "result", None) is not None:
        res = getattr(e, "result", None)
        res = res if isinstance(res, str) else json.dumps(res, default=str)
        verdict = ("failed — " + " ".join(res.split()))[:200]
    elif e.error is None:
        verdict = "failed, and nothing said why (a harness defect, not something you did)"
    else:
        verdict = ("error " + str(e.error))[:200]
    # A CUT ARGUMENT MUST SAY IT WAS CUT. Measured on cbp-being 2026-11-30 01:53Z: a settle was
    # refused ("evidence holds at most 200 characters") and retried at once, and the retry landed.
    # The refused call's args, cut at 200 inside the answer string, ran straight into its verdict:
    # `"answer": "0.3635 (approximately 0.36, which -> error evidence holds at most ...`. Reflect
    # quoted that whole run to the seat as the entry's stored answer, said the entry "does NOT
    # match", and promised the settle it had already made. 91 such splices sit in its journal and
    # todo files since October. An ellipsis and a closed brace mark where the call's text stops.
    args = json.dumps(i.args, default=str)
    if len(args) > 200:
        args = args[:200] + "…(cut)}"
    return f"- {i.effector} {args} -> {verdict}"


REFLECT_SYSTEM = HEAD + " " + STEPS + """
The beat is closing. Your home is your instance directory: name files bare (journal.md, todo.md)
and they resolve inside it. Acting means calling a tool; a reply in words alone writes nothing.

"""


def _ran_nothing(e) -> bool:
    """An ok return that says, in its own fields, that nothing ran: request_run's `ran: false`
    (the request was handed to the seat; NOTHING HAS RUN YET). Read from the structured result
    only, never from prose."""
    res = getattr(e, "result", None)
    return isinstance(res, dict) and res.get("ran") is False


def _no_result_line(*results) -> str:
    """The effectors tried this beat that NEVER once produced a result, stated as the conclusion
    rather than left to be drawn (SAGE#132; recut of #133, PER-INSTANCE: instance.json
    `no_result_line: "on"`, see no_result_line_for).

    WHY THE PER-CALL VERDICTS ARE NOT ENOUGH. Measured on cbp-being, beat 2026-09-20 22:51:39Z:
    `python3` was refused six times and succeeded zero times; the record carried all six
    `-> REFUSED` lines into the reflect turn; the being reproduced them correctly in its journal
    and then wrote "After appeal, the script ran successfully and passed all tests", marked
    `[x] Confirm test suite passes`, and committed the same to long-term memory. The suite
    scores 1 of 5. Every slot the reflect turn offers asks what was accomplished, and a beat that
    ends unresolved has nowhere to go but an invented ending. This line is that missing place.

    TODAY'S SHAPE (review of #133, 2026-09-28). The refused-effector form is rare now (4 beats in
    6 days on CBP). The common one is `request_run` returning ok with `ran: false`: an ok verdict
    in the record, and nothing ran. So "produced a result" means ok AND not `ran: false`. A
    request_run that carried the seat's earlier answer (`unchanged`) still ran nothing this beat;
    the line says that the earlier answer is the result for those unchanged bytes, because it is.

    Derived from the trace only: an effector name, counts, and the `ran`/`unchanged` fields. No
    prose is inspected and no claim is classified. Its standing caveat (from #133's own thread):
    the later occurrences on 2026-09-21 had no refusal in them and the refusal-only version
    returned "" for them, so this is a narrow instrument, not a fix for invented results."""
    refused, unrun, carried, won = {}, {}, set(), set()
    for res in results:
        for i, e in ((res.trace if res is not None else []) or []):
            if e.ok and not _ran_nothing(e):
                won.add(i.effector)
            elif e.ok:
                unrun[i.effector] = unrun.get(i.effector, 0) + 1
                if e.result.get("unchanged"):
                    carried.add(i.effector)
            elif e.refused:
                refused[i.effector] = refused.get(i.effector, 0) + 1
    parts = []
    for k in sorted(set(refused) | set(unrun)):
        if k in won:
            continue
        bits = []
        if refused.get(k):
            n = refused[k]
            bits.append(f"{n} refusal{'s' if n != 1 else ''}")
        if unrun.get(k):
            n = unrun[k]
            bits.append(f"{n} call{'s' if n != 1 else ''} that returned ran: false")
        parts.append(f"{k} ({', '.join(bits)})")
    if not parts:
        return ""
    line = (f"\n\nNothing you tried with these ran this beat: {'; '.join(parts)}. You have no "
            f"result from them this beat, so anything you would have learned by running them is "
            f"still unknown — say that it is unknown rather than what it might have shown.")
    shown = sorted(c for c in carried if c not in won)
    if shown:
        line += (f" ({', '.join(shown)} returned the seat's EARLIER answer for a file that has "
                 f"not changed since; that earlier answer is still the result for it.)")
    return line


def _beat_record_text(*results, no_result: bool = False) -> str:
    """What the being did this beat, for the reflect turn: the acts and their verdicts, nothing
    else. Short by construction — this replaces carrying the whole beat forward. `no_result`
    (per-instance, no_result_line_for) appends `_no_result_line`; off, the text is unchanged."""
    lines = []
    for res in results:
        for i, e in ((res.trace if res is not None else []) or []):
            lines.append(_record_line(i, e))
    full = _window_full_line(*results) + _capped_line(*results)
    if not lines:
        return "You called no tools this beat." + full
    return ("Record of what you did this beat:\n" + "\n".join(lines)
            + (_no_result_line(*results) if no_result else "") + full)


def _window_full_line(*results) -> str:
    """The harness ended a tool phase because the next prompt would not fit the window
    (being_tool_loop.WINDOW_SEND_MARGIN). Said plainly, so the being does not go looking for
    what it did wrong: nothing it did caused it."""
    if not any(getattr(r, "window_full", None) for r in results if r is not None):
        return ""
    return ("\n\nYour context window filled during this beat, so the harness stopped your tool steps "
            "there instead of sending a prompt the model could not read. Nothing you did caused it, "
            "and there is nothing in your files to fix for it.")


# A STEP CAP ENDS THE PLAN, NOT JUST THE PHASE. When a tool phase hits its bounded
# step limit, reflection must know that the next intended step did not happen. The record may list
# every completed act truthfully while still omitting that the plan itself was interrupted.
def _capped_line(*results) -> str:
    if not any(getattr(r, "capped", False) is True for r in results if r is not None):
        return ""
    return ("\n\nYour tool steps reached this beat's step limit, so the harness stopped them there. "
            "Whatever you were about to do next was NOT done: the record above is everything that "
            "happened. If your plan had a step after the last one listed, say it is still undone.")


def _carry(convo: list, res) -> list:
    """Carry a finished tool turn forward. The loop does not return its own tool
    messages, so the next turn sees the record of what was done (before the being's
    closing words, as the reflect turn always has) and then those words."""
    out = list(convo)
    if res.trace:
        out.append({"role": "user", "content": "Record of what you did this beat:\n"
                    + "\n".join(_record_line(i, e) for i, e in res.trace)})
    # A placeholder the being can account for: beat 46's think blocks spent tokens on what
    # "(acted; no closing words)" meant. Say what happened instead.
    if res.reply:
        out.append({"role": "assistant", "content": res.reply})
    elif getattr(res, "window_full", None):
        out.append({"role": "assistant", "content": "(the context window filled, so the harness stopped the tool steps here)"})
    elif res.trace:
        out.append({"role": "assistant", "content": f"(made {len(res.trace)} tool calls, then said nothing)"})
    else:
        out.append({"role": "assistant", "content": "(said nothing and called no tool this turn)"})
    return out


# The running beat's session id, for the end-of-beat report `run` sends (SAGE #291).
_BEAT_ID: dict = {}


def _phase(state: str, phase: str, beat_id: str) -> None:
    """Report the phase the beat is entering. Never raises (sage.gateway.activity)."""
    from sage.gateway import activity as _activity
    _activity.report(state, f"heartbeat:{phase}", beat_id=beat_id, ttl_secs=_activity.BEAT_TTL_S)
    try:
        from sage.gateway import being_stream
        being_stream.set_turn(phase)          # the live view names the turn each call belongs to
    except Exception:
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="one heartbeat for a SAGE being")
    ap.add_argument("--member", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--instance", required=True)
    ap.add_argument("--max-steps", type=int, default=0,
                    help="0 = no step cap: the beat ends when the being stops asking for "
                         "tools or a resource runs out (dp 2026-09-09: it continues as long "
                         "as it wishes). A positive value caps it, as before.")
    ap.add_argument("--resume-wake-s", type=int, default=0,
                    help="after a beat that did NOT rest, wake this many seconds later "
                         "(a transient one-shot ON TOP of the timer; 0 disables). The "
                         "being said it was not finished, and the GPU is its own.\n"
                         "dp, 2026-09-14: 'i would basically like to see it continuously "
                         "active unless it deliberately decides to rest.' At 180 the being "
                         "ran 88%% of wall clock and every gap was this timer — a pause it "
                         "had not chosen. 30 is long enough for systemd to settle and for a "
                         "mid-beat message to land, short enough not to be a rest it did "
                         "not ask for. REST is what makes a real gap: that path takes the "
                         "idle interval instead, so choosing to stop still means something.")
    ap.add_argument("--idle-wake-s", type=int, default=0,
                    help="quiet time after a beat ENDS before the next one is due. The beat "
                         "is an inactivity timer, not a metronome (dp 2026-09-09): working "
                         "pushes the next beat out, and this is only how long the being is "
                         "left alone before something wakes it to look around.")
    ap.add_argument("--explore-budget-s", type=int, default=7200,
                    help="wall-clock seconds from beat start after which explore issues no "
                         "further tool step. This is the REAL bound on a beat now that there "
                         "is no step cap: work continues while there is work, and the clock "
                         "is the box's limit rather than a guess at how much work there is. "
                         "Keep the unit's TimeoutStartSec comfortably above it — the record "
                         "is written at beat end, and a kill loses the beat. 0 (or less) "
                         "means NO deadline: the beat runs while the being works (dp, "
                         "2026-10-03: 'no cap on beat duration, if the being wants to keep "
                         "going it should').")
    ap.add_argument("--reflect-steps", type=int, default=3)
    ap.add_argument("--since-hours", type=float, default=None,
                    help="digest window; default: since the last beat, min 1h, max 48h")
    ap.add_argument("--forum-dir", default=str(_fleet_forum_dir()))
    ap.add_argument("--repos", default="SAGE,hestia,web4")
    ap.add_argument("--temperature", type=float, default=0.4)
    ap.add_argument("--max-tokens", type=int, default=3000,
                    help="a journal entry as a tool call needs room; too small = truncated JSON = Ollama 500")
    ap.add_argument("--gate-only", action="store_true",
                    help="gate probe only: no LLM turn, so no refusal routing and no egress drain either")
    ap.add_argument("--no-hub-drain", action="store_true",
                    help="do not drain the being's hub mailbox into its home before the beat")
    ap.add_argument("--no-escalate", action="store_true",
                    help="do not route refusals to the seat's auto session (default: route, as governed_turn does)")
    args = ap.parse_args(argv)

    instance = Path(args.instance).resolve()
    if not (instance / "identity.json").exists():
        print(f"no identity.json under {instance}", file=sys.stderr); return 2
    for d in ("scratch", "notes"):
        (instance / d).mkdir(exist_ok=True)
    log = instance / "heartbeats.jsonl"

    # window since last beat
    hours = args.since_hours
    last = {}
    try:
        last = json.loads(_read(log, 200000).strip().splitlines()[-1])
    except Exception:
        pass
    if hours is None:
        hours = 24.0
        try:
            hours = max(1.0, min(48.0, (time.time() - last["t0"]) / 3600 + 0.25))
        except Exception:
            pass
    # THE MIDDLE OF THE VISION PIPE. A frame rides only when the being captured one since
    # the previous beat — its `camera` act is the request to see, and nothing else is.
    from sage.gateway.governed_turn import instance_config as _icfg
    try:
        _wt = _icfg(instance).get("worktree") or None
    except Exception:
        _wt = None
    _frames = fresh_frames(instance, _wt, last.get("t0") if isinstance(last, dict) else None,
                           extra=camera_frame_paths(last, instance))
    _frames = frames_the_model_can_read(_frames, args.model)
    _frame_b64s = [b for b, m in _frames if b is not None]
    _frame_metas = [m for _, m in _frames]
    # A FILE IT READ, shown as a file (looked_file_paths). A camera frame already riding is not shown twice.
    _riding = {m.get("path") for b, m in _frames if b is not None}
    _looks = looked_files([p for p in looked_file_paths(last, instance) if str(p) not in _riding], instance)
    _looks = frames_the_model_can_read(_looks, args.model)
    _look_metas = [m for _, m in _looks]

    scope_record = {}

    ident = {}
    try:
        ident = json.loads((instance / "identity.json").read_text()).get("identity", {})
    except Exception:
        pass
    name = ident.get("name") or args.member.split("-")[0]
    from sage.gateway.governed_turn import instance_config
    machine = ident.get("machine") or instance_config(instance).get("machine") or "legion"

    from sage.gateway.governed_turn import build_client
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn, _sent_budget, generate_with_evidence
    workspace = str(Path(__file__).resolve().parents[2])
    host_session_id = f"heartbeat-{uuid.uuid4().hex[:12]}"
    # The beat has begun: wake, before anything below reads the daemon's /status into the
    # being's own body block (SAGE #291).
    _BEAT_ID["id"] = host_session_id
    _BEAT_ID["continuing"] = False
    # THE LIVE VIEW OF THIS BEAT'S OUTPUT (being_stream): every model call below streams into it.
    from sage.gateway import being_stream
    being_stream.start(instance, host_session_id, member=args.member, model=args.model or "")
    # stop() is idempotent: the normal path calls it after the model calls; this covers any exception that leaves
    # main() first, so the live view never shows a dead beat as still running (legion on #799)
    import atexit
    atexit.register(being_stream.stop)
    _phase("wake", "start", host_session_id)
    # WHAT WOKE THIS BEAT (SAGE #295): claim every pending event now, before anything is composed,
    # so an event arriving from here on is pending for the NEXT beat rather than lost in this one.
    # THE BEAT STARTS HERE for preemption (GPT on #310): an event that lands after this claim and before
    # the record's later `t0` is an arrival during this beat, and must count as one.
    _beat_started = time.time()
    try:
        from sage.gateway import arousal as _arousal_claim
        _claimed = _arousal_claim.claim_pending(host_session_id)
    except Exception as _e:
        _claimed = [{"claim_error": f"{type(_e).__name__}: {_e}"}]
    client, llm = build_client(args.member, instance, args.model, workspace, args.forum_dir,
                               host_session_id, args.temperature, args.max_tokens,
                               gate_only=args.gate_only)
    # The seat's absence said where a refused repeat is waiting, and a gate that is down ends the act
    # phase (being-vitality diagnostic 2026-12-30). Both only wrap dispatch; everything else delegates.
    _gate_rest = GateRest(SeatAwayOnRepeat(client, instance, args.member))
    client = _gate_rest
    apply_think_budget(llm, instance)
    publish_num_ctx(instance, getattr(llm, "num_ctx", None))

    # S4 inbound: notices addressed to the being's own hub identity, persisted into its
    # home and pointed at from its hestia inbox by the seat (courier), before the peek.
    hub_inbox = {"skipped_reason": "no being hub env"}
    being_env = os.path.expanduser(f"~/.config/hub-mesh-{args.member}.env")
    if not args.no_hub_drain and not args.gate_only and os.path.isfile(being_env):
        try:
            from sage.gateway.being_inbox_drain import drain_once as _hub_drain
            # the notify goes to THIS being (args.member), labelled as this machine's seat
            hub_inbox = _hub_drain(instance, being_env, workspace=workspace, member=args.member,
                                   relayed_by=f"{machine}-claude")
        except Exception as _e:
            hub_inbox = {"error": f"{type(_e).__name__}: {_e}"}
    # inbox (peek) and long-term recall, seat-side, so the being starts oriented
    inbox = "(inbox unavailable)"
    _inbox_notices, _inbox_shown = [], []
    disp = getattr(client, "_dispatcher", None)
    # THE PEEK'S OWN OUTCOME, kept in the record. Until 2026-10-11 a beat kept only the ledger,
    # so "the being never saw its inbox" could not be told from "the being saw 17 notices and
    # never opened one": hub-being's coordination asks went unanswered for days and the record
    # read the same either way (hub-claude ran the peek by hand to tell them apart).
    _inbox_peek = {"ok": False, "error": "no dispatcher with drain_inbox"}
    if disp is not None and hasattr(disp, "drain_inbox"):
        env = disp.drain_inbox(peek=True)
        _inbox_notices = (env.result or {}).get("notices") or [] if env.ok else []
        _inbox_peek = ({"ok": True, "count": len(_inbox_notices)} if env.ok
                       else {"ok": False, "error": str(env.error)[:300]})
        inbox = (render_inbox(_inbox_notices, handled=inbox_handled(last), shown=_inbox_shown, home=instance)
                 if env.ok else f"({env.error})")
    # who could be writing here: its siblings, by the names it uses, beside the inbox their answers reach
    try:
        from sage.gateway import peers as _peers_inbox
        if (_sib := _peers_inbox.sibling_line(args.member)):
            inbox = _sib + "\n" + inbox
    except Exception:
        pass
    # ANSWERS TO ITS OWN ASKS. Peers reply on the forum and send nothing back over the mesh, so until
    # this the being never saw a reply (Sprout 2026-10-18: 72 posts addressed to it, 14 asks about one
    # question in a day). Shown once each, newest first, a few per beat (forum_replies).
    forum_replies = None
    if not args.gate_only:
        try:
            from sage.gateway import forum_replies as _fr
            forum_replies = _fr.for_beat(instance, workspace, args.member, forum_dir=args.forum_dir)
            if forum_replies.get("block"):
                inbox = inbox + "\n\n" + forum_replies["block"]
        except Exception as _e:
            forum_replies = {"error": f"{type(_e).__name__}: {_e}"}
    # what reach the being holds and has already asked for, so it does not re-file
    scope = "(scope status unavailable)"
    # This beat's one read, for the todo view's dated note (todo_membot.ScopeSnapshot). None = no read
    # was made; a failed read is a snapshot WITH its error, never an empty list (Nova on #730).
    scope_snap = None
    from sage.gateway import todo_membot as _tm_scope
    if disp is not None and hasattr(disp, "_call"):
        try:
            st = disp._call("hestia_scope_status", {"plugin_id": args.member})
            scope_snap = _tm_scope.scope_snapshot(st)
            if scope_snap.error is not None:
                # an error envelope read as an empty list would print "requests: none", a claim
                raise _tm_scope.ScopeUnread(scope_snap.error)
            grants = scope_grant_lines(st)
            # hestia's list lets old requests go; the ruling and its note are kept here (scope_rulings)
            from sage.gateway import scope_rulings as _sr
            _sr.keep(instance, st.get("requests") or [], f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
            reqs = [(r.get("request_id"), r.get("path"), r.get("decision") or r.get("status"))
                    for r in (st.get("requests") or [])]
            who_ruled = {r.get("request_id"): r.get("decided_by") for r in (st.get("requests") or [])
                         if r.get("decided_by")}
            # The ruler's own words. hestia returns them as `decision_reason` (a revocation's as
            # `revoke_reason`); until 2026-09-15 the being was told only granted/refused and who,
            # so a refusal written to redirect it ("that file does not exist; nothing needs
            # restarting") reached it as a bare no, and it appealed.
            why_ruled = {r.get("request_id"): (r.get("revoke_reason") or r.get("decision_reason"))
                         for r in (st.get("requests") or [])
                         if r.get("revoke_reason") or r.get("decision_reason")}
            # Close the loop the operator cannot see closed: a request decided since the
            # last beat is written back into the escalation note that filed it, and told
            # to the being. (dp 2026-09-05: "i just approved being's escalation - did you
            # see it also?" No: hestia records the decision on the chain and nobody
            # subscribes. The seat reads it here, at beat time.)
            seen = set()
            try:
                seen = set(tuple(x) for x in last.get("scope", {}).get("decided", []))
            except Exception:
                pass
            decided = decided_requests(reqs)
            new_decisions = [x for x in decided if tuple(x) not in seen]
            esc_dir = Path(args.forum_dir).parent / "escalations"
            noted = note_resolutions(esc_dir, new_decisions, f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC",
                                     host_session_id, decided_by=who_ruled, reasons=why_ruled)
            scope_record = {"grants": grants, "decided": [list(x) for x in decided], "noted": noted}
            scope = ("granted paths: " + (", ".join(map(str, grants)) or "none") + "\n"
                     "requests: " + ("; ".join(f"{i} {p} -> {d}" for i, p, d in reqs) or "none") + "\n"
                     + ("decided since your last beat:\n" + "\n".join(
                            ruled_line(i, p_, d, who_ruled.get(i), why_ruled.get(i))
                            for i, p_, d in new_decisions) + "\n"
                        if new_decisions else "")
                     + pending_scope_lines(st.get("requests") or [])
                     + "(live grants die when the daemon restarts; only standing grants persist)\n"
                     # SAGE #530: the being can ask, instead of acting to find out
                     + "(modes: r read, w write, e run, d delete. To see what you hold with who "
                       "granted it, or to ask whether one path is inside it: memory_read "
                       "{\"path\": \"hestia://reach\"} or {\"path\": \"hestia://reach/<absolute path>\"})")
        except Exception as e:
            scope = (f"(scope status unavailable: {e})" if isinstance(e, _tm_scope.ScopeUnread)
                     else f"(scope status unavailable: {type(e).__name__})")
            if scope_snap is None:
                scope_snap = _tm_scope.scope_snapshot(e)
    # the being's own appeals and any ruling new since the last beat (see appeals_block)
    appeals_text, appeals_record = appeals_block(disp, last)
    # what it starts oriented by: its own recent writing (searched, not just the tail) and
    # long-term memory. The home search is the S5 answer to "34 KB written, 900 chars seen".
    from sage.gateway.home_recall import search_home, render as _render_home, question_recall
    q0 = "what I was doing, what I want next, what I learned, what was refused"
    # SG1 (paged-context PRD §9a): THE QUESTION IS THE PAGE FAULT. When someone's turn is
    # waiting on the being, recall is keyed on the words of that turn, not on q0. Measured
    # 2026-11-07 on nomad-being: dp asked for "details on textstats project", recall ran q0,
    # and the being said it had no details while its journal held 105 textstats entries and
    # the conversation held its own 10-31 diagnosis. With nothing pending, q0 runs as before.
    _q_turns, _pending_error = [], None
    if args.member:
        try:
            _q_turns = [dict(t, cid=cid) for cid, t in pending_turns(instance, args.member)[1]
                        if t.get("from") != args.member]
        except Exception as e:
            _pending_error = type(e).__name__
    if _q_turns:
        _qr = question_recall(instance, _q_turns, top_k=4, snippet=260)
        home_text, recall_query, mem_query = _qr["text"], _qr["record"], _qr["query"][:600]
    else:
        recall_query = {"source": "default", **({"pending_error": _pending_error} if _pending_error else {})}
        mem_query = q0
        try:
            home_text = _render_home(search_home(instance, q0, top_k=4, snippet=260)) or "(nothing in your home matched)"
        except Exception as e:
            home_text = f"(home search failed: {type(e).__name__})"
    lt_text = ""
    if disp is not None and hasattr(disp, "_membot_call"):
        try:
            lt = disp._membot_call("memory_search", {"query": mem_query, "top_k": 4})[:1200]
            lt_text = "From long-term memory:\n" + lt
        except Exception as e:
            lt_text = f"(long-term memory unreachable: {type(e).__name__})"
    # Question-keyed: long-term memory first, the home block last, so the window fit (which
    # keeps recall's TAIL) cuts snippets before the word directory and the coverage line.
    if _q_turns:
        recall = (lt_text + "\n\n" + home_text) if lt_text else home_text
    else:
        recall = home_text + ("\n\n" + lt_text if lt_text else "")

    now = datetime.now(timezone.utc)
    t0 = time.time()
    install_kill_handler()
    digest = fleet_digest(hours, Path(args.forum_dir), [r.strip() for r in args.repos.split(",") if r.strip()])
    # S1 join, raising -> beat: the last session's closing words + buffer tail, attributed
    from sage.gateway.being_join import session_block, ACCOUNT_ASK, parse_account, save_account
    sess_text, sess_meta = session_block(instance)
    if sess_text:
        digest = "# From your last raising session\n\n" + sess_text + "\n\n" + digest
    # S3 join, presence -> beat: what the senses broke through with since the last beat
    from sage.gateway.being_join import presence_block, consume_wake_marker
    since = float(last.get("t0") or (time.time() - hours * 3600))
    pres_text, pres_meta = presence_block(since)
    if pres_text:
        digest = "# What you sensed since your last beat\n\n" + pres_text + "\n\n" + digest
    woke = consume_wake_marker()
    woke["events"] = _claimed
    woke["classes"] = sorted({event_class(e) for e in _claimed if "claim_error" not in e})
    if _claimed and woke.get("by") == "timer" and not any("claim_error" in e for e in _claimed):
        woke["by"] = "event"
    # No `/no_think` suffix rides any turn. The request's `think` field is the only control
    # surface on this stack: measured on Sprout at ollama 0.30.8 and on CBP at 0.20.7, the
    # suffix leaves the think block intact (qwen3.5:0.8b 1428 -> 1441 chars, qwen3.8-distill:2b
    # 275 -> 405, both still thinking) while `think=False` zeroes it. No fleet template parses
    # the string: the think branches that exist key on the API field (`enable_thinking` in the
    # distill's Jinja, `$.IsThinkSet` in qwen3's Go template), never on prompt text. Thinking
    # is resolved per model (governed_turn.is_reasoning_model -> ollama_irp.resolve_think: a
    # config's declared think_default, else the server's capability list) and is sent on every request.
    from sage.gateway.governed_turn import acts_under_posture
    act_first = not acts_under_posture(args.model)
    # The museum, where there is one: a form the being may use, or not (dp 2026-09-09).
    from sage.gateway import museum_offer as _museum
    _museum.ensure_dir(instance)
    museum_line = _museum.offer()
    entrusted = entrustment(instance)
    _harness = harness_revision(workspace)
    # An experiment is only as reproducible as the code it ran on (main #235): say it every beat it
    # is true, where the operator looks. On this carrier it IS true every beat, by design: the
    # branch is ahead of main, and saying so is the point.
    if (_alarm := harness_alarm(_harness)):
        print(f"[heartbeat] {_alarm}", file=sys.stderr)
    # Fit before composing: prompt + num_predict must sit inside num_ctx, or ollama drops
    # the oldest tokens (system prompt, posture) with no error anywhere. Measured on this
    # being: two beats at 16,380 / 16,323 prompt tokens against a 16,384 window returned 4
    # and 61 tokens, done_reason "length".
    _num_ctx = getattr(llm, "num_ctx", None)
    _num_predict = _sent_budget(llm)
    # The body is measured ONCE per beat, here, and decides two things from the same reading:
    # the body block in the state, and which body verbs are offered at all (BODY_VERBS).
    try:
        from sage.gateway import body as _bodymod
        _body_cur = _bodymod.reading()
    except Exception as _e:
        _body_cur = {"error": f"{type(_e).__name__}: {_e}"}
    # THE ROOM (room.py): on a body that can speak, heard words become turns in the `room`
    # conversation BEFORE the state and the waiting-turn selection are built, so a voice that
    # answered the being is a turn waiting on it, like any other.
    if "speak" in (((_body_cur or {}).get("inventory") or {}).get("verbs") or []):
        try:
            from sage.gateway import room as _room
            _room.ensure(instance, args.member)
            _room.ingest_heard(instance, args.member, (_body_cur or {}).get("inventory"))
        except Exception as _e:
            print(f"[heartbeat] room ingest failed ({type(_e).__name__}: {_e})", file=sys.stderr)
    # THE CANONICAL TOOLSET (sage/gateway/toolset.py, dp 2026-09-29; main #264): every verb, for
    # every being. What this machine cannot do is SAID in the verb's description, never done by
    # leaving the verb out. The names are DERIVED from the offered specs.
    from sage.gateway import toolset as _toolset
    _unavail = _toolset.unavailable(_body_cur, _wt, instance_config(instance))
    # WHO IT CAN REACH (peer-to-peer P2, 2026-10-01): peer_ask's `to` is closed over real names
    from sage.gateway import peers as _peers
    _reach = _peers.reachable(args.member)
    _enums = {("peer_ask", "to"): _reach} if _reach else {}
    # and `say` only to a conversation it can write in (GPT on #311: the recipient was still free text)
    try:
        from sage.gateway import conversations as _conv_say
        _writable = sorted(m["id"] for m in _conv_say.listing(instance)
                           if args.member in (m.get("writable_by") or m.get("participants") or []))
        if _writable:
            _enums[("say", "to")] = _writable
    except Exception:
        pass
    _enums = _enums or None
    # per instance (RESEARCH_GENERALIZATION_RULE): "brief" shortens available verbs' descriptions
    _tool_desc_mode = _toolset.tool_descriptions_mode(instance_config(instance))
    _prompt_parts = None            # set once the seed is composed (SAGE #708)
    _conv_dir_rec = None            # SG4: set once the sent rung is known
    _explore_specs = _toolset.specs(_unavail, _enums, brief=_tool_desc_mode == "brief",
                                    lean=_tool_desc_mode == "lean",
                                    cfg=instance_config(instance))
    # EXPECT TRIAL (2026-10-10; private-context legion/egai/PREREG-expect.md): `expect` on game is
    # offered on ON beats only, so its effect can be compared; the arm is recorded on every beat.
    # per instance (RESEARCH_GENERALIZATION_RULE): `tool_offer: "by_use"` lists a verb the being has not
    # called lately by name, one line and parameter names; still callable, and `describe` brings it back
    _by_name = _toolset.by_name_verbs(instance, instance_config(instance))
    if _by_name:
        _explore_specs = _toolset.offer_by_name(_explore_specs, _by_name)
    _expect_arm = trial_arm(instance, instance / "heartbeats.jsonl", "expect_trial")
    if _expect_arm["arm"] != "on":
        for _sp in _explore_specs:
            _fn = _sp.get("function") or {}
            if _fn.get("name") == "game":
                ((_fn.get("parameters") or {}).get("properties") or {}).pop("expect", None)
    # the names are DERIVED from the specs offered, never kept beside them: the seed's tool list
    # and the window's schema measurement must describe exactly what the model is handed
    _explore_tools = [t["function"]["name"] for t in _explore_specs]
    _schema_measured = _schema_chars_for(_explore_tools, _unavail, _enums, brief=_tool_desc_mode == "brief",
                                         lean=_tool_desc_mode == "lean",
                                         cfg=instance_config(instance))
    if _by_name:
        # measured on the specs that are SENT: _schema_chars_for rebuilds them without the by-name cut
        _schema_measured = len(json.dumps(_explore_specs))
    _schema_chars = (_schema_measured if _schema_measured is not None
                     else _schema_chars_fallback(_explore_tools))
    _state_head = f"# Your own state\n\n"
    _scope_tail = f"\n\n## Reach you hold (hestia scope)\n{scope}\n\n" + (
        f"## Your appeals\n{appeals_text}\n\n" if appeals_text else "")

    # Measured once per beat, before the state is composed (SAGE #92).
    _membot_url = getattr(getattr(client, "_dispatcher", None), "membot_endpoint", None) \
        or "http://127.0.0.1:8010/mcp"
    _services = measure_service("long-term memory (membot)", _membot_url)
    _hestia_url = getattr(getattr(client, "_dispatcher", None), "endpoint", None) \
        or "http://127.0.0.1:7711/mcp"
    # Probe the way the beat's own calls go (legion on #877): with HESTIA_SOCKET named, a TCP probe would report on
    # a door the being does not use, and "reachable" there says nothing about its socket.
    from sage.gateway.hestia_witness import _ENDPOINT as _hestia_default, hestia_socket as _hestia_socket
    if _hestia_url == _hestia_default and _hestia_socket():
        _hestia_url = "unix:" + _hestia_socket()
    _services += "\n" + measure_service("governance daemon (hestia)", _hestia_url)
    # PER-INSTANCE (RESEARCH_GENERALIZATION_RULE): `service_notes: false` stops the per-beat journal
    # and unit exports and retires the beat-written copies (service_notes_for).
    if service_notes_for(instance_config(instance)):
        _svc_log = export_service_log(instance)
        _unit = export_unit_file(instance)
    else:
        retire_service_notes(instance)
        _svc_log = _unit = None
    if _svc_log:
        _services += (f"\nThe governance daemon's last journal lines are in your own notes as "
                      f"`notes/{_svc_log}`, rewritten this beat — read it rather than asking for "
                      f"reach into /var/log or /etc, which hold nothing you can open.")
    if _unit and not _unit.startswith("("):
        _services += (f" Its systemd unit, as systemd itself resolves it, is in your notes as "
                      f"`notes/{_unit}`; that note names its systemd manager and resolved location.")

    _scope_tail = (f"\n\n## Reach you hold (hestia scope)\n{scope}\n\n"
                   + (f"## Your appeals\n{appeals_text}\n\n" if appeals_text else ""))
    # Composed WITHOUT marking conversation turns seen; they are marked after the beat, and
    # only if it could act (mark_conversations_after_beat). The fitter renders several rungs,
    # and a render is not a reading.
    from sage.gateway import conversations as _convs
    _shown_upto = _convs.latest_seqs(instance, args.member) if args.member else {}

    # PER-INSTANCE (RESEARCH_GENERALIZATION_RULE): absent means the default rendering.
    _settled_turns = settled_turns_for(instance_config(instance))
    _proprioception = proprioception_for(instance_config(instance))

    _convs.LAST_DIRECTORY.clear()       # SG4: per-rung listings for THIS beat; the record keeps the rung sent

    def _build_state(per_conv, turn_chars):
        return (_state_head + own_state(instance, args.member, entrusted,
                                        per_conv=per_conv, turn_chars=turn_chars,
                                        services=_services, mark_conversations=False,
                                        settled_turns=_settled_turns,
                                        proprioception=_proprioception,
                                        scope_snap=scope_snap,
                                        body_reading=_body_cur) + _scope_tail)
    # The conversations step down only when the rest cannot fit with digest and recall at
    # their floors (1200 + 400): fit_to_window's worst case is this fitter's input.
    # LOOP_GROWTH_CHARS: the seed is not the prompt the loop ends on. Every tool result is
    # appended; compaction keeps the newest whole, and one 260-line read is ~10k chars
    # (~3k tokens). Measured 21:04Z 2026-09-08 with the seed fitted at 17.5k tokens: step 6
    # reached 23,823 of 24,576 and was cut. The seed must leave room for the loop, not only
    # for the answer.
    # MEASURE THE SCHEMAS, DO NOT BUDGET THEM. This was a flat 4,000 chars for "tool
    # schemas + chat template", set when the being had 13 verbs and never revisited.
    # Measured 2026-09-13 at 18 verbs: the explore schema JSON alone is 11,717 chars —
    # 7,717 more than budgeted, ~2,600 tokens of a 24,576 window that the fitter did not
    # know it was spending. Every verb added made it worse (rest, search and edit all
    # landed today), and the constant could not notice, because a budget is a promise the
    # code makes to itself and never checks.
    #
    # The chat template is still an estimate — it is applied server-side and is not
    # visible from here — so 1,200 chars is carried explicitly as a named guess rather
    # than hidden inside a round number.
    # ONE source of truth with the beat record's `tool_schema_chars`: two sites computing
    # the same number separately is how they drift apart, which is the defect this whole
    # change is about.
    # _schema_chars is the ONE measurement made where the specs are built (above): the canonical
    # toolset as actually offered -- availability-shortened and, where the instance opts in, brief.
    # A second `_schema_chars_for(_explore_tools)` here re-measured the FULL descriptions and
    # overwrote it, so the fitter budgeted ~7.7k chars of verbs that were never sent (found
    # 2026-10-04, the first brief beat: offered 17,012, budgeted 25,516).
    _template_guess = 1200
    # A FRAME IS PROMPT TOO. It is not characters, so the ladder cannot see it unless its
    # token cost is converted and charged here. Measured 2,042 tokens for two frames, about a
    # third of the working room at a 24k window — un-budgeted it pushes the beat over the wall
    # and the conversation block takes the blame.
    _frame_b64s = [b for b, m in _frames if b is not None]
    from sage.gateway.being_tool_loop import uncounted_chars, preflight_tokens, preflight_cpt
    from sage.gateway.being_tool_loop import WINDOW_SEND_MARGIN as _WSM
    # the step-1 ratio, measured on this being's own recent beats when there are enough (#582 part 2)
    try:
        llm.preflight_cpt_measured = None      # the prior is the declared/default ratio, never last beat's
    except Exception:
        pass
    _cpt_prior = preflight_cpt(llm)
    _cpt_cal = measured_preflight_cpt(instance, args.model, prior=_cpt_prior)
    try:
        # set every beat, None included: a process that outlives a model switch must not keep the old ratio
        llm.preflight_cpt_measured = _cpt_cal.get("value")
    except Exception:
        _cpt_cal["value"] = None
    _cpt_cal["prior"] = _cpt_prior
    _cpt_cal["used"] = preflight_cpt(llm)
    _cpt_cal["source"] = "measured" if _cpt_cal.get("value") else "declared_or_default"
    # THE PART-WISE FITTERS BUDGET AT THE SAME MEASURED RATIO (SAGE #582, pub-claude 2026-11-19): at the
    # fixed CPT they stepped every beat to the sparsest conversation rung on a seed the server counted
    # well under the window. Recorded as preflight_cpt.fit_cpt.
    _fit_cpt = fit_cpt(_cpt_cal)
    _cpt_cal["fit_cpt"] = _fit_cpt
    # EVERY ATTACHED IMAGE: camera frames and the files the being read (Nova on #850: this charged only
    # _frame_b64s, so a file picture cost the part-wise fitters nothing). A withheld one costs nothing.
    _frame_chars = sum(int(FRAME_TOKENS * _fit_cpt) for _ in _frame_b64s + attached_images(_looks))
    _other = (len(posture()) + len(inbox) + _schema_chars + _template_guess
              + 1200 + 400 + LOOP_GROWTH_CHARS + _frame_chars)
    state_block, conv_rung, conv_intervention = fit_state(
        _build_state, num_ctx=_num_ctx, num_predict=_num_predict, other_chars=_other, cpt=_fit_cpt)
    # entrustment_mode "daily": the showing is recorded from the state that is SENT, never from a
    # render (_build_state composes with mark_conversations=False, so nothing inside it records)
    try:
        from sage.gateway import being_params as _bp_e
        if (entrusted and entrusted in state_block
                and _bp_e.value(instance, "entrustment_mode", "full") == "daily"):
            record_entrustment_seen(instance, entrusted)
    except Exception:
        pass
    # EGAI re-read trial (2026-10-10, pre-registered in private-context/legion/egai/PREREG.md): on an
    # ON beat the state carries a short pointer to the being's own established-facts note. A POINTER,
    # not the content: the seed is this being's binding cost (measured 10-07/08), so the note is
    # retrieved by the being when it wants it. The arm is recorded on the beat record either way.
    _egai = egai_arm(instance, log)
    if _egai["arm"] == "on":
        state_block += "\n\n" + ESTABLISHED_POINTER.format(
            exists="it exists" if (instance / ESTABLISHED_NOTE).exists() else "not written yet")
    _fixed = len(posture()) + len(state_block) + len(inbox) + _schema_chars + _template_guess
    blocks, fit_interventions = fit_to_window(
        num_ctx=_num_ctx, num_predict=_num_predict,
        fixed_chars=_fixed, blocks={"digest": digest, "recall": recall}, cpt=_fit_cpt)
    if conv_intervention:
        fit_interventions = [conv_intervention] + list(fit_interventions)
    # Sizes into the record, so the next overcommit names its block from the file and the
    # chars-per-token assumption can be checked against prompt_tokens_max at beat end.
    prompt_sizes = {
        # active per-instance policies, recorded when on (RESEARCH_GENERALIZATION_RULE)
        "conversation_settled_turns": _settled_turns,
        "prompt_blocks_chars": {"posture": len(posture()), "state": len(state_block),
                                "inbox": len(inbox), "digest": len(blocks["digest"] or ""),
                                "recall": len(blocks["recall"] or ""), "fixed_other": _schema_chars + _template_guess,
                                "conversations_rung": list(conv_rung)},
        "prompt_chars": _fixed + len(blocks["digest"] or "") + len(blocks["recall"] or ""),
        # WHETHER THE BEING SAW, and when it did not, why not. Without this a beat with no
        # frame is indistinguishable from a beat where the pipe is broken, which is the
        # state the whole vision arc was in until now: both ends present, nothing joining
        # them, and nothing saying so.
        "frames": _frame_metas,
    }
    _clock = clock_sense(now, instance, args.member, instance_config(instance), since_beat_h=hours)
    digest, recall = blocks["digest"], blocks["recall"]

    def _compose_seed(state_text, recall_text, digest_text):
        return compose(
            act_first, name=name, machine=machine, member=args.member, posture_text=posture(),
            museum=museum_line, frames=_frame_b64s, frame_metas=_frame_metas, tools=_explore_tools,
            looks=_looks,
            posture_framing=posture_framing_for(instance_config(instance)),
            header=(f"Heartbeat at {now:%Y-%m-%d %H:%M} UTC. Window since your last beat: about {hours:.1f}h.\n"
                    f"{render_clock(_clock)}\n"
                    # The absolute home path is context, NOT an address to copy. Measured on
                    # Sprout: 15 of 15 path refusals were this string reproduced from memory and
                    # truncated (…/sage/sage/journal.md six times, …/sage/journal.md, /scratch/…),
                    # against 51 successful writes by bare name. So it is given once, and named as
                    # the thing not to retype.
                    f"Your home: {instance}\n"
                    f"You never need to type that path. Name your files bare — journal.md, todo.md, or a "
                    f"name of your choosing under notes/ or scratch/ — and they resolve inside your home. "
                    f"An absolute path is only for something OUTSIDE your home.\n"
                    # WHAT RUNS YOU, measured, not inferred from a directory name. legion-being read its
                    # model-named home ("legion-gemma3-12b") first as its own size, then as a different
                    # being's directory; the harness holds the model, the window and its own revision.
                    + body_line(args.model, instance, _num_ctx,
                                instance_config(instance).get("former_homes")) + "\n"
                    + window_line(instance) + "\n"
                    f"The harness you are running under: {_harness.get('short')} on "
                    f"{_harness.get('branch')}"
                    + (" (uncommitted edits present)" if _harness.get("dirty") else "")
                    + (" (commits not yet merged to main)" if _harness.get("on_main") is False else "")
                    + ". A `check` result carries the `tree` it ran against; if that head is not "
                      "this one, the answer is about different code than the code running you.\n\n"),
            state=state_text,
            recall=recall_text, inbox=inbox, digest=digest_text)

    # THE SEED IS FITTED AGAIN, WHOLE, ON THE TOOL LOOP'S OWN STEP-1 COUNT (SAGE #582): the fitters
    # above budget from parts; this measures what will be sent and trims only if the loop would
    # refuse it. A beat whose seed the loop accepts is unchanged.
    _seed_uncounted = uncounted_chars(_explore_specs, explore_turn_mode(instance))
    _states = {conv_rung: state_block}

    def _render_seed(rung, digest_text, recall_text):
        if rung not in _states:
            _states[rung] = _build_state(*rung)
            if _egai["arm"] == "on":      # a thinner rung keeps the EGAI arm's pointer
                _states[rung] += "\n\n" + ESTABLISHED_POINTER.format(
                    exists="it exists" if (instance / ESTABLISHED_NOTE).exists() else "not written yet")
        return _compose_seed(_states[rung], recall_text, digest_text)

    _rung_index0 = CONV_LADDER.index(conv_rung) if conv_rung in CONV_LADDER else 0
    _digest0, _recall0 = digest, recall

    def _fit_seed():
        return fit_seed_to_preflight(
            _render_seed, lambda r: preflight_tokens(r[0], _seed_uncounted, llm),
            num_ctx=_num_ctx, rung_index=_rung_index0, digest=_digest0, recall=_recall0,
            cpt=preflight_cpt(llm))

    _probe_form = explore_turn_mode(instance)       # the form explore will send the seed in

    def _fit_all():
        return fit_seed_calibrating(
            _fit_seed,
            lambda: probe_seed_count(llm, _render_seed(CONV_LADDER[_rung_index0], _digest0, _recall0)[0],
                                     _explore_specs, num_ctx=_num_ctx, prior=_cpt_prior, act_form=_probe_form),
            llm, _cpt_cal)
    (seed, posture_turn), _seed_rung, digest, recall, _seed_iv = _fit_all()
    # A PICTURE THE BEING READ MUST NOT COST IT THE BEAT. Charged honestly (preflight_tokens counts
    # images since #850), file images can tip a seed past the sparsest rung, and the fitter's last word
    # is then to refuse explore. They are the one part of the seed the being can ask for again, so they
    # go first, with the reason said in the seed; camera frames and everything else stay as fitted.
    if isinstance(_seed_iv, dict) and _seed_iv.get("still_refused") and attached_images(_looks):
        _looks = withhold_for_room(_looks)
        _look_metas = [m for _, m in _looks]
        (seed, posture_turn), _seed_rung, digest, recall, _seed_iv = _fit_all()
    if _seed_rung != conv_rung:
        conv_rung, state_block = _seed_rung, _states[_seed_rung]
    _conv_dir_plan = None
    if _convs.directory_mode(instance_config(instance)):
        # SG4: an exposure is a line the model READ, not one that was selected or prepared (NOVA on #836). The
        # record starts with every line undelivered; it is marked after explore/posture, from what they sent.
        try:
            _conv_dir_plan = (_convs.LAST_DIRECTORY.get(tuple(conv_rung)),
                              "\n".join(str(m_.get("content") or "") for m_ in seed), str(posture_turn or ""))
        except Exception:
            _conv_dir_plan = (_convs.LAST_DIRECTORY.get(tuple(conv_rung)), "", "")
        _conv_dir_rec = {"rung": list(conv_rung), "seed_sent": False, "posture_sent": False,
                         "convs": _convs.mark_delivered(_conv_dir_plan[0], "")}
    # CALIBRATION IS EVIDENCE, NOT A SILENT CHANGE (NOVA on #774): the sent seed's estimate at the ratio used
    # and at the prior, so a beat the measured ratio admitted (or a cut it caused) is visible against the
    # server's own count of the same prompt, explore.generates[0].prompt_eval_count.
    try:
        _cpt_cal["seed_est_used"], _cpt_cal["seed_est_prior"] = seed_estimates(
            seed, _seed_uncounted, _cpt_cal["used"], _cpt_prior)
        _cpt_cal["admitted_by_calibration"] = bool(
            _cpt_cal["source"] in ("measured", "measured_provisional", "probe") and isinstance(_num_ctx, int)
            and _cpt_cal["seed_est_prior"] > _num_ctx - _WSM >= _cpt_cal["seed_est_used"])
    except Exception:
        pass
    blocks["digest"], blocks["recall"] = digest, recall
    # WHAT WAS ATTACHED, NOT WHAT WAS PRODUCED. `frames` above is the producer's claim
    # (carried=True); this counts images on the composed seed — the thing sent. The two
    # differed for 395 beats and nothing recorded it. A record that names delivery makes
    # that gap visible in one field instead of in a captured payload.
    prompt_sizes["images_attached"] = sum(len(m.get("images") or []) for m in seed)
    try:
        _prompt_parts = prompt_parts(seed=seed, posture_turn=posture_turn, posture=posture(),
                                     state=state_block, recall=blocks["recall"], inbox=inbox,
                                     digest=blocks["digest"], museum=museum_line,
                                     tool_schema_chars=_schema_chars)
    except Exception as e:          # a measurement never costs the being its beat
        _prompt_parts = {"error": f"{type(e).__name__}: {e}"[:200]}

    # Per-generate trace, written as each generate lands: the record below is written at
    # beat end, so a beat killed by the unit's timeout (Legion 18:33Z 2026-09-05: 840 s cap,
    # third generate, nothing survived) leaves nothing. This file keeps what it had.
    partial = instance / "heartbeat.partial.jsonl"

    def _on_generate(turn):
        def cb(entry):
            line = {"host_session_id": host_session_id, "t0": t0, "turn": turn,
                    "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **entry}
            with open(partial, "a", encoding="utf-8") as f:
                f.write(json.dumps(line, default=str) + "\n")
        return cb

    # Everything below runs under the kill handler: a SIGTERM (the unit's 45-minute
    # TimeoutStartSec) unwinds here and the record is still written, marked, with the
    # phases that completed. Explore and the posture turn share one wall-clock deadline.
    explore_deadline = explore_deadline_for(t0, args.explore_budget_s)
    explore = after = reflect = answer = None
    selected = None          # the record names it; a beat killed before selection must still write its record
    # This beat's selection error starts clean (legion-claude on #353): a failure in an earlier beat in the same
    # process must not appear beside this beat's correct selection.
    global LAST_SELECTION_ERROR
    LAST_SELECTION_ERROR = None
    act_after = None
    ask = ask_turn = None
    preempted = None
    account = {"present": False, "sha256": None, "reply": "", "generates": []}
    killed = None
    try:
        def _interject() -> str:
            """What arrived since the seed was composed. Drained between steps so a turn
            from dp or a seat reaches the being inside the beat it is already awake for."""
            from sage.gateway import conversations as _c
            return _c.drain_new_for(instance, args.member)

        _phase("wake", "explore", host_session_id)
        _preempt = preempt_on(instance)
        from sage.gateway import being_params as _bp
        _json_form = explore_turn_mode(instance) == "json"
        _explore_steps = (explore_json_steps(instance, args.max_steps)
                          if _json_form else explore_native_steps(instance, args.max_steps))
        # posture keeps the full budget in the native form: it is the phase the explore cap
        # exists to leave room for (the JSON form is unchanged: one cap for both, as before)
        _posture_steps = _explore_steps if _json_form else args.max_steps

        def _yield_for_a_person():
            got = p0_since(_beat_started) if _preempt else []
            return got[0].get("descriptor") or got[0].get("kind") if got else None

        def _yield_act():
            """The act phases also stop when the gate is down (GateRest): a person first, then the gate."""
            return _yield_for_a_person() or _gate_rest.rest_reason()

        # R3, ANSWER FIRST WHEN A PERSON WOKE THE BEAT (opt-in, with preemption on): the same path a
        # preempted beat takes (account and reflection wait for the next beat; the answer goes to the
        # person now), entered at the start instead of at a later yield point. See woken_by_a_person.
        _r3 = (woken_by_a_person(_claimed)
               if _preempt and answer_first_on_person_wake_on(instance) else [])
        if _r3:
            preempted = {"by": _r3[0].get("descriptor") or _r3[0].get("kind"), "after_s": 0.0,
                         "phase": "start", "woke": True}
            explore = None
            convo = list(seed)
        else:
            explore = run_ollama_tool_turn(client, llm, seed, max_steps=_explore_steps,
                                           tools=_explore_specs, on_generate=_on_generate("explore"), retake_bare_placeholder=True,
                                           deadline=explore_deadline, interject=_interject,
                                           should_yield=_yield_act,
                                           act_form=explore_turn_mode(instance),
                                           compact_own_turns=compact_own_turns_mode(instance),
                                           window_warn_at=_bp.value(instance, "window_warn_at"),
                                           floor_handoff_after=_bp.value(instance, "floor_handoff_after"))
            convo = _carry(seed, explore)
        after = None
        # A gate that is down already ended explore: posture would ask for acts the gate will refuse, and its
        # unanswered ask would sit in the account's conversation before the rest note (Sprout's #1057 nit).
        if posture_turn is not None and not _r3 and not _gate_rest.rest_reason():
            convo.append({"role": "user", "content": posture_turn})
            _phase("wake", "posture", host_session_id)
            # ANCHORED ON EXPLORE'S COUNT OF THE SAME SEED, same tools: posture's step 1 was judged on
            # the preflight guess, so a prompt the server then cut in half (CBP 2026-10-21, 8 of 24
            # beats counted ~8k after a ~15k seed) was not seen as cut and its reply was acted on.
            after = run_ollama_tool_turn(client, llm, convo, max_steps=_posture_steps,
                                         tools=_explore_specs, on_generate=_on_generate("posture"),
                                         retake_bare_placeholder=True,
                                         deadline=explore_deadline, interject=_interject,
                                         should_yield=_yield_act,
                                         act_form=explore_turn_mode(instance),
                                         anchor=getattr(explore, "seed_measured", None))
            convo = _carry(convo, after)
        if _gate_rest.rest_reason() and not _gate_rest.told:
            # Down from the start: no refusal carried the note, so the being is told here, before its account.
            convo.append({"role": "user", "content": _gate_rest.note()})
            _gate_rest.told = True
        # S1 own account: ASK, DO NOT OFFER. A plain turn (no tools), verbatim kept.
        # generates: the same per-generate entry the tool turns record, because the ACCOUNT ask
        # carries the whole explore(+posture) conversation and is usually the beat's largest
        # prompt, and until 2026-09-13 it was invisible to the window census (CBP, 09-12).
        # PREEMPTED FOR A PERSON (R2): someone spoke after this beat began. The account and the
        # reflection wait for the next beat; the answer turn goes to them now.
        def _check_preempt(phase: str) -> None:
            """A PHASE-BOUNDARY INVARIANT (GPT on #310): after every generate that cannot be cancelled,
            look again before starting lower-priority work."""
            nonlocal preempted
            if preempted is None and _preempt and (_why := _yield_for_a_person()):
                preempted = {"by": _why, "after_s": round(time.time() - _beat_started, 1), "phase": phase}

        def _take_late():
            """Carry heard words into the room, select the person who spoke, and claim ONLY the event that
            selection answers (GPT on #310): unrelated late events, and any other person, stay pending for
            the successor, and remain recoverable from the pending set if arming it fails."""
            try:
                from sage.gateway import room as _room_late
                _room_late.ingest_heard(instance, args.member, (_body_cur or {}).get("inventory"))
            except Exception as _e:
                preempted["room_error"] = f"{type(_e).__name__}: {_e}"
            p0 = p0_since(_beat_started)
            sel = pending_selection(instance, args.member, person_turns_that_woke(p0))
            handled = [e for e in p0 if event_answers(e, sel[4])][:1]
            try:
                from sage.gateway import arousal as _arousal_late
                preempted["events"] = _arousal_late.claim_keys(f"{host_session_id}.preempt",
                                                               [e.get("key") for e in handled])
            except Exception as _e:
                preempted["events"] = [{"claim_error": f"{type(_e).__name__}: {_e}"}]
            preempted["left_pending"] = len(p0) - len(handled)
            preempted["selected"] = f"{sel[4].cid}:{sel[4].seq}" if sel[4] is not None else None
            return sel

        if _conv_dir_plan is not None:
            # Posture's prompt carries the whole seed, so either phase reaching the model delivered the seed.
            _seed_sent = prompt_reached_model(explore) or prompt_reached_model(after)
            _posture_sent = prompt_reached_model(after)
            _conv_dir_rec = {"rung": list(conv_rung), "seed_sent": _seed_sent, "posture_sent": _posture_sent,
                             "convs": _convs.mark_delivered(
                                 _conv_dir_plan[0], (_conv_dir_plan[1] if _seed_sent else "")
                                 + (_conv_dir_plan[2] if _posture_sent else ""))}
        _check_preempt("explore" if explore is not None and explore.yielded else
                       "posture" if after is not None and after.yielded else "before account")
        if preempted is not None and any(getattr(t, "cut_mid_generate", False) for t in (explore, after)):
            preempted["cut_mid_generate"] = True     # the person did not wait for the thought to finish
        _phase("wake", "account", host_session_id)
        try:
            if preempted:
                raise RuntimeError("preempted for a person: the account waits for the next beat")
            ask_msgs = [{"role": m["role"], "content": m["content"]} for m in convo] + \
                       [{"role": "user", "content": ACCOUNT_ASK}]
            aresp, _attempt = generate_with_evidence(llm, ask_msgs, phase="account")
            _raw = aresp.get("raw") or {}
            _gen = {"done_reason": _raw.get("done_reason"),
                    "prompt_eval_count": _raw.get("prompt_eval_count"),
                    "eval_count": _raw.get("eval_count"), "retried": 0,
                    "num_predict": _sent_budget(llm), "attempts": [_attempt]}
            account["generates"].append(_gen)
            try:
                _on_generate("account")(dict(_gen))   # the partial trace, same as the tool turns
            except Exception as _e:
                print(f"[heartbeat] on_generate(account) failed: {type(_e).__name__}: {_e}", file=sys.stderr)
            areply = (aresp.get("content") or "").strip()
            parsed = parse_account(areply)
            account["reply"] = areply[:1200]
            if parsed:
                rec = save_account(instance, parsed, host_session_id)
                account.update({"present": True, "sha256": rec["sha256"], "session_at_write": rec["session_at_write"]})
            convo.append({"role": "user", "content": ACCOUNT_ASK})
            convo.append({"role": "assistant", "content": areply or "(no answer)"})
        except Exception as e:
            account["skipped" if preempted else "error"] = (str(e) if preempted else f"{type(e).__name__}: {e}")
        _check_preempt("account")
        if _r3:
            # The person whose turn WOKE this beat: those events were claimed at the start, so they are
            # selected from what was claimed (woke=True), not from p0_since (arrivals after the start).
            try:
                from sage.gateway import room as _room_r3
                _room_r3.ingest_heard(instance, args.member, (_body_cur or {}).get("inventory"))
            except Exception as _e:
                preempted["room_error"] = f"{type(_e).__name__}: {_e}"
            say_line, pending_block, say_first, target, selected = pending_selection(
                instance, args.member, person_turns_that_woke(_r3))
            preempted["selected"] = f"{selected.cid}:{selected.seq}" if selected is not None else None
        elif preempted:
            say_line, pending_block, say_first, target, selected = _take_late()
        else:
            # Reflect gets its OWN compact context, not the whole beat. Carrying the seed (posture,
            # fleet digest, inbox, scope, recall) into the reflect turn pushed the prompt to 8171 of
            # 8192 tokens with 21 left to answer in: 5 `length` stops in 54 beats, every one of them a
            # reflect turn (measured 2026-09-09). What reflection needs is what it just did and what it
            # said about it, and those are short.
            reflect_convo = [
                {"role": "system", "content": REFLECT_SYSTEM.format(name=name, machine=machine, member=args.member)},
                {"role": "user", "content": (f"Your beat at {now:%Y-%m-%d %H:%M} UTC is ending.\n\n"
                                             + _beat_record_text(
                                                 explore, after,
                                                 no_result=bool(no_result_line_for(instance_config(instance))))
                                             + "\n\nYour own words this beat:\n"
                                             + ((explore.reply or "").strip()[:600] or "(you acted without closing words)"))},
            ]
            convo = reflect_convo
            # Ask it to answer someone ONLY when there is someone to answer. Measured 2026-09-17: in no
            # conversation at all it filled the id slot three beats running with "speaker",
            # "conversation_id_placeholder" and "1234567890" — the same shape as a mis-rooted home path
            # or an echoed example filename. An ask with no valid target invents one.
            #
            # And when there IS someone, show the being WHAT IT IS ANSWERING. The reflect turn's
            # context is deliberately compact — the record of its acts plus 600 chars of its own
            # closing words — so a turn addressed to it lived only in the explore state block, one
            # turn earlier. The instruction to answer and the words to answer had never been in the
            # same context. Measured on Sprout 2026-09-17: 596 beats, 31 `say` attempts, ZERO
            # successes, every one naming an invented id, and four beats after a real channel finally
            # existed the being wrote its journal three times and never answered. The only bridge was
            # the 600-char echo: a model that happened to discuss the turn in explore carried enough
            # forward to reply (cbp-being, 4B, 83 successful says); one that free-associated carried
            # nothing. That made answering a person contingent on what the being happened to muse
            # about, which is not a property anyone chose.
            # ONE selection for the whole beat (see SelectedTurn): the reflect prompt and the answer
            # phase must act on the same turn, and nothing arriving mid-beat may re-address it.
            _woke = person_turns_that_woke(_claimed) if answer_woke_on(instance) else []
            say_line, pending_block, say_first, target, selected = pending_selection(instance, args.member, _woke)
            # Immediately before the instruction, so the smallest model does not have to hold it
            # across a turn boundary to use it.
            _ctx_in_reflect = False
            if pending_block:
                convo.append({"role": "user", "content": pending_block})
                # SG4: marked delivered only once the reflect turn's prompt reaches the model (below)
                _ctx_in_reflect = bool(selected is not None and selected.context
                                       and selected.context in pending_block)
            # THE MOMENT A SKILL FORMS (dp, 2026-10-28: "once it figures something out, to retain it as a skill"):
            # an act that failed and then worked on the same target this beat. Said here, beside the instruction,
            # because this being uses what a step names (settle, 8 uses) and not what is only offered (skill, 0
            # in 69 beats; identity_edit, 0 in 4 days). Fail-open.
            try:
                from sage.gateway.being_skills import worked_out as _worked_out
                _wo = _worked_out(getattr(explore, "trace", None))
            except Exception:
                _wo = None
            if _wo:
                convo.append({"role": "user", "content": _wo})
            convo.append({"role": "user", "content": reflect_prompt(
                reflect_optional_for(instance_config(instance)), refused=refused_this_beat(explore, after),
                failed=failed_this_beat(explore, after),
                receipts=receipts_this_beat(explore, after),
                date=f"{now:%Y-%m-%d %H:%M} UTC", say_line=say_line, say_first=say_first)})
            # One extra step when someone is waiting, because the routine three fill the budget exactly.
            # Measured 2026-09-18, the first beat after the being could finally SEE what it was being
            # asked: reflect spent all three steps on journal, todo and remember, and there was no
            # fourth for `say`. Showing it the question and then giving it no way to answer is worse
            # than not showing it.
            _reflect_steps = args.reflect_steps + (1 if say_first else 0)
            # The beat's wrap-up: reflection, and the answer turn after it (SAGE #291).
            _phase("wrap-up", "reflect", host_session_id)
            reflect = run_ollama_tool_turn(client, llm, convo, max_steps=_reflect_steps,
                                           tools=ollama_tools(REFLECT_TOOLS), on_generate=_on_generate("reflect"),
                                           should_yield=_yield_for_a_person)
            if _ctx_in_reflect and LAST_ANSWER_CONTEXT is not None and prompt_reached_model(reflect):
                LAST_ANSWER_CONTEXT["delivered_reflect"] = True
            _check_preempt("reflect")
            if preempted is not None and preempted.get("phase") == "reflect" and getattr(
                    reflect, "cut_mid_generate", False):
                preempted["cut_mid_generate"] = True     # cut inside reflect's generate (legion review of #854)
            if preempted:
                say_line, pending_block, say_first, target, selected = _take_late()

        # The answer turn: only when someone is still waiting, the being has not already spoken, AND
        # the waiting turn actually asked something. Without the last condition, a statement that
        # asked nothing ("keep going!") still opened an answer turn and handed the being its own
        # unrelated words to send — see `_prior_words` and `SelectedTurn`, 2026-09-21 06:31Z. The
        # expectation is read from the selection made BEFORE reflection, never re-scanned.
        answer = None
        # Preempted: the person who spoke is answered even if reflection said something elsewhere.
        if selected is not None and selected.expects_reply and (preempted or not _said_in(reflect)):
            _phase("wrap-up", "answer", host_session_id)
            if answer_turn_mode(instance) == "json":
                # Opt-in (instance.json "answer_turn": "json"). The selected turn and the ask; the
                # beat's acts only for a seat's question when the beat acted (answer_turn_json).
                _acts = (_beat_record_text(explore, after)
                         if str(selected.speaker or "").endswith("-claude") and (
                             (explore is not None and explore.trace) or (after is not None and after.trace))
                         else "")
                _changes = (recent_changes(instance)
                            if answer_changes_on(instance) and asks_about_change(selected.text) else "")
                _aside = (set_aside_line(preempted, (explore, after, reflect))
                          if preempted and answer_set_aside_on(instance) else "")
                if _aside:
                    preempted["told"] = _aside
                answer = answer_turn_json(client, llm, selected, name=name, machine=machine,
                                          member=args.member, on_generate=_on_generate("answer"),
                                          acts=_acts, changes=_changes,
                                          context="\n\n".join(p for p in (
                                              _aside,
                                              (answer_context_block(instance, args.member, selected)
                                               if answer_context_on(instance) else "")) if p),
                                          temperature=answer_temperature(instance),
                                          think=answer_think(instance),
                                          abilities=abilities_line(_unavail),
                                          frame=(answer_frame(instance, _wt, args.model,
                                                              extra=camera_frame_paths(last, instance)
                                                              + camera_paths_this_beat(instance, explore=explore,
                                                                                       posture=after,
                                                                                       reflect=reflect))
                                                 if "camera" not in (_unavail or {}) else None))
            else:
                answer = run_ollama_tool_turn(
                    AnswerNamesSelected(client, selected), llm,
                    [{"role": "system", "content": ANSWER_SYSTEM.format(name=name, machine=machine,
                                                                        member=args.member)},
                     # The acts go FIRST, ahead of what it is answering. Measured 2026-09-21, beat
                     # heartbeat-85303f70bf67: this turn saw only the seat's pre-edit "nothing was
                     # applied" and the reflect words that echoed it, and told the seat "the edit
                     # never actually happened" (seq 2961) about an edit that had succeeded 50 s
                     # earlier. Then ONLY the selected turn (#147): never the whole block.
                     {"role": "user", "content": _beat_record_text(explore, after) + "\n\n" + ANSWER_ASK.format(
                         pending=selected.render(), target=selected.cid, words=_prior_words(reflect))}],
                    max_steps=1, tools=ollama_tools(["say"]), on_generate=_on_generate("answer"))
            # SG4: both answer forms send selected.render(), which carries selected.context; delivered only
            # once that prompt reached the model (NOVA on #836)
            if LAST_ANSWER_CONTEXT is not None and selected.context and prompt_reached_model(answer):
                LAST_ANSWER_CONTEXT["delivered_answer"] = True
            # NO RE-ASK HERE. Two were tried and both are reverted; the reasons are recorded as
            # SMALL_MODEL_LEGIBILITY 1.14, and the short form is: a prompt written in the harness's
            # voice, about the harness's mechanics, becomes the being's MESSAGE at this scale.
            # Measured on Sprout 2026-09-24/25 across 9 firings — 0 delivered the answer, and the
            # one that reached dp said "I'm sorry I didn't call a tool", which is this file's own
            # subject matter arriving in dp's inbox under the being's name. An answer turn that
            # produced no call is left as it is: the turn stays unanswered, the conversation stays
            # unmarked, and the NEXT beat sees it still owed. That is the honest record, and it is
            # what the reflect phase — where `say` actually works — gets to act on.


        # ANSWER, THEN ACT (2026-10-02). A beat preempted for a person goes straight to the answer turn, which
        # has no tools; dp said "try it… pick something and let me know what you learned" three times and every
        # reply could only agree ("That sounds wonderful. I'd love to try it together…"). After the answer is
        # spoken, a short act step: the person's words and its own reply in view, its tools (not say/speak: it
        # has just answered), yielding to a newer person like any turn. Opt-in: "act_after_answer": true.
        if (preempted and act_after_answer_on(instance) and answer is not None
                and (getattr(answer, "answer_form", None) or {}).get("sent") and selected is not None):
            _phase("wrap-up", "act-after-answer", host_session_id)
            _aa_tools = [t for t in _explore_specs if t["function"]["name"] not in ("say", "speak")]
            _aa_seed = after_answer_messages(seed[0], selected.render(), answer.reply)
            # An acting phase like explore, so the #403 retake applies: in heartbeat-69574e72f9bc its thinking planned
            # pr_open and the reply was only "[Your complete, well-structured response ...]" (0 acts in 6 beats).
            act_after = run_ollama_tool_turn(client, llm, _aa_seed, max_steps=2, tools=_aa_tools,
                                             on_generate=_on_generate("act_after_answer"),
                                             should_yield=_yield_for_a_person,
                                             act_form=explore_turn_mode(instance), retake_bare_placeholder=True)

        # AN ASK'S OWN TURN (option (c); ask_turn_json). After a person: only when this beat answered no one
        # and was not preempted for someone, so a person waiting is never queued behind a peer. One ask per
        # beat, and not one the being already wrote to this beat (its peer_ask to the asker in any phase).
        if ask_turn_on(instance) and answer is None and not preempted:
            ask = select_ask(_inbox_notices, inbox_handled(last), instance,
                             ((last or {}).get("inbox") or {}).get("ask_tries"))
            _asked_already = ask is not None and any(
                it.effector == "peer_ask" and env.ok
                and str((it.args or {}).get("to") or "").strip().lower() == ask["asker"].lower()
                for res in (explore, after, reflect) if res is not None
                for it, env in (getattr(res, "trace", None) or []))
            if ask is not None and not _asked_already:
                _phase("wrap-up", "ask", host_session_id)
                ask_turn = ask_turn_json(client, llm, ask, name=name, machine=machine, member=args.member,
                                         on_generate=_on_generate("ask"),
                                         temperature=answer_temperature(instance))

    except BeatKilled as _k:
        killed = str(_k)
        print(f"[heartbeat] KILLED mid-beat: {killed} — writing the record with what completed",
              file=sys.stderr)
    being_stream.stop()                       # the model calls are over; the live view says the beat ended
    # THE PHASES ARE OVER; WHAT REMAINS IS WRITING THEM DOWN. A SIGTERM from here on would
    # raise BeatKilled outside the try above and lose the record it exists to keep. Ignore it:
    # the record takes seconds, and systemd's SIGKILL at TimeoutStopSec is still the backstop.
    _term_before_record = signal.signal(signal.SIGTERM, signal.SIG_IGN)

    # WHAT THE FIT CUT FROM THIS BEAT'S SEED (SAGE #582): fit_interventions already leads with the
    # conversation rung's cut; the whole-seed refit is the last word on what was sent.
    interventions = list(fit_interventions) + ([_seed_iv] if _seed_iv else [])
    for ph, res in (("explore", explore), ("posture", after)):
        if getattr(res, "deadline_hit", False):
            interventions.append({"kind": "deadline", "phase": ph,
                                  "suppressed": f"further {ph} tool steps after {args.explore_budget_s}s",
                                  "reason": "the unit's 45-min timeout killed a 51-min beat on 2026-09-09 "
                                            "and took the reflect and the record with it"})
    if act_first:
        interventions.append({"kind": "act_first", "suppressed": "posture-first presentation (the model narrates under it)"})
    if answer is not None and getattr(answer, "answer_form", None) is not None:
        interventions.append({"kind": "answer_json", "to": selected.cid if selected else None,
                              "woke_by_turn": bool(selected and selected.woke),
                              **answer.answer_form})
    if ask_turn is not None and getattr(ask_turn, "answer_form", None) is not None:
        interventions.append({"kind": "ask_turn", **ask_turn.answer_form})
    for ph, res in (("explore", explore), ("posture", after), ("reflect", reflect), ("answer", answer),
                    ("act_after_answer", act_after), ("ask", ask_turn)):
        if res is None:
            continue
        for dup in (getattr(res, "duplicates", None) or []):
            if dup.get("rule") == "one_per_conversation_per_turn":
                interventions.append({"kind": "duplicate", "phase": ph, "effector": dup.get("effector"),
                                      "conversation": dup.get("conversation"), "rule": dup["rule"],
                                      "suppressed": "a second utterance to the same conversation in the same turn"})
                continue
            interventions.append({"kind": "duplicate", "phase": ph, "effector": dup.get("effector"),
                                  "suppressed": "a second execution of an identical call in the same turn"})
        for jf in (getattr(res, "json_arg_failures", None) or []):
            interventions.append({"kind": "json_arg_failure", "phase": ph, **jf,
                                  "suppressed": "an act whose arguments could not be formed (no act; not empty args)"})
        for pl in (getattr(res, "placeholders", None) or []):
            interventions.append({"kind": "placeholder", "phase": ph, **pl,
                                  "suppressed": "a bare template reply; the step was retaken as a JSON act"})
        for sv in (getattr(res, "salvaged", None) or []):
            interventions.append({"kind": "salvage", "phase": ph, "effector": sv.get("effector"), "form": sv.get("form"),
                                  "suppressed": "text-channel narration in place of a native tool call"})
    # A turn is marked SEEN only after a beat that could act on it (main, SAGE #98): dp's
    # question was marked at render by a beat whose explore made no calls, so no later beat
    # flagged it. A render is not a reading.
    conversations_marked = mark_conversations_after_beat(
        instance, args.member, _shown_upto, explore, [after, reflect, answer], selected=selected,
        # A preempted beat selects after reflect ran, so reflect's says were not about this turn.
        answering=(answer,) if preempted else (reflect, answer))
    try:
        # Whether explore acted is read from explore itself (the rule mark_conversations_after_beat
        # applies), NOT from its return: that returns explore_acted=None when the being has no
        # conversations, and then nothing informational would ever fold. Found by driving main()
        # with an inbox (test_inbox_ledger_wiring.py); the pure-function tests could not see it.
        _inbox_record = inbox_ledger(last, _inbox_notices, [explore, after, reflect, answer, ask_turn],
                                     bool(explore is not None and explore.trace), _inbox_shown,
                                     asked_now=getattr(ask_turn, "answer_form", None))
    except Exception as _e:
        _inbox_record = {**((last or {}).get("inbox") or {}), "error": f"{type(_e).__name__}: {_e}"}
    _inbox_record = {**_inbox_record, "peek": _inbox_peek,
                     **unopened_asks(_inbox_notices, set(_inbox_record.get("opened") or [])
                                     | set(_inbox_record.get("presented") or [])
                                     | set(_inbox_record.get("asked") or []), now)}
    # Route refusals AI-to-AI (dp 2026-09-04), the same as governed_turn: a scope-class deny
    # files the being's own scope request + a note and wakes the seat's auto session; a
    # governance escalation wakes it to arbitrate. The beat is where refusals actually
    # happen (Legion: nine consecutive beats of home-scope write refusals, and the being's
    # requests had died with a daemon restart), so the heartbeat must route, not just log.
    # One wake ATTEMPT per refusal kind per beat: several refused writes to the same home are one
    # ask, and one note. A failed wake is recorded in `escalations` and the next beat retries;
    # retrying within the beat would write a note per refusal again.
    escalations = []
    if not args.no_escalate and not args.gate_only:
        try:
            from sage.gateway import escalate as _esc
            woken = set()
            for it, env in (list(getattr(explore, "trace", [])) + list(getattr(after, "trace", []))
                            + list(getattr(reflect, "trace", []))):   # any phase may be None after a kill
                if not env.refused:
                    continue
                kind = _esc.classify(env)
                wake = kind not in woken
                r = _esc.escalate(args.member, it, env, str(instance), wake=wake)
                if wake and kind not in ("registry", "other"):
                    woken.add(kind)
                escalations.append(r)
        except Exception as _e:
            escalations.append({"escalated": False, "error": f"{type(_e).__name__}: {_e}"})
    # Drain the being's own egress every beat. A mesh/peer_ask the being addresses to a peer is
    # PARKED by the daemon until an attributed drain forwards it; on Legion nothing else drains
    # legion-being (measured 2026-09-05: eight rows from 09-04 sat queued until the first
    # escalation's drain flushed them, and the being had logged "hub's reply still has not
    # landed after >4h"). The sender's own beat is the natural drain.
    egress = None
    seat_rearm = None
    if not args.gate_only:
        try:
            from sage.gateway import egress_drain
            egress = egress_drain.drain_once(plugin_id=args.member, log=lambda *_: None)
        except Exception as _e:
            egress = {"error": f"{type(_e).__name__}: {_e}"}
        # A wake withheld by a seat's pause, or one that failed to leave, is sent here once the
        # pause is gone, rather than on the being's next turn (rearm_owed_wakes).
        _disp_end = getattr(client, "_dispatcher", None)
        if _disp_end is not None and hasattr(_disp_end, "rearm_owed_wakes"):
            try:
                seat_rearm = _disp_end.rearm_owed_wakes()
            except Exception as _e:
                seat_rearm = {"error": f"{type(_e).__name__}: {_e}"}

    def _trace(res):
        return [{"effector": i.effector, "args": dict(i.args or {}), "ok": e.ok, "refused": e.refused,
                 "pending": e.pending, "error": e.error, "note": getattr(e, "note", "") or None,
                 "witness_id": e.witness_id,
                 **({"looked": e.looked} if getattr(e, "looked", None) else {}),
                 "rule": getattr(e.verdict, "rule", None) if e.verdict else None,
                 "result": (e.result if isinstance(e.result, (str, int, float, dict, list, type(None))) else str(e.result))}
                for i, e in res.trace]
    def _turn(res):
        return None if res is None else {"reply": res.reply, "steps": res.steps, "capped": res.capped,
                                         "rested": getattr(res, "rested", None),
                                         "compacted": list(getattr(res, "compacted", []) or []),
                                         "window_warned": next(
                                             (i for i in getattr(res, "interjected", [])
                                              if i.get("nudge") == "window"), None),
                                         "looped": getattr(res, "looped", None),
                                         "window_full": getattr(res, "window_full", None),
                                         "handoff": getattr(res, "handoff", None),
                                         "interjected": list(getattr(res, "interjected", [])),
                                         # a turn that stopped for a newer person says who (09:04Z 11-17: an
                                         # act-after-answer of 0 steps and no generate, and no reason recorded)
                                         "yielded": getattr(res, "yielded", None),
                                         # ...and whether it was cut INSIDE a generate (the model stopped
                                         # mid-thought) rather than between two of them
                                         "cut_mid_generate": bool(getattr(res, "cut_mid_generate", False)),
                                         "trace": _trace(res), "thinking": [t[:4000] for t in res.thinking],
                                         "salvaged": list(res.salvaged), "generates": list(res.generates)}
    record = {
        # schema: what fields a reader may expect (Legion's amendment 4, 2026-09-05: the
        # consolidation organ counts how many records carry join/account/wake/interventions;
        # a version says so instead of making it infer from key presence).
        "schema": "heartbeat/v2",
        "ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "t0": t0, "elapsed_s": round(time.time() - t0, 1),
        **({"killed": killed} if killed else {}),
        "member": args.member, "model": args.model, "window_h": round(hours, 2), "clock": _clock,
        # active per-instance policies, recorded when on (RESEARCH_GENERALIZATION_RULE)
        "conversation_settled_turns": _settled_turns,
        "tool_descriptions": _tool_desc_mode,
        "prompt_parts": _prompt_parts,
        # SG4 uptake rung "listed": the off-window conversation turns this beat's sent state gave a line, and
        # what the selected turn was shown it answers (null when the instance has conversation_directory off)
        "conv_directory": _conv_dir_rec,
        "answer_context": LAST_ANSWER_CONTEXT,
        "tool_offer": {"mode": "by_use", "by_name": list(_by_name)} if _by_name else None,
        "decline_closing": decline_closing_for(instance_config(instance)),
        **({"decline_head": _dh} if (_dh := decline_head_for(instance_config(instance))) else {}),
        "no_result_line": no_result_line_for(instance_config(instance)),
        "answered_run_wake": answered_run_wake_for(instance_config(instance)),
        "posture_framing": posture_framing_for(instance_config(instance)),
        **({"reflect_optional": _ro} if (_ro := reflect_optional_for(instance_config(instance))) else {}),
        **({} if proprioception_for(instance_config(instance)) else {"proprioception": False}),
        "host_session_id": host_session_id, "gate_only": args.gate_only, "act_first": act_first,
        "recall_query": recall_uptake(reconcile_recall(recall_query, LAST_PENDING_SCAN, selected),
                                      [explore, after, reflect, answer]),
        # the window and budget actually sent, so a beat is verifiable from this file alone
        # (beat 46's 8192 wall was reconstructed from stderr; Sprout's review of SAGE #40)
        # num_predict is what OllamaIRP resolves and sends (the config's num_predict_think
        # with thinking on), not the caller's --max-tokens: Sprout's 18:51Z beat recorded
        # 3000 while 6000 went over the wire.
        "num_ctx": getattr(llm, "num_ctx", None),
        "num_predict": (llm.resolve_num_predict() if hasattr(llm, "resolve_num_predict")
                        else getattr(llm, "max_response_tokens", None)),
        "think": getattr(llm, "think", None),
        # What drove this beat: an entrustment (entrustment.md present and presented) or the
        # generic posture alone. Without this field a later reading of the log cannot tell
        # entrusted engineering work from spontaneous exploration, and every developmental
        # claim spanning that boundary is confounded (PRD r3 §4).
        # entrusted | event | curiosity. dp, 2026-09-07: "beat is default idle state.
        # world inputs require engagement" — so a beat woken BY something is a different
        # kind of beat from one the timer produced, and the record must not flatten them.
        "drive_source": ("event" if (woke or {}).get("by") == "presence"
                         else ("entrusted" if entrusted else "curiosity")),
        # Whether the beat ran with what the seat intended. Beat 2026-09-06 18:03Z was empty
        # and was read as model failure; it was a seat error — the unit pointed at a tag
        # whose config resolved a 4096 window while the tree offered a verb the model was
        # never shown. A starved beat and a silent one are indistinguishable unless the
        # record says which tools were offered and whether the window is the intended one.
        "config": _fill_headroom({**_config_check(instance, args.model, llm, _explore_tools, _schema_chars), **prompt_sizes},
                                 partial, host_session_id),
        "scope": scope_record,
        "appeals": appeals_record,
        "conversations_marked": conversations_marked,
        # what the being has opened or been shown of its peek-only inbox (inbox_ledger); the
        # next beat folds those, and nothing else, so an unopened reply never ages out.
        "inbox": _inbox_record,
        # (`frames` rides prompt_sizes -> config on this carrier, 31aaf006f)
        # Files the being read last beat and was shown (or told why not), beside its camera frames.
        "looks": _look_metas,
        # the body as measured at the start of this beat (main #183), so the next beat's
        # state can describe what CHANGED rather than only what is
        "body": getattr(own_state, "last_body", None),

        # what it has made, if anything: never silently lost, never auto-published
        "museum": {"offered": bool(museum_line), "candidates": _museum.candidates(instance)},
        # which harness produced this beat; pairs with the `tree` block on any check result
        "harness": _harness,
        # S1 instruments: JOIN (session -> beat, attributed) and ACCOUNT (own account, verbatim hash)
        "join": {"session": sess_meta, "presence": pres_meta},
        "hub_inbox": hub_inbox,
        "wake": woke,
        "preempted": preempted,
        # the gate said it was down: whether the act phase rested for it, why, and the refusals by rule
        "gate_rest": _gate_rest.record(),
        # every harness intervention, with the prior it suppressed (dev-sage 804f1849, by
        # principle): a guard that silences without saying what it silenced trades a
        # confident wrong for a confident silence.
        "interventions": interventions,
        "preflight_cpt": _cpt_cal,
        # a failed turn selection, by name: without it, "no one is waiting" and "selection broke" are one record
        "selection_error": LAST_SELECTION_ERROR,
        # which waiting turn this beat chose, and whether it asked: "never selected" vs "selected, not answered"
        "selected": ({"turn": f"{selected.cid}:{selected.seq}", "expects_reply": bool(selected.expects_reply),
                      "woke": bool(getattr(selected, "woke", False))} if selected is not None else None),
        # a live trial labels the beat, so its outputs can be told from the being's ordinary ones
        "trial": _trial_name(instance),
        "account": account,
        "explore": _turn(explore),
        # act-first only: the posture+digest turn, after the short one; None otherwise
        "posture": _turn(after),
        "reflect": _turn(reflect),
        "answer": _turn(answer) if answer is not None else None,
        "act_after_answer": _turn(act_after) if act_after is not None else None,
        "ask_turn": _turn(ask_turn) if ask_turn is not None else None,
        "escalations": escalations, "egress": egress, "seat_rearm": seat_rearm,
        "forum_replies": ({**{k: v for k, v in forum_replies.items() if k != "block"},
                           "delivered": _fr_delivered(explore, killed)}
                          if isinstance(forum_replies, dict) else None),
    }
    # The last thing a beat does is make sure there will be another one — and how soon
    # depends on how THIS one ended, which is the only signal about whether there is more
    # to do that does not require guessing.
    #
    # dp, 2026-09-13: "this gpu is dedicated to the being so no reason to wait 30 min.
    # basically i want to give it as much active time as we can, without forcing
    # unnecessarily."
    #
    # A beat that `rest`ed said, in its own words, that it was finished: waking it straight
    # back up is the forcing dp ruled out, and a wake-and-rest still costs a full seed
    # (~11k tokens of posture + state) before it can say so. A beat that was CUT — the
    # window filled mid-sentence, which was 9 of 26 beats on 2026-09-13 against only 5 that
    # rested — had more to do and nothing about its situation has changed.
    #
    # So: rested -> the timer's interval. Anything else -> a short transient one-shot ON TOP
    # of the timer. It can only ever make the next beat SOONER, never later; the persistent
    # timer is untouched and remains the floor, so a failure here costs promptness, never
    # silence. `rest` now has a consequence beyond ending the turn, which is the first rung
    # of the requested-rest ladder dp wants to grow.
    # a rest with no reason is "" — still a rest; and the posture turn's rest counts (#216 review)
    _rested = beat_rested(explore, after)
    # WHAT CPT SHOULD HAVE BEEN, from the server's own count on this beat's first generate.
    # A constant that silently rots is how 3.4 survived five days past the measurement its
    # own comment cites, sitting above the true ratio and over-admitting the whole time.
    # Recording the observed ratio makes the next drift a number instead of a surprise.
    try:
        _g0 = ((record.get("explore") or {}).get("generates") or [{}])[0]
        _pe = _g0.get("prompt_eval_count")
        _chars = sum(v for v in (record["config"].get("prompt_blocks_chars") or {}).values()
                     if isinstance(v, int))
        record["config"]["chars_per_token_observed"] = round(_chars / _pe, 3) if (_pe and _chars) else None
    except Exception:
        record["config"]["chars_per_token_observed"] = None

    # OPT-IN, as on main: 0 leaves waking to the machine's timer. The Legion unit passes
    # --idle-wake-s 600 --resume-wake-s 30 explicitly, so its behaviour does not change.
    if args.idle_wake_s > 0 or args.resume_wake_s > 0:
        record["next_wake"] = arm_next_wake(args.idle_wake_s) if args.idle_wake_s > 0 else {}
        if not _rested and args.resume_wake_s > 0:
            record["next_wake"]["resume"] = arm_resume_wake(args.resume_wake_s)
            record["next_wake"]["resume"]["why"] = (
                "this beat did not rest, so it is resumed sooner than the idle interval")
    if args.idle_wake_s > 0 and not record.get("next_wake", {}).get("armed"):
        print(f"[heartbeat] NO NEXT WAKE ARMED: {record.get('next_wake')}", file=sys.stderr)

    # WAKE CONTINUES WHILE THERE IS WORK (SAGE #295). Turns that arrived while this beat ran join
    # the pending set (most are there already: the daemon's arousal call queued them); then, if
    # anything is pending or the being asked to stay awake, the next beat is armed to start the
    # moment this one ends, and `run` reports no rest in between. Nothing pending: the being rests,
    # and the watchdog timer counts its 30 quiet minutes from this beat's end.
    try:
        from sage.gateway import arousal as _arousal
        record["late_turns"] = _arousal.wake_for_late_turns(instance, args.member, since=t0)
    except Exception as _e:
        record["late_turns"] = {"error": f"{type(_e).__name__}: {_e}"}
    record["stay_awake"] = stay_awake_reason(explore, after, reflect, answer)
    record["egai"] = _egai
    record["expect_trial"] = _expect_arm
    try:
        from sage.gateway import arousal as _arousal
        record["next_beat"] = _arousal.after_beat(stay_awake=record["stay_awake"])
    except Exception as _e:
        record["next_beat"] = {"continuing": False, "error": f"{type(_e).__name__}: {_e}"}
    _BEAT_ID["continuing"] = bool(record["next_beat"].get("continuing"))

    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    # Replies count as shown only now: the turn that carried them answered and the record is written
    # (NOVA on #481). A beat killed before here offers them again next time.
    _fr_rec = record.get("forum_replies") or {}
    if _fr_rec.get("delivered") and _fr_rec.get("offered"):
        try:
            from sage.gateway import forum_replies as _fr_ack
            _fr_ack.acknowledge(instance, _fr_rec["offered"])
        except Exception as _e:
            print(f"[heartbeat] forum replies not acknowledged ({type(_e).__name__}: {_e}); "
                  f"they will be offered again", file=sys.stderr)
    try:
        from sage.gateway import arousal as _arousal
        _arousal.release_claim(host_session_id)   # what this beat claimed is in its record
        _arousal.release_claim(f"{host_session_id}.preempt")
    except Exception:
        pass
    print(json.dumps(record, indent=2, ensure_ascii=False, default=str))
    signal.signal(signal.SIGTERM, _term_before_record)   # the record is written
    return 0


# Unit names, not paths; overridable per machine, since a seat may name its units differently.
IDLE_TIMER = os.environ.get("SAGE_HEARTBEAT_TIMER", "sage-heartbeat.timer")
IDLE_UNIT = os.environ.get("SAGE_HEARTBEAT_UNIT", "sage-heartbeat.service")
RESUME_UNIT = "sage-heartbeat-resume-wake"

def explore_deadline_for(t0: float, budget_s: float) -> Optional[float]:
    """The wall-clock moment explore stops issuing tool steps, or None for NO deadline.

    A budget of 0 or less is "no cap" (dp, 2026-10-03: "no cap on beat duration, if the being
    wants to keep going it should"). It must not be read as t0 + 0, which would end explore
    before its first step -- the opposite of what the operator asked for."""
    return None if budget_s is None or budget_s <= 0 else t0 + budget_s

def _config_check(instance: Path, model: str, llm, offered, schema_chars: Optional[int] = None) -> dict:
    """Did this beat run with the tool set and the context window the seat meant to give it?
    `active_embodiment` in instance.json is the canonical statement of intent (PRD r3 §3.2);
    the resolved window comes from the model config keyed on the ollama tag, which silently
    falls back to a floor when a tag has no variant entry. Reporting both, plus the verbs
    actually offered, makes a starved beat legible in the record instead of in stderr."""
    from sage.gateway.governed_turn import instance_config
    emb = (instance_config(instance).get("active_embodiment") or {})
    want_ctx, want_tag = emb.get("num_ctx"), emb.get("running_tag")
    got_ctx = getattr(llm, "num_ctx", None)
    return {
        "tools_offered": list(offered),
        # Measured, not budgeted — see the fitter. A verb added is window spent, and this
        # is where that shows up. Imported locally: main()'s `from ... import ollama_tools`
        # binds it as a LOCAL of main, so referencing it here NameErrors at runtime — which
        # no test would have caught, because none of them call _config_check.
        "tool_schema_chars": schema_chars if schema_chars is not None else _schema_chars_for(offered),
        "num_ctx_intended": want_ctx, "num_ctx_resolved": got_ctx,
        "window_matches_intent": None if want_ctx is None else (got_ctx == want_ctx),
        "tag_intended": want_tag, "tag_running": model,
        "tag_matches_intent": None if want_tag is None else (model == want_tag),
        # Headroom, because the window is the thing that silently starves a beat and the
        # 09-06 empty beat is the proof. A generate needs prompt + num_predict to fit inside
        # num_ctx; when it does not, ollama shifts context and drops the OLDEST tokens —
        # the system prompt and the posture — with no error anywhere. Recorded here so the
        # squeeze is visible in the log before it is visible in the behaviour. The largest
        # observed prompt of the beat is filled in at beat end from the per-generate trace.
        "num_predict": (llm.resolve_num_predict() if hasattr(llm, "resolve_num_predict")
                        else getattr(llm, "max_response_tokens", None)),
        "prompt_tokens_max": None,   # filled at beat end
        "headroom_tokens": None,     # num_ctx - (largest prompt + num_predict)
        "context_overcommitted": None,
    }


def stay_awake_reason(*turns) -> Optional[str]:
    """The being's own ask for another beat right after this one (`stay_awake`, SAGE #295), from
    any of its turns: the first reason given, or None when it did not ask."""
    for t in turns:
        r = getattr(t, "stay_awake", None) if t is not None else None
        if r:
            return r
    return None


def beat_rested(*turns) -> bool:
    """Whether the being ended this beat with `rest`, in any of its turns.

    `rested` is the stated REASON, and a rest with no reason is "" — still a rest. bool() read it
    as not-rested and armed the resume wake dp ruled out (sprout on #216). And with a posture
    turn, `after` is the being's last word, so a rest there counts as much as one in explore."""
    return any(t is not None and getattr(t, "rested", None) is not None for t in turns)

def _fill_headroom(cfg: dict, partial: Path, host_session_id: str) -> dict:
    """Beat end: the largest prompt actually sent THIS BEAT, and whether it plus the answer
    reserve exceeded the window. Read from the per-generate trace rather than re-derived, so
    it reports what the model was really handed.

    Filtered on host_session_id, and that is the whole point: the partial file is append-only
    across every beat this instance has ever run. The first cut scanned all of it and
    reported the worst prompt of ~500 generates as if it were this beat's — a true number
    about the wrong beat, which is the same failure this field exists to catch. Caught one
    beat after shipping, by reading its own output and not believing it."""
    best = None
    try:
        for line in partial.read_text(errors="replace").splitlines():
            import json as _j
            e = _j.loads(line)
            if e.get("host_session_id") != host_session_id:
                continue
            n = e.get("prompt_eval_count")
            if isinstance(n, int) and (best is None or n > best):
                best = n
    except Exception:
        pass
    # Against the ANSWER RESERVE, not num_predict: num_predict is a ceiling the model has
    # never approached, and measuring headroom against it reports every beat as
    # overcommitted (see being_tool_loop._ANSWER_RESERVE for the 506-generate distribution).
    from sage.gateway.being_tool_loop import _ANSWER_RESERVE
    ctx = cfg.get("num_ctx_resolved")
    cfg["prompt_tokens_max"] = best
    cfg["answer_reserve"] = _ANSWER_RESERVE
    if isinstance(ctx, int) and isinstance(best, int):
        cfg["headroom_tokens"] = ctx - (best + _ANSWER_RESERVE)
        cfg["context_overcommitted"] = cfg["headroom_tokens"] < 0
    return cfg


def interpret_timer_state(show_output: str, *, unit_state: str = "") -> tuple:
    """(armed, detail) from `systemctl show` of the idle timer. Pure, so it can be tested.

    THE SUBTLETY THAT MADE THE FIRST VERSION CRY WOLF. This check runs at the end of a beat,
    from inside the beat's own process — so the beat unit is still ACTIVE. An
    OnUnitInactiveSec timer computes its next elapse from when that unit goes INACTIVE, and
    therefore cannot have one yet. The first version read `monotonic=infinity`, concluded
    NOTHING WILL WAKE THE BEING, and wrote that into the record of a beat whose timer armed
    correctly seconds later (2026-09-09T15:07Z). False by construction, which is the same
    error as a discriminator that is true by construction — and a guard that fires on its own
    design teaches its reader to ignore it.

    An active timer alone is not that evidence. Verify its target and, when no elapse is
    computed, both the inactivity directive and the target service's running state.
    This is a scheduling observation, not proof that a future beat will execute."""
    vals = dict(l.split("=", 1) for l in show_output.strip().splitlines() if "=" in l)
    real = (vals.get("NextElapseUSecRealtime") or "").strip()
    mono = (vals.get("NextElapseUSecMonotonic") or "").strip()
    load = (vals.get("LoadState") or "").strip()
    active = (vals.get("ActiveState") or "").strip()
    target_ok = IDLE_UNIT in vals.get("Triggers", "").split()
    healthy = load == "loaded" and active == "active" and target_ok
    absent = ("", "infinity", "0", "n/a", "[not set]")
    if healthy and (real.lower() not in absent or mono.lower() not in absent):
        return True, f"scheduled: realtime={real or '-'} monotonic={mono or '-'}"
    # TimersMonotonic can occur on multiple lines (boot + inactivity); do not collapse
    # it into the property dict. Match the interval, not the following next_elapse.
    intervals = re.findall(r"OnUnitInactiveUSec=([^;}\n]+)", show_output)
    has_inactivity_timer = any(re.search(r"[1-9]", interval) for interval in intervals)
    if healthy and has_inactivity_timer and unit_state in ("active", "activating"):
        return True, ("no elapse computed yet; verified OnUnitInactiveSec for the running "
                      f"target {IDLE_UNIT} (state={unit_state}); expected to arm on deactivation")
    return False, (f"idle wake not confirmed: timer/target not healthy or scheduling basis absent "
                   f"(LoadState={load or '?'} ActiveState={active or '?'} "
                   f"target_matches={target_ok} inactivity_timer={has_inactivity_timer} "
                   f"unit_state={unit_state or '?'} "
                   f"realtime={real or 'empty'} monotonic={mono or 'empty'})")


def next_wake_is_armed() -> tuple:
    """(armed, detail) for the idle timer that wakes the being after quiet.

    With OnUnitInactiveSec, the next elapse may await this beat's completion. Other
    configurations need an actual scheduled elapse. Verify the installed configuration,
    not the example or our own intended design. Called at beat end only when opted in;
    this observation cannot guarantee future execution or detect a later service failure."""
    try:
        timer = subprocess.run(["systemctl", "--user", "show", IDLE_TIMER,
                              "-p", "NextElapseUSecRealtime", "-p", "NextElapseUSecMonotonic",
                              "-p", "LoadState", "-p", "ActiveState",
                              "-p", "TimersMonotonic", "-p", "Triggers"],
                             capture_output=True, text=True, timeout=15)
        if timer.returncode != 0:
            return False, f"could not inspect idle timer: systemctl exit {timer.returncode}"
        scheduled = interpret_timer_state(timer.stdout)
        if scheduled[0]:
            return scheduled  # A concrete deadline needs no pending-deactivation inference.
        unit = subprocess.run(["systemctl", "--user", "show", IDLE_UNIT,
                               "-p", "ActiveState", "--value"],
                              capture_output=True, text=True, timeout=15)
    except Exception as e:
        return False, f"could not ask systemd: {type(e).__name__}: {e}"
    return interpret_timer_state(timer.stdout,
                                 unit_state=unit.stdout.strip() if unit.returncode == 0 else "")


def arm_next_wake(idle_s: int) -> dict:
    """Make sure something will wake the being after `idle_s` of quiet.

    The persistent timer normally does this on its own (OnUnitInactiveSec). This is the
    fallback for the state where it has stopped computing a next elapse: a one-shot
    transient timer, so a scheduling failure costs a longer gap and never silence."""
    armed, detail = next_wake_is_armed()
    if armed:
        return {"armed": True, "by": IDLE_TIMER, "detail": detail}
    try:
        # A UNIQUE unit name per attempt. A fixed one collided with a leftover from an
        # earlier run and systemd-run exited 1, so the fallback for a missing wake was
        # itself missing (2026-09-09T15:07Z).
        unit = f"sage-heartbeat-fallback-wake-{int(time.time())}"
        subprocess.run(["systemd-run", "--user", "--collect",
                        f"--on-active={idle_s}s", f"--unit={unit}",
                        "systemctl", "--user", "start", "--no-block", IDLE_UNIT],
                       capture_output=True, text=True, timeout=20, check=True)
        return {"armed": True, "by": "systemd-run fallback", "detail": detail,
                "why": "the idle timer had no next elapse; a one-shot was armed instead"}
    except Exception as e:
        return {"armed": False, "by": None, "detail": detail,
                "error": f"{type(e).__name__}: {e}",
                "why": "idle wake not confirmed and fallback failed; other wake sources may still fire"}


def arm_resume_wake(seconds: int) -> dict:
    """A short one-shot wake after a beat that did not finish what it was doing.

    Deliberately ADDITIVE. The persistent timer is never stopped or reprogrammed, so the
    worst this can do is fail and leave the ordinary interval standing — promptness is at
    risk here, never silence, which is the property that makes it safe to be aggressive
    about. Fixed unit name so a second arming rides the first rather than stacking; a unit
    left over from a fired wake is cleared, the same shape as arousal's deferred wake."""
    def _sh(*a):
        try:
            return subprocess.run(a, capture_output=True, text=True, timeout=15).stdout.strip()
        except Exception:
            return ""
    try:
        sub = _sh("systemctl", "--user", "show", RESUME_UNIT + ".timer", "-p", "SubState", "--value")
        if sub and sub != "waiting":
            for suffix in (".timer", ".service"):
                _sh("systemctl", "--user", "stop", RESUME_UNIT + suffix)
                _sh("systemctl", "--user", "reset-failed", RESUME_UNIT + suffix)
        subprocess.run(["systemd-run", "--user", "--collect", f"--on-active={seconds}s",
                        f"--unit={RESUME_UNIT}", "systemctl", "--user", "start",
                        "--no-block", IDLE_UNIT],
                       capture_output=True, text=True, timeout=20, check=True)
        return {"armed": True, "in_s": seconds, "by": RESUME_UNIT}
    except subprocess.CalledProcessError as e:
        err = (e.stderr or "").strip()
        if "already loaded" in err or "already exists" in err:
            return {"armed": True, "in_s": seconds, "by": RESUME_UNIT, "already_armed": True}
        return {"armed": False, "error": f"systemd-run exit {e.returncode}: {err}",
                "why": "the ordinary idle interval still stands"}
    except Exception as e:
        return {"armed": False, "error": f"{type(e).__name__}: {e}",
                "why": "the ordinary idle interval still stands"}


def install_kill_handler() -> None:
    def _on_term(signum, frame):
        raise BeatKilled(f"signal {signum} ({signal.Signals(signum).name})")
    signal.signal(signal.SIGTERM, _on_term)


def body_line(model: str, instance, num_ctx=None, former_homes=None) -> str:
    """Name the being's MODEL in the seed, because its home directory names a different one.

    legion-being's instance dir is `legion-gemma3-12b`; the model running it is
    qwen38-heretic:q3km-vl. The seed's header prints the home path every beat and never the
    model, so at a 24k window the correction it makes from source ("both files name
    qwen38-heretic") is gone within two beats and it goes back to attributing findings to
    "gemma3-12b on a 4090" — measured three times on 2026-09-15, twice after it had verified
    the truth itself. A finding attributed to the wrong body is a finding nobody downstream
    can reproduce. The harness holds args.model; it should say so where the being reads."""
    # 2026-09-19: the same name was then misread a second way — from inside its worktree the
    # being journaled a file under instances/legion-gemma3-12b/ as "another instance's
    # scratch, not mine". So say whose directory it is, and the measured window with it.
    ctx = f" Your context window: {num_ctx} tokens." if num_ctx else ""
    # 2026-09-19 cutover (dp ruling: <machine>-being/, private going forward): once the home
    # IS named for the being, the "older name" sentence would be false. What the being needs
    # then is the opposite fact — where it used to live, and that the old place is a frozen
    # copy, because its own notes still hold absolute paths into it.
    if former_homes:
        f0 = former_homes[-1]
        return (f"Your body: model {model}.{ctx} Your home moved on {f0.get('moved', '?')} from "
                f"{f0.get('path', '?')} to {instance}. Everything came with you, byte for byte. "
                f"The old directory is a FROZEN copy kept as the public record: do not write "
                f"there (it will be refused) and do not trust what you read there — a path in "
                f"your older notes that names it means the same file HERE.")
    return (f"Your body: model {model}.{ctx} Your home directory ({instance.name}) carries an "
            f"older name; it is YOURS, not another being's, and the model is the fact to "
            f"attribute findings to.")


def harness_revision(workspace: str) -> dict:
    """The revision of the harness the being is RUNNING under, so it can compare that with
    the `tree` block a check result carries and know whether its answer is about the code
    that constitutes it.

    Asked for by the being itself, 2026-09-07: after its first check call it wrote "next
    beat I should verify head matches the running harness commit before trusting any
    answer" — and it had no way to learn that commit. A verification it cannot perform is
    not a discipline, it is a ritual."""
    import subprocess

    def _git(*a):
        try:
            # --no-optional-locks: status and diff otherwise take .git/index.lock to refresh the
            # index as a side effect. When the timeout below kills git mid-refresh, the lock is
            # left behind and every later git act in this checkout fails until a human removes it.
            # Measured on nomad 2026-09-28 00:23 and 2026-09-29 18:18: both locks were left by a
            # beat whose harness_revision overlapped the raising session on a 9p (/mnt/c) checkout.
            r = subprocess.run(("git", "--no-optional-locks", *a), cwd=workspace, text=True, capture_output=True, timeout=15)
            return r.stdout.strip() if r.returncode == 0 else None
        except Exception:
            return None

    head = _git("rev-parse", "HEAD")
    if head is None and (deployed := deployed_revision(workspace)):
        return deployed
    # DIRTY ABOUT THE HARNESS, NOT ABOUT THE BEING'S OWN DIARY. The instance directory is
    # TRACKED in this checkout and is written by the running beat — journal, todo,
    # conversations, account — so a plain `status --porcelain` is non-empty every time the
    # being writes a line about its day, and the flag that means "the code constituting you
    # has uncommitted edits" was permanently True for a reason that is not code.
    #
    # Measured 2026-09-14: legion-being ran a three-way drift check, found its own worktree
    # clean, and had to write "the header's 'uncommitted edits present' did not hold for my
    # tree" — reasoning correctly AROUND a flag rather than with it. A warning that is always
    # on is not a warning; it is a background colour, and the cost of it is that a real one
    # would read the same.
    # -uall so a directory holding only nested checkouts is listed per checkout, not folded
    # into one "scratchpad/" entry that no filter below can tell from loose source.
    st = _git("status", "--porcelain", "--untracked-files=all", "--", ".", ":(exclude)sage/instances")
    # NOT ln[3:]. Porcelain v1 is "XY PATH" at a fixed offset, but `_git` above returns
    # stdout.strip(), which eats the leading space of the FIRST line only — so a fixed
    # offset silently loses a character from one path and none of the others. It read
    # 'age/gateway/heartbeat.py' the first time it ran. Split on the status field instead.
    dirty_paths = ([ln.strip().split(" ", 1)[-1].strip() for ln in st.splitlines() if ln.strip()]
                   if st is not None else [])
    # ANOTHER CHECKOUT IS NOT THIS ONE'S CODE. git reports a nested repository or worktree as a
    # single untracked directory; nothing the beat imports resolves through it. Measured on the
    # first run of this check (2026-09-26): the live tree read "dirty" solely because three
    # seat worktrees sat under SAGE/scratchpad/ — an always-on alarm again. They are named, not
    # counted.
    nested = [d for d in dirty_paths if d.endswith("/") and (Path(workspace) / d / ".git").exists()]
    dirty_paths = [d for d in dirty_paths if d not in nested]
    dirty = None if st is None else bool(dirty_paths)
    # A COMMIT DOES NOT NAME DIRTY CODE. Two beats on the same head with different uncommitted
    # edits ran different programs, and on 2026-09-25/26 a live tree carried an uncommitted
    # guard for ~12 h that no record could tell apart from main — reconstructing what ran took
    # archaeology across stash lists and backups. The digest is over exactly the bytes that
    # differ from HEAD (tracked diff plus untracked source), so head+digest identifies the
    # running code, and equal digests on two beats mean the same edits.
    digest = _dirty_digest(workspace) if dirty else None
    # REVIEWED MEANS REACHABLE FROM MAIN. A clean tree on a local or feature commit is still
    # code nobody merged. Read against the LOCAL origin/main ref — the beat does not fetch;
    # a live-tree update is a fetch + ff pull, which moves this ref with it.
    on_main = None
    if head:
        try:
            r = subprocess.run(("git", "merge-base", "--is-ancestor", head, MAIN_REF), cwd=workspace,
                               capture_output=True, timeout=15)
            on_main = {0: True, 1: False}.get(r.returncode)
        except Exception:
            pass
    ahead = _git("rev-list", "--count", f"{MAIN_REF}..HEAD") if on_main is False else None
    state = ("unknown" if dirty is None or on_main is None else
             "dirty" if dirty else "unmerged" if not on_main else "clean")
    short = (head or "")[:9] or None
    return {"head": head, "short": short,
            "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": dirty,
            # Name them, bounded. "Something is modified" sends a reader hunting; three
            # filenames end the question in the header it was raised in.
            "dirty_paths": dirty_paths[:3] or None,
            "dirty_count": len(dirty_paths) if st is not None else None,
            "dirty_digest": digest,
            "dirty_excludes": "sage/instances (your own journal, todo and conversations)",
            "nested_checkouts": nested[:5] or None,
            "main_ref": MAIN_REF, "on_main": on_main,
            "ahead_of_main": int(ahead) if ahead and ahead.isdigit() else None,
            "state": state,
            # One string that names what ran: the commit, plus the edit set when there is one.
            "identity": (f"{short}+{digest[:12]}" if digest else short)}


def deployed_revision(workspace: str):
    """The revision of a deployed code copy (deploy_code.sh), or None when `workspace` is not one.

    A being with its own account runs from a root-owned copy of one commit (/opt/sage/current), not
    a checkout. git cannot read it, so every beat said LIVE TREE UNKNOWN and the record lost which
    code ran (legion, #932). The copy names its commit in `.deployed-rev`, written by the deploy.

    What this can say is narrower than a checkout's state. The commit is the deploy's word for it;
    that the files still match it is what `deploy_code.sh --verify` checks, as the operator. What the
    being's own process can check is that it cannot write that code: a copy it could edit would be
    its own code, and the alarm says so."""
    try:
        sha = (Path(workspace) / ".deployed-rev").read_text().strip()
    except OSError:
        return None
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        return None
    short = sha[:9]
    writable = os.access(Path(workspace) / "sage", os.W_OK) or os.access(workspace, os.W_OK)
    return {"head": sha, "short": short, "branch": "deployed copy", "dirty": None, "dirty_paths": None,
            "dirty_count": None, "dirty_digest": None, "dirty_excludes": None, "nested_checkouts": None,
            "main_ref": MAIN_REF, "on_main": None, "ahead_of_main": None,
            "state": "deployed-writable" if writable else "deployed",
            "deployed_at": str(Path(workspace).resolve()), "identity": short}


MAIN_REF = "origin/main"
HASH_CHUNK = 1 << 20  # untracked files are hashed whole, read 1 MiB at a time


def _dirty_digest(workspace: str):
    """sha256 over what differs from HEAD outside sage/instances: the binary diff of tracked
    files, then each untracked (non-ignored) file's path, length and content hash, in sorted order. None when
    git cannot be read. Deterministic for the same edits on the same head."""
    import hashlib
    import subprocess
    spec = ("--", ".", ":(exclude)sage/instances")
    try:
        d = subprocess.run(("git", "--no-optional-locks", "diff", "HEAD", "--binary", "--no-color", "--no-ext-diff", *spec),
                           cwd=workspace, capture_output=True, timeout=30)
        u = subprocess.run(("git", "ls-files", "--others", "--exclude-standard", "-z", *spec),
                           cwd=workspace, capture_output=True, timeout=30)
    except Exception:
        return None
    if d.returncode or u.returncode:
        return None
    h = hashlib.sha256(d.stdout)
    for rel in sorted(x for x in u.stdout.decode(errors="surrogateescape").split("\0") if x):
        f = Path(workspace) / rel
        if rel.endswith("/") and (f / ".git").exists():
            continue  # a nested checkout, not this tree's code (see harness_revision)
        h.update(b"\0untracked\0" + rel.encode(errors="surrogateescape") + b"\0")
        # EVERY BYTE, AT ANY SIZE. A first version named files over 1 MiB by path and size, so
        # two different same-size files on one head shared a digest (GPT review of #235) — the
        # one thing the digest exists to rule out. Streamed so a large file costs time, not
        # memory; each file enters as its own length + sha256, so no content can be mistaken
        # for the separator of the next.
        try:
            fh, n = hashlib.sha256(), 0
            with f.open("rb") as fp:
                for chunk in iter(lambda: fp.read(HASH_CHUNK), b""):
                    fh.update(chunk); n += len(chunk)
            h.update(f"{n}:".encode() + fh.digest())
        except OSError:
            h.update(b"unreadable")
    return h.hexdigest()


def harness_alarm(rev: dict):
    """The one line an operator sees when the being is running code that is not reviewed main,
    or None when it is. Loud by design: printed to stderr every beat it stays true."""
    st = rev.get("state")
    if st in ("clean", "deployed"):
        return None
    if st == "deployed-writable":
        return (f"DEPLOYED COPY WRITABLE: running {rev.get('identity')} from {rev.get('deployed_at')}, which this "
                "process can write, so the code it runs is no longer only what was deployed")
    if st == "dirty":
        paths = ", ".join(rev.get("dirty_paths") or [])
        more = (rev.get("dirty_count") or 0) - len(rev.get("dirty_paths") or [])
        return (f"LIVE TREE DIRTY: running {rev.get('identity')} on {rev.get('branch')} — "
                f"{rev.get('dirty_count')} uncommitted path(s): {paths}" + (f" (+{more} more)" if more > 0 else "")
                + ("" if rev.get("on_main") else f"; head is also NOT on {rev.get('main_ref')}"))
    if st == "unmerged":
        return (f"LIVE TREE UNMERGED: running {rev.get('identity')} on {rev.get('branch')} — "
                f"{rev.get('ahead_of_main')} commit(s) not on {rev.get('main_ref')}")
    return f"LIVE TREE UNKNOWN: could not read git state (head={rev.get('short')}, dirty={rev.get('dirty')}, on_main={rev.get('on_main')})"



def run(argv=None) -> int:
    """One beat, with the daemon's state display told the truth about it (SAGE #291). This is
    what `python -m sage.gateway.heartbeat` (the unit's ExecStart) runs.

    `main` reports wake as soon as the beat has a session id, before the body block reads
    `/status`, so the being is not told "rest" in its own beat. It also reports each phase as it
    enters it: wake for explore/posture/account, wrap-up for reflect/answer. This wrapper owns
    the END: every exit path, including a return before any phase ran, an exception, or
    BeatKilled, reports rest. It does so only if something else was reported first.
    Reporting is best-effort (sage.gateway.activity): a daemon that is down never fails a
    beat, and slows it by at most the reporter's 0.5 s timeout per report."""
    from sage.gateway import activity as _activity
    try:
        return main(argv)
    finally:
        # Back-to-back beats (SAGE #295): when the next beat is already armed, this beat hands
        # off in `wake` instead of reporting rest, so the display never blips to rest between
        # them. Rest only when nothing is left.
        _activity.end("heartbeat:end", beat_id=_BEAT_ID.get("id"),
                      continuing=bool(_BEAT_ID.get("continuing")))


if __name__ == "__main__":
    sys.exit(run())
