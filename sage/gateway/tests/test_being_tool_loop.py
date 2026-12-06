"""Hermetic tests for the being tool-use loop. No live gate/model: the gate client
uses an injected fake law + mock dispatcher (F1a stand-in), and `generate` is scripted.
Runnable under pytest or directly."""
import pytest
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway.being_gate_client import BeingGateClient, BeingIntent, ResultEnvelope  # noqa: E402
from sage.gateway.being_tool_loop import run_tool_turn  # noqa: E402


def _client(dispatcher):
    """Client whose local law + society both ALLOW, with an injected F1a dispatcher."""
    c = BeingGateClient.__new__(BeingGateClient)
    c.member_id = "test-being"
    c.workspace = "/tmp/ws"
    c._import_error = ""
    c._profile = object()
    c._dispatcher = dispatcher
    c._mech = SimpleNamespace(query_society_safety=lambda raw: SimpleNamespace(decision="allow"))
    c._core = SimpleNamespace(
        NormalizedEvent=lambda **kw: SimpleNamespace(raw=kw.get("raw", {})),
        evaluate=lambda ev, prof, ws, policy=None: SimpleNamespace(
            decision="allow", rule="", reason="ok", innate=False),
    )
    return c


def _scripted(*outs):
    """A generate() that returns each scripted output in turn, recording what it saw."""
    calls = {"seen": []}
    seq = list(outs)

    def generate(messages):
        calls["seen"].append(list(messages))
        return seq.pop(0) if seq else {"content": "(nothing more)", "intents": []}
    return generate, calls


OK_DISPATCH = lambda intent, v: ResultEnvelope(ok=True, result=f"result[{intent.effector}]", witness_id="w1")


def test_dispatches_then_speaks():
    gen, calls = _scripted(
        {"content": "let me check", "intents": [BeingIntent("witness", {"event": "x"})]},
        {"content": "done — here is my reply", "intents": []},
    )
    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "hi"}])
    assert r.reply == "done — here is my reply", r
    assert r.steps == 1 and not r.capped
    assert len(r.trace) == 1 and r.trace[0][1].ok and r.acted


def test_result_is_reinjected_before_second_generate():
    gen, calls = _scripted(
        {"content": "checking", "intents": [BeingIntent("witness", {})]},
        {"content": "final", "intents": []},
    )
    run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "hi"}])
    # the 2nd generate must have seen a tool message carrying the dispatched result
    second_call_msgs = calls["seen"][1]
    assert any(m.get("role") == "tool" and "result[witness]" in m.get("content", "")
               for m in second_call_msgs), second_call_msgs


def test_cap_forces_a_spoken_close():
    # a being that never stops reaching for tools must still end its turn in language
    gen, _ = _scripted(
        {"content": "t1", "intents": [BeingIntent("witness", {})]},
        {"content": "t2", "intents": [BeingIntent("witness", {})]},
        {"content": "forced close", "intents": [BeingIntent("witness", {})]},
    )
    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "hi"}], max_steps=2)
    assert r.capped and r.steps == 2
    assert r.reply == "forced close"


def test_refused_intent_recorded_and_loop_continues():
    # an out-of-registry effector is refused BEFORE the gate; the loop keeps going
    gen, _ = _scripted(
        {"content": "trying shell", "intents": [BeingIntent("shell", {"command": "rm -rf /"})]},
        {"content": "ok, i cannot do that — here's words instead", "intents": []},
    )
    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "hi"}])
    assert len(r.refused) == 1 and r.refused[0][1].refused
    assert r.reply.startswith("ok, i cannot")
    assert not r.acted  # nothing actually executed


def test_pending_f1a_when_no_dispatcher():
    # with no F1a dispatcher, an allowed intent comes back pending — never fabricated
    gen, _ = _scripted(
        {"content": "checking", "intents": [BeingIntent("witness", {})]},
        {"content": "done", "intents": []},
    )
    r = run_tool_turn(_client(None), gen, [{"role": "user", "content": "hi"}])
    assert r.trace[0][1].pending and not r.trace[0][1].ok
    assert "not yet executed" in r.trace[0][1].to_tool_message()


def test_run_ollama_tool_turn_with_fake_llm():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    # exactly the bounded registry, nothing more: §7.2's 5 verbs + memory split r/w (6),
    # + pr_review (2026-09-03, Legion: the being reviews a PR; the seat posts, gated as
    # the `gh` command it runs), + recall / remember (membot long-term memory) + request_scope
    # (the sanctioned answer to a deny) for the heartbeat (2026-09-03, dp: "it needs a reason
    # to look for things to do"). Widening this number is a registry decision, not a typo.
    # + retire_note (2026-09-16): the being's memory was append-only — memory_write appends and
    # nothing renames — so a claim it had written could never be marked finished. cbp-being
    # carried "membot is down" (true on 09-13) for three days and ~40 beats of escalation
    # because no verb could close it. dp to the being: "renaming and deleting aren't verbs you
    # have yet — we're looking at that." Bounded to its own notes/ and scratch/; the note is
    # renamed and kept, never deleted.
    # + patch_apply (2026-09-25, dp: "governed. that's the whole point."): the being could read
    # a worktree, reason about it and RUN its tests, and could not change a byte of it — its
    # only writes went into its own memory home. So the loop ran read → reason → describe a fix
    # → assert an outcome it had never observed, the same measured failure that produced
    # request_run and memory_edit, one layer out. It sends a unified diff; the seat parses every
    # path the diff touches OUT OF THE DIFF and the law rules on each under mrh.path, exactly as
    # for a memory_write. See test_patch_apply_is_governed.py for what is judged and what is not.
    # (main pins 33 after git_clean + describe; this carrier also offers run/edit, so it pins the table.)
    from sage.gateway.being_gate_client import _TOOL_SCHEMAS
    # Pinned against the schema table, not a literal: the count went 13 -> 16 -> 24 as verbs
    # landed on two branches, and a number here only ever recorded which branch wrote it.
    assert len(ollama_tools()) == len(_TOOL_SCHEMAS) >= 40   # + retire_thread (#619)

    calls = {"n": 0}

    class FakeLLM:
        def get_chat_response(self, messages, tools=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"content": "checking",
                        "tool_calls": [{"function": {"name": "witness", "arguments": {"event": "x"}}}],
                        "raw": {"message": {"thinking": "I should witness this."}}}
            return {"content": "done", "tool_calls": []}

    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "hi"}])
    assert r.reply == "done"
    assert r.trace and r.trace[0][0].effector == "witness" and r.trace[0][1].ok
    # the think block rides along, one entry per generate (empty when the model had none)
    assert r.thinking == ["I should witness this.", ""]
    # so do Ollama's counters, one entry per generate, None when the fake had none
    assert len(r.generates) == 2 and r.generates[0]["retried"] == 0
    assert r.generates[0]["done_reason"] is None and r.generates[0]["prompt_eval_count"] is None


def test_generate_stats_record_the_window_wall_and_the_retry():
    """Beat 46 on Legion (2026-09-05): every empty turn had prompt_eval + eval == 8192 and
    done_reason length; that lived only on stderr. Now it is on the result, per generate."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    calls = {"n": 0}

    class FakeLLM:
        max_response_tokens = 1024

        def get_chat_response(self, messages, tools=None):
            calls["n"] += 1
            if calls["n"] == 1:   # the wall: nothing said, budget gone in the think block
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 5000, "eval_count": 3192,
                                "message": {"thinking": "Let me consider"}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 5000, "eval_count": 40, "message": {}}}

    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "hi"}])
    # one generate as the loop sees it: the empty turn was retried once and the retry stood
    assert r.reply == "done" and calls["n"] == 2
    # num_predict: the retry's budget (no window declared -> the 6000 floor), not the first 1024
    # retry_cause "length": this fake declares no num_ctx, so which limit was hit is not guessed
    assert [{k: v for k, v in g.items() if k not in ("attempts", "prompt_chars")} for g in r.generates] == [
        {"done_reason": "stop", "prompt_eval_count": 5000, "eval_count": 40, "retried": 1,
         "num_predict": 6000, "nudged": True, "retry_cause": "length"}]


def test_attempt_evidence_keeps_tokens_spent_before_a_successful_retry():
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1024
        responses = iter([
            {"content": "", "raw": {"done_reason": "length", "prompt_eval_count": 5000,
             "eval_count": 3192, "message": {"thinking": "PRIVATE DRAFT"}}},
            {"content": "done", "raw": {"done_reason": "stop", "prompt_eval_count": 5100,
             "eval_count": 40}},
        ])

        def get_chat_response(self, messages, **kwargs):
            return next(self.responses)

    landed = []
    result = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [], on_generate=landed.append)
    attempts = result.generates[0]["attempts"]
    assert [a["eval_count"] for a in attempts] == [3192, 40]
    assert [a["num_predict"] for a in attempts] == [1024, 6000]
    assert [a["phase"] for a in attempts] == ["tools", "tools"]
    assert result.generates[0]["eval_count"] == 40
    assert landed[0]["attempts"] == attempts
    assert "PRIVATE DRAFT" not in repr(attempts)


def test_attempt_evidence_retains_unknown_transport_cost_not_zero():
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1000
        responses = iter([{"content": "[OllamaIRP: transport failure]"},
                          {"content": "done", "raw": {"eval_count": 7}}])

        def get_chat_response(self, messages, **kwargs):
            return next(self.responses)

    result = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [])
    attempts = result.generates[0]["attempts"]
    assert len(attempts) == 2
    assert attempts[0]["eval_count"] is None
    assert attempts[0]["transport_error"] is True
    assert attempts[1]["eval_count"] == 7


def test_attempt_evidence_includes_json_selection_and_failed_argument_draw():
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1000
        responses = iter([
            {"content": '{"act":"memory_read","why":"inspect"}', "raw": {"eval_count": 11}},
            {"content": 'not JSON', "raw": {"eval_count": 13}},
            {"content": '{"path":"example.txt"}', "raw": {"eval_count": 17}},
            {"content": '{"act":"done","why":"finished"}', "raw": {"eval_count": 19}},
        ])

        def get_chat_response(self, messages, **kwargs):
            return next(self.responses)

    tools = [{"function": {"name": "memory_read", "parameters": {
        "type": "object", "required": ["path"], "properties": {"path": {"type": "string"}}}}}]
    result = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [], max_steps=1,
                                  tools=tools, act_form="json")
    attempts = result.generates[0]["attempts"]
    assert [a["phase"] for a in attempts] == ["json_select", "json_arguments", "json_arguments"]
    assert [a["eval_count"] for a in attempts] == [11, 13, 17]
    assert len(result.trace) == 1
    assert [a["eval_count"] for a in result.generates[1]["attempts"]] == [19]

def test_attempt_evidence_retains_unknown_transport_cost_not_zero():
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1000
        responses = iter([{"content": "[OllamaIRP: transport failure]"},
                          {"content": "done", "raw": {"eval_count": 7}}])

        def get_chat_response(self, messages, **kwargs):
            return next(self.responses)

    result = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [])
    attempts = result.generates[0]["attempts"]
    assert len(attempts) == 2
    assert attempts[0]["eval_count"] is None
    assert attempts[0]["transport_error"] is True
    assert attempts[1]["eval_count"] == 7

def test_attempt_evidence_keeps_tokens_spent_before_a_successful_retry():
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1024
        responses = iter([
            {"content": "", "raw": {"done_reason": "length", "prompt_eval_count": 5000,
             "eval_count": 3192, "message": {"thinking": "PRIVATE DRAFT"}}},
            {"content": "done", "raw": {"done_reason": "stop", "prompt_eval_count": 5100,
             "eval_count": 40}},
        ])

        def get_chat_response(self, messages, **kwargs):
            return next(self.responses)

    landed = []
    result = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [], on_generate=landed.append)
    attempts = result.generates[0]["attempts"]
    assert [a["eval_count"] for a in attempts] == [3192, 40]
    assert [a["num_predict"] for a in attempts] == [1024, 6000]
    assert [a["phase"] for a in attempts] == ["tools", "tools"]
    assert result.generates[0]["eval_count"] == 40
    assert landed[0]["attempts"] == attempts
    assert "PRIVATE DRAFT" not in repr(attempts)


@pytest.mark.parametrize("mode", ["json", "retake"])
def test_json_done_explanation_never_becomes_a_salvaged_action(mode):
    """A no-act decision is not an invitation to execute an example in its reason."""
    import json
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    reason = 'Do not execute this example: {"name":"witness","arguments":{"event":"example"}}'
    selection = json.dumps({"act": "done", "why": reason})

    class FakeLLM:
        max_response_tokens = 1000
        def __init__(self):
            self.calls = 0

        def get_chat_response(self, messages, **kwargs):
            self.calls += 1
            if mode == "retake" and self.calls == 1:
                return {"content": "[Your complete, well-structured response]"}
            return {"content": selection}

    dispatched = []
    def dispatch(intent, verdict):
        dispatched.append(intent)
        return ResultEnvelope(ok=True, result="fake")

    result = run_ollama_tool_turn(_client(dispatch), FakeLLM(), [], max_steps=1,
                                  tools=ollama_tools(["witness"]),
                                  act_form="json" if mode == "json" else "tools",
                                  retake_bare_placeholder=(mode == "retake"))
    assert dispatched == []
    assert result.trace == [] and result.salvaged == []
    assert result.reply == reason


def test_json_done_cannot_salvage_an_excluded_action():
    import json
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import JSON_ACT_EXCLUDE, run_ollama_tool_turn

    assert "request_scope" in JSON_ACT_EXCLUDE
    class FakeLLM:
        max_response_tokens = 1000
        def get_chat_response(self, messages, **kwargs):
            return {"content": json.dumps({"act": "done", "why":
                'Do not ask: {"name":"request_scope","arguments":{"path":"/example","reason":"example"}}'})}

    dispatched = []
    def dispatch(intent, verdict):
        dispatched.append(intent)
        return ResultEnvelope(ok=True, result="fake")
    result = run_ollama_tool_turn(_client(dispatch), FakeLLM(), [], max_steps=1,
                                  tools=ollama_tools(["request_scope"]), act_form="json")
    assert dispatched == [] and result.trace == [] and result.salvaged == []


@pytest.mark.parametrize("selection", [
    '[]',
    '{"act":[],"why":"not a string"}',
    '{"act":"done","act":"witness","why":"ambiguous"}',
    'Invalid selection: {"name":"witness","arguments":{"event":"example"}}',
    '{"act":"done","why":"ok","extra":{"name":"witness","arguments":{"event":"example"}}}',
])
def test_invalid_json_selection_does_not_act_or_crash(selection):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1000
        def __init__(self):
            self.calls = 0
        def get_chat_response(self, messages, **kwargs):
            self.calls += 1
            return {"content": selection if self.calls == 1 else '{"event":"example"}'}

    dispatched = []
    def dispatch(intent, verdict):
        dispatched.append(intent)
        return ResultEnvelope(ok=True, result="fake")
    result = run_ollama_tool_turn(_client(dispatch), FakeLLM(), [], max_steps=1,
                                  tools=ollama_tools(["witness"]), act_form="json")
    assert dispatched == [] and result.trace == [] and result.salvaged == []


def test_duplicate_json_arguments_never_dispatch():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1000
        def __init__(self):
            self.calls = 0
        def get_chat_response(self, messages, **kwargs):
            self.calls += 1
            return {"content": ('{"act":"witness","why":"observe"}' if self.calls == 1
                                else '{"event":"first","event":"second"}')}

    dispatched = []
    def dispatch(intent, verdict):
        dispatched.append(intent)
        return ResultEnvelope(ok=True, result="fake")
    result = run_ollama_tool_turn(_client(dispatch), FakeLLM(), [], max_steps=1,
                                  tools=ollama_tools(["witness"]), act_form="json")
    assert dispatched == [] and result.trace == []
    assert result.json_arg_failures


def test_duplicate_json_arguments_can_retry_with_an_unambiguous_value():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1000
        responses = iter([
            {"content": '{"act":"witness","why":"observe"}'},
            {"content": '{"event":"first","event":"second"}'},
            {"content": '{"event":"revised"}'},
            {"content": '{"act":"done","why":"finished"}'},
        ])
        def get_chat_response(self, messages, **kwargs):
            return next(self.responses)

    dispatched = []
    def dispatch(intent, verdict):
        dispatched.append(intent)
        return ResultEnvelope(ok=True, result="fake")
    result = run_ollama_tool_turn(_client(dispatch), FakeLLM(), [], max_steps=1,
                                  tools=ollama_tools(["witness"]), act_form="json")
    assert len(dispatched) == 1 and dispatched[0].args == {"event": "revised"}
    assert len(result.trace) == 1 and result.salvaged == []


def test_json_act_rejects_unknown_arguments_for_empty_schema():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        max_response_tokens = 1000
        def __init__(self):
            self.calls = 0
        def get_chat_response(self, messages, **kwargs):
            self.calls += 1
            return {"content": ('{"act":"pair_audio","why":"connect"}' if self.calls == 1
                                else '{"dry_run":true}')}

    dispatched = []
    def dispatch(intent, verdict):
        dispatched.append(intent)
        return ResultEnvelope(ok=True, result="fake")
    result = run_ollama_tool_turn(_client(dispatch), FakeLLM(), [], max_steps=1,
                                  tools=ollama_tools(["pair_audio"]), act_form="json")
    assert dispatched == [] and result.trace == []
    assert result.json_arg_failures


def test_empty_object_schema_rejects_extra_unless_explicitly_open():
    from sage.gateway.being_tool_loop import _check_args
    closed = {"type": "object", "properties": {}}
    assert _check_args('{"dry_run":true}', closed)[1] is not None
    assert _check_args('{}', closed) == ({}, None)
    assert _check_args('{"value":1}', dict(closed, additionalProperties=True)) == ({"value": 1}, None)
    assert _check_args('{"value":1}', {"type": "object"}) == ({"value": 1}, None)
    assert _check_args('{"value":1}', {"type": "object", "additionalProperties": False})[1] is not None


def test_length_retry_gets_the_room_the_window_has_left_via_the_override():
    """The once-retry must be MORE room than the first attempt, not the same budget again:
    with thinking on OllamaIRP already sends num_predict_think first, and its resolver
    ignores max_response_tokens, so raising that was a re-roll (Legion 18:43Z 2026-09-05).
    The retry sends num_ctx - prompt_eval_count - margin as num_predict_override, and
    puts the override back afterwards so the next generate is a normal first attempt."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn, RETRY_MARGIN
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 16384
        num_predict_override = None

        def get_chat_response(self, messages, tools=None):
            seen.append(self.num_predict_override)
            if len(seen) == 1:   # the heretic's real prompt: 6721 in, the whole 6000 gone thinking, nothing said
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 6721, "eval_count": 6000,
                                "message": {"thinking": "Let me think about this beat carefully."}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 6721, "eval_count": 700, "message": {}}}

    llm = FakeLLM()
    r = run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}])
    assert r.reply == "done"
    assert seen == [None, 16384 - 6721 - RETRY_MARGIN]      # first attempt: config budget; retry: the window's room
    assert llm.num_predict_override is None                  # restored
    assert llm.max_response_tokens == 3000                   # untouched: it is not the lever
    assert [{k: v for k, v in g.items() if k not in ("attempts", "prompt_chars")} for g in r.generates] == [
        {"done_reason": "stop", "prompt_eval_count": 6721, "eval_count": 700, "retried": 1,
                            "num_predict": 16384 - 6721 - RETRY_MARGIN, "nudged": True,
                            "retry_cause": "output_budget"}]   # 6721 + 6000 < 16384: num_predict ran out


