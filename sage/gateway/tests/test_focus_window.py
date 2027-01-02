# SPDX-License-Identifier: AGPL-3.0-or-later
"""The focus-first window (focus_window.py), through the real heartbeat.main on a made-up home: no model, no gate.

Off, the beat is what it was. On, a block is whole because something on this beat needs it, else at most one line that
really opens what it names; doubt shows the block; and only what reached the model is remembered as shown."""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway import being_settled, conversations as conv, focus_window as fw, reference_f1a  # noqa: E402
from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict, ResultEnvelope  # noqa: E402
from sage.gateway.tests import synthetic_home as synth  # noqa: E402

ME = synth.MEMBER
CALM_CEILING = 3500


@pytest.fixture
def home(tmp_path, monkeypatch):
    """home(**build options) -> Beats, with the opt-in on and every Plan kept (the record holds no text)."""
    made = []

    def make(num_ctx=20480, on=True, **kw):
        if on:
            kw["focus_window"] = True
        b = synth.Beats(synth.build(tmp_path, num_ctx=num_ctx, **kw), tmp_path, monkeypatch, num_ctx=num_ctx)
        real = fw.plan

        def plan(**s):
            b.plan = real(**s)
            return b.plan
        monkeypatch.setattr(fw, "plan", plan)
        made.append(b)
        return b
    return make


def _ok(effector, args=None, **kw):
    env = ResultEnvelope(ok=kw.pop("ok", True), result=kw.pop("result", {}), error=kw.pop("error", None))
    return BeingIntent(effector, args or {}), env


def _form(b, name):
    return b.block(name)["form"]


# ---------------------------------------------------------------- off

@pytest.mark.parametrize("value", ["absent", False, "no", 1, None])
def test_off_the_prompts_are_exactly_what_compose_returned(home, monkeypatch, value):
    b = home(on=False, waiting=True)
    if value != "absent":
        b.config(focus_window=value)
    monkeypatch.setattr(fw, "Plan", lambda *a: pytest.fail("the module ran with the opt-in off"))
    composed = []
    real = b.hb.compose
    monkeypatch.setattr(b.hb, "compose", lambda *a, **k: composed.append(real(*a, **k)) or composed[-1])
    b.run()
    # the preflight renders the seed at several sizes and sends one of them, unchanged
    assert (b.calls[0]["messages"], b.posture) in composed
    assert "# Your own state" in b.explore and "## journal.md (tail)" in b.explore
    assert "focus_window" not in b.rec and "in_window" not in b.rec["recall_query"]
    assert not [f for f in reference_f1a.FOCUS_OWNED if (b.inst / f).exists()]


def test_the_opt_in():
    from sage.gateway.heartbeat import focus_window_on
    assert all(focus_window_on({"focus_window": v}) for v in (True, "on", "true"))
    assert not any(focus_window_on(c) for c in (None, {}, {"focus_window": False}, {"focus_window": "yes"},
                                                {"focus_window": 1}))


# ---------------------------------------------------------------- calm

def test_a_calm_beat_fits_the_ceiling_and_every_condition_is_quiet(home):
    b = home(run_census=True, beat_health=True)
    from sage.gateway import run_census
    (b.inst / run_census.CACHE).write_text(json.dumps({
        "python": "3.12", "modules": {m: "1.0" for m in run_census.DEFAULT_MODULES}, "tools": {}, "network": False,
        "measured_at": "2027-01-01 00:00 UTC", "ts": time.time() + 9e6}))
    b.run().run()
    size = len(b.system) + len(b.explore)
    assert size <= CALM_CEILING, size
    whole = {x["name"] for x in b.rec["focus_window"]["blocks"] if x["form"] == fw.FULL}
    assert whole == {"identity", "acting", "beat", "ask"}
    assert b.rec["focus_window"]["focus"] == {"kind": "want"}
    for head in (fw.INDEX_HEAD, fw.NOW_HEAD):
        assert head in b.explore
    assert b.explore.rstrip().endswith("One thing done with attention is enough.")
    assert "Nobody is waiting" in b.explore


def test_a_newborn_beat_names_nothing_that_is_not_there(home):
    b = home(newborn=True)
    b.run().run()
    assert len(b.system) + len(b.explore) <= CALM_CEILING
    assert "None is written yet" in b.explore and "no todo list yet" in b.explore
    assert {x["name"] for x in b.rec["focus_window"]["blocks"] if x["form"] != fw.ABSENT} >= {"files", "todo", "ask"}
    for name in ("self", "settled_index", "from_the_seat", "want", "entrustment", "session"):
        assert _form(b, name) == fw.ABSENT, name


# ---------------------------------------------------------------- the record

