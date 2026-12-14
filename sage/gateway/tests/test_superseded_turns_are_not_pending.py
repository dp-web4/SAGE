"""#866: a RUN RESULT superseded by a later, answered turn of the same speaker is not offered as waiting.

cbp-being 2026-12-14: with the seat talking every few minutes, the turns the being never named stayed
"waiting" (the 24 h window runs from the NEWEST open turn), and once the current turn was answered the
ask and the say receipt offered an old one. Says 20391 and 20394 each answered a `[request_run]` result
28 and 43 min old as fresh news, with no run in the beat.

NOVA's hold on #988: same-speaker chronology does not show that an earlier turn was resolved, so only a
run result (which by construction reports a run and asks nothing) can be superseded; any other turn, a
request above all, stays pending until the being names it. The filter applies to the unseen list as well
as the unanswered tail. NOVA's hold on #675 (an unrelated turn closes nothing) is untouched."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway import conversations as conv  # noqa: E402
from sage.gateway import heartbeat as hb  # noqa: E402
from sage.gateway.being_gate_client import BeingIntent  # noqa: E402
from sage.gateway.tests.test_hestia_dispatch import _ALLOW, _disp  # noqa: E402

ME = "sprout-being"
RUN_OLD = "[request_run] I ran scratch/t.py (sha 1111). exit code 1. stderr: RuntimeError Float to Long."
RUN_NEW = "[request_run] I ran scratch/t.py (sha 2222). exit code 0. stdout: 20 passed."


def _home():
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "dp", ME], writable_by=["seat", "dp", ME])
    return d, home


def _say(home, speaker, text, **extra):
    return conv.append(home, "seat", speaker=speaker, text=text, enforce_write=False, extra=extra or None)


def _seqs(turns):
    return [t["seq"] for t in turns]


def _pending(home):
    return [t["seq"] for cid, t in hb.pending_turns(home, ME)[1] if cid == "seat"]


def test_an_answered_later_turn_of_the_same_speaker_supersedes_an_earlier_run_result():
    d, home = _home()
    old = _say(home, "seat", RUN_OLD)["seq"]
    new = _say(home, "seat", RUN_NEW)["seq"]
    _say(home, ME, "Thanks, noted.", answers=[new])
    assert _seqs(conv.unanswered(home, "seat", ME)) == [old], "the default reading is unchanged"
    assert conv.unanswered(home, "seat", ME, drop_superseded=True) == []


def test_an_independent_earlier_request_stays_pending():
    # NOVA's counterexample on #988: answering the later report says nothing about the earlier request.
    d, home = _home()
    ask = _say(home, "seat", "please rotate the logs")["seq"]
    rep = _say(home, "seat", "Test run succeeded.")["seq"]
    _say(home, ME, "Good to hear.", answers=[rep])
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [ask]
    conv.mark_seen(home, ME, "seat", rep)       # all shown: pending falls to the unanswered tail
    assert _pending(home) == [ask]


def test_a_bare_imperative_stays_pending():
    # the ask detector reads "Make that one edit, then run the file." as asking nothing; it is still a request
    d, home = _home()
    ask = _say(home, "seat", "One edit on lines 84-97. Make that one edit, then run the file.")["seq"]
    assert not hb.turn_expects_reply("One edit on lines 84-97. Make that one edit, then run the file.")
    rep = _say(home, "seat", RUN_NEW)["seq"]
    _say(home, ME, "Thanks.", answers=[rep])
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [ask]


def test_another_speakers_answered_turn_does_not_supersede():
    d, home = _home()
    q = _say(home, "dp", RUN_OLD)["seq"]
    s = _say(home, "seat", RUN_NEW)["seq"]
    _say(home, ME, "Thanks.", answers=[s])
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [q]


def test_an_unnamed_or_empty_answers_turn_supersedes_nothing():
    # NOVA's hold on #675: a turn about something else closes nothing, so it supersedes nothing either.
    d, home = _home()
    old = _say(home, "seat", RUN_OLD)["seq"]
    new = _say(home, "seat", RUN_NEW)["seq"]
    _say(home, ME, "Status update, still reading.", answers=[])
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [old, new]


def test_a_later_unanswered_turn_does_not_supersede():
    d, home = _home()
    old = _say(home, "seat", RUN_OLD)["seq"]
    new = _say(home, "seat", RUN_NEW)["seq"]
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [old, new]


def test_answering_an_earlier_turn_does_not_supersede_a_later_one():
    d, home = _home()
    a = _say(home, "seat", RUN_OLD)["seq"]
    b = _say(home, "seat", RUN_NEW)["seq"]
    _say(home, ME, "About the first.", answers=[a])
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [b]


def test_the_say_receipt_does_not_list_a_superseded_run_result():
    d, home = _home()
    old = _say(home, "seat", RUN_OLD)["seq"]
    new = _say(home, "seat", RUN_NEW)["seq"]
    r = d(BeingIntent("say", {"to": "seat", "text": "Thanks, the clean run is what I see too.",
                              "answers": str(new)}), _ALLOW)
    assert r.ok, r.error
    assert "still_waiting" not in r.result, r.result
    # the superseded turn is still a valid seq to name
    r2 = d(BeingIntent("say", {"to": "seat", "text": "And on the older run report, also noted here.",
                               "answers": str(old)}), _ALLOW)
    assert r2.ok, r2.error


def test_pending_turns_skips_a_superseded_run_result():
    d, home = _home()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conv.append(home, "seat", speaker="seat", text=RUN_OLD, ts=now, enforce_write=False)
    conv.append(home, "seat", speaker="seat", text=RUN_NEW, ts=now, enforce_write=False)
    conv.append(home, "seat", speaker="seat", text="One more thing about the todo.", ts=now, enforce_write=False)
    conv.append(home, "seat", speaker=ME, text="Thanks.", ts=now, enforce_write=False, extra={"answers": [2]})
    conv.mark_seen(home, ME, "seat", 4)            # all shown: pending falls to the unanswered tail
    assert _pending(home) == [3]


def test_unseen_superseded_run_result_is_not_the_primary_pending_turn():
    # NOVA's P2 on #988: the unseen list (`awaiting`) is filtered too. Two run results from the seat,
    # the being answers the later one, the earlier one was never shown; an unseen independent request
    # stays.
    d, home = _home()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conv.append(home, "seat", speaker="dp", text="Morning.", ts=now, enforce_write=False)            # 1
    conv.append(home, "seat", speaker="seat", text="Rotate the logs.", ts=now, enforce_write=False)  # 2
    conv.append(home, "seat", speaker="seat", text=RUN_OLD, ts=now, enforce_write=False)            # 3
    conv.append(home, "seat", speaker="seat", text=RUN_NEW, ts=now, enforce_write=False)            # 4
    conv.append(home, "seat", speaker=ME, text="Thanks.", ts=now, enforce_write=False, extra={"answers": [4]})
    conv.mark_seen(home, ME, "seat", 1)            # the seen record lags: 2-4 count as not yet shown
    assert _seqs(conv.awaiting(home, "seat", ME)) == [2, 3, 4]
    assert _seqs(conv.awaiting(home, "seat", ME, drop_superseded=True)) == [2, 4]
    # before #988's repair the primary path took awaiting() unfiltered: its last two were [3, 4], the
    # superseded run result first in line, and the independent request 2 was cut
    assert _pending(home) == [2, 4]
