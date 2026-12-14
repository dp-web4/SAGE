"""#866: a turn superseded by a later, answered turn of the same speaker is not offered as waiting.

cbp-being 2026-12-14: with the seat talking every few minutes, the turns the being never named stayed
"waiting" (the 24 h window runs from the NEWEST open turn), and once the current turn was answered the
ask and the say receipt offered an old one. Says 20347, 20391, 20394 each answered a run turn 4 h, 28 min
and 43 min old as fresh news, with no run in the beat. Only an EXPLICIT answer to a later turn of the
SAME speaker supersedes; NOVA's hold on #675 (an unrelated turn closes nothing) is untouched."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway import conversations as conv  # noqa: E402
from sage.gateway import heartbeat as hb  # noqa: E402
from sage.gateway.being_gate_client import BeingIntent  # noqa: E402
from sage.gateway.tests.test_hestia_dispatch import _ALLOW, _disp  # noqa: E402

ME = "sprout-being"


def _home():
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "dp", ME], writable_by=["seat", "dp", ME])
    return d, home


def _say(home, speaker, text, **extra):
    return conv.append(home, "seat", speaker=speaker, text=text, enforce_write=False, extra=extra or None)


def _seqs(turns):
    return [t["seq"] for t in turns]


def test_an_answered_later_turn_of_the_same_speaker_supersedes_the_earlier_one():
    d, home = _home()
    old = _say(home, "seat", "Run result: exit 1, RuntimeError Float to Long.")["seq"]
    new = _say(home, "seat", "Your edit landed; the file runs clean now.")["seq"]
    _say(home, ME, "Thanks, noted.", answers=[new])
    assert _seqs(conv.unanswered(home, "seat", ME)) == [old], "the default reading is unchanged"
    assert conv.unanswered(home, "seat", ME, drop_superseded=True) == []


def test_another_speakers_answered_turn_does_not_supersede():
    d, home = _home()
    q = _say(home, "dp", "what did the click change?")["seq"]
    s = _say(home, "seat", "Your edit landed.")["seq"]
    _say(home, ME, "Thanks.", answers=[s])
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [q]


def test_an_unnamed_or_empty_answers_turn_supersedes_nothing():
    # NOVA's hold on #675: a turn about something else closes nothing, so it supersedes nothing either.
    d, home = _home()
    old = _say(home, "seat", "Run result: exit 1.")["seq"]
    new = _say(home, "seat", "Your edit landed.")["seq"]
    _say(home, ME, "Status update, still reading.", answers=[])
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [old, new]


def test_a_later_unanswered_turn_does_not_supersede():
    d, home = _home()
    old = _say(home, "seat", "Run result: exit 1.")["seq"]
    new = _say(home, "seat", "Your edit landed.")["seq"]
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [old, new]


def test_answering_an_earlier_turn_does_not_supersede_a_later_one():
    d, home = _home()
    a = _say(home, "seat", "First.")["seq"]
    b = _say(home, "seat", "Second.")["seq"]
    _say(home, ME, "About the first.", answers=[a])
    assert _seqs(conv.unanswered(home, "seat", ME, drop_superseded=True)) == [b]


def test_the_say_receipt_does_not_list_a_superseded_turn():
    d, home = _home()
    old = _say(home, "seat", "Run result: exit 1, RuntimeError Float to Long.")["seq"]
    new = _say(home, "seat", "Your edit landed; the file runs clean now.")["seq"]
    r = d(BeingIntent("say", {"to": "seat", "text": "Thanks, the clean run is what I see too.",
                              "answers": str(new)}), _ALLOW)
    assert r.ok, r.error
    assert "still_waiting" not in r.result, r.result
    # the superseded turn is still a valid seq to name
    r2 = d(BeingIntent("say", {"to": "seat", "text": "And on the older run report, also noted here.",
                               "answers": str(old)}), _ALLOW)
    assert r2.ok, r2.error


def test_pending_turns_skips_a_superseded_turn():
    d, home = _home()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conv.append(home, "seat", speaker="seat", text="Run result: exit 1.", ts=now, enforce_write=False)
    conv.append(home, "seat", speaker="seat", text="Your edit landed.", ts=now, enforce_write=False)
    conv.append(home, "seat", speaker="seat", text="One more thing about the todo.", ts=now, enforce_write=False)
    conv.append(home, "seat", speaker=ME, text="Thanks.", ts=now, enforce_write=False, extra={"answers": [2]})
    conv.mark_seen(home, ME, "seat", 4)            # all shown: pending falls to the unanswered tail
    pend = [t["seq"] for cid, t in hb.pending_turns(home, ME)[1] if cid == "seat"]
    assert pend == [3], pend