def test_the_recorded_blocks_are_what_was_sent(home):
    b = home(waiting=True)
    for _ in range(2):
        b.run()
        rec, sent = b.rec["focus_window"], {"system": b.system, "explore": b.explore, "posture_turn": b.posture}
        blocks = {x.name: x for x in b.plan._all()}
        assert sorted(x["name"] for x in rec["blocks"]) == sorted(blocks)
        used = dict.fromkeys(sent, 0)
        for r in rec["blocks"]:
            text, where = blocks[r["name"]].text(), r["slot"] if r["slot"] in sent else "explore"
            assert r["chars"] == len(text) and (r["form"] == fw.ABSENT) == (not text), r
            assert sent[where].count(text) == 1 or not text, r["name"]
            used[where] += len(text)
        assert rec["chars"] == {k: len(v) for k, v in sent.items()}
        # what no block accounts for is headings and blank lines, nothing else
        for where, text in sent.items():
            heads = sum(len(h) for h in (fw.INDEX_HEAD, fw.NOW_HEAD)) if where == "explore" else 0
            assert 0 <= len(text) - used[where] - heads <= 2 * len(rec["blocks"]), where
        assert sum(b.rec["prompt_parts"]["chars"][k] for k in
                   ("posture", "state", "recall", "inbox", "digest", "museum", "other")) == sum(map(len, sent.values()))


def test_the_record_holds_no_words_of_the_home(home):
    b = home(waiting=True)
    b.run()
    said = json.dumps(b.rec["focus_window"]).lower()
    assert not [w for w in synth.WORDS + synth.SETTLED if re.search(rf"\b{w}\b", said)]


# ---------------------------------------------------------------- each condition, firing (quiet: the calm beat above)

def _todo(b, line):
    with open(b.inst / "todo.md", "a") as f:
        f.write(f"\n{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC\nadded:\n- {line}\n")


def _say(b, cid, who, text):
    return conv.append(b.inst, cid, speaker=who, text=text, enforce_write=False, via="say")["seq"]


def _rulings(b):
    b.disp.requests = [{"request_id": "scope-0123456789ab", "path": "/srv/x", "decision": "refused",
                        "decided_by": "dp", "decision_reason": "that file does not exist"}]


def _appeal(b):
    b.disp.appeals = [{"deny_hash": "d" * 64, "status": "ruled",
                       "ruling": {"verdict": "upheld", "adjudicator": "dp", "ruled_at": "2027", "rationale": "as said"}}]


def _closed(b):
    (b.inst / "todo.retired-thread-1.md").write_text(
        "> RETIRED 2026-12-30 10:00Z with retire_thread. Topic words: brass sextant.\n"
        "> No longer current: the sextant was returned\n")
    _todo(b, "look for the brass sextant")


def _session(b):
    (b.inst / "sessions").mkdir()
    (b.inst / "sessions" / "session_004.json").write_text(json.dumps({"phase": "p", "conversation": [
        {"speaker": "tutor", "text": "what would you like to remember?"},
        {"speaker": "SAGE", "text": "I would like to remember the sound of the harbor bell."}]}))


def _mail(b):
    b.disp.notices = [{"id": 9, "kind": "coordination", "from_plugin": "seat", "queued_at": "2027-01-01T00:00:00Z",
                       "pointer_uri": "hestia://notice/9"}]


def _last(b, **kw):
    """Change fields of the last beat's record: what the next beat reads about the one before it."""
    p = b.inst / "heartbeats.jsonl"
    *rest, last = p.read_text().strip().splitlines()
    p.write_text("\n".join(rest + [json.dumps({**json.loads(last), **kw})]) + "\n")


def _noted(b):
    last = being_settled.read(b.inst)[0][0]
    conv.create(b.inst, "s2", title="s2", participants=["s2", ME], writable_by=["s2", ME])
    time.sleep(1.1)         # the note must be from after the entry
    seq = _say(b, "s2", "s2", "the lintel is not where you settled it is")
    being_settled.seat_note(b.inst, last["id"], "s2", seq, "the lintel has moved")
    _say(b, "s2", ME, "thank you")


