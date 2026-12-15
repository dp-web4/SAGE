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


# -- a refusal here is the pipeline's refusal (Nova on #991) --------------------------------------
# Each of these holds an object that a LATER reader would lift as a call of its own, so an empty answer
# from this reader alone proves nothing: calls() goes through the whole of salvage_tool_calls.
INNER = '{"name": "recall", "arguments": {"query": "q"}}'


@pytest.mark.parametrize("text", [
    'skill {"name": "recall", "dry_run": true}',                       # unknown argument
    'skill {"name": "recall", "name": "recall"}',                       # repeated
    'skill {"name": "recall"} and then I will rest',                    # words after it
    'skill {"name": "recall"}\n' + INNER,                               # a second call after it
    'skill [{"name": "recall"}]',                                       # not an object
    'memory_write {"path": "a.md", "content": ' + INNER,                # unterminated, a call inside
    'memory_write {"recall": {"query": "q"}}',                          # the tool-name-as-key form inside
    'memory_write {"path": "a.md"}\nrecall(query="q")',
    'peer_ask {"name": "recall", "arguments": {"query": "q"}}',         # a real tool, not offered
])
def test_a_refused_named_call_is_not_read_again_by_another_reader(text):
    assert calls(text) == []


def test_the_texts_above_do_hold_something_a_later_reader_would_lift():
    """The control: without the opening name, the same objects ARE calls, so the [] above is the refusal."""
    for text in ('{"name": "recall", "dry_run": true}', '[{"name": "recall"}]', INNER,
                 '{"recall": {"query": "q"}}'):
        assert [c[0] for c in calls(text)] == ["recall"], text


def test_replies_in_the_other_forms_are_read_as_before():
    recall = ("recall", {"query": "q"})
    assert calls(INNER) == [recall + ("json",)]
    assert calls("```json\n" + INNER + "\n```") == [recall + ("json",)]
    assert calls("Looking back first.\n\n" + INNER) == [recall + ("json",)]
    assert calls("json " + INNER) == [recall + ("json",)], "a word that names no tool opens no named call"
    assert calls('```python\nrecall(query="q")\n```') == [recall + ("python",)]
    assert calls('recall(query="q")') == [recall + ("python",)]
    assert calls('recall query="q"') == [recall + ("attr",)]
    assert calls('recall {"query": "q"}') == [recall + ("named_json",)]


def test_the_turn_runs_nothing_for_a_refused_named_call():
    """Through the loop's own last step: what salvage returns is what becomes the turn's intents."""
    from sage.gateway.being_gate_client import parse_tool_calls
    assert parse_tool_calls(salvage_tool_calls('skill {"name": "recall", "dry_run": true}', TOOLS)) == []
    got = parse_tool_calls(salvage_tool_calls('recall {"query": "q"}', TOOLS))
    assert [(i.effector, i.args) for i in got] == [("recall", {"query": "q"})]
