"""The answer turn is told, as plain fact, what the being set aside to answer (dp 2026-11-28: a proprioception
thing). After #849 a voice cuts the routine thought; the answer turn did not know anything had stopped."""
from types import SimpleNamespace

from sage.gateway.heartbeat import set_aside_line


def _turn(n, refused=0, cut=False, dup=0):
    return SimpleNamespace(trace=[("act", SimpleNamespace(ok=True, note=None))] * n
                           + [("act", SimpleNamespace(ok=False, note=None))] * refused
                           + [("act", SimpleNamespace(ok=True, note="duplicate"))] * dup, cut_mid_generate=cut)


def test_nothing_set_aside_says_nothing():
    assert set_aside_line(None) == ""
    assert set_aside_line({}) == ""
    # a person WOKE the beat: nothing was under way
    assert set_aside_line({"phase": "start", "woke": True, "after_s": 0.0}) == ""


def test_a_cut_explore_says_what_when_and_that_the_thought_is_gone():
    line = set_aside_line({"phase": "explore", "after_s": 110.4, "cut_mid_generate": True},
                          (_turn(3), None, None))
    assert line.startswith("You were exploring 1 min 50 s into this beat when this arrived")
    assert "set that aside to answer" in line
    assert "stopped mid-thought" in line and "not kept" in line
    assert "The 3 acts you made before stopping stand." in line


def test_a_yield_between_generates_is_not_called_mid_thought():
    line = set_aside_line({"phase": "reflect", "after_s": 30}, (_turn(1), _turn(0), _turn(0)))
    assert line.startswith("You were reflecting on what you did 30 s into this beat when")
    assert "mid-thought" not in line
    assert "The 1 act you made before stopping stands." in line


def test_no_acts_yet_is_said_plainly():
    line = set_aside_line({"phase": "explore", "after_s": 5}, (_turn(0),))
    assert line.endswith("You had made no acts yet this beat.")


def test_an_unknown_phase_still_reads():
    line = set_aside_line({"phase": "something new"}, ())
    assert line.startswith("You were in the middle of this beat when this arrived")


def test_the_line_reaches_the_answer_prompt_first():
    """answer_turn_json puts `context` first in the user turn; the heartbeat passes the line there."""
    from sage.gateway import heartbeat as hb
    seen = {}

    def fake_generate(llm, msgs, schema):
        seen["user"] = msgs[1]["content"]
        return {"content": '{"answer": false}', "raw": {"done_reason": "stop"}}, False, []

    sel = SimpleNamespace(cid="room", seq=1, speaker="dp", text="hey", expects_reply=True,
                          render=lambda: "dp: hey")
    orig = hb._answer_generate
    hb._answer_generate = fake_generate
    try:
        try:
            hb.answer_turn_json(None, SimpleNamespace(), sel, name="n", machine="m", member="b",
                                context="You were exploring when this arrived, and you set that aside to answer.",
                                abilities="")
        except Exception:
            pass   # what happens after the generate is not this test's question
    finally:
        hb._answer_generate = orig
    assert seen["user"].startswith("You were exploring when this arrived")


def test_a_reflect_cut_mid_generate_is_told_mid_thought():
    """legion on #854: the dict's flag is set from (explore, posture) before reflect runs."""
    line = set_aside_line({"phase": "reflect", "after_s": 200}, (_turn(1), _turn(0), _turn(0, cut=True)))
    assert "reflecting on what you did" in line and "stopped mid-thought" in line
    # a cut reflect does not relabel a beat set aside earlier, in another phase
    line = set_aside_line({"phase": "explore", "after_s": 20}, (_turn(0), None, _turn(0, cut=True)))
    assert "mid-thought" not in line


def test_refused_acts_do_not_stand():
    line = set_aside_line({"phase": "explore", "after_s": 70}, (_turn(1, refused=2),))
    assert "The 1 act you made before stopping stands. 2 others you tried did not go through." in line
    line = set_aside_line({"phase": "explore", "after_s": 70}, (_turn(0, refused=1),))
    assert line.endswith("The 1 act you tried this beat did not go through.")
    line = set_aside_line({"phase": "explore", "after_s": 70}, (_turn(0, refused=3),))
    assert line.endswith("None of the 3 acts you tried this beat went through.")


def test_a_repeated_act_is_not_a_second_act():
    """McNugget on #854: a duplicate is answered ok=True but was not run again."""
    line = set_aside_line({"phase": "explore", "after_s": 70}, (_turn(1, dup=2),))
    assert line.endswith("The 1 act you made before stopping stands.")
    line = set_aside_line({"phase": "explore", "after_s": 70}, (_turn(0, dup=1),))
    assert line.endswith("You had made no acts yet this beat.")


def test_the_account_phase_is_named_and_no_label_repeats_this_beat():
    line = set_aside_line({"phase": "account", "after_s": 400}, (_turn(0),))
    assert line.startswith("You were past your account and about to reflect 6 min 40 s into this beat when")
    from sage.gateway.heartbeat import _SET_ASIDE_DOING
    assert all("this beat" not in v for v in _SET_ASIDE_DOING.values())