CONDITIONS = {
    # block: (what makes its condition hold, words the block then carries)
    "waiting": (lambda b: _say(b, "dp", "dp", "Where is the brass sextant?"), "Where is the brass sextant?"),
    "recall": (lambda b: _say(b, "dp", "dp", "Where is the amber orchard?"), "From your own home"),
    "settled": (lambda b: _todo(b, being_settled.read(b.inst)[0][3]["question"]) or b.config() or
                (b.inst / "account.json").unlink(), "[s4"),
    "entrustment": (lambda b: (b.inst / "entrustment.md").write_text("# Entrusted\n\nthe brass sextant"), "sextant"),
    "self": (lambda b: __import__("sage.gateway.being_self", fromlist=["x"]).edit(
        b.inst, "values", "the brass sextant", why="x"), "sextant"),
    "from_dp": (lambda b: (b.inst / "notes/from-dp.md").write_text("the brass sextant"), "sextant"),
    "from_the_seat": (lambda b: (b.inst / "notes/from-the-seat.md").write_text("the brass sextant"), "sextant"),
    "session": (_session, "harbor bell"),
    "closed_threads": (_closed, "the sextant was returned"),
    "files_and_runs": (lambda b: (b.inst / "scratch/probe.py").write_text("x = 1\n") and
                       _todo(b, "wait, probe.py is still running"), "probe.py: sha"),
    "services": (lambda b: setattr(b, "up", False), "NOT reachable"),
    "recent_asks": (lambda b: (b.inst / "asks_sent.jsonl").write_text(
        "".join(json.dumps({"t": time.time() - i, "peer": "other-being"}) + "\n" for i in range(2))), "other-being: 2"),
    "reach": (_rulings, "that file does not exist"),
    "appeals": (_appeal, "upheld, by dp"),
    "after_a_refusal": (lambda b: b.traces.update({0: [(BeingIntent("run", {}), NS(
        ok=False, refused=True, pending=False, error="no", result=None, witness_id=None, verdict=None))]}) or b.run()
        or None, "- appeal: after a refusal"),
    "skills": (lambda b: _todo(b, "the traceback came back"), "<- matches now: traceback"),
    "inbox": (_mail, "hestia://notice/9"),
    "todo_closed": (lambda b: (b.inst / "todo.md").open("a").write(
        f"\n{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC\ndone:\n- all: harbor\n"), "your `all: harbor`"),
    "window": (lambda b: _last(b, explore={**b.rec["explore"], "window_full": {"cause": "preflight"}}), "tune"),
    "beat_health": (lambda b: b.config(beat_health=True) or _last(
        b, next_beat={"continuing": True, "stay_awake": "I will mend the brass sextant"}) or b.run() and None,
        "mend the brass sextant"),
    "replies": (lambda b: (b.forum / "other-to-synth-2026-12-31.md").write_text(
        f"---\nfrom: other-being\nto: {ME}\ndate: {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}\n---\n\n"
        "The brass sextant is in the harbor."), "The brass sextant is in the harbor."),
    "harness": (lambda b: b.harness.update(short="fff0000"), "fff0000 on main"),
    "body": (lambda b: b.body.update(perception={"live": True, "descriptor": "a lamp is lit", "eyes": 1,
                                                 "eyes_live": 1}), "a lamp is lit"),
    "home_name": (lambda b: b.config(former_homes=[{"path": "/srv/old", "moved": "2026-12-01"}]), "FROZEN copy"),
    "people": (lambda b: b.config(rhythms=[{"who": "dp", "asleep_from": "00:00", "asleep_to": "23:59", "tz": "UTC"},
                                           {"who": "dp", "asleep_from": "23:59", "asleep_to": "00:00", "tz": "UTC"}]),
               "may simply mean sleep"),
    "vision": (lambda b: b.traces.update({0: [_ok("camera")]}) or b.run() or None, "Vision: NO frame"),
}


@pytest.mark.parametrize("name", CONDITIONS)
def test_a_condition_that_holds_shows_its_block_whole(home, name):
    b = home()
    b.run()
    assert _form(b, name) != fw.FULL or name in ("self", "from_the_seat"), "quiet before"
    make_true, words = CONDITIONS[name]
    b.run()
    assert _form(b, name) != fw.FULL
    make_true(b)
    b.traces = {} if name not in ("after_a_refusal", "vision") else b.traces
    b.run()
    got = b.block(name)
    assert got["form"] == fw.FULL, got
    assert words in b.explore and "error" not in got
    # and nothing else fell over on the way
    assert not [x for x in b.rec["focus_window"]["blocks"] if x.get("error")]


def test_a_measured_line_about_runs_stays_when_the_block_does_not(home):
    b = home()
    (b.inst / "scratch/probe.py").write_text("x = 1\n")
    _say(b, "seat", ME, "[request_run] scratch/probe.py")
    b.run().run()
    assert _form(b, "files_and_runs") == fw.LINE
    assert "nothing of yours is running, and a request of yours is waiting for 1 file" in b.explore


def test_a_run_answered_since_the_last_beat_is_shown_once(home):
    b = home()
    (b.inst / "scratch/probe.py").write_text("x = 1\n")
    b.run()
    time.sleep(1.1)
    _say(b, "seat", "seat", "[request_run] I ran scratch/probe.py (sha256 0123456789ab): exit code 0")
    b.run()
    assert _form(b, "files_and_runs") == fw.FULL
    assert "exit code 0" in b.explore and _form(b, "waiting") == fw.FULL, "the answer itself is a turn to it"


def test_the_run_box_and_the_declines_are_shown_apart(home):
    """A count of declines is in no file, so it is never folded into a block that can become a line (NOVA on #838)."""
    b = home(run_census=True)
    from sage.gateway import run_census
    (b.inst / run_census.CACHE).write_text(json.dumps({
        "python": "3.12", "modules": {m: "1.0" for m in run_census.DEFAULT_MODULES}, "tools": {}, "network": False,
        "measured_at": "2027-01-01 00:00 UTC", "ts": time.time() + 9e6}))
    b.run()
    assert (_form(b, "run_box"), _form(b, "run_declines")) == (fw.LINE, fw.ABSENT)
    _say(b, "seat", "seat", "[request_run] I did not run scratch/a.py: it would install a package")
    _say(b, "seat", ME, "I see")
    b.run()
    assert (_form(b, "run_box"), _form(b, "run_declines")) == (fw.LINE, fw.FULL)
    assert "the seat declined 1 that would install packages" in b.explore
    _todo(b, "install scipy in the box")
    b.run()
    assert _form(b, "run_box") == fw.FULL and "scipy imports in your box (1.0)" in b.explore


def test_senses_and_the_museum(home, monkeypatch):
    from sage.gateway import being_join, museum_offer
    b = home()
    monkeypatch.setattr(museum_offer, "offer", lambda *a, **k: "- There is a museum on this machine.")
    monkeypatch.setattr(being_join, "presence_block", lambda *a, **k: ("a bell rang", {"count": 1}))
    (b.inst / "museum").mkdir()
    b.run()
    assert "There is a museum on this machine." in b.explore and "a bell rang" in b.explore
    monkeypatch.setattr(being_join, "presence_block", lambda *a, **k: ("", {"count": 0}))
    b.run()
    assert (_form(b, "museum"), _form(b, "presence")) == (fw.LINE, fw.ABSENT)