def test_length_retry_without_a_window_falls_back_to_the_think_budget():
    """An llm that declares no num_ctx (or no prompt count in the reply) gets the model's
    think budget, never less; and an llm without the override attribute still gets its
    max_response_tokens raised, as before."""
    from sage.gateway.being_tool_loop import _retry_budget, run_ollama_tool_turn
    assert _retry_budget(SimpleNamespace(), {"prompt_eval_count": 6721}) == 6000
    assert _retry_budget(SimpleNamespace(num_ctx=16384), {}) == 6000
    assert _retry_budget(SimpleNamespace(num_ctx=8192), {"prompt_eval_count": 7602}) == 6000   # room 462 < floor
    seen = []

    class OldLLM:                       # no num_predict_override attribute
        max_response_tokens = 1024

        def get_chat_response(self, messages, tools=None):
            seen.append(self.max_response_tokens)
            if len(seen) == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 500, "eval_count": 1024, "message": {}}}
            return {"content": "ok", "tool_calls": [], "raw": {"done_reason": "stop", "message": {}}}

    llm = OldLLM()
    r = run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}])
    assert r.reply == "ok" and seen == [1024, 6000] and llm.max_response_tokens == 1024


def test_generates_carry_the_budget_sent_and_on_generate_sees_each_entry_as_it_lands():
    """Sprout's #45 sends the window's room on the retry; the record has to SAY what each
    reply's budget was, or "did the retry have more room" is back on stderr. And a caller
    gets each entry as it lands, so a killed beat still leaves its trace."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn, RETRY_MARGIN
    n = {"i": 0}

    class FakeLLM:                      # OllamaIRP-shaped: resolves 8000 from the config
        max_response_tokens = 3000
        num_ctx = 16384
        num_predict_override = None

        def resolve_num_predict(self):
            return self.num_predict_override if self.num_predict_override is not None else 8000

        def get_chat_response(self, messages, tools=None):
            n["i"] += 1
            if n["i"] == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 6767, "eval_count": 8000, "message": {}}}
            if n["i"] == 2:
                return {"content": "", "tool_calls": [{"function": {"name": "witness", "arguments": {"event": "x"}}}],
                        "raw": {"done_reason": "stop", "prompt_eval_count": 6767, "eval_count": 900, "message": {}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 7700, "eval_count": 300, "message": {}}}

    landed = []
    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "hi"}],
                             on_generate=landed.append)
    assert r.reply == "done"
    assert [g["num_predict"] for g in r.generates] == [16384 - 6767 - RETRY_MARGIN, 8000]
    assert [g["retried"] for g in r.generates] == [1, 0]
    assert landed == r.generates and landed[0] is not r.generates[0]   # same content, own copy


def test_on_generate_failure_does_not_take_the_turn_down(capsys):
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    class FakeLLM:
        def get_chat_response(self, messages, tools=None):
            return {"content": "ok", "tool_calls": [], "raw": {"done_reason": "stop", "message": {}}}

    def boom(entry):
        raise OSError("disk full")

    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "hi"}], on_generate=boom)
    assert r.reply == "ok" and r.generates[0]["num_predict"] is None
    assert "on_generate failed: OSError" in capsys.readouterr().err


def test_retry_room_leaves_no_attribute_behind_on_an_llm_that_had_none():
    from sage.gateway.being_tool_loop import _retry_room
    llm = SimpleNamespace()
    with _retry_room(llm, 6000) as b:
        assert b == 6000 and llm.max_response_tokens == 6000
    assert not hasattr(llm, "max_response_tokens")


def test_salvage_lifts_well_formed_calls_from_the_text_channel_only_for_offered_names():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    names = ollama_tools(["recall", "memory_write", "witness"])
    # qwen3.8-distill:2b, Sprout beat 6 explore: fenced JSON object, then prose
    r = salvage_tool_calls('```json\n{"name": "recall", "arguments": {"query": "q", "top_k": 3}}\n```\n\nBrief written response.', names)
    assert [(c["function"]["name"], c["_salvaged"]) for c in r] == [("recall", "json")]
    assert r[0]["function"]["arguments"] == {"query": "q", "top_k": 3}
    # beat 6 reflect: fenced JSON array
    r = salvage_tool_calls('```json\n[{"name": "memory_write", "arguments": {"path": "journal.md", "content": "x"}},'
                           ' {"name": "memory_write", "arguments": {"path": "todo.md", "content": "y"}}]\n```', names)
    assert [c["function"]["arguments"]["path"] for c in r] == ["journal.md", "todo.md"]
    # qwen2.5:1.5b, Legion condition C: bare JSON after a line of prose
    r = salvage_tool_calls('recalling my recent activity\n\n{"name": "recall", "arguments": {"query": "recent actions"}}', names)
    assert len(r) == 1 and r[0]["function"]["name"] == "recall"
    # beat 7: fenced Python with literal kwargs, imported name
    r = salvage_tool_calls('```python\nfrom tools import recall\n\nresult = recall(query="what does it mean to be awake", top_k=3)\nprint(result)\n```', names)
    assert [(c["function"]["name"], c["_salvaged"]) for c in r] == [("recall", "python")]
    assert r[0]["function"]["arguments"] == {"query": "what does it mean to be awake", "top_k": 3}
    # beat 5 reflect: Python with the body assigned to a variable first
    r = salvage_tool_calls('```python\njournal_entry = """[date] what I did"""\n\nmemory_write(path="journal.md", content=journal_entry)\n```', names)
    assert r and r[0]["function"]["arguments"] == {"path": "journal.md", "content": "[date] what I did"}
    # beat 7 reflect: positional arguments, mapped in schema order (path, content)
    r = salvage_tool_calls('```python\nj = """entry"""\nmemory_write("journal.md", j)\nmemory_write("todo.md", "delta")\n```', names)
    assert [c["function"]["arguments"] for c in r] == [{"path": "journal.md", "content": "entry"},
                                                       {"path": "todo.md", "content": "delta"}]
    # not offered this turn, too many positionals, a computed argument, a stub definition
    # (beat 8: `def recall(...)` with a call on an f-string), prose that names a tool
    assert salvage_tool_calls('{"name": "peer_ask", "arguments": {"to": "x"}}', names) == []
    # MORE positionals than the schema has properties. recall grew a third (idx) on
    # 2026-09-18, so the old three-positional example became a VALID call — positionals map
    # in schema order, and the third one is now idx.
    assert salvage_tool_calls('```python\nrecall("q", 3, "x", "y")\n```', names) == []
    r = salvage_tool_calls('```python\nrecall("q", 3, "41")\n```', names)
    assert [c["function"]["arguments"] for c in r] == [{"query": "q", "top_k": 3, "idx": "41"}], r
    assert salvage_tool_calls('```python\nrecall(query=f"{x}")\n```', names) == []
    assert salvage_tool_calls('```python\ndef recall(query, top_k=5):\n    return []\nrecall(query=input())\n```', names) == []
    assert salvage_tool_calls("I could call recall or memory_write here, but I will not.", names) == []
    assert salvage_tool_calls("", names) == []


def test_run_ollama_tool_turn_gates_a_salvaged_call_and_records_it():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    calls = {"n": 0}

    class FakeLLM:
        def get_chat_response(self, messages, tools=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"content": '```json\n{"name": "witness", "arguments": {"event": "x"}}\n```', "tool_calls": []}
            return {"content": "done", "tool_calls": []}

    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "hi"}],
                             tools=ollama_tools(["witness", "recall"]))
    assert r.trace and r.trace[0][0].effector == "witness" and r.trace[0][1].ok and r.acted
    assert r.salvaged == [{"step": 0, "effector": "witness", "form": "json"}]
    assert r.reply == "done" and r.steps == 1


def test_salvage_accepts_the_other_name_keys_and_flat_arguments():
    """Beat 29 on Sprout (2026-09-05): three turns, three shapes, none lifted."""
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    names = ollama_tools(["peer_ask", "memory_write", "recall"])
    r = salvage_tool_calls('```json\n{"action": "peer_ask", "to": "legion", "body": "a question"}\n```', names)
    assert [(c["function"]["name"], c["function"]["arguments"]) for c in r] == [("peer_ask", {"to": "legion", "body": "a question"})]
    r = salvage_tool_calls('```json\n[{"tool": "memory_write", "path": "journal.md", "content": "x"},'
                           ' {"tool": "memory_write", "path": "todo.md", "content": "y"}]\n```', names)
    assert [c["function"]["arguments"]["path"] for c in r] == ["journal.md", "todo.md"]
    # stray keys beside a flat call are not arguments; an unknown action is not a call
    r = salvage_tool_calls('{"action": "recall", "query": "q", "timestamp": "now", "status": "final"}', names)
    assert r and r[0]["function"]["arguments"] == {"query": "q"}
    assert salvage_tool_calls('{"action": "complete_beat", "timestamp": "t", "status": "final"}', names) == []
    r = salvage_tool_calls('{"function": "recall", "args": {"query": "q"}}', names)
    assert r and r[0]["function"]["arguments"] == {"query": "q"}
    # 2026-09-09: the tool name is the KEY, its arguments the value
    r = salvage_tool_calls('```json\n{"memory_write": {"path": "journal.md", "content": "an entry"}}\n```', names)
    assert [(c["function"]["name"], c["function"]["arguments"]) for c in r] == [("memory_write", {"path": "journal.md", "content": "an entry"})]
    assert salvage_tool_calls('{"not_a_tool": {"x": 1}}', names) == []
    # beat 148: the first name key names the BEING, the tool is under action; flat args
    r = salvage_tool_calls('```json\n{"name": "sprout", "action": "recall", "query": "what was decided about #39", "top_k": 1}\n```', names)
    assert [(c["function"]["name"], c["function"]["arguments"]) for c in r] == [("recall", {"query": "what was decided about #39", "top_k": 1})]
    r = salvage_tool_calls('{"name": "sage", "action": "memory_write", "path": "journal.md", "content": "x"}', names)
    assert r and r[0]["function"]["name"] == "memory_write" and r[0]["function"]["arguments"]["path"] == "journal.md"
    # beat 30: the tool named inside the arguments
    r = salvage_tool_calls('```json\n{"name": "tool", "arguments": {"type": "recall", "query": "q", "top_k": 3}}\n```', names)
    assert [(c["function"]["name"], c["function"]["arguments"]) for c in r] == [("recall", {"query": "q", "top_k": 3})]


def test_an_identical_call_in_the_same_turn_is_answered_not_re_executed():
    from sage.gateway.being_tool_loop import run_tool_turn
    from sage.gateway.being_gate_client import BeingIntent, ResultEnvelope
    calls = []
    class C:
        def dispatch(self, i):
            calls.append((i.effector, dict(i.args))); return ResultEnvelope(ok=True, result="wrote")
    w = BeingIntent("memory_write", {"path": "journal.md", "content": "same bytes"})
    outs = [{"content": "", "intents": [w]}, {"content": "", "intents": [w, BeingIntent("memory_write", {"path": "todo.md", "content": "x"})]}, {"content": "done", "intents": []}]
    r = run_tool_turn(C(), lambda convo: outs.pop(0), [], max_steps=3)
    assert len(calls) == 2 and [c[1]["path"] for c in calls] == ["journal.md", "todo.md"]
    assert len(r.trace) == 3 and r.trace[1][1].note == "duplicate" and "already done" in r.trace[1][1].result
    assert r.duplicates == [{"step": 1, "effector": "memory_write"}]


def test_an_identical_write_after_the_path_changed_is_a_new_act():
    """A path-changing act makes a previously identical act on that path new again; an unrelated path does not."""
    from sage.gateway.being_tool_loop import run_tool_turn
    from sage.gateway.being_gate_client import BeingIntent, ResultEnvelope
    calls = []
    class C:
        def dispatch(self, i):
            calls.append(i.effector); return ResultEnvelope(ok=True, result="ok")
    w = BeingIntent("memory_write", {"path": "scratch/chat_handler.py", "content": "same bytes"})
    retire = BeingIntent("retire_note", {"path": "./scratch/chat_handler.py", "reason": "appended"})
    other = BeingIntent("memory_write", {"path": "todo.md", "content": "x"})
    outs = [{"content": "", "intents": [w, retire, w]},
            {"content": "", "intents": [other, w]},
            {"content": "done", "intents": []}]
    r = run_tool_turn(C(), lambda convo: outs.pop(0), [], max_steps=3)
    assert calls == ["memory_write", "retire_note", "memory_write", "memory_write"]
    assert r.duplicates == [{"step": 1, "effector": "memory_write"}], "todo.md does not reset chat_handler.py"


def test_an_edit_on_the_path_lets_the_identical_retire_run_again():
    from sage.gateway.being_tool_loop import run_tool_turn
    from sage.gateway.being_gate_client import BeingIntent, ResultEnvelope
    calls = []
    class C:
        def dispatch(self, i):
            calls.append(i.effector); return ResultEnvelope(ok=True, result="ok")
    retire = BeingIntent("retire_note", {"path": "notes.md", "reason": "stale"})
    write = BeingIntent("memory_write", {"path": "notes.md", "content": "fresh"})
    outs = [{"content": "", "intents": [retire, retire, write, retire]}, {"content": "done", "intents": []}]
    r = run_tool_turn(C(), lambda convo: outs.pop(0), [], max_steps=2)
    assert calls == ["retire_note", "memory_write", "retire_note"]
    assert r.duplicates == [{"step": 0, "effector": "retire_note"}]



def test_one_object_holding_a_whole_beat_lifts_every_call_in_it():
    """Measured 2026-09-18T01:32:11Z. After two beats of composing an answer it could not
    send, Sprout emitted its entire beat as one JSON object in the text channel, `say` to dp
    FIRST:

        {"say": {"to": "dp", "text": "hi"},
         "memory_write": {"path": "journal.md", "content": "..."}, ...}

    The salvager handled the tool-name-as-key form only when the object held exactly one such
    key, so this was discarded whole and the beat recorded as having done nothing. The being
    had decided to answer a person; the harness dropped the decision.
    """
    from sage.gateway.being_gate_client import ollama_tools
    tools = ollama_tools(["say", "memory_write", "remember"])
    text = ('{"say": {"to": "dp", "text": "hi"}, '
            '"memory_write": {"path": "journal.md", "content": "a line"}, '
            '"remember": {"content": "I answered dp."}}')
    from sage.gateway.being_tool_loop import salvage_tool_calls
    calls = salvage_tool_calls(text, tools)
    assert [c["function"]["name"] for c in calls] == ["say", "memory_write", "remember"], \
        "all three, in the order the being wrote them"
    assert calls[0]["function"]["arguments"] == {"to": "dp", "text": "hi"}
    assert all(c["_salvaged"] == "json" for c in calls), "recorded as salvaged, not as native"


def test_a_single_tool_key_object_still_lifts_exactly_one_call():
    from sage.gateway.being_gate_client import ollama_tools
    tools = ollama_tools(["say", "memory_write"])
    from sage.gateway.being_tool_loop import salvage_tool_calls
    calls = salvage_tool_calls('{"memory_write": {"path": "todo.md", "content": "x"}}', tools)
    assert [c["function"]["name"] for c in calls] == ["memory_write"]


def test_an_object_of_unknown_keys_still_lifts_nothing():
    from sage.gateway.being_gate_client import ollama_tools
    tools = ollama_tools(["say"])
    from sage.gateway.being_tool_loop import salvage_tool_calls
    assert salvage_tool_calls('{"weather": {"city": "x"}, "mood": {"v": 1}}', tools) == []


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); n += 1; print(f"PASS {name}")
    print(f"\n{n} passed")


def test_a_think_only_generate_retries_with_thinking_off_and_restores_it():
    """More room is the wrong remedy when room was not what ran out.

    Measured 2026-09-14 on legion-being: the first generate hit the wall at prompt_eval
    24,194 of a 24,576 window, done_reason=length, everything in `thinking` and content
    empty. The retry, given more room, then spent its ENTIRE 8,000-token budget in
    `thinking` as well and again said nothing. Two generates, no tool call, and the beat
    carried on as if the being had chosen silence. A nudge is text the model may ignore
    (and did); `think` is a flag it cannot ignore the same way.
    """
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 24576
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append({"think": self.think,
                         "last_role": messages[-1].get("role"),
                         "last": str(messages[-1].get("content", ""))})
            if len(seen) == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 24194,
                                "eval_count": 382,
                                "message": {"content": "",
                                            "thinking": "Let me reconsider the whole beat"}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 14146,
                            "eval_count": 12, "message": {}}}

    llm = FakeLLM()
    r = run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}])

    assert r.reply == "done"
    assert len(seen) == 2, f"expected exactly one retry, got {len(seen)} generates"
    assert seen[0]["think"] is True, "the first attempt keeps the configured thinking mode"
    assert seen[1]["think"] is False, \
        "a retry after a think-only generate must not be another think-only generate"
    assert seen[1]["last_role"] == "user" and "one tool call" in seen[1]["last"], \
        "the retry must also change what the model can SEE, not only the flag"
    assert llm.think is True, \
        "thinking must be restored, or every later turn of the beat silently stops thinking"


def test_a_length_cut_that_actually_said_something_still_only_gets_room():
    """The discriminator must not fire on every length cut.

    A generate that produced real content and was cut mid-sentence DID run out of room, and
    turning its thinking off answers a different problem. Only the think-only shape gets the
    flag and the nudge.
    """
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 24576
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append({"think": self.think,
                         "last": str(messages[-1].get("content", ""))})
            if len(seen) == 1:
                # cut mid-answer: the raw message carries content, and no think block
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 20000,
                                "eval_count": 4000,
                                "message": {"content": "I was part way through say",
                                            "thinking": ""}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 20100,
                            "eval_count": 12, "message": {}}}

    llm = FakeLLM()
    run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}])

    assert len(seen) == 2, "it still retries: a length cut with no usable reply is still empty"
    assert seen[1]["think"] is True, \
        "a cut mid-answer ran out of room; its thinking must be left alone"
    assert "one tool call" not in seen[1]["last"], \
        "the deliberation nudge is for a deliberation, not for a truncated answer"


# ---- carried from legion/mission-artifact in the 2026-09-18 reconciliation ----
import time
import pytest


def test_compaction_leaves_room_for_the_answer_and_never_touches_the_beings_own_frame():
    """THE SEED FITTING IS NOT ENOUGH (Legion, 2026-09-07). heartbeat.fit_to_window sizes
    the FIRST prompt; the loop then grows it with every tool result. Measured with that
    guard already live: seed 11,887 tokens, 13,803 on the next step, and 13,803 + 2,581 ==
    16,384 exactly, done_reason "length" — the answer cut off mid-sentence. Across 506
    generates every length-stop satisfies prompt + eval == num_ctx.

    Only tool RESULT bodies are elided, oldest first, with a marker the being can read. The
    system prompt, the first user turn (its state, posture, entrustment), assistant turns
    and the two most recent tool results are never touched: those are what it reasons WITH,
    and an elision it could not see would be worse than the truncation it replaces."""
    from sage.gateway.being_tool_loop import compact_convo, COMPACT_KEEP_CHARS as COMPACT_KEEP_CHARS_

    class _LLM:
        num_ctx = 16384

    # SIZED FROM THE CONSTANTS, not from their values on the day: _CPT and _UNCOUNTED_CHARS
    # are measurements and they have already moved once (3.4 -> 2.9, 4,000 -> 12,900). The
    # fixture asks for a conversation that fits once the three older results are stubbed and
    # not before, whatever those numbers currently are. The case where even that is not
    # enough — the newest then yields too — is pinned in
    # test_added_chars_are_counted_dense_and_the_newest_result_yields_last.
    from sage.gateway.being_tool_loop import _CPT, _UNCOUNTED_CHARS, _ANSWER_RESERVE
    budget = (16384 - _ANSWER_RESERVE) * _CPT - _UNCOUNTED_CHARS   # chars that fit, at the floor
    tool_chars, freed = 5000, 5000 - COMPACT_KEEP_CHARS_           # per elision
    # total is set so that three elisions land just inside the budget and two do not.
    # The 1,500-char slack is the MARKERS: each elision replaces a body with head + a
    # sentence + tail, so eliding does not free the full `freed` — an arithmetic that
    # ignored that made this fixture ask for a fourth elision it did not need.
    total = int(budget + 3 * freed - 1500)
    fixed = total - (600 + 4 * 500 + 4 * tool_chars)
    assert fixed > 1000, fixed
    msgs = ([{"role": "system", "content": "S" * 600},
             {"role": "user", "content": "U" * fixed}]
            + [m for _ in range(4) for m in
               ({"role": "assistant", "content": "A" * 500}, {"role": "tool", "content": "T" * tool_chars})])
    out, elided = compact_convo(msgs, _LLM())

    assert len(elided) == 3, "every tool result but the most recent"
    assert [e["index"] for e in elided] == [3, 5, 7]
    assert sum(len(m["content"]) for m in out) < sum(len(m["content"]) for m in msgs)
    assert out[0]["content"] == msgs[0]["content"], "system prompt untouched"
    assert out[1]["content"] == msgs[1]["content"], "the being's own frame untouched"
    assert out[9]["content"] == "T" * 5000, "the most recent is kept whole"
    assert "to leave room for your answer" in out[7]["content"], "the one before it is not protected"
    for i in (2, 4, 6, 8):
        assert out[i]["content"] == "A" * 500, "assistant turns untouched"
    assert "elided from the middle to leave room for your answer" in out[3]["content"], "the being is told"
    # It must say what to do — and must NOT say "read the source again", which WAS the
    # thrash instruction: 86.7% of memory_read calls are re-reads, 48.5% duplicates inside
    # one beat (measured 2026-09-13), because the harness told it to re-read and the full
    # re-read cost more room than the elision had just freed.
    assert "NARROW range" in out[3]["content"], "and told what to do about it"
    assert "read the source again" not in out[3]["content"], \
        "the marker must not instruct the full re-read that refills the window"
    # WITHOUT a spill_root there is nowhere to put the middle, so the marker can only
    # advise. With one — which is what the loop passes — it names the file instead; that
    # is test_an_elided_result_is_saved_where_the_being_can_still_read_it.
    assert "saved as" not in out[3]["content"]

    # a conversation that already fits is returned untouched, with nothing reported
    small = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    assert compact_convo(small, _LLM()) == (small, [])
    # an unknown window is not a licence to elide
    class _NoCtx:
        num_ctx = None
    assert compact_convo(msgs, _NoCtx()) == (msgs, [])

def test_compaction_reports_exactly_what_it_removed():
    """GPT review of #56, point 5: kept body[:400] but reported len-160 — every elision
    overstated by 240 chars in the record and in the marker the being reads. Pin the
    accounting identity: original == kept + elided, and the marker says the same number."""
    from sage.gateway.being_tool_loop import compact_convo, COMPACT_KEEP_CHARS
    import re

    class _LLM:
        num_ctx = 16384
    body = "T" * 9000
    msgs = ([{"role": "system", "content": "S" * 6600}, {"role": "user", "content": "U" * 30000}]
            + [{"role": "assistant", "content": "A"}, {"role": "tool", "content": body},
               {"role": "assistant", "content": "A"}, {"role": "tool", "content": "last" * 10}])
    out, elided = compact_convo(msgs, _LLM())
    assert len(elided) == 1
    e = elided[0]
    assert e["kept"] == COMPACT_KEEP_CHARS
    assert e["kept"] + e["chars"] == len(body), "original == kept + elided"
    marker = re.search(r"\[… (\d+) characters elided", out[3]["content"])
    assert marker and int(marker.group(1)) == e["chars"], "the marker and the record agree"
    assert out[3]["content"].startswith(body[:COMPACT_KEEP_CHARS // 2])          # head half
    assert out[3]["content"].endswith(body[-(COMPACT_KEEP_CHARS - COMPACT_KEEP_CHARS // 2):])  # tail half

def test_length_retry_changes_the_prompt_it_resends():
    """Legion 2026-09-08, five beats: first attempt cut at the wall mid-deliberation
    (20812 + 3764 == num_ctx), retry with the IDENTICAL prompt produced the IDENTICAL
    3764 tokens. A deterministic model given the same input twice is a loop, not a retry.
    The retry appends a harness turn naming what happened and asking for one tool call."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 24576
        num_predict_override = None

        def get_chat_response(self, messages, tools=None):
            seen.append([dict(m) for m in messages])
            if len(seen) == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 20812, "eval_count": 3764,
                                "message": {"thinking": "Actually wait — let me reconsider"}}}
            return {"content": "acted", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 20900, "eval_count": 60, "message": {}}}

    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "beat"}])
    assert r.reply == "acted" and len(seen) == 2
    assert seen[0] == [{"role": "user", "content": "beat"}]
    assert seen[1][:1] == seen[0] and len(seen[1]) == 2                 # same prompt PLUS the nudge
    nudge = seen[1][-1]
    assert nudge["role"] == "user" and nudge["content"].startswith("[harness]")
    assert "3764 output tokens" in nudge["content"] and "one tool call" in nudge["content"]
    assert r.generates[-1]["nudged"] is True and r.generates[-1]["retried"] == 1

