"""A reply that is exactly `tool {json arguments}` is that call; anything around it is not (#251's rule)."""
import pytest

from sage.gateway.being_gate_client import ollama_tools
from sage.gateway.being_tool_loop import salvage_tool_calls
from sage.gateway.heartbeat import quoted_whole

TOOLS = ollama_tools(["memory_read", "memory_write", "recall", "skill", "say"])
WRITE = 'memory_write {"path": "journal.md", "content": "A first line.\\n{\\"not\\": \\"a call\\"}"}'


def calls(text):
    return [(c["function"]["name"], c["function"]["arguments"], c["_salvaged"])
            for c in salvage_tool_calls(text, TOOLS)]


def test_the_whole_reply_is_the_call():
    want = [("memory_write", {"path": "journal.md", "content": 'A first line.\n{"not": "a call"}'}, "named_json")]
    assert calls(WRITE) == want
    assert calls("\n  " + WRITE + " \n") == want


def test_the_form_the_harness_shows_is_a_form_it_reads():
    """The line a being sees every time a ruling is cut, with its call copied out."""
    line = quoted_whole("x" * 5000, "hestia://scope/scope-1")
    shown = line[line.index("memory_read {"):line.index(" shows them whole")]
    assert calls(shown) == [("memory_read", {"path": "hestia://scope/scope-1"}, "named_json")]
    assert calls(line) == [], "quoting the harness's line is not the act it describes"


def test_the_name_outside_the_object_is_the_tool():
    assert calls('skill {"name": "recall"}') == [("skill", {"name": "recall"}, "named_json")]


@pytest.mark.parametrize("text", [
    "I will not " + WRITE,
    "For example: " + WRITE,
    WRITE + "\nThat is what I would write, if anyone asked.",
    WRITE + "\n" + WRITE,
    "```\n" + WRITE + "\n```",
    "`" + WRITE + "`",
])
def test_anything_around_the_call_refuses_it(text):
    assert calls(text) == []


@pytest.mark.parametrize("text", [
    'memory_write {"path": "a.md", "content": "x", "dry_run": true}',
    'memory_write {"path": "a.md", "path": "b.md", "content": "x"}',
    'memory_write {"path": "a.md"}',
    'memory_write {"path": "a.md", "content": "x"',
    'memory_write ["a.md", "x"]',
    'peer_ask {"to": "legion", "text": "x"}',
])
def test_arguments_the_tool_cannot_honour_refuse_it(text):
    assert calls(text) == []