def test_an_entry_the_seat_disagreed_with_is_whole_until_delivered(home):
    b = home()
    b.run()
    _noted(b)
    b.reached = False
    b.run()
    assert _form(b, "settled") == fw.FULL and "the lintel has moved" in b.explore
    b.run()
    assert _form(b, "settled") == fw.FULL, "the last one never reached the model"
    b.reached = True
    b.run().run()
    assert _form(b, "settled") == fw.ABSENT


# ---------------------------------------------------------------- remembered as shown = shown

def _note(b, entry, says, at, seq=1, by="seat"):
    """A seat's note on a settled entry, in the file's own format, said at second `at`."""
    n = {"at": f"2027-01-01T00:00:{at:02d}Z", "id": entry["id"], "entry_at": entry["at"], "by": by, "conv": by,
         "seq": seq, "said_at": "2027-01-01T00:00:00Z", "says": says}
    with open(b.inst / being_settled.SEAT_NOTES, "a") as f:
        f.write(json.dumps(n) + "\n")
    return being_settled.note_key(n)


def _told(b):
    return set(json.loads((b.inst / fw.SEEN_FILE).read_text()).get("seat_notes") or [])


def _printed(b, notes):
    return {k for k, says in notes.items() if f": {says}" in b.explore}


def test_every_fresh_seat_note_arrives_in_words_over_the_next_beats(home):
    b = home()
    b.run()
    es = being_settled.read(b.inst)[0]
    notes = {_note(b, es[i], f"disagreement number {i}.", at=10 + i): f"disagreement number {i}." for i in range(7)}
    arrived = []
    for want in (3, 3, 1):
        before = _told(b)
        b.run()
        got = _printed(b, notes)
        assert len(got) == want and not got & before
        assert _told(b) - before == got, "recorded is exactly what was printed"
        arrived += got
    assert sorted(arrived) == sorted(notes)
    b.run()
    assert not _printed(b, notes) and _form(b, "settled") == fw.ABSENT


def test_told_notes_that_are_newer_never_keep_an_untold_one_out(home):
    b = home()
    es = being_settled.read(b.inst)[0]
    q = es[3]["question"]
    for e in es[4:7]:           # four entries close to what the beat is about, so they are shown on every beat
        e["question"] = q
    (b.inst / "settled.json").write_text(json.dumps({"next": 99, "entries": es}))
    (b.inst / "account.json").unlink()
    _todo(b, q)
    told = {_note(b, e, f"old word {e['id']}.", at=50 + i): f"old word {e['id']}." for i, e in enumerate(es[4:7])}
    b.run()
    assert _printed(b, told) == set(told) == _told(b)
    fresh = {_note(b, es[0], "the word that must arrive.", at=5): "the word that must arrive."}
    b.run()
    assert _printed(b, fresh) == set(fresh) <= _told(b)
    assert len(_printed(b, told)) == 2, "the slots left over"


def test_two_notes_on_one_entry_both_arrive(home):
    b = home()
    b.run()
    e = being_settled.read(b.inst)[0][0]
    a = {_note(b, e, "the first word.", at=1, seq=4): "the first word."}
    z = {_note(b, e, "the second word.", at=2, seq=4, by="other"): "the second word."}
    b.run()
    assert (_printed(b, a), _printed(b, z)) == (set(a), set())
    b.run()
    assert _printed(b, z) == set(z)


def test_without_told_the_notes_printed_are_the_newest_as_before():
    notes = {f"s{i}": [{"id": f"s{i}", "at": f"{9 - i}", "seq": i, "by": "x"}] for i in range(5)}
    assert set(being_settled.notes_shown(notes)) == {"s0", "s1", "s2"}
    assert being_settled.notes_shown(notes) == being_settled.notes_shown(
        notes, told={being_settled.note_key(n[0]) for n in notes.values()})
    assert set(being_settled.notes_shown(notes, told=set())) == {"s2", "s3", "s4"}


@pytest.mark.parametrize("name,rel", [("from_the_seat", "notes/from-the-seat.md"), ("from_dp", "notes/from-dp.md")])
def test_a_long_letter_arrives_whole_part_by_part(home, name, rel):
    b = home()
    b.run()
    letter = "\n".join(f"Line {i} of the letter, with the brass sextant in it." for i in range(170))
    (b.inst / rel).write_text(letter)
    b.reached = False
    b.run()
    assert "Part 1 of" in b.explore
    b.reached, got = True, []
    while (b.run() and _form(b, name)) == fw.FULL:
        got += re.findall(r"Line (\d+) of the letter", b.explore)
        assert len(got) < 400
    assert got == [str(i) for i in range(170)]
    assert f"{rel}, unchanged since shown" in b.explore


def test_pages_lose_nothing():
    for text in ("", "a", "x" * 25, "ab\ncd\n" * 9 + "z" * 30 + "\nend"):
        got = fw.pages(text, 10)
        assert "".join(got) == text and all(0 < len(p) <= 10 for p in got)