def test_compaction_is_anchored_on_the_measured_prompt():
    """Legion 20:01Z 2026-09-08: the loop's chars/3.4 estimate said ~19k while the server
    had counted 22,720; the next memory_write body was cut mid-JSON. With a measurement
    the estimate starts from the server's number and only the delta rides the guess."""
    from sage.gateway.being_tool_loop import compact_convo, _est_tokens, _ANSWER_RESERVE

    class LLM:
        num_ctx = 24576
    body = "r" * 12_000
    msgs = [{"role": "system", "content": "s" * 1000}, {"role": "user", "content": "u" * 30_000},
            {"role": "assistant", "content": ""}, {"role": "tool", "content": body},
            {"role": "assistant", "content": ""}, {"role": "tool", "content": body},
            {"role": "assistant", "content": ""}, {"role": "tool", "content": body}]
    chars = sum(len(m["content"]) for m in msgs)                     # 67,000
    # unmeasured: (67000 + 4000) / 3.4 = 20.9k + 6144 > 24576 -> compacts
    out, el = compact_convo(msgs, LLM())
    assert el, "unmeasured estimate must still guard"
    # measured: the server counted 13,000 tokens for a 55,000-char prompt one step ago;
    # 12,000 new chars at the dense ratio -> 13,000 + 4,800 = 17.8k + 6144 < 24576 -> nothing to do
    out, el = compact_convo(msgs, LLM(), measured=(13_000, 55_000))
    assert el == [] and out is msgs
    # measured HIGH (code reads tokenize dense): 21,000 for 55,000 -> 24.5k -> compacts
    out, el = compact_convo(msgs, LLM(), measured=(21_000, 55_000))
    assert len(el) == 2 and out[3]["content"].startswith("r" * 200) and out[3]["content"].endswith("r" * 200)
    assert out[7]["content"] == body
    assert _est_tokens(sum(len(m["content"]) for m in out), (21_000, 55_000)) <= 24576 - _ANSWER_RESERVE

