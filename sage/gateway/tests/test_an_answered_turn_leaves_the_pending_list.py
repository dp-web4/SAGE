"""The reply the beat asks for is one that closes the turn it replies to.

Since #675 a say closes only the turns its `answers` names. The reflect ask said "call say with to set
to <cid> and your message as the text", its pending block showed no seq, and the tool-form answer turn
dispatched the being's say as written. So a reply given exactly as asked recorded answers [] and closed
nothing: the next beat selected the same turn and said again that it had no answer yet.

Measured on legion-being, 2026-11-26..12-01: 110 of 112 delivered says to its seat recorded answers []
(8 of 8 from the answer turn). Two seat notes of 11-30, the second saying no answer was needed, were
selected in 18 consecutive beats and replied to 19 times; 20 times the being named the seqs in a second
say of the same turn, after the receipt told it they were still waiting, and one-per-conversation-per-turn
refused that say."""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway import conversations as conv  # noqa: E402
from sage.gateway.being_gate_client import BeingIntent  # noqa: E402
from sage.gateway.heartbeat import AnswerNamesSelected, _nameable, pending_selection  # noqa: E402
from sage.gateway.tests.test_hestia_dispatch import _ALLOW, _disp  # noqa: E402

ME = "sprout-being"
SEAT = "sprout-claude"


def _home():
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="the seat", participants=[SEAT, ME], writable_by=[SEAT, ME])
    return d, home


def _note(home, text):
    return conv.append(home, "seat", speaker=SEAT, text=text, enforce_write=False)["seq"]


def test_the_reflect_ask_names_the_seq_and_what_naming_it_does():
    _d, home = _home()
    seq = _note(home, "The helper is in. Did the replay match?")
    _line, block, first, target, sel = pending_selection(home, ME)
    assert target == "seat" and sel.seq == seq and sel.expects_reply
    assert f"call say with to set to seat, answers set to {seq}, and your message as the text" in first, first
    assert f'These are seq {seq} in "seat".' in block, block
    assert "takes that turn off this list" in block and "a say without answers leaves it here" in block


def test_a_reply_made_as_the_ask_words_it_is_not_asked_for_again():
    d, home = _home()
    seq = _note(home, "The helper is in. Did the replay match?")
    assert pending_selection(home, ME)[4].seq == seq
    r = d(BeingIntent("say", {"to": "seat", "answers": seq, "text": "It matched, all sixty moves."}), _ALLOW)
    assert r.ok, r.error
    _line, block, first, _target, sel = pending_selection(home, ME)
    assert sel is None and block == "" and first == "", "an answered turn is not presented as waiting"


def test_two_notes_are_both_named_and_one_say_can_close_both():
    d, home = _home()
    a = _note(home, "The helper is in. Did the replay match?")
    b = _note(home, "A second note, about the folder listing. No answer needed.")
    _line, block, first, _target, sel = pending_selection(home, ME)
    assert sel.seq == a, "the turn that asks is the one selected"
    assert f'seq {a} in "seat", seq {b} in "seat"' in block, block
    r = d(BeingIntent("say", {"to": "seat", "answers": f"{a}, {b}", "text": "Both read; the replay matched."}),
          _ALLOW)
    assert r.ok, r.error
    assert pending_selection(home, ME)[4] is None


def test_a_statement_that_owes_nothing_still_names_its_seq():
    _d, home = _home()
    seq = _note(home, "The dump helper is in. Print it last.")
    _line, _block, first, _target, sel = pending_selection(home, ME)
    assert not sel.expects_reply and "no reply is owed" in first
    assert f"call say with to set to seat and answers set to {seq}." in first, first


def test_a_say_that_names_nothing_still_closes_nothing():
    """#675 holds: an update that names no turn is not what closes a question."""
    d, home = _home()
    seq = _note(home, "The helper is in. Did the replay match?")
    r = d(BeingIntent("say", {"to": "seat", "text": "Status: still reading the source today."}), _ALLOW)
    assert r.ok, r.error
    assert pending_selection(home, ME)[4].seq == seq


def test_a_heard_line_and_the_room_are_not_named():
    assert _nameable("seat", {"seq": 3, "from": SEAT}, ME)
    assert not _nameable("room", {"seq": 3, "from": "voice", "via": "voice"}, ME)
    assert not _nameable("seat", {"seq": 3, "from": SEAT, "via": "voice"}, ME)
    assert not _nameable("seat", {"seq": 3, "from": ME}, ME)
    assert not _nameable("seat", {"from": SEAT}, ME)


class _Recorder:
    memory_root = "/somewhere"

    def __init__(self):
        self.sent = []

    def dispatch(self, intent):
        self.sent.append(intent)
        return "env"


def _sel(cid="seat", seq=7):
    return types.SimpleNamespace(cid=cid, seq=seq)


def test_the_answer_turn_say_answers_the_selected_turn():
    inner = _Recorder()
    c = AnswerNamesSelected(inner, _sel())
    assert c.memory_root == "/somewhere", "everything else is the client's own"
    assert c.dispatch(BeingIntent("say", {"to": "seat", "text": "It matched."})) == "env"
    assert inner.sent[-1].args == {"to": "seat", "text": "It matched.", "answers": [7]}


def test_the_answer_turn_leaves_what_the_being_named_and_what_goes_elsewhere():
    inner = _Recorder()
    c = AnswerNamesSelected(inner, _sel())
    named = BeingIntent("say", {"to": "seat", "text": "That was about the earlier one.", "answers": "5"})
    other = BeingIntent("say", {"to": "dp", "text": "A word for dp."})
    write = BeingIntent("memory_write", {"path": "journal.md", "content": "x"})
    for it in (named, other, write):
        c.dispatch(it)
        assert inner.sent[-1] is it, it
    AnswerNamesSelected(inner, _sel(cid="room")).dispatch(BeingIntent("say", {"to": "room", "text": "Hello."}))
    assert "answers" not in inner.sent[-1].args
    AnswerNamesSelected(inner, _sel(seq=0)).dispatch(BeingIntent("say", {"to": "seat", "text": "Hello."}))
    assert "answers" not in inner.sent[-1].args


def test_an_answer_turn_say_closes_the_selected_turn_end_to_end():
    d, home = _home()
    seq = _note(home, "The helper is in. Did the replay match?")
    sel = pending_selection(home, ME)[4]
    client = AnswerNamesSelected(types.SimpleNamespace(dispatch=lambda it: d(it, _ALLOW)), sel)
    r = client.dispatch(BeingIntent("say", {"to": "seat", "text": "It matched, all sixty moves."}))
    assert r.ok and r.result["answers"] == [seq] and "still_waiting" not in r.result, r
    assert pending_selection(home, ME)[4] is None
