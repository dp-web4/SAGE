"""Three fixes for argument-shape failures that were the harness's, not the model's (pub-being, 11-10..11-29).

1. On a `tools_on_last_user_only` template (ollama's llama3.1) a prompt ending in a tool result carries no tool
   schemas, so steps after the first named arguments from memory: memory_edit 0/6 failed at step 0, 212/465
   after; say 0/27 vs 56/139. The tool loop now restates the offered verbs' argument names on such a turn.
2. `say` with peer_ask's `body` (32 times, 25 right after a peer_ask) is read as the text.
3. memory_edit with `old` and a lone `end_line` (71 refusals "must be line numbers") runs in text mode, and
   the receipt says the end_line was set aside.
"""
import json
from pathlib import Path

from sage.gateway import conversations as conv
from sage.gateway.being_gate_client import BeingIntent
from sage.gateway.being_tool_loop import arg_reminder, run_ollama_tool_turn
from sage.gateway.tests.test_hestia_dispatch import _ALLOW, _disp
from sage.gateway.tests.test_tool_loop_window_full import _Client, _LLM, _LlamaLLM, _call

TOOLS = [
    {"type": "function", "function": {"name": "say", "parameters": {
        "properties": {"to": {}, "text": {}, "answers": {}}, "required": ["to", "text"]}}},
    {"type": "function", "function": {"name": "peer_ask", "parameters": {
        "properties": {"to": {}, "body": {}}, "required": ["to", "body"]}}},
    {"type": "function", "function": {"name": "memory_edit", "parameters": {
        "properties": {"path": {}, "old": {}, "start_line": {}, "end_line": {}, "new": {}},
        "required": ["path", "new"]}}},
    {"type": "function", "function": {"name": "witness", "parameters": {
        "properties": {"event": {}}, "required": ["event"]}}},
]


def _replies(n):
    out = [{"content": "", "tool_calls": _call(i), "raw": {"prompt_eval_count": 3000, "eval_count": 18}}
           for i in range(1, n)]
    return out + [{"content": "done", "tool_calls": [], "raw": {"prompt_eval_count": 3100, "eval_count": 5}}]


# 1. the reminder ------------------------------------------------------------------------------------------

def test_the_line_names_required_then_optional_and_the_two_mode_verb_plainly():
    r = arg_reminder(TOOLS)
    assert "say(to, text; optional: answers)" in r
    assert "peer_ask(to, body)" in r
    assert "memory_edit(path, new, and EITHER old (exact text) OR start_line and end_line)" in r
    assert "witness(event)" in r
    assert arg_reminder([]) == ""


def test_on_a_template_that_drops_the_tools_the_post_tool_turn_carries_the_names():
    llm = _LlamaLLM(_replies(3))
    run_ollama_tool_turn(_Client(), llm, [{"role": "user", "content": "go"}], max_steps=5, tools=TOOLS)
    first, second = llm.sent[0], llm.sent[1]
    assert "Tool argument names" not in json.dumps(first), "step 1 has the schemas; nothing is added"
    assert second[-1]["role"] == "tool" and "peer_ask(to, body)" in second[-1]["content"]
    assert sum("Tool argument names" in m.get("content", "") for m in llm.sent[2]) == 1, \
        "only the newest tool message carries it, never stacked"


def test_a_template_that_keeps_the_tools_gets_nothing_added():
    llm = _LLM(_replies(3))
    run_ollama_tool_turn(_Client(), llm, [{"role": "user", "content": "go"}], max_steps=5, tools=TOOLS)
    assert not any("Tool argument names" in json.dumps(s) for s in llm.sent)


def test_the_instance_can_turn_it_off(tmp_path):
    (tmp_path / "instance.json").write_text(json.dumps({"post_tool_arg_reminder": False}))
    client = _Client()
    client.memory_root = str(tmp_path)
    llm = _LlamaLLM(_replies(3))
    run_ollama_tool_turn(client, llm, [{"role": "user", "content": "go"}], max_steps=5, tools=TOOLS)
    assert not any("Tool argument names" in json.dumps(s) for s in llm.sent)


def test_the_loop_record_keeps_the_tool_result_as_it_was():
    llm = _LlamaLLM(_replies(3))
    r = run_ollama_tool_turn(_Client(), llm, [{"role": "user", "content": "go"}], max_steps=5, tools=TOOLS)
    assert r.reply == "done"
    assert not any("Tool argument names" in str(getattr(env, "result", "")) for _, env in r.trace)


# 2. say reads body -------------------------------------------------------------------------------------------

ME = "sprout-being"


def _home():
    d, root = _disp()
    home = Path(root)
    conv.create(home, "dp", title="dp", participants=["dp", ME], writable_by=["dp", ME])
    return d, home


def test_say_with_peer_asks_body_is_delivered_as_the_text():
    d, home = _home()
    r = d(BeingIntent("say", {"to": "dp", "body": "The latch set on the first click."}), _ALLOW)
    assert r.ok, r.error
    assert conv.recent(home, "dp", limit=1)[-1]["text"] == "The latch set on the first click."


def test_an_explicit_text_wins_over_body():
    d, home = _home()
    r = d(BeingIntent("say", {"to": "dp", "text": "the words", "body": "other words"}), _ALLOW)
    assert r.ok, r.error
    assert conv.recent(home, "dp", limit=1)[-1]["text"] == "the words"


def test_say_with_neither_is_still_refused():
    d, _ = _home()
    r = d(BeingIntent("say", {"to": "dp"}), _ALLOW)
    assert not r.ok


# 3. memory_edit with old and a lone end_line ----------------------------------------------------------------

def _edit(args, text="name: list\ncolour: blue\nsize: small\n"):
    d, root = _disp()
    (Path(root) / "notes.md").write_text(text)
    r = d(BeingIntent("memory_edit", {"path": "notes.md", **args}), _ALLOW)
    return r, (Path(root) / "notes.md").read_text()


def test_old_with_a_lone_end_line_edits_by_text_and_says_the_end_line_was_set_aside():
    r, text = _edit({"old": "colour: blue", "new": "colour: green", "end_line": 2})
    assert r.ok, r.error
    assert text == "name: list\ncolour: green\nsize: small\n"
    assert "end_line 2 was set aside" in str(r.result)


def test_a_failed_text_edit_still_says_the_end_line_was_set_aside():
    r, text = _edit({"old": "colour: red", "new": "colour: green", "end_line": 2})
    assert not r.ok and text.startswith("name: list\ncolour: blue")
    assert "not in 'notes.md'" in r.error and "set aside" in r.error


def test_a_real_range_is_unchanged():
    r, text = _edit({"start_line": 2, "end_line": 2, "new": "colour: green"})
    assert r.ok, r.error
    assert text == "name: list\ncolour: green\nsize: small\n"
    assert "set aside" not in str(r.result)


def test_a_lone_end_line_without_old_is_still_refused_as_before():
    r, _ = _edit({"new": "colour: green", "end_line": 2})
    assert not r.ok and "must be line numbers" in r.error