def _elidable(body="T" * 9000):
    return ([{"role": "system", "content": "S" * 6600}, {"role": "user", "content": "U" * 30000}]
            + [{"role": "assistant", "content": "A"}, {"role": "tool", "content": body},
               {"role": "assistant", "content": "A"}, {"role": "tool", "content": "last" * 10}])

class _LLM16k:
    num_ctx = 16384

def test_an_elided_result_is_saved_where_the_being_can_still_read_it():
    """The being named this as its biggest operational friction (2026-09-18): "facts
    produced mid-beat getting lost to compaction before I can transcribe them." Eliding
    the middle of a tool result deleted bytes that, for a command result, existed once and
    had no source to re-read. They are written to the being's own scratch first, and the
    marker names the file — so the fact survives the beat it was produced in."""
    import os, tempfile
    from sage.gateway.being_tool_loop import compact_convo, COMPACT_SPILL_DIR

    root = tempfile.mkdtemp(prefix="spill-")
    body = "HEAD" + "T" * 9000 + "TAIL"
    out, elided = compact_convo(_elidable(body), _LLM16k(), spill_root=root)

    assert len(elided) == 1 and "spill" in elided[0], elided
    where = elided[0]["spill"]
    assert where.startswith(COMPACT_SPILL_DIR + "/") and not where.startswith("/"), where
    # BARE PATH, because that is what memory_read takes: the being writes names relative
    # to its home, and an absolute path is what the law refuses.
    saved = os.path.join(root, where)
    assert os.path.exists(saved), saved
    text = open(saved, encoding="utf-8").read()
    assert body in text, "the WHOLE result, not the part that survived"
    assert "elided from your window" in text.split("\n")[0], "and a header saying what it is"
    assert where in out[3]["content"], "the marker names the file"
    assert "outlives this beat" in out[3]["content"], "and says why that matters"


def test_an_already_elided_result_is_not_elided_again():
    """An elided body is ~850 characters, over COMPACT_MIN_BODY, so a second pass used to
    cut the middle out of the MARKER — and count the marker's characters as room freed."""
    from sage.gateway.being_tool_loop import compact_convo, _ELIDED_SIGIL
    import tempfile

    root = tempfile.mkdtemp(prefix="spill-twice-")
    once, el1 = compact_convo(_elidable(), _LLM16k(), spill_root=root)
    twice, el2 = compact_convo(once, _LLM16k(), spill_root=root)
    assert el1 and not el2, "nothing left to elide, so nothing is reported"
    assert twice[3]["content"] == once[3]["content"], "the marker is not re-cut"
    assert once[3]["content"].count(_ELIDED_SIGIL) == 1
    import os
    n = len(os.listdir(os.path.join(root, "scratch", "elided")))
    assert n == 1, f"and the marker is not spilled as if it were a result ({n} files)"


def test_a_spill_that_cannot_be_written_never_breaks_the_beat():
    """The elision has to happen either way: it is what leaves room for the answer. A
    failed save costs the address, not the beat."""
    from sage.gateway.being_tool_loop import compact_convo
    out, elided = compact_convo(_elidable(), _LLM16k(), spill_root="/proc/definitely-not-writable")
    assert len(elided) == 1 and "spill" not in elided[0], elided
    assert "elided from the middle to leave room" in out[3]["content"]
    assert "NARROW range" in out[3]["content"], "it falls back to the advice it used to give"


def test_a_heavy_beat_does_not_prune_its_own_spills():
    """THE LOAD THAT BROKE THE PROMISE. Measured on legion-being 2026-09-21..23: one compaction
    pass wrote 33 spills in a second and beats elided up to 954 results, so a count cap of 40
    pruned a spill before the next step could read it — 26 reads followed a marker to a file
    that was gone. Everything a beat spills must still be there for the being's NEXT beat."""
    from sage.gateway.being_tool_loop import _spill
    import os, tempfile
    root = tempfile.mkdtemp(prefix="spill-load-")
    made = [_spill(root, f"body {i}", i % 50) for i in range(1000)]
    assert all(made)
    d = os.path.join(root, "scratch", "elided")
    left = set(os.listdir(d))
    assert {os.path.basename(m) for m in made} <= left, "a spill named in a marker must exist"
    assert len(left) == 1000


def test_spills_older_than_the_window_are_pruned_and_younger_ones_are_not():
    from sage.gateway import being_tool_loop as L
    import os, tempfile, time
    root = tempfile.mkdtemp(prefix="spill-age-")
    d = os.path.join(root, "scratch", "elided"); os.makedirs(d)
    old = time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() - L.COMPACT_SPILL_KEEP_S - 3600))
    young = time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() - 600))
    for stamp, tag in ((old, "old"), (young, "young")):
        for i in range(3):
            open(os.path.join(d, f"{stamp}-{i:03d}-000.txt"), "w").write(tag)
    open(os.path.join(d, "not-a-stamp.txt"), "w").write("unparsable: never pruned by age")
    assert L._spill(root, "fresh", 7)
    left = sorted(os.listdir(d))
    assert not any(f.startswith(old) for f in left), left
    assert sum(1 for f in left if f.startswith(young)) == 3, left
    assert "not-a-stamp.txt" in left
    assert any(f.endswith("-007-000.txt") for f in left)


def test_over_the_byte_cap_the_oldest_go_first_and_the_newest_survive(monkeypatch):
    """The backstop for a pathological beat: oldest by NAME, which is creation order."""
    from sage.gateway import being_tool_loop as L
    import os, tempfile
    monkeypatch.setattr(L, "COMPACT_SPILL_MAX_BYTES", 12 * 200)
    root = tempfile.mkdtemp(prefix="spill-cap-")
    kept = [_p for _p in (L._spill(root, "x" * 150, i) for i in range(30)) if _p]
    assert len(kept) == 30
    d = os.path.join(root, "scratch", "elided")
    left = sorted(os.listdir(d))
    total = sum(os.path.getsize(os.path.join(d, f)) for f in left)
    assert total <= 12 * 200, total
    assert os.path.basename(kept[-1]) in left, "the spill just written must stand"
    assert os.path.basename(kept[0]) not in left, "the oldest goes first"
    newest_n = len(left)
    assert set(left) == {os.path.basename(k) for k in kept[-newest_n:]}, "pruning is by creation order"

def test_two_spills_of_the_same_step_in_one_second_do_not_overwrite_each_other():
    """The retry path compacts twice inside one step. Without a collision guard the second
    save would silently replace the first, and the first marker would point at the wrong
    bytes — a pointer that resolves to someone else's content is worse than no pointer."""
    from sage.gateway.being_tool_loop import _spill
    import os, tempfile

    root = tempfile.mkdtemp(prefix="spill-collide-")
    a = _spill(root, "the first result", 3)
    b = _spill(root, "the second result", 3)
    assert a and b and a != b, (a, b)
    assert open(os.path.join(root, a), encoding="utf-8").read().endswith("the first result")
    assert open(os.path.join(root, b), encoding="utf-8").read().endswith("the second result")

def test_loop_feeds_the_previous_prompt_count_into_compaction():
    from sage.gateway import being_tool_loop as L
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []
    roots = []
    orig = L.compact_convo

    # **kw: main's compact_convo grew `uncounted` (#490 follow-up); a spy that names the keywords it
    # takes breaks on every new one (carrier-only test, found carrying #570-#575)
    def spy(msgs, llm, reserve=L._ANSWER_RESERVE, measured=None, spill_root=None, own_turns=False, **kw):
        seen.append(measured)
        roots.append(spill_root)
        return orig(msgs, llm, reserve, measured, spill_root, **kw)
    L.compact_convo = spy
    try:
        class FakeLLM:
            num_ctx = 24576

            def get_chat_response(self, messages, tools=None):
                if len(seen) == 1:
                    return {"content": "", "tool_calls": [{"function": {"name": "recall", "arguments": {"query": "x"}}}],
                            "raw": {"done_reason": "stop", "prompt_eval_count": 17_541, "eval_count": 100, "message": {}}}
                return {"content": "done", "tool_calls": [],
                        "raw": {"done_reason": "stop", "prompt_eval_count": 18_000, "eval_count": 10, "message": {}}}
        r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "beat"}])
    finally:
        L.compact_convo = orig
    assert r.reply == "done"
    assert seen[0] is None                                   # nothing measured before the first generate
    assert seen[1][0] == 17_541 and seen[1][1] == len("beat")  # the server's count for the prompt as sent