def test_a_block_whose_seen_record_fails_is_shown_and_not_remembered():
    def seen():
        raise OSError
    b = fw._block("x", "measured", lambda: "due", lambda: "REAL TEXT", seen=seen)
    assert b.form == fw.FULL and b.text() == "REAL TEXT"
    assert b.error == "OSError" and b.record()["error"] == "OSError" and b.seen == {}


def test_a_block_that_failed_is_not_remembered():
    def fails():
        raise OSError
    for when, full in ((lambda: "due", fails), (fails, lambda: "text")):
        b = fw._block("x", "measured", when, full, seen=lambda: {"whole": {"x": {}}})
        assert b.form == fw.FULL and b.error == "OSError" and b.seen == {}
    # and what is remembered is read before what is shown
    order = []
    fw._block("x", "measured", lambda: "due", lambda: order.append("text") or "t", seen=lambda: order.append("seen"))
    assert order == ["seen", "text"]


def test_every_piece_of_mail_is_quoted_before_it_counts_as_shown(home):
    from sage.gateway.being_inbox_drain import DELIVERED_HEADING
    b = home()
    (b.inst / "notes/inbox").mkdir()
    b.disp.notices = [{"id": None, "kind": "coordination", "from_plugin": "seat", "pointer_uri": "hestia://notice/x"}]
    for i in range(5):
        p = b.inst / f"notes/inbox/m{i}.md"
        p.write_text(f"{DELIVERED_HEADING}\n\n~~~~\nThe words of ask {i}.\n~~~~\n")
        b.disp.notices.append({"id": i + 1, "kind": "coordination", "from_plugin": "seat", "pointer_uri": str(p)})
    got = []
    for waiting in (3, 1, 0):
        b.run()
        now = re.findall(r"The words of ask (\d)", b.explore)
        got.append(now)
        assert (f"{waiting} more not shown yet" in b.explore) == bool(waiting)
        seen = json.loads((b.inst / fw.SEEN_FILE).read_text())["inbox"]
        assert seen == sorted(str(int(x) + 1) for xs in got for x in xs)
    assert got[0][0] == "4" and sorted(sum(got, [])) == list("01234")


def test_a_statement_is_not_cut_and_then_forgotten(home):
    b = home()
    _say(b, "seat", "seat", "Start with the sextant. " + "amber " * 300 + "Then the harbor.")
    b.run()
    assert "Then the harbor." in b.explore and "cut here" not in b.explore


def test_a_turn_passed_over_by_an_answer_is_still_delivered(home):
    """Answering the newest turn moves the conversation's one seen mark past earlier turns nobody showed it."""
    b = home()
    for i in range(7):
        _say(b, "dp", "dp", f"Note number {i} about the sextant.")
    asked = _say(b, "dp", "dp", "What do you think?")
    def shown():
        text = next(x for x in b.plan._all() if x.name == "waiting").text()
        return re.findall(r"Note number (\d)", text)
    b.run()
    assert shown() == list("01234")
    conv.append(b.inst, "dp", speaker=ME, text="I think well of it.", enforce_write=False, via="say", extra={"answers": [asked]})
    conv.mark_seen(b.inst, ME, "dp", asked)
    b.run()
    assert shown() == list("56")
    b.run()
    assert _form(b, "waiting") == fw.ABSENT


def test_a_run_result_the_talk_moved_past_is_shown_as_old(home):
    b = home()
    conv.append(b.inst, "seat", speaker="seat", text="[request_run] I ran scratch/a.py: exit code 0",
                enforce_write=False, via="run-result")
    later = _say(b, "seat", "seat", "And a word after it.")
    conv.append(b.inst, "seat", speaker=ME, text="Yes.", enforce_write=False, via="say", extra={"answers": [later]})
    (b.inst / "conversations" / conv.SEEN_FILE).write_text(json.dumps({f"{ME}:seat": later - 2}))
    b.run()
    assert "I ran scratch/a.py" in b.explore and "an older turn" in b.explore


def test_appeals_and_replies_survive_a_seed_that_was_refused(home, monkeypatch):
    from sage.gateway import being_tool_loop
    b = home()
    _appeal(b)
    (b.forum / "other-to-synth-2026-12-31.md").write_text(
        f"---\nfrom: other-being\nto: {ME}\ndate: {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}\n---\n\n"
        "The brass sextant is in the harbor.")
    real = being_tool_loop.run_ollama_tool_turn

    def refused(*a, **k):
        res = real(*a, **k)
        res.generates = [{"window_full": "preflight", "retried": 0}] if not b.reached else [{"done_reason": "stop"}]
        return res
    monkeypatch.setattr(being_tool_loop, "run_ollama_tool_turn", refused)
    b.reached = False
    b.run().run()
    for reached in (False, True):
        b.reached = reached
        b.run()
        assert "upheld, by dp" in b.explore and "The brass sextant is in the harbor." in b.explore
    b.run()
    assert _form(b, "appeals") == _form(b, "replies") == fw.ABSENT


def test_a_newest_entry_something_measured_speaks_to_is_whole(home):
    b = home()
    being_settled.settle(b.inst, {"id": "s1", "reopen": "true", "why": "the list is full"})
    assert being_settled.settle(b.inst, {"question": "Is scope-0123456789ab granted?", "answer": "It is still pending",
                                         "evidence": "the beat said so", "why": "x"})[0]
    _rulings(b)
    b.run().run()
    assert _form(b, "settled") == fw.FULL and "refused by dp, in this beat's hestia read" in b.explore


