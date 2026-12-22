"""#866: an older turn offered as "not yet answered" says when it was said and what came after it.

cbp-being 2026-12-20 08:30Z: the being had answered the seat's newest turn, so two turns from 07:12Z and
07:17Z were offered again, undated, under a line saying they were "what cbp-claude last said". The reflect
turn took the 07:12Z turn's report on a since-retired file for that beat's news.
The turn is still offered (NOVA on #988: only a run result may be hidden)."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway import conversations as conv  # noqa: E402
from sage.gateway import heartbeat as hb  # noqa: E402
from sage.gateway.tests.test_hestia_dispatch import _disp  # noqa: E402

ME = "sprout-being"


def _home():
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "dp", ME], writable_by=["seat", "dp", ME])
    return d, home


def _at(minutes_ago):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _turn(home, speaker, text, ago, answers=None):
    extra = None if answers is None else {"answers": answers}
    return conv.append(home, "seat", speaker=speaker, text=text, ts=_at(ago), enforce_write=False, extra=extra)["seq"]


def _stamp(ago_ts):
    return ago_ts[:10] + " " + ago_ts[11:16] + " UTC"


def test_the_live_case_an_older_turn_comes_back_dated_after_the_newest_is_answered():
    d, home = _home()
    old = _turn(home, "seat", "The model gives 2 numbers per point.", 80)
    ts = conv.recent(home, "seat", limit=1)[-1]["ts"]
    _turn(home, ME, "Beat complete.", 78, answers=[])
    new = _turn(home, "seat", "Your last run drew no pictures.", 8)
    _turn(home, ME, "You are right.", 5, answers=[new])
    conv.mark_seen(home, ME, "seat", 4)
    _, block, first, cid, sel = hb.pending_selection(home, ME)
    assert hb.LAST_SELECTION_ERROR is None
    assert sel.seq == old                           # still offered: nothing is hidden
    note = f"an older turn, from {_stamp(ts)}; seat has written 1 more here since, and you have answered seq {new}"
    assert f'- in "seat", seat said ({note}): The model gives' in block, block
    assert f"detected in seq {old} ({note}), so no reply is owed" in first, first
    assert "last said" not in first, first
    assert sel.render().startswith(f'In "seat", seat said ({note}): The model'), sel.render()


def test_the_speakers_newest_turn_reads_as_before():
    d, home = _home()
    _turn(home, "seat", "The run is done.", 3)
    _, block, first, _, sel = hb.pending_selection(home, ME)
    assert sel.older == ""
    assert '- in "seat", seat said: The run is done.' in block, block
    assert "detected in what seat last said, so no reply is owed" in first, first
    assert sel.render() == 'In "seat", seat said: The run is done.'


def test_another_speakers_later_turn_does_not_make_this_one_older():
    d, home = _home()
    _turn(home, "seat", "The run is done.", 9)
    _turn(home, "dp", "Keep going.", 3)
    turns = conv.recent(home, "seat", limit=10)
    assert conv.older_turn_note(turns, ME, turns[0]) == ""


def test_an_answer_to_an_earlier_turn_is_not_reported_as_moving_on():
    d, home = _home()
    a = _turn(home, "seat", "First.", 9)
    _turn(home, "seat", "Second.", 8)
    _turn(home, "seat", "Third.", 7)
    _turn(home, ME, "On the first.", 5, answers=[a])
    turns = conv.recent(home, "seat", limit=10)
    note = conv.older_turn_note(turns, ME, turns[1])
    assert "seat has written 1 more here since" in note and "answered" not in note, note


def test_a_turn_with_no_readable_time_still_says_it_is_older():
    turns = [{"seq": 1, "from": "seat", "text": "a"}, {"seq": 2, "from": "seat", "text": "b"}]
    assert conv.older_turn_note(turns, ME, turns[0]) == "an older turn; seat has written 1 more here since"