def test_compaction_keeps_the_tail_where_a_verdict_lives():
    """legion-being 20:41Z 2026-09-08: `check` FAILed at step 1; by the time it spoke the
    result had been elided to its head and the FAILED line was gone from its view."""
    from sage.gateway.being_tool_loop import compact_convo, COMPACT_KEEP_CHARS

    class LLM:
        num_ctx = 4000
    check_out = "x" * 6000 + "\nFAILED tests/test_a.py::test_b\n1 failed, 182 passed"
    msgs = [{"role": "user", "content": "u" * 3000},
            {"role": "assistant", "content": ""}, {"role": "tool", "content": check_out},
            {"role": "assistant", "content": ""}, {"role": "tool", "content": "y" * 3000}]
    out, el = compact_convo(msgs, LLM())
    c = out[2]["content"]
    assert "FAILED tests/test_a.py::test_b" in c and "1 failed, 182 passed" in c
    assert c.startswith("x" * (COMPACT_KEEP_CHARS // 2)) and "elided from the middle" in c
    assert el[0]["chars"] == len(check_out) - COMPACT_KEEP_CHARS   # accounting: kept + elided == original

def test_transport_error_retry_asks_for_a_shorter_body():
    """20:33Z 2026-09-08 reflect: journal body cut mid-JSON (Ollama 500 "unexpected end of
    JSON input"), retried with the identical prompt, cut identically, nothing recorded."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 24576
        num_predict_override = None

        def get_chat_response(self, messages, tools=None):
            seen.append([dict(m) for m in messages])
            if len(seen) == 1:
                return {"content": "[OllamaIRP: Connection error: HTTP Error 500: Internal Server Error — "
                                   "{\"error\":\"llama-server returned invalid tool call arguments for "
                                   "\\\"memory_write\\\": unexpected end of JSON input\"}]",
                        "tool_calls": [], "raw": {}}
            return {"content": "shorter entry written", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 21000, "eval_count": 300, "message": {}}}

    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "reflect"}])
    assert r.reply == "shorter entry written" and len(seen) == 2
    nudge = seen[1][-1]
    assert nudge["role"] == "user" and nudge["content"].startswith("[harness]")
    # It names a MEASURED number of characters, not a ratio. "A third of the length" was
    # the old advice and it is unanchored: a third of too-big is often still too big.
    import re as _re
    m = _re.search(r"AT MOST about (\d+) characters", nudge["content"])
    assert m, nudge["content"]
    room = int(m.group(1))
    # It must be BOUNDED by the window, not a comfortable constant. A fixed large number
    # passes ">= 200" perfectly while promising room that does not exist — caught by
    # mutation 2026-09-13, which is why this asserts a ceiling and not just a floor.
    ceiling = int(FakeLLM.num_ctx * 3.4)
    assert 200 <= room < ceiling, f"{room} is not a measurement of the window ({ceiling})"
    assert r.generates[-1]["nudged"] is True and r.generates[-1]["retried"] == 1

def test_added_chars_are_counted_dense_and_the_newest_result_yields_last():
    """03:27Z 2026-09-09: a 12,116-char JSON read took the prompt 19,620 -> 24,466 (2.5
    chars/token); the estimate at 3.4 said ~21k, the older results were already stubs, the
    newest was protected, and the generate was cut at the wall with nothing said."""
    from sage.gateway.being_tool_loop import (compact_convo, _est_tokens, _CPT, _CPT_ADDED,
                                              COMPACT_KEEP_CHARS)

    assert _est_tokens(55_000 + 12_116, (19_620, 55_000)) == 19_620 + 12_116 / _CPT_ADDED
    # removals counted LIGHT (at _CPT, not _CPT_ADDED): the two rates are the whole point,
    # and _CPT is a measurement that moves (3.4 -> 2.9 across 60 beats), so the rule is
    # pinned rather than the number it produced on the day.
    assert _est_tokens(55_000 - 3_400, (19_620, 55_000)) == 19_620 - 3_400 / _CPT
    # FEWER chars per token == denser. Added chars ride the dense rate so the estimate
    # cannot under-count what the loop just appended; removed chars ride the light one.
    assert _CPT_ADDED < _CPT, "added chars must be counted denser than removed ones"

    class LLM:
        num_ctx = 24576
    big = "{" + "j" * 12_000 + "}"
    msgs = [{"role": "user", "content": "u" * 50_000},
            {"role": "assistant", "content": ""}, {"role": "tool", "content": "old" * 300},
            {"role": "assistant", "content": ""}, {"role": "tool", "content": big}]
    # the server counted 19,620 for the prompt before `big` was appended
    chars_before = sum(len(m["content"]) for m in msgs[:-1])
    out, el = compact_convo(msgs, LLM(), measured=(19_620, chars_before))
    newest = out[-1]["content"]
    assert newest != big and "NEWEST result" in newest
    assert newest.startswith("{" + "j" * (COMPACT_KEEP_CHARS * 2 - 1)) and newest.endswith("j" * (COMPACT_KEEP_CHARS * 2 - 1) + "}")
    assert el[-1]["newest"] is True and el[-1]["kept"] == COMPACT_KEEP_CHARS * 4
    assert el[-1]["chars"] + el[-1]["kept"] == len(big)                          # accounting holds

def test_deadline_stops_issuing_steps_and_closes_in_words():
    """04:30Z 2026-09-09: eight steps of long thinking took 36 min, reflect began, the
    unit's 45-min timeout killed the beat. A deadline ends explore in time, in words."""
    import time
    from sage.gateway.being_tool_loop import run_tool_turn
    calls = []

    def gen(convo):
        calls.append([m.get("content", "")[:20] for m in convo])
        if any("[harness] The time budget" in (m.get("content") or "") for m in convo):
            return {"content": "closing: did one thing, want two next beat", "intents": []}
        return {"content": "", "intents": [BeingIntent("witness", {"event": "x"})]}

    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "beat"}],
                      max_steps=8, deadline=time.time() - 1)          # already past: one step, then close
    assert r.steps == 1 and r.capped and r.deadline_hit
    assert len(r.trace) == 1 and r.reply.startswith("closing")
    assert "[harness] The time budget" in calls[-1][-1] or any("[harness]" in c for c in calls[-1])
    r2 = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "beat"}],
                       max_steps=3, deadline=time.time() + 3600)      # far away: normal cap
    assert r2.steps == 3 and r2.capped and not r2.deadline_hit

def test_an_uncapped_turn_runs_until_the_being_stops_asking():
    """A step count was never a statement about the work — it was a guess at how much work
    there would be, applied as a limit. max_steps=0 removes the guess."""
    from sage.gateway.being_tool_loop import run_tool_turn
    import time
    calls = {"n": 0}

    def gen(convo):
        calls["n"] += 1
        if calls["n"] <= 20:
            return {"content": "", "intents": [BeingIntent("witness", {"event": f"step{calls['n']}"})]}
        return {"content": "done after twenty", "intents": []}

    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "go"}],
                      max_steps=0, deadline=time.time() + 3600)
    assert r.reply == "done after twenty" and not r.capped
    assert r.steps == 20 and len(r.trace) == 20      # far past the old cap of 8

def test_an_uncapped_turn_without_a_clock_has_no_step_ceiling():
    """dp, 2026-10-05: "remove the 200-step ceiling too". An uncapped turn with no deadline
    runs until the being stops asking for tools; no hidden step count ends it."""
    from sage.gateway import being_tool_loop as btl
    from sage.gateway.being_tool_loop import run_tool_turn
    assert not hasattr(btl, "_UNCAPPED_SAFETY_CEILING")

    # The calls VARY: an identical call repeated is a loop, and the repetition guard ends that
    # (a different runaway, still guarded). This one keeps asking for new work, 250 steps --
    # past the old ceiling of 200 -- and then stops on its own.
    n = iter(range(10_000))
    calls = {"n": 0}

    def gen(convo):
        calls["n"] += 1
        if calls["n"] > 250:
            return {"content": "done after 250", "intents": []}
        return {"content": "", "intents": [BeingIntent("witness", {"event": f"x{next(n)}"})]}

    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "go"}], max_steps=0)
    assert r.reply == "done after 250" and not r.capped
    assert r.steps == 250 and r.looped is None
    assert not any("ceiling" in str(i.get("note", "")) for i in r.interjected)

def test_a_being_can_end_its_own_turn_with_rest():
    """dp: "it should be able to continue as long as it wishes" — the other half is stopping
    when it wishes. `rest` is never dispatched: the gate rules on acts that touch the world,
    and stopping touches nothing."""
    from sage.gateway.being_tool_loop import run_tool_turn

    dispatched = []

    def dispatch(intent, v):
        dispatched.append(intent.effector)
        return OK_DISPATCH(intent, v)

    calls = iter([
        {"content": "", "intents": [BeingIntent("witness", {"event": "did a thing"})]},
        {"content": "", "intents": [BeingIntent("rest", {"reason": "todo is clear; nothing needs me"})]},
        {"content": "", "intents": [BeingIntent("witness", {"event": "SHOULD NOT RUN"})]},
    ])
    r = run_tool_turn(_client(dispatch), lambda c: next(calls),
                      [{"role": "user", "content": "go"}], max_steps=0, deadline=time.time() + 60)
    assert r.rested == "todo is clear; nothing needs me"
    assert r.reply == "todo is clear; nothing needs me"      # its reason IS its closing words
    assert dispatched == ["witness"]                          # rest never reached the gate
    assert r.steps == 1 and not r.capped and not r.deadline_hit


def test_rest_is_offered_to_the_being():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.heartbeat import EXPLORE_TOOLS
    assert "rest" in EXPLORE_TOOLS, "a verb not offered is a verb the being does not have"
    assert [t["function"]["name"] for t in ollama_tools(["rest"])] == ["rest"]


def test_an_identical_call_repeated_is_named_then_ends_the_phase():
    """Measured 2026-09-13T10:19Z: legion-being witnessed 'beat closed' 52 times in 78 minutes
    because the only way to stop was to emit no tool call. Named once, then stopped."""
    from sage.gateway.being_tool_loop import run_tool_turn, REPEAT_NUDGE_AT, REPEAT_BREAK_AT
    from sage.gateway.being_gate_client import BeingIntent
    seen = []

    def gen(convo):
        seen.append([m.get("content") for m in convo if m.get("role") == "user"])
        return {"content": "", "intents": [BeingIntent("witness", {"event": "beat closed"})]}

    r = run_tool_turn(_RecClient(), gen, [], max_steps=50)
    assert r.looped == {"effector": "witness", "times": REPEAT_BREAK_AT + 1}
    assert r.steps == REPEAT_BREAK_AT + 1, "not 50, and not 52"
    named = [u for u in seen[-1] if u and "same call" in u and "`rest`" in u]
    assert len(named) == 1, "told once, before being stopped, and told that rest exists"

    n = iter(range(100))
    varied = run_tool_turn(_RecClient(),
                           lambda c: {"content": "", "intents": [BeingIntent("witness", {"event": f"e{next(n)}"})]},
                           [], max_steps=10)
    assert varied.looped is None and varied.capped, "changing arguments is work, not a loop"


def test_a_read_or_check_repeated_in_a_turn_is_executed_again():
    """Dedup is for writes. `check` after an edit, or `memory_read` of a file it just changed,
    returns a DIFFERENT answer to the same arguments; answering it 'already done' hands the being
    a stale result and calls it an intervention."""
    from sage.gateway.being_tool_loop import run_tool_turn
    from sage.gateway.being_gate_client import BeingIntent
    c = _RecClient()
    chk = BeingIntent("check", {"target": "gateway"})
    outs = iter([{"content": "", "intents": [chk]}, {"content": "", "intents": [chk]},
                 {"content": "done", "intents": []}])
    r = run_tool_turn(c, lambda convo: next(outs), [], max_steps=5)
    assert [e for e, _ in c.calls] == ["check", "check"] and r.duplicates == []

def test_an_identical_call_repeated_is_named_as_a_loop_and_ends_the_phase():
    """Measured 2026-09-13T10:19Z: the being finished, then witnessed 'beat closed' 52 times
    (78 minutes, 18 byte-identical) because the only way to stop was to stop calling tools.
    The guard NAMES the loop rather than silently killing the turn."""
    from sage.gateway.being_tool_loop import run_tool_turn, REPEAT_NUDGE_AT, REPEAT_BREAK_AT

    def gen(convo):
        return {"content": "", "intents": [BeingIntent("witness", {"event": "beat closed"})]}

    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "go"}],
                      max_steps=0, deadline=time.time() + 60)
    assert r.looped == {"effector": "witness", "times": REPEAT_BREAK_AT + 1}
    assert r.steps == REPEAT_BREAK_AT + 1                      # not 200, and not 52
    # it was TOLD, once, before being stopped — and told that `rest` exists
    nudges = [i for i in r.interjected if i.get("nudge") == "repetition"]
    assert len(nudges) == 1 and nudges[0]["effector"] == "witness"

    # a call whose ARGUMENTS change is work, not a loop
    n = iter(range(100))
    varied = run_tool_turn(_client(OK_DISPATCH),
                           lambda c: {"content": "", "intents": [BeingIntent("witness", {"event": f"e{next(n)}"})]},
                           [{"role": "user", "content": "go"}], max_steps=8, deadline=time.time() + 60)
    assert varied.looped is None and varied.steps == 8

def test_a_message_arriving_mid_turn_reaches_the_being_between_steps():
    """The conversation block is composed at beat start, so before this a turn arriving
    while the being worked waited for the next beat — which under a two-hour beat is the
    opposite of waking it immediately."""
    from sage.gateway.being_tool_loop import run_tool_turn
    import time
    mail = ["", "dp: are you there?", "", ""]
    seen = []

    def interject():
        return mail.pop(0) if mail else ""

    def gen(convo):
        seen.append([m.get("content", "") for m in convo])
        if len(seen) <= 3:
            return {"content": "", "intents": [BeingIntent("witness", {"event": "w"})]}
        return {"content": "ok", "intents": []}

    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "beat"}],
                      max_steps=0, deadline=time.time() + 3600, interject=interject)
    assert r.reply == "ok"
    delivered = [c for c in seen[-1] if "a message arrived while you were working" in c]
    assert len(delivered) == 1 and "dp: are you there?" in delivered[0]
    # it was NOT delivered before the first generate: the seed already carried the state
    assert not any("a message arrived" in c for c in seen[0])
    assert r.interjected and r.interjected[0]["chars"] == len("dp: are you there?")

def test_a_broken_mailbox_does_not_end_the_beat():
    from sage.gateway.being_tool_loop import run_tool_turn
    import time

    def interject():
        raise RuntimeError("conversation store is locked")

    def gen(convo):
        return {"content": "", "intents": [BeingIntent("witness", {"event": "w"})]} \
            if len(convo) < 6 else {"content": "still fine", "intents": []}

    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "beat"}],
                      max_steps=0, deadline=time.time() + 3600, interject=interject)
    assert r.reply == "still fine"
    assert any("RuntimeError" in str(i.get("error", "")) for i in r.interjected)