@pytest.mark.parametrize("name,line", [
    ("from_the_seat", "notes/from-the-seat.md, unchanged"), ("self", "self.json"), ("reach", "hestia://reach"),
    ("inbox", "1 notice shown before and not opened")])
def test_what_was_delivered_is_a_line_on_the_next_beat(home, name, line):
    b = home()
    _rulings(b)
    _mail(b)
    b.run()
    assert _form(b, name) == fw.FULL
    b.run()
    assert _form(b, name) == fw.LINE and line in b.explore


def test_rulings_and_mail_survive_a_beat_that_reached_nobody(home):
    b = home()
    _rulings(b)
    _mail(b)
    b.reached = False
    b.run().run()
    assert _form(b, "reach") == _form(b, "inbox") == fw.FULL


# ---------------------------------------------------------------- doubt shows the block

def _boom(*a, **k):
    raise OSError("synthetic failure")


@pytest.mark.parametrize("name,where,attr,words", [
    ("files_and_runs", "sage.gateway.heartbeat", "files_and_runs", "files and runs: could not be read"),
    ("self", "sage.gateway.being_self", "read", "self: could not be read"),
    ("closed_threads", "sage.gateway.being_threads", "closed", ""),
    ("window", "sage.gateway.being_params", "sense_window", ""),
    ("waiting", "sage.gateway.heartbeat", "pending_turns", "## Your conversations (both directions"),
    ("body", "sage.gateway.body", "camera_change", "body: could not be read")])
def test_a_condition_that_cannot_be_read_shows_the_block_and_says_so(home, monkeypatch, name, where, attr, words):
    b = home()
    b.run()
    monkeypatch.setattr(sys.modules[where], attr, _boom)
    b.run()
    got = b.block(name)
    assert got["error"] and (got["form"] == fw.FULL or name in ("closed_threads", "window")), got
    assert words in b.explore
    assert "synthetic failure" not in json.dumps(b.rec["focus_window"]["blocks"]), "a name, never the message"


def test_unread_scope_mail_and_settled_are_said(home):
    b = home()
    b.run()
    b.disp.fail = {"hestia_scope_status", "inbox", "hestia_my_appeals"}
    (b.inst / "settled.json").write_text("{not json")
    b.run()
    for words in ("scope status unavailable", "the inbox did not answer", "settled.json could not be read",
                  "Your appeals could not be read"):
        assert words in b.explore, words


@pytest.mark.parametrize("what", ["plan", "compose", "record", "prompt_parts"])
def test_a_plan_that_fails_leaves_the_whole_window(home, monkeypatch, what):
    b = home(waiting=True)
    monkeypatch.setattr(*((fw, "Plan") if what == "plan" else (fw.Plan, what)), _boom)
    b.run()
    assert "# Your own state" in b.explore and "## journal.md (tail)" in b.explore
    assert "amber orchard?" in b.explore
    assert b.rec["focus_window"] == {"error": "OSError"}


# ---------------------------------------------------------------- every handle opens

def _dispatcher(b):
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher
    from sage.gateway.tests.test_hestia_dispatch import FakeMcp

    class Fake(FakeMcp):
        def call(self, name, args):
            if name == "hestia_scope_status":
                return {"result": {"structuredContent": b.disp._call(name, args)}}
            return super().call(name, args)
    FakeMcp.calls, FakeMcp.fail = [], {}
    return HestiaF1aDispatcher(ME, str(b.inst), mcp_factory=lambda ep, pid: Fake(ep, pid))


MISS = ("[no such path", "[empty file", "[past the end", "there are no", "nothing was read", "could not be read")


def test_every_handle_a_line_names_opens(home):
    b = home(run_census=True)
    from sage.gateway import run_census
    (b.inst / run_census.CACHE).write_text(json.dumps({
        "python": "3.12", "modules": {m: "1.0" for m in run_census.DEFAULT_MODULES}, "tools": {}, "network": False,
        "measured_at": "2027-01-01 00:00 UTC", "ts": time.time() + 9e6}))
    (b.inst / "entrustment.md").write_text("# Entrusted\n\nwords")
    (b.inst / "notes/from-dp.md").write_text("words")
    _session(b)
    _closed(b)
    (b.inst / "todo.md").write_text("2027-01-01 00:00 UTC\nadded:\n- a thing\n")
    (b.inst / "notes/inbox").mkdir()
    mail = b.inst / "notes/inbox/one.md"
    mail.write_text("words")
    b.disp.notices = [{"id": 9, "kind": "coordination", "from_plugin": "seat", "pointer_uri": str(mail)}]
    b.run().run()
    disp, opened = _dispatcher(b), set()
    for x in b.plan._all():
        if x.form != fw.LINE:
            continue
        for verb, args in x.opens:
            env = disp(BeingIntent(verb, args), GatewayVerdict("allow"))
            out = str(env.result if env.ok else env.error)
            assert env.ok and out.strip() and not out.lower().startswith(MISS), (x.name, verb, args, out[:200])
            opened.add(x.name)
            # and what it opens is what the line said: the verb's target is in the words the being reads
            if args.get("path"):
                assert str(args["path"]).split("/")[-1].removesuffix(".jsonl") in (b.explore + b.posture), args
    assert opened >= {"files", "window", "entrustment", "self", "from_dp", "from_the_seat", "settled_index", "run_box",
                      "closed_threads", "reach", "session", "skills", "digest", "todo", "want", "conversations", "inbox",
                      "posture"}
    # the reverse: nothing that looks like a file of the home is named without being there
    for f in re.findall(r"(?<![\w/.-])((?:[\w-]+/)*[\w.-]+\.(?:md|jsonl?))\b", b.explore + b.posture):
        assert (b.inst / f).exists() or "<name>" in f or f == "name.jsonl", f


