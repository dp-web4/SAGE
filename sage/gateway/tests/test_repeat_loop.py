"""A reply that runs to the output cap repeating itself is recorded as `repeat_loop` on its generate (SAGE #275).

pub-being 11-08..11-21: 19 cuts at num_predict, 17 of them one physical line ("6 distinct words in 335"), and
`looped` (identical CALLS repeated) stayed null on every one. Judged only on a `length` stop, on the share of
distinct 8-word sequences in the reply's tail."""
import pytest

from sage.gateway.being_tool_loop import repeat_loop, run_ollama_tool_turn
from sage.gateway.tests.test_tool_loop_window_full import _Client, _LLM

LOOP_LINE = " ".join(["memory_write journal.md I will continue investigating witness."] * 120)
PROSE = " ".join(f"step {i} reads the file, compares line {i * 3} with the note, and records what differed "
                 f"because entry {i} was written on day {i % 7} after the seat answered question {i * 11}."
                 for i in range(60))
CODE = "\n".join(f"    total_{i} = compute(rows[{i}], weight={i * 0.5}, label='row-{i}')" for i in range(120))


def test_a_single_line_repeat_is_named():
    r = repeat_loop(LOOP_LINE)
    assert r and r["distinct"] / r["tail_ngrams"] < 0.05


def test_long_prose_and_regular_code_are_not():
    assert repeat_loop(PROSE) is None
    assert repeat_loop(CODE) is None


def test_short_text_is_never_judged():
    assert repeat_loop("again " * 50) is None


def test_the_generate_entry_carries_it_only_on_a_length_stop():
    cut = {"content": LOOP_LINE, "tool_calls": [], "raw": {"done_reason": "length", "prompt_eval_count": 2000,
                                                            "eval_count": 3000}}
    r = run_ollama_tool_turn(_Client(), _LLM([cut]), [{"role": "user", "content": "go"}], max_steps=1)
    assert r.generates[0].get("repeat_loop"), r.generates[0]
    stopped = {"content": LOOP_LINE, "tool_calls": [], "raw": {"done_reason": "stop", "prompt_eval_count": 2000,
                                                                "eval_count": 900}}
    r = run_ollama_tool_turn(_Client(), _LLM([stopped]), [{"role": "user", "content": "go"}], max_steps=1)
    assert "repeat_loop" not in r.generates[0]


def test_a_repeat_inside_a_tool_calls_argument_is_named_too():
    call = [{"function": {"name": "witness", "arguments": {"event": LOOP_LINE}}}]
    cut = {"content": "", "tool_calls": call, "raw": {"done_reason": "length", "prompt_eval_count": 2000,
                                                       "eval_count": 3000}}
    done = {"content": "done", "tool_calls": [], "raw": {"done_reason": "stop", "prompt_eval_count": 2100,
                                                          "eval_count": 5}}
    r = run_ollama_tool_turn(_Client(), _LLM([cut, done]), [{"role": "user", "content": "go"}], max_steps=2)
    assert r.generates[0].get("repeat_loop")


@pytest.mark.parametrize("malformed", [None, False, 12, "broken", [], {}])
def test_recording_a_length_cut_leaves_malformed_rows_to_the_existing_parser(malformed):
    calls = [malformed, {"function": {"name": "witness", "arguments": {"event": LOOP_LINE}}}]
    cut = {"content": "", "tool_calls": calls,
           "raw": {"done_reason": "length", "prompt_eval_count": 2000, "eval_count": 3000}}
    done = {"content": "done", "tool_calls": [],
            "raw": {"done_reason": "stop", "eval_count": 5}}
    client, llm = _Client(), _LLM([cut, done])
    r = run_ollama_tool_turn(client, llm, [{"role": "user", "content": "go"}], max_steps=2)
    assert r.reply == "done" and len(llm.sent) == 2
    assert client.calls == ["?", "witness"], "the existing parser still supplies the unknown intent"
    assert r.generates[0].get("repeat_loop"), "the valid neighboring call still contributes telemetry"
    assert all(entry["retried"] == 0 for entry in r.generates), "recording adds no retry"