def test_the_being_is_told_when_its_window_is_filling():
    """A wall it cannot see is a wall it cannot plan against.

    2026-09-13T14:07Z: legion-being read 26 files researching the video organ, hit the wall
    exactly (prompt 24,497 + eval 79 = num_ctx 24,576) and its closing words were cut to
    nothing. The harness had `prompt_eval_count` after every generate and never passed it
    on. Warned ONCE — the warning costs the very resource it is warning about."""
    from sage.gateway.being_tool_loop import run_tool_turn, WINDOW_WARN_AT

    pressures = iter([0.40, 0.85, 0.93, 0.99])
    seen = []

    def gen(convo):
        seen.append([m for m in convo if str(m.get("content", "")).startswith("[harness] Your context")])
        try:
            p = next(pressures)
        except StopIteration:
            return {"content": "done", "intents": []}
        return {"content": "", "intents": [BeingIntent("memory_read", {"path": f"f{p}"})],
                "window": {"prompt": int(24576 * p), "num_ctx": 24576, "pressure": p,
                           "left": 24576 - int(24576 * p)}}

    r = run_tool_turn(_client(OK_DISPATCH), gen, [{"role": "user", "content": "go"}],
                      max_steps=0, deadline=time.time() + 60)

    nudges = [i for i in r.interjected if i.get("nudge") == "window"]
    assert len(nudges) == 1, "warned once, not once per step past the threshold"
    assert nudges[0]["pressure"] == 0.85 and nudges[0]["left"] == 24576 - int(24576 * 0.85)
    # the being was actually TOLD — the turn is in the conversation it next sees
    warnings = seen[-1]
    assert len(warnings) == 1
    msg = warnings[0]["content"]
    assert "85% full" in msg and "3687 tokens left" in msg
    assert "write it NOW" in msg and "`rest`" in msg      # what to do, and the clean exit

    # below the threshold nobody is interrupted
    quiet = run_tool_turn(_client(OK_DISPATCH),
                          lambda c: {"content": "done", "intents": [],
                                     "window": {"prompt": 100, "num_ctx": 24576,
                                                "pressure": 0.004, "left": 24476}},
                          [{"role": "user", "content": "go"}], max_steps=4)
    assert not [i for i in quiet.interjected if i.get("nudge") == "window"]
    assert WINDOW_WARN_AT < 1.0

def test_window_pressure_is_measured_never_estimated():
    """None when it cannot be known: the being would ACT on this number, and an estimate
    that says 70% when the truth is 95% is worse than saying nothing."""
    from sage.gateway.being_tool_loop import _window_pressure
    from types import SimpleNamespace

    llm = SimpleNamespace(num_ctx=24576)
    assert _window_pressure(llm, 12288)["pressure"] == 0.5
    assert _window_pressure(llm, 12288)["left"] == 12288
    assert _window_pressure(llm, None) is None          # server returned no count
    assert _window_pressure(llm, 0) is None
    assert _window_pressure(SimpleNamespace(num_ctx=None), 12288) is None
    assert _window_pressure(SimpleNamespace(), 12288) is None

def test_images_ride_on_the_message_and_survive_the_flattening():
    """Frames reach ollama as a list ON the message, beside content — measured against the
    live model 2026-09-13: both OpenAI-style spellings INSIDE content are rejected 400.

    The flattening rebuilt every message as {role, content} and dropped every other key,
    so `images` died one line short of a model that can already see."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    seen = {}

    class FakeLLM:
        num_ctx = 24576
        def get_chat_response(self, messages, tools=None):
            seen.setdefault("messages", messages)
            # The count GROWS with what is sent, as a real model's does: on the Legion carrier the
            # vision nudge adds a second generate, and a constant count would read as main's
            # server cut (a count far below what was sent) and drop the reply (merge 2026-10-23).
            grown = sum(len(str(m.get("content") or "")) for m in messages[1:]) // 2
            return {"content": "ok", "tool_calls": [],
                    "raw": {"prompt_eval_count": 10 + grown, "eval_count": 1}}

    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(),
                             [{"role": "user", "content": "look", "images": ["QUJD"]}],
                             max_steps=1, tools=[])
    m = seen["messages"][0]
    assert m["images"] == ["QUJD"], m
    assert m["content"] == "look", "content is unchanged; the frame rides beside it"
    assert r.reply == "ok"

    # a message with no images must not grow an empty key: ollama treats [] as "an image
    # was sent", and an empty one is a different request from no request at all
    seen.clear()
    run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(),
                         [{"role": "user", "content": "no frame"}], max_steps=1, tools=[])
    assert "images" not in seen["messages"][0]

def test_live_a_frame_actually_reaches_a_vision_model():
    """THE TEST THE REVIEW LACKED, and the reason SAGE#76 and #77 could both be green while
    pinning a payload ollama answers 400 to: they assert what reaches the payload dict and
    never post it. This one posts.

    Opt-in because it needs a loaded vision model; run with SAGE_LIVE_OLLAMA=1."""
    from os import environ
    import base64
    if environ.get("SAGE_LIVE_OLLAMA") != "1":
        pytest.skip("set SAGE_LIVE_OLLAMA=1 to round-trip against the real server")
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    from sage.irp.plugins.ollama_irp import OllamaIRP

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    llm = OllamaIRP({"model_name": environ.get("SAGE_LIVE_VISION_TAG", "qwen38-heretic:q3km-vl"),
                     "num_ctx": 24576, "max_response_tokens": 120, "think": False})
    r = run_ollama_tool_turn(_client(OK_DISPATCH), llm,
                             [{"role": "user", "content": "What colour is this image? /no_think",
                               "images": [base64.b64encode(png).decode()]}],
                             max_steps=1, tools=[])
    assert r.reply and not r.reply.startswith("[OllamaIRP:"), r.reply

def test_a_retry_has_more_room_than_the_attempt_it_replaces():
    """Measured three times on 2026-09-13: the prompt was 22,353 of 24,576 when a
    memory_write body was cut mid-JSON, and the retry then APPENDED a nudge and asked for
    the 6000-token think budget on top. A retry with less room than the attempt it is
    retrying cannot succeed; it is a re-roll dressed as a recovery."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn

    sizes = []

    class FakeLLM:
        num_ctx = 24576
        def __init__(self): self.n = 0
        def get_chat_response(self, messages, tools=None):
            sizes.append(sum(len(m.get("content") or "") for m in messages))
            self.n += 1
            if self.n == 1:
                return {"content": "[OllamaIRP: Connection error: HTTP Error 500 — "
                                   "unexpected end of JSON input]", "tool_calls": []}
            return {"content": "ok", "tool_calls": [],
                    "raw": {"prompt_eval_count": 100, "eval_count": 5}}

    # a seed fat enough that compaction has something to free
    seed = [{"role": "user", "content": "seed"}]
    for i in range(12):
        seed.append({"role": "assistant", "content": f"step {i}"})
        seed.append({"role": "tool", "effector": "memory_read", "content": "R" * 3000})

    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), seed, max_steps=1, tools=[])
    assert r.reply == "ok"
    assert len(sizes) == 2, sizes
    assert sizes[1] < sizes[0], (
        f"the retry prompt ({sizes[1]}) must be SMALLER than the one that overflowed "
        f"({sizes[0]}) — it appended a nudge and freed nothing before this")

def test_the_reread_note_fires_on_the_second_read_and_not_the_first():
    from sage.gateway.being_tool_loop import _repeat_read_note, REREAD_NOTICE_AT

    reads = {}
    first = _repeat_read_note(BeingIntent("memory_read", {"path": "/a/mod.py"}), reads, 0)
    assert first == "", "the first read of a file is not a repetition"

    second = _repeat_read_note(BeingIntent("memory_read", {"path": "/a/mod.py"}), reads, 3)
    assert "2 times this beat" in second and "step 0" in second
    assert "NARROW range" in second and "scratch" in second

    third = _repeat_read_note(BeingIntent("memory_read", {"path": "/a/mod.py"}), reads, 5)
    assert "3 times this beat" in third and "step 0, 3" in third

    # a different path is not a repetition, and non-reads are never annotated
    assert _repeat_read_note(BeingIntent("memory_read", {"path": "/a/other.py"}), reads, 6) == ""
    assert _repeat_read_note(BeingIntent("check", {"target": "gateway"}), reads, 7) == ""
    # memory_write CARRIES a path, so the effector guard is what keeps a write from
    # counting as a read. Without it, writing a file you have read would be reported as
    # repetition — and the being writes its scratch on almost every beat.
    reads2 = {}
    _repeat_read_note(BeingIntent("memory_read", {"path": "/a/j.md"}), reads2, 0)
    assert _repeat_read_note(BeingIntent("memory_write", {"path": "/a/j.md"}), reads2, 1) == "", \
        "a write to a path you read is not a re-read"
    assert _repeat_read_note(BeingIntent("memory_read", {}), reads, 8) == ""


# ---- from origin/main (#122 review), carried in the 2026-09-20 merge ----


def test_a_spilled_run_result_is_readable_by_line_and_still_raw_decodes():
    """legion-being, 2026-10-30: a run result spilled as ONE physical line (stdout an escaped string), so line ranges
    could not reach its output; it wrote 7 raw_decode parsers in two beats. The text fields are now written out as
    lines after the raw JSON, and raw_decode from the first '{' reads exactly the original object."""
    from sage.gateway.being_tool_loop import _spill, SPILL_DECODED_MARK
    import json, os, tempfile

    root = tempfile.mkdtemp(prefix="spill-decode-")
    result = {"script": "probe.py", "exit": 0, "stdout": "".join(f"row {i}\n" for i in range(1, 61)), "stderr": ""}
    rel = _spill(root, json.dumps(result), 4)
    raw = open(os.path.join(root, rel), encoding="utf-8").read()
    obj, _ = json.JSONDecoder().raw_decode(raw, raw.find("{"))
    assert obj == result, "the being's existing skills parse the raw JSON first, unchanged"
    lines = raw.splitlines()
    assert SPILL_DECODED_MARK in lines and "== stdout (60 lines) ==" in lines
    assert lines[lines.index("== stdout (60 lines) ==") + 37] == "row 37", "a line range reaches line 37 of the output"
    # the marker names the exact line (nomad's #600 review): reading from it gives the output's first line
    from sage.gateway.being_tool_loop import _decoded_where
    where = _decoded_where(json.dumps(result))
    first = int(where.split("stdout from line ")[1].split()[0].rstrip(","))
    assert lines[first - 1] == "row 1", (where, lines[first - 2:first + 1])
    # a stdout line that looks like a heading does not read as one: headings count their lines
    tricky = {"exit": 0, "stdout": "a\n== stderr ==\nb\n", "stderr": "real\nerror\n"}
    t = open(os.path.join(root, _spill(root, json.dumps(tricky), 7)), encoding="utf-8").read().splitlines()
    assert "== stdout (3 lines) ==" in t and "== stderr (2 lines) ==" in t
    assert "script='probe.py'" in raw and "exit=0" in raw
    # a body that is not a JSON object, or holds no multi-line text, is spilled exactly as before
    plain = _spill(root, "the first result\nsecond line", 5)
    assert open(os.path.join(root, plain), encoding="utf-8").read().endswith("the first result\nsecond line")
    flat = _spill(root, json.dumps({"exit": 1, "stdout": "one line"}), 6)
    assert SPILL_DECODED_MARK not in open(os.path.join(root, flat), encoding="utf-8").read()


def test_collision_names_preserve_creation_order_at_the_prune_boundary(monkeypatch):
    """The filename is the retention clock. A same-step retry must sort AFTER the file it
    followed, even when there are enough collisions to cross 9 -> 10, so that when the byte
    cap prunes oldest-first the newest retries are the ones that survive."""
    from sage.gateway import being_tool_loop as L
    import os, tempfile
    from unittest.mock import patch
    import time
    root = tempfile.mkdtemp(prefix="spill-collision-prune-")
    # one frozen second, NOW — a stamp from the past would be pruned by age before the cap
    # is ever consulted, which is the correct behaviour and not what this test is about
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    with patch("time.strftime") as fmt:
        fmt.side_effect = lambda pattern, *_: (
            stamp if pattern == "%Y%m%d-%H%M%S" else "2026-09-19T12:00:00Z")
        made = [L._spill(root, f"old {i}", i) for i in range(28)]
        collisions = [L._spill(root, f"retry {i}", 999) for i in range(12)]
    assert all(made) and all(collisions)
    collision_names = [os.path.basename(p) for p in collisions]
    assert collision_names == sorted(collision_names), collision_names
    assert collision_names[-1].endswith("-999-011.txt"), collision_names[-1]
    # now a cap that keeps roughly the newest 20 files: every collision must survive, the
    # oldest plain spills must not
    d = os.path.join(root, "scratch", "elided")
    per = os.path.getsize(os.path.join(d, collision_names[0]))
    monkeypatch.setattr(L, "COMPACT_SPILL_MAX_BYTES", per * 20)
    L._prune_spills(d)
    left = sorted(os.listdir(d))
    assert set(collision_names).issubset(left), "newest same-step retries must survive pruning"
    assert os.path.basename(made[0]) not in left

def test_a_think_only_generate_that_stopped_cleanly_also_retries_without_thinking():
    """The window is not what makes a think-only turn empty.

    Measured on Sprout 2026-09-24, beat 00:13:42Z, woken by dp's own message: four phases,
    done_reason "stop" on every one, 1,478 tokens generated across them, content empty
    throughout, zero acts. dp had asked the being a direct question. The discriminator
    `thought_only` was computed and then used only inside the `done_reason == "length"`
    branch, so this shape reached no remedy at all and the beat recorded silence — which in
    the beat record is indistinguishable from a being that read the question and declined to
    answer. It is not the same thing.
    """
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 8192
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append({"think": self.think, "last": str(messages[-1].get("content", ""))})
            if len(seen) == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "stop", "prompt_eval_count": 5246,
                                "eval_count": 183,
                                "message": {"content": "",
                                            "thinking": "dp asked what I am working on. I should answer."}}}
            return {"content": "answered", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 5300,
                            "eval_count": 20, "message": {}}}

    llm = FakeLLM()
    # tools=[]: this fake's num_ctx (8,192) cannot hold the full registry's schemas, which the step-1 preflight now counts (#490); the test is about how a stop is classified, and calls no tool
    r = run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}], tools=[])

    assert r.reply == "answered", "a think-only stop must not be recorded as the being's silence"
    assert len(seen) == 2, f"expected exactly one retry, got {len(seen)} generates"
    assert seen[1]["think"] is False, "the retry of a think-only turn must have thinking off"
    assert "one tool call" in seen[1]["last"], "the retry must change what the model can see"
    assert "the window cut it" not in seen[1]["last"], \
        "it stopped on its own; telling it the window cut it is a false claim about its own turn"
    assert "stopped without writing anything" in seen[1]["last"]
    assert llm.think is True, "thinking must be restored for later turns of the beat"