def test_opening_the_inbox_handle_is_counted_as_opening_it(home):
    b = home()
    (b.inst / "notes/inbox").mkdir()
    mail = b.inst / "notes/inbox/one.md"
    mail.write_text("words")
    b.disp.notices = [{"id": 9, "kind": "coordination", "from_plugin": "seat", "pointer_uri": str(mail)}]
    b.run().run()
    path = next(a["path"] for v, a in next(x for x in b.plan._all() if x.name == "inbox").opens)
    b.traces = {0: [_ok("memory_read", {"path": path}, result="words")]}
    b.run()
    assert b.rec["inbox"]["opened"] == [9]
    b.run()
    assert _form(b, "inbox") == fw.ABSENT


# ---------------------------------------------------------------- the turn that is waiting

def test_the_waiting_turn_is_whole_and_verbatim(home):
    b = home()
    text = "First line.\n\n## A heading of theirs\n- " + "word " * 700 + "\nWhat do you think?"
    seq = _say(b, "dp", "dp", text)
    b.run()
    assert "\n".join("    " + ln for ln in text.splitlines()) in b.explore
    assert f"answers set to {seq}" in b.explore
    assert b.rec["focus_window"]["focus"] == {"kind": "turn", "conversation": "dp", "seq": seq, "expects_reply": True}


def test_a_statement_is_shown_until_the_being_has_seen_it(home):
    """It asks nothing, so no reply is owed; but an instruction or a result is what the beat is about."""
    b = home()
    _say(b, "seat", "seat", "Use the brass sextant next.")
    b.run()
    assert _form(b, "waiting") == fw.FULL and "Use the brass sextant next." in b.explore
    assert "Waiting on you" not in b.explore
    b.traces = {0: [_ok("witness", {"event": "x"})]}         # a beat that acted marks it seen
    b.run().run()
    assert _form(b, "waiting") == fw.ABSENT and "Nobody is waiting" in b.explore


def test_a_turn_that_was_not_shown_is_not_marked_seen(home):
    b = home()
    seqs = [_say(b, "seat", "seat", f"Note number {i} about the sextant.") for i in range(8)]
    b.traces = {0: [_ok("witness", {"event": "x"})]}
    b.run()
    assert "3 more unseen turns" in b.explore
    assert conv.last_seen(b.inst, ME, "seat") == seqs[4]
    b.run()
    assert "Note number 5" in b.explore and "Note number 7" in b.explore and "Note number 4" not in b.explore
    assert conv.last_seen(b.inst, ME, "seat") == seqs[7]


def test_recall_says_whether_it_was_in_the_window(home):
    b = home()
    b.run()
    assert b.rec["recall_query"]["in_window"] is False
    _say(b, "dp", "dp", "Where is the amber orchard?")
    b.run()
    assert b.rec["recall_query"]["in_window"] is True


def test_a_window_still_too_large_is_refused_with_the_waiting_turn_whole(home):
    b = home(num_ctx=8192, waiting=True)
    b.run()
    iv = [x for x in b.rec["interventions"] if x.get("cause") == "step1_preflight"]
    assert iv and iv[0]["still_refused"] is True
    assert iv[0]["suppressed"].startswith("nothing"), "nothing is claimed to have been cut"
    assert not [x for x in b.rec["interventions"] if x.get("block") in ("conversations", "digest", "recall")]
    assert "amber orchard?" in b.explore


# ---------------------------------------------------------------- dp's posture

@pytest.fixture
def words(monkeypatch, tmp_path):
    from sage.gateway import heartbeat
    p = tmp_path / "POSTURE.md"
    p.write_text("# Posture\n\nWords of the posture, all of them.\n\n## More\n\nThe last words.\n")
    monkeypatch.setattr(heartbeat, "POSTURE_FILE", p)
    return p


def test_the_posture_is_whole_once_a_day_and_when_it_changes(home, words):
    b = home()
    b.run()
    text = words.read_text().strip()
    assert text in b.posture and _form(b, "posture") == fw.FULL
    assert "supplied whole" in b.posture and "{" not in b.posture
    b.run()
    assert text not in b.posture and f"memory_read path {fw.POSTURE_COPY}" in b.posture
    assert (b.inst / fw.POSTURE_COPY).read_text() == text
    # a change in its last words only: the whole text decides, not how it starts
    words.write_text(words.read_text().replace("The last words.", "The last words, changed."))
    b.run()
    assert words.read_text().strip() in b.posture
    assert b.block("posture")["why"] == "changed since it was supplied whole"
    b.run()
    assert _form(b, "posture") == fw.LINE and (b.inst / fw.POSTURE_COPY).read_text() == words.read_text().strip()


