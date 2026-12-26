"""#866: a speaker can declare its own earlier turns done (`closes`), and they stop being offered as waiting.

cbp-being 2026-12-20 09:13Z: six finished seat turns were still open. The being had answered the seat's
newest, so the reflect ask offered an older one, two hours old, as waiting.

The speaker says it; nothing is inferred. NOVA's holds stand: an unnamed turn stays open (#675, #988),
and no speaker can close another's."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway import conversations as conv  # noqa: E402
from sage.gateway.tests.test_superseded_turns_are_not_pending import (  # noqa: E402
    ME, _home, _pending, _say, _seqs)


def _open(home):
    return _seqs(conv.unanswered(home, "seat", ME))


def test_the_live_case_an_answered_newest_no_longer_brings_the_old_ones_back():
    _, home = _home()
    old = [_say(home, "seat", f"finding {i} about the old file")["seq"] for i in range(3)]
    new = _say(home, "seat", "the old file is finished", closes=old)["seq"]
    _say(home, ME, "understood", answers=[new])
    conv.mark_seen(home, ME, "seat", new)
    assert _open(home) == []
    assert _pending(home) == []


def test_a_turn_it_does_not_name_stays_open():
    _, home = _home()
    ask = _say(home, "seat", "please rotate the logs")["seq"]
    old = _say(home, "seat", "line 60 is right now")["seq"]
    new = _say(home, "seat", "line 60 is finished", closes=[old])["seq"]
    assert _open(home) == [ask, new]
    _say(home, ME, "ok", answers=[new])
    assert _open(home) == [ask]


def test_no_speaker_closes_another_speakers_turn():
    _, home = _home()
    dp = _say(home, "dp", "what did you find?")["seq"]
    new = _say(home, "seat", "done", closes=[dp])["seq"]
    assert _open(home) == [dp, new]


def test_it_closes_neither_itself_nor_a_later_turn():
    _, home = _home()
    first = _say(home, "seat", "a")["seq"]
    new = _say(home, "seat", "b", closes=[first, first + 1, first + 2])["seq"]
    later = _say(home, "seat", "c")["seq"]
    assert _open(home) == [new, later]


def test_a_malformed_closes_closes_nothing():
    for bad in ("1", 1, None, {"1": 1}, [True, "1", 1.0, 0, -1, None]):
        _, home = _home()
        first = _say(home, "seat", "a")["seq"]
        new = _say(home, "seat", "b", closes=bad)["seq"]
        assert first == 1 and _open(home) == [first, new], bad


def test_a_closed_turn_the_being_has_not_seen_is_still_shown():
    _, home = _home()
    conv.mark_seen(home, ME, "seat", _say(home, "seat", "hello")["seq"])
    old = _say(home, "seat", "line 60 is right now")["seq"]
    new = _say(home, "seat", "line 60 is finished", closes=[old])["seq"]
    assert _seqs(conv.awaiting(home, "seat", ME)) == [old, new]


def test_a_closed_turn_can_still_be_answered():
    from sage.gateway.being_gate_client import BeingIntent
    from sage.gateway.tests.test_hestia_dispatch import _ALLOW
    d, home = _home()
    old = _say(home, "seat", "line 60 is right now")["seq"]
    _say(home, "seat", "line 60 is finished", closes=[old])
    r = d(BeingIntent("say", {"to": "seat", "text": "thanks for line 60", "answers": str(old)}), _ALLOW)
    assert r.ok, r.error
    assert r.result["answers"] == [old]