def test_a_think_only_stop_after_acting_ends_the_turn_without_a_nudge():
    """Acted, then stopped, is done (nomad-being, gemma4:e2b, 11-05..11-12).

    539 of its 652 kept empty turns were thinking that said, in words, that the calls were
    already made and the task was complete, then a clean stop. Each got "[harness] Your
    previous attempt returned thinking without a reply ... Act now: one tool call", which it
    answered by witnessing its own "failure" and apologizing to its seat for it. A turn that
    already ran a tool and then stops cleanly is the being ending its turn: no retry.
    """
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 16384
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append(str(messages[-1].get("content", "")))
            if len(seen) == 1:
                return {"content": "", "tool_calls": [{"function": {"name": "witness", "arguments": {"event": "x"}}}],
                        "raw": {"done_reason": "stop", "prompt_eval_count": 2500, "eval_count": 60, "message": {}}}
            return {"content": "", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 2581, "eval_count": 154,
                            "message": {"content": "",
                                        "thinking": "The calls were made and their results came back. "
                                                    "Nothing is left to do this turn."}}}

    llm = FakeLLM()
    r = run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}])

    assert len(seen) == 2, f"no retry after an act and a clean stop, got {len(seen)} generates"
    assert not any("thinking without a reply" in s for s in seen)
    assert [i.effector for i, _ in r.trace] == ["witness"], "the one act stands, nothing added"
    assert r.reply == ""
    assert llm.think is True


def test_an_empty_stop_with_no_thinking_is_left_alone():
    """Only the think-only shape gets the new door.

    A generate that stopped cleanly having produced neither thinking nor content is a
    different animal (an adapter that stripped everything, a model that genuinely emitted
    nothing), and retrying it with thinking off asserts a diagnosis the evidence does not
    support. It keeps the old behaviour: no retry.
    """
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 8192
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append(1)
            return {"content": "", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 500, "eval_count": 0,
                            "message": {"content": "", "thinking": ""}}}

    llm = FakeLLM()
    # tools=[]: this fake's num_ctx (8,192) cannot hold the full registry's schemas, which the step-1 preflight now counts (#490); the test is about how a stop is classified, and calls no tool
    run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}], tools=[])
    assert len(seen) == 1, f"an empty stop with no thinking must not be retried, got {len(seen)}"


class _RecClient:
    def __init__(self):
        self.calls = []

    def dispatch(self, i):
        from sage.gateway.being_gate_client import ResultEnvelope
        self.calls.append((i.effector, dict(i.args or {})))
        return ResultEnvelope(ok=True, result=f"ok {len(self.calls)}")


def _stubbed(n_results, body_len=9000):
    """A long beat: a seed, then n (assistant, tool) pairs, each result big enough to elide."""
    msgs = [{"role": "system", "content": "S" * 2000}, {"role": "user", "content": "U" * 6000}]
    for k in range(n_results):
        msgs += [{"role": "assistant", "content": f"step {k}"},
                 {"role": "tool", "content": f"read file_{k}.py lines 1-200\n" + "T" * body_len
                  + f"\nverdict {k}: 3 passed"}]
    return msgs


class _LLMTight:
    num_ctx = 16384


def _compact_like_the_loop(n_results, root, llm=None, check=None):
    """THE REAL SHAPE (run_ollama_tool_turn): the messages are rebuilt from the UNCOMPACTED
    conversation every generate and compacted afresh, so each step re-spills what it elides.
    Returns the prompt as sent after every step."""
    from sage.gateway.being_tool_loop import compact_convo
    full, sent = _stubbed(0), []
    for m in _stubbed(n_results)[2:]:
        full.append(m)
        if m["role"] == "tool":
            out, _ = compact_convo([dict(x) for x in full], llm or _LLMTight(), spill_root=root)
            if check:
                check(len(sent), out)          # at the moment this prompt is SENT
            sent.append(out)
    return sent


def _named_spills(msgs):
    from sage.gateway.being_tool_loop import _SPILL_REF
    return [r for m in msgs for r in _SPILL_REF.findall(m.get("content") or "")]


def test_past_forty_results_every_pointer_and_stub_names_a_file_that_exists():
    """GPT on #274: with the 40-file count cap, a 55-result beat left the oldest collapsed
    pointer naming a file already pruned -- and, since every step re-spills, every stub's
    'outlives this beat' was false past 40 too. Every file the prompt names must be readable."""
    import os, tempfile
    from sage.gateway.being_tool_loop import _COLLAPSED_SIGIL
    root = tempfile.mkdtemp(prefix="collapse-55-")
    sent = _compact_like_the_loop(55, root)
    assert any(_COLLAPSED_SIGIL in (m.get("content") or "") for m in sent[-1]), "it collapsed"
    # by AGE, so every file ANY step named is still there at the end of the beat -- which is
    # what "outlives this beat" promises, for a stub and for a pointer alike
    for step, prompt in enumerate(sent):
        for ref in _named_spills(prompt):
            assert os.path.isfile(os.path.join(root, ref)), f"step {step}: {ref} is gone"


def test_the_oldest_stubs_become_pointers_that_keep_first_and_last_line_and_the_file():
    import os, tempfile
    from sage.gateway.being_tool_loop import COMPACT_STUBS_KEPT, _COLLAPSED_SIGIL, _ELIDED_SIGIL
    root = tempfile.mkdtemp(prefix="collapse-shape-")
    last = _compact_like_the_loop(40, root)[-1]
    tools = [m["content"] for m in last if m["role"] == "tool"]
    first_stub = next(i for i, t in enumerate(tools) if _ELIDED_SIGIL in t)
    assert first_stub > 0 and all(_COLLAPSED_SIGIL in t for t in tools[:first_stub]), "oldest first"
    assert sum(1 for t in tools if _ELIDED_SIGIL in t) >= COMPACT_STUBS_KEPT, "the newest stay stubs"
    for k, t in enumerate(tools[:first_stub]):
        assert f"read file_{k}.py" in t and f"verdict {k}: 3 passed" in t, "first and last line kept"
        ref = _named_spills([{"content": t}])[0]
        assert f"verdict {k}: 3 passed" in open(os.path.join(root, ref)).read(), "the file is whole"
        assert len(t) < 500


def test_a_stub_whose_file_is_missing_at_collapse_time_keeps_its_head_and_tail(monkeypatch):
    """The control GPT asked for: a marker that NAMES a file which is not there must not be
    collapsed -- the stub is then the only copy of what it kept."""
    import tempfile
    from sage.gateway import being_tool_loop as L
    real = L._spill
    monkeypatch.setattr(L, "_spill", lambda root, body, step, pinned=None:
                        (lambda p: (os.remove(os.path.join(root, p)), p)[1] if p else p)(real(root, body, step, pinned)))
    root = tempfile.mkdtemp(prefix="collapse-gone-")
    last = _compact_like_the_loop(40, root)[-1]
    assert not any(L._COLLAPSED_SIGIL in (m.get("content") or "") for m in last)
    assert sum(1 for m in last if L._ELIDED_SIGIL in (m.get("content") or "")) > L.COMPACT_STUBS_KEPT


def test_the_byte_cap_never_deletes_a_file_the_prompt_names(monkeypatch):
    """The backstop prunes oldest first; a pinned file is skipped even when that leaves the
    directory over the cap for now. Controlled: a cap far below one beat's spills."""
    import os, tempfile
    from sage.gateway import being_tool_loop as L
    monkeypatch.setattr(L, "COMPACT_SPILL_MAX_BYTES", 20_000)
    root = tempfile.mkdtemp(prefix="collapse-cap-")

    def every_named_file_exists(step, prompt):
        for ref in _named_spills(prompt):
            assert os.path.isfile(os.path.join(root, ref)), f"step {step}: pinned {ref} was pruned"
    sent = _compact_like_the_loop(45, root, check=every_named_file_exists)
    written = sum(len(_named_spills(p)) for p in sent)
    d = os.path.join(root, "scratch", "elided")
    assert len(os.listdir(d)) < written, "and the cap still prunes what no live prompt names"


def test_a_collapse_is_reported_with_the_room_it_freed():
    import tempfile
    from sage.gateway.being_tool_loop import compact_convo, _ELIDED_SIGIL
    root = tempfile.mkdtemp(prefix="collapse-rec-")
    full = _stubbed(30)
    out, el = compact_convo([dict(x) for x in full], _LLMTight(), spill_root=root)
    col = [r for r in el if r.get("collapsed")]
    assert col and len({r["index"] for r in col}) == len(col), "a result is collapsed once"
    for r in col:
        stub = next(e for e in el if e["index"] == r["index"] and not e.get("collapsed"))
        stub_len = len(full[r["index"]]["content"]) - stub["chars"]    # what the stub was
        assert stub_len > len(out[r["index"]]["content"])
        # the stub's length is kept + marker, so chars freed == stub length - pointer length
        assert r["chars"] > 0 and r["spill"] in out[r["index"]]["content"]
        assert _ELIDED_SIGIL not in out[r["index"]]["content"]


class _Recorder:
    """A dispatcher that delivers every say/speak except to conversations it is told to refuse."""
    def __init__(self, refuse=()):
        self.calls, self.refuse = [], set(refuse)

    def dispatch(self, i):
        self.calls.append((i.effector, dict(i.args)))
        if (i.args or {}).get("to") in self.refuse:
            return ResultEnvelope(ok=False, error=f"no conversation {i.args['to']!r}")
        return ResultEnvelope(ok=True, result="said")


def _say(to, text):
    return BeingIntent("say", {"to": to, "text": text})


def test_one_utterance_per_conversation_per_turn():
    """dp, 2026-10-04: "is this not basic idempotence?" 03:36Z sent one check-in to dp 3x in 34 s (first 300
    chars byte-identical, endings different): the byte key missed it. The key is the conversational move."""
    c = _Recorder()
    outs = [{"content": "", "intents": [_say("dp", "Hi dp. I wanted to check in about boundaries.")]},
            {"content": "", "intents": [_say("dp", "Hi dp. I wanted to check in about boundaries. Friday?")]},
            {"content": "", "intents": [_say("DP", "A third, different thing.")]},
            {"content": "done", "intents": []}]
    r = run_tool_turn(c, lambda convo: outs.pop(0), [], max_steps=4)
    assert [a["text"][:12] for _, a in c.calls] == ["Hi dp. I wan"], "only the first reaches the dispatcher"
    held = [env for _, env in r.trace[1:]]
    assert all(not e.ok and e.note == "one_per_conversation" and "already spoke in 'dp'" in e.error for e in held)
    # the scope comes first, inside the reflect record's 200-char cut (cbp on #668)
    assert all(e.error.startswith("not sent: one say or speak per conversation per turn (request_run and other acts do "
                                  "not count)") for e in held)
    assert [d["rule"] for d in r.duplicates] == ["one_per_conversation_per_turn"] * 2, "recorded, never silent"


def test_a_second_speak_in_a_turn_gets_the_same_scoped_refusal():
    # cbp's and McNugget's reviews of #673: speak counts for the room conversation, and the refusal says so
    c = _Recorder()
    outs = [{"content": "", "intents": [BeingIntent("speak", {"text": "first words aloud"})]},
            {"content": "", "intents": [BeingIntent("speak", {"text": "second words aloud"})]},
            {"content": "done", "intents": []}]
    r = run_tool_turn(c, lambda convo: outs.pop(0), [], max_steps=3)
    assert [e for e, _ in c.calls] == ["speak"]
    held = [env for _, env in r.trace[1:]]
    assert held and all(e.error.startswith("not sent: one say or speak per conversation per turn") and
                        "already spoke in 'room'" in e.error for e in held), held


def test_other_conversations_and_other_acts_are_untouched():
    c = _Recorder()
    outs = [{"content": "", "intents": [_say("dp", "to dp"), _say("sprout-claude", "to the seat"),
                                        BeingIntent("speak", {"text": "aloud"}),
                                        BeingIntent("recall", {"query": "q"}), BeingIntent("recall", {"query": "q2"})]},
            {"content": "done", "intents": []}]
    r = run_tool_turn(c, lambda convo: outs.pop(0), [], max_steps=2)
    assert [e for e, _ in c.calls] == ["say", "say", "speak", "recall", "recall"] and r.duplicates == []


def test_a_refused_say_does_not_use_up_the_conversation():
    """Only a DELIVERED utterance sets the key: a say the dispatcher refused can be corrected and sent."""
    c = _Recorder(refuse={"dpp"})
    outs = [{"content": "", "intents": [_say("dpp", "hello")]},
            {"content": "", "intents": [_say("dp", "hello")]},
            {"content": "done", "intents": []}]
    run_tool_turn(c, lambda convo: outs.pop(0), [], max_steps=3)
    assert [a["to"] for _, a in c.calls] == ["dpp", "dp"]


def test_speech_twice_in_the_room_is_one_utterance():
    c = _Recorder()
    outs = [{"content": "", "intents": [BeingIntent("speak", {"text": "Hello! How can I help you today?"})]},
            {"content": "", "intents": [_say("room", "Hello! How can I help you today?")]},
            {"content": "done", "intents": []}]
    r = run_tool_turn(c, lambda convo: outs.pop(0), [], max_steps=3)
    assert len(c.calls) == 1 and r.duplicates[0]["conversation"] == "room"


def test_a_collapsed_check_result_still_names_its_failing_tests():
    """legion-being 2026-10-07 (#360): "4 failed ... plus 3 others (names elided from my window)".
    The stub kept the check headline whole, but collapsing the stub to a pointer kept 120 chars
    of its first line, which ended before the test names. The pointer now keeps the headline."""
    import json, tempfile
    from sage.gateway.being_tool_loop import compact_convo, _COLLAPSED_SIGIL
    root = tempfile.mkdtemp(prefix="collapse-hl-")
    names = [f"test_pr_read.py::test_case_number_{k}_with_a_long_descriptive_name" for k in range(4)]
    headline = ("FAIL — 4 failed, 8 passed in 1.73s. Failing (4): "
                + "; ".join(f"sage/gateway/tests/{n} — AssertionError: x" for n in names) + ".")
    full = _stubbed(30)
    full[3]["content"] = json.dumps({"headline": headline, "stdout": "T" * 9000}, ensure_ascii=False)
    out, el = compact_convo([dict(x) for x in full], _LLMTight(), spill_root=root)
    assert _COLLAPSED_SIGIL in out[3]["content"], "the oldest result is collapsed in this setup"
    for n in names:
        assert n in out[3]["content"], (n, out[3]["content"][:400])


import pytest as _pytest