def test_the_posture_is_whole_on_the_first_beat_of_the_next_utc_day(home, words):
    b = home()
    b.run()
    seen = json.loads((b.inst / fw.SEEN_FILE).read_text())
    yesterday = f"{datetime.now(timezone.utc) - timedelta(days=1):%Y-%m-%d}"
    seen["whole"]["posture"]["day"] = yesterday
    (b.inst / fw.SEEN_FILE).write_text(json.dumps(seen))
    b.run()
    assert b.block("posture")["why"] == "first beat of the UTC day"
    b.run()
    assert _form(b, "posture") == fw.LINE


def test_due_at_the_day_boundary():
    seen = {"whole": {"k": {"day": "2026-12-31", "sha": fw.sha("text")}}}
    assert fw.due(seen, True, "k", "text", "2026-12-31") == ""
    assert fw.due(seen, True, "k", "text", "2027-01-01") == "first beat of the UTC day"
    assert fw.due(seen, True, "k", "text", "2027-01-01", daily=False) == ""
    assert fw.due(seen, True, "k", "text and more", "2026-12-31")
    assert fw.due(seen, False, "k", "text", "2026-12-31") and fw.due({}, True, "k", "text", "2026-12-31")


@pytest.mark.parametrize("record", ["{not json", "[]", ""])
def test_an_unreadable_record_sends_the_posture_whole(home, words, record):
    b = home()
    b.run().run()
    assert _form(b, "posture") == fw.LINE
    (b.inst / fw.SEEN_FILE).write_text(record)
    b.run()
    assert words.read_text().strip() in b.posture and b.rec["focus_window"]["supplied_record_readable"] is False
    b.run()
    assert _form(b, "posture") == fw.LINE, "and the record is good again"


def test_a_posture_that_did_not_reach_the_model_is_sent_again(home, words):
    b = home()
    b.reached = False
    b.run().run()
    assert words.read_text().strip() in b.posture


def test_a_file_of_the_beings_own_is_never_overwritten_or_pointed_at(home, words):
    b = home()
    mine = "Standing posture: my own notes on how I hold a pen."
    (b.inst / fw.POSTURE_COPY).write_text(mine)
    (b.inst / fw.DIGEST_COPY).write_text(mine)
    b.run().run()
    assert words.read_text().strip() in b.posture
    assert "could not be kept" in b.block("posture")["why"]
    assert (b.inst / fw.POSTURE_COPY).read_text() == (b.inst / fw.DIGEST_COPY).read_text() == mine
    assert _form(b, "digest") == fw.FULL and "Forum posts in the last" in b.explore


def test_posture_first_carries_it_in_the_system_prompt(home, words, monkeypatch):
    from sage.gateway import governed_turn
    monkeypatch.setattr(governed_turn, "acts_under_posture", lambda m: True)
    b = home()
    b.run()
    assert words.read_text().strip() in b.system and b.rec["posture"] is None
    b.run()
    assert words.read_text().strip() not in b.system and fw.POSTURE_COPY in b.system


# ---------------------------------------------------------------- the harness's files, and pictures

def test_the_being_cannot_write_the_harness_files(tmp_path):
    assert {fw.POSTURE_COPY, fw.DIGEST_COPY, fw.SEEN_FILE} <= set(reference_f1a.FOCUS_OWNED)
    disp = reference_f1a.ReferenceF1aDispatcher(memory_root=str(tmp_path))
    for f in reference_f1a.FOCUS_OWNED:
        for path in (f, f.upper(), f"notes/../{f}", str(tmp_path / f)):
            env = disp(BeingIntent("memory_write", {"path": path, "content": "x"}), GatewayVerdict("allow"))
            assert not env.ok and "kept by the harness" in str(env.error), path
    assert list(p.name for p in tmp_path.iterdir() if p.name.lower() in reference_f1a.FOCUS_OWNED) == []
    assert disp(BeingIntent("memory_write", {"path": f"notes/{fw.POSTURE_COPY}", "content": "mine"}),
                GatewayVerdict("allow")).ok


def test_a_picture_and_the_sentence_about_it_come_from_one_list(home):
    b = home()
    b.run()
    seed, _ = b.plan.compose(frames=["QUJD"], frame_metas=[{"carried": True, "age_s": 5, "path": "/c/a.jpg"}])
    assert seed[1]["images"] == ["QUJD"] and "you CAN see" in seed[1]["content"]
    seed, _ = b.plan.compose(frames=[], frame_metas=[{"carried": True, "age_s": 5, "path": "/c/a.jpg"}])
    assert "images" not in seed[1] and "NO frame" in seed[1]["content"] and "you CAN see" not in seed[1]["content"]
    seed, _ = b.plan.compose()
    assert "Vision" not in seed[1]["content"]


def test_only_picks_settled_entries_with_everything_measured_about_them(tmp_path):
    for i, q in enumerate(("Is the gable sound", "Does the eave leak", "Is scope-0123456789ab granted")):
        being_settled.settle(tmp_path, {"question": q + "?", "answer": "yes, by what I saw", "evidence": "I looked",
                                        "why": "x"})
    entries = being_settled.read(tmp_path)[0]
    assert being_settled.render(tmp_path) == being_settled.render(tmp_path, only=[e["id"] for e in entries])
    one = being_settled.render(tmp_path, only=[entries[2]["id"]])
    assert "scope request" in one and "gable" not in one
    assert [being_settled.has_measured_fact(tmp_path, entries, e["id"]) for e in entries] == [False, False, True]