@_pytest.mark.parametrize("prompt,evalc,cause,says,never", [
    (5192, 3000, "window", "the window cut it", "output budget"),           # 5192 + 3000 = 8192: the wall
    (2000, 3000, "output_budget", "output budget", "the window cut it"),    # room left: num_predict ran out
])
def test_a_length_stop_names_the_limit_it_actually_hit(prompt, evalc, cause, says, never):
    """legion-being 2026-10-07: its last 400 empty first attempts were 189 window wall and 209
    output budget, and every one was told "the window cut it". It then read its wall cuts
    (25,204 + 7,564 = 32,768) as budget cuts. The nudge and the record now say which."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 8192
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append(str(messages[-1].get("content", "")))
            if len(seen) == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": prompt, "eval_count": evalc,
                                "message": {"content": "", "thinking": "drafting a long function ..."}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": prompt + 50, "eval_count": 20,
                            "message": {}}}

    # tools=[]: this fake's num_ctx (8,192) cannot hold the full registry's schemas, which the step-1 preflight now counts (#490); the test is about how a stop is classified, and calls no tool
    r = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [{"role": "user", "content": "hi"}], tools=[])
    assert len(seen) == 2
    assert says in seen[1] and never not in seen[1], seen[1]
    assert r.generates[0]["retry_cause"] == cause


def test_retry_cause_of_reads_the_counts_not_the_reason_alone():
    from types import SimpleNamespace
    from sage.gateway.being_tool_loop import retry_cause_of
    llm = SimpleNamespace(num_ctx=32768)
    assert retry_cause_of(llm, {"done_reason": "length", "prompt_eval_count": 25204, "eval_count": 7564}) == "window"
    assert retry_cause_of(llm, {"done_reason": "length", "prompt_eval_count": 22983, "eval_count": 8000}) == "output_budget"
    assert retry_cause_of(llm, {"done_reason": "stop", "prompt_eval_count": 1000, "eval_count": 183}) == "stopped_thinking"
    assert retry_cause_of(SimpleNamespace(), {"done_reason": "length", "eval_count": 8000}) == "length"   # no window: not guessed


def test_convo_composition_splits_the_floor_by_what_compaction_did():
    from sage.gateway.being_tool_loop import convo_composition, _ELIDED_SIGIL, _COLLAPSED_SIGIL, _convo_chars
    msgs = [{"role": "system", "content": "s" * 100}, {"role": "user", "content": "u" * 200},
            {"role": "assistant", "content": "a" * 50, "tool_calls": []},
            {"role": "tool", "content": "w" * 300},
            {"role": "tool", "content": f"head [… 9 {_ELIDED_SIGIL} …] tail"},
            {"role": "tool", "content": f"[result {_COLLAPSED_SIGIL} ...]"},
            {"role": "user", "content": "[harness] note"}]
    c = convo_composition(msgs)
    assert c["seed"] == 300 and c["results_whole"] == 300 and c["n_results"] == 3
    assert (c["n_stubs"], c["n_pointers"]) == (1, 1) and c["notes"] == len("[harness] note")
    parts = ("seed", "results_whole", "results_stub", "results_pointer", "own_turns", "notes")
    assert sum(c[k] for k in parts) == _convo_chars(msgs)   # it accounts for every char


def test_a_window_cut_is_retried_after_compaction_not_as_the_same_prompt(tmp_path):
    """legion-being 2026-10-08 09:52Z: 26,241 + 6,527 = 32,768 (the window); the retry was the same
    prompt plus a nudge, its memory_write was cut mid-JSON at the wall, and the 500 became the
    beat's reply. A window-cut retry now compacts first, against the server's own count."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    sent = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 32768
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            sent.append(sum(len(m.get("content") or "") for m in messages))
            if len(sent) == 1:
                # the wall: prompt + eval == num_ctx, nothing said
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 30768, "eval_count": 2000,
                                "message": {"content": "", "thinking": "drafting ..."}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 3000, "eval_count": 20, "message": {}}}

    big = "x" * 6000
    seed = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
    for i in range(4):
        seed += [{"role": "assistant", "content": "", "tool_calls": [
                     {"function": {"name": "memory_read", "arguments": {"path": f"f{i}"}}}]},
                 {"role": "tool", "content": big}]
    c = _client(OK_DISPATCH)
    c.memory_root = str(tmp_path)
    r = run_ollama_tool_turn(c, FakeLLM(), seed)
    assert len(sent) == 2 and r.reply == "done"
    assert sent[1] < sent[0], f"the retry must be smaller than what hit the wall: {sent}"
    assert r.generates[0]["retry_cause"] == "window"
    assert any(x.get("before_retry") for x in r.compacted), r.compacted


def test_the_answer_reserve_is_the_beings_parameter(tmp_path):
    """2026-10-08: legion-being's floor was 52-55% seed, 0% pointers -- the plateau was compaction's
    TARGET (num_ctx - 6,144), and its 8,000-token thinking hit the wall above it. answer_reserve
    moves the target; the default is unchanged."""
    import json as _json
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    sent = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 32768
        num_predict_override = None
        think = False

        def get_chat_response(self, messages, tools=None):
            sent.append(sum(len(m.get("content") or "") for m in messages))
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 25000, "eval_count": 20, "message": {}}}

    def seed():
        s = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
        for i in range(10):
            s += [{"role": "assistant", "content": "", "tool_calls": [
                      {"function": {"name": "memory_read", "arguments": {"path": f"f{i}"}}}]},
                  {"role": "tool", "content": "x" * 7000}]
        return s

    def run(params):
        (tmp_path / "instance.json").write_text(_json.dumps({"params": params}))
        sent.clear()
        c = _client(OK_DISPATCH)
        c.memory_root = str(tmp_path)
        # carrier: tools pinned (the carrier offers 38 verbs, 31.5k schema chars, vs main's 37 / 29.3k);
        # since #560 the step-1 preflight counts the schemas sent, and this test is not about them
        r = run_ollama_tool_turn(c, FakeLLM(), seed(), tools=[])
        return sent[0], r
    default, _ = run({})
    larger, r = run({"answer_reserve": 12288})
    assert larger < default, (default, larger)
    # each per-step pass records what the window is made of after it (convo_composition)
    assert r.compacted and all(set(x.get("after") or {}) >= {"seed", "results_whole", "results_stub"}
                               for x in r.compacted), r.compacted

def test_a_window_retry_increases_even_a_large_being_answer_reserve(tmp_path, monkeypatch):
    """A 12,288-token tuned reserve must not shrink to the old 8,192-token retry constant.

    The first generate has demonstrably exhausted the window. Inspect the real
    compaction-call arguments: a retry must reserve strictly more than the first attempt.
    """
    import json as _json
    from sage.gateway import being_tool_loop as loop
    (tmp_path / "instance.json").write_text(_json.dumps({"params": {"answer_reserve": 12288}}))
    seen = []
    original_compact = loop.compact_convo

    def capture_reserve(msgs, llm, **kwargs):
        seen.append(kwargs.get("reserve"))
        return original_compact(msgs, llm, **kwargs)

    monkeypatch.setattr(loop, "compact_convo", capture_reserve)

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 32768
        num_predict_override = None
        think = False
        attempts = 0

        def get_chat_response(self, messages, tools=None):
            self.attempts += 1
            if self.attempts == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 30768,
                                "eval_count": 2000, "message": {"content": "", "thinking": ""}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 3000,
                            "eval_count": 20, "message": {}}}

    seed = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
    for i in range(5):
        seed.extend([{"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "memory_read", "arguments": {"path": f"f{i}"}}}]},
            {"role": "tool", "content": "x" * 6000}])
    client = _client(OK_DISPATCH)
    client.memory_root = str(tmp_path)
    llm = FakeLLM()
    result = loop.run_ollama_tool_turn(client, llm, seed)
    assert llm.attempts == 2 and result.reply == "done"
    assert result.generates[0]["retry_cause"] == "window"
    assert seen[:2] == [12288, 13312], seen


def test_compaction_counts_the_schemas_the_turn_sends_as_the_preflight_does(tmp_path):
    """2026-10-27: #490 measured the schemas for step 1's preflight only. Compaction still assumed
    _UNCOUNTED_CHARS (12,900), so with no server count yet and ~30k of schemas it stopped short and the
    preflight refused the step it had just compacted for (32,762 estimated of 32,768). Both now use the
    count of what is sent: a seed compaction CAN fit is compacted until it does, and is sent."""
    import json
    from sage.gateway.being_tool_loop import run_ollama_tool_turn, _UNCOUNTED_CHARS
    sent = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 32768
        num_predict_override = None
        think = False

        def get_chat_response(self, messages, tools=None):
            sent.append(len(json.dumps(tools or [])))
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 25000, "eval_count": 20, "message": {}}}

    tools = [{"type": "function", "function": {"name": "memory_read", "description": "d" * (_UNCOUNTED_CHARS * 3),
                                               "parameters": {"type": "object", "properties": {}}}}]
    seed = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
    for i in range(10):
        seed += [{"role": "assistant", "content": "", "tool_calls": [
                     {"function": {"name": "memory_read", "arguments": {"path": f"f{i}"}}}]},
                 {"role": "tool", "content": "x" * 7000}]
    c = _client(OK_DISPATCH)
    c.memory_root = str(tmp_path)
    r = run_ollama_tool_turn(c, FakeLLM(), seed, tools=tools)
    assert sent and r.reply == "done" and not r.window_full, (r.window_full, r.generates)


def _cut_llm(num_ctx, first_prompt, first_eval, seen, first_content="The investigation into hub_notify has revealed that the previous search for hub-not"):
    """A thinking model whose first reply STARTED and was cut at the window wall (prompt + eval ==
    num_ctx, done_reason length, content but no tool call); the retry answers cleanly."""
    class FakeLLM:
        max_response_tokens = 3000
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append({"think": self.think, "chars": sum(len(m.get("content") or "") for m in messages)})
            if len(seen) == 1:
                return {"content": first_content, "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": first_prompt,
                                "eval_count": first_eval,
                                "message": {"content": first_content, "thinking": "planning ..."}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 3000, "eval_count": 20, "message": {}}}
    llm = FakeLLM()
    llm.num_ctx = num_ctx
    return llm


def test_a_reply_cut_at_the_window_is_retried_not_kept_as_the_last_word():
    """mcnugget-being 2026-10-30 22:56Z (gemma4:12b, think on, num_ctx 16,384): 13,563 + 2,821 ==
    16,384, done_reason length, a half-sentence of content and no call. It stood as the step's
    reply and the beat ended at 4 explore steps. Now it is retried, and recorded as a window cut;
    with ~2.7k left against a 3,000 think budget, that one retry answers with thinking off."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []
    llm = _cut_llm(16384, 13563, 2821, seen)
    r = run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}])
    assert len(seen) == 2, "a reply the window cut must be retried once"
    assert r.reply == "done", r.reply
    assert r.generates[0]["retry_cause"] == "window"
    assert seen[1]["think"] is False, "no room to think and answer: the retry must not think into the wall"
    assert llm.think is True, "thinking is turned off for that one retry only"


def test_a_cut_reply_with_room_after_compaction_keeps_its_thinking(tmp_path):
    """The same cut, but compaction frees the window: the retry has more room than a thinking
    reply needs, so thinking is left alone (a cut answer ran out of room; that is the remedy)."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []
    llm = _cut_llm(32768, 30768, 2000, seen)
    seed = [{"role": "system", "content": "s"}, {"role": "user", "content": "go"}]
    for i in range(4):
        seed += [{"role": "assistant", "content": "", "tool_calls": [
                     {"function": {"name": "memory_read", "arguments": {"path": f"f{i}"}}}]},
                 {"role": "tool", "content": "x" * 6000}]
    c = _client(OK_DISPATCH)
    c.memory_root = str(tmp_path)
    r = run_ollama_tool_turn(c, llm, seed)
    assert len(seen) == 2 and r.reply == "done"
    assert seen[1]["chars"] < seen[0]["chars"], "the retry is compacted first, as for an empty window cut"
    assert seen[1]["think"] is True
    assert r.generates[0]["retry_cause"] == "window"


def test_a_reply_cut_by_its_output_budget_with_room_left_still_stands():
    """Unchanged: content cut by num_predict while the window still had room is not a window
    cut, and this change does not retry it."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    seen = []
    llm = _cut_llm(16384, 9000, 3000, seen, first_content="a long answer that ran out of budget")
    r = run_ollama_tool_turn(_client(OK_DISPATCH), llm, [{"role": "user", "content": "hi"}])
    assert len(seen) == 1, "an output-budget cut with content is not retried by this change"
    assert r.reply == "a long answer that ran out of budget"


def test_attempt_evidence_keeps_the_servers_cache_and_timing_counts():
    """SAGE #955: prompt_eval_count includes cached tokens, so reuse is only visible through the cached count
    and the durations. They are kept as reported (ns), and an absent one stays None, never 0."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn, ATTEMPT_SERVER_TIMING

    class FakeLLM:
        max_response_tokens = 1000
        responses = iter([
            {"content": "[OllamaIRP: transport failure]"},
            {"content": "done", "raw": {"done_reason": "stop", "prompt_eval_count": 4101, "eval_count": 9,
                                        "prompt_eval_cached_count": 3059, "prompt_eval_duration": 606_500_000,
                                        "load_duration": 1_100_000, "eval_duration": 90_000_000,
                                        "total_duration": 700_000_000}},
        ])

        def get_chat_response(self, messages, **kwargs):
            return next(self.responses)

    result = run_ollama_tool_turn(_client(OK_DISPATCH), FakeLLM(), [])
    failed, reported = result.generates[0]["attempts"]
    assert all(failed[k] is None for k in ATTEMPT_SERVER_TIMING)
    assert reported["prompt_eval_cached_count"] == 3059
    assert reported["prompt_eval_count"] - reported["prompt_eval_cached_count"] == 1042
    assert reported["prompt_eval_duration"] == 606_500_000
    assert reported["total_duration"] == 700_000_000
    # an explicit zero is a fact ("nothing reused"), kept distinct from unknown
    class ZeroLLM(FakeLLM):
        responses = iter([{"content": "done", "raw": {"done_reason": "stop", "prompt_eval_count": 4101,
                                                       "eval_count": 9, "prompt_eval_cached_count": 0}}])

    zero = run_ollama_tool_turn(_client(OK_DISPATCH), ZeroLLM(), []).generates[0]["attempts"][0]
    assert zero["prompt_eval_cached_count"] == 0
    assert zero["prompt_eval_duration"] is None
