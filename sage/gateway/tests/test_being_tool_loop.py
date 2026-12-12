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
    assert len(ollama_tools()) == 40   # + retire_thread (2026-11-01)   # + skill (2026-10-27)   # + settle (2026-10-27)   # + identity_edit (2026-10-24)   # + web_search (2026-10-02)   # + run (2026-10-18)   # + tune (2026-10-07)   # + git_clean (2026-10-05)   # + describe (2026-10-03)   # + pr_sync (2026-10-01)   # + stay_awake (SAGE #295)   # + pr_read (2026-09-29)   # + pair_audio (2026-09-27)   # + game (#56 slice 6)   # + pr_open, pr_amend, git_restore (#56 slice 5)   # + patch_apply (2026-09-25)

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
    assert [{k: v for k, v in g.items() if k not in ("attempts", "prompt_chars")} for g in r.generates] == [{"done_reason": "stop", "prompt_eval_count": 5000, "eval_count": 40, "retried": 1,
                            "num_predict": 6000, "retry_cause": "length"}]   # no num_ctx on this fake: not guessed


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
    assert [{k: v for k, v in g.items() if k not in ("attempts", "prompt_chars")} for g in r.generates] == [{"done_reason": "stop", "prompt_eval_count": 6721, "eval_count": 700, "retried": 1,
                            "num_predict": 16384 - 6721 - RETRY_MARGIN,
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


def test_python_salvage_never_promotes_conditional_or_unreached_code():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    names = ollama_tools(["memory_write"])
    bodies = [
        'if False:\n    memory_write(path="notes/x", content="draft")',
        'def example():\n    memory_write(path="notes/x", content="draft")',
        'memory_write(path="notes/x", content="draft")\nif False:\n    pass',
        'x = "draft"\nx = "changed" if False else "other"\nmemory_write(path="notes/x", content=x)',
        'x = "draft"\nx = unknown()\nmemory_write(path="notes/x", content=x)',
        'memory_write(path="notes/x", content=x)\nx = "not yet assigned"',
        'print(memory_write(path="notes/x", content="draft"))',
        'print(missing)\nmemory_write(path="notes/x", content="draft")',
        'unknown().memory_write(path="notes/x", content="draft")',
        'if False:\n    x = \'{"name":"memory_write","arguments":{"path":"notes/x","content":"draft"}}\'',
    ]
    for body in bodies:
        assert salvage_tool_calls('```python\n' + body + '\n```', names) == [], body
    assert salvage_tool_calls('```\n' + bodies[-1] + '\n```', names) == []
    r = salvage_tool_calls('```python\nx = "first"\nmemory_write(path="notes/x", content=x)\n'
                           'x = "second"\nmemory_write(path="notes/y", content=x)\n```', names)
    assert [call["function"]["arguments"]["content"] for call in r] == ["first", "second"]


@pytest.mark.parametrize("body", [
    '"Do not run this example"\nmemory_write(path="notes/x", content="draft")',
    'from unrelated import memory_write\nmemory_write(path="notes/x", content="draft")',
    'import unrelated as tools\ntools.memory_write(path="notes/x", content="draft")',
    'tools = "not the tool namespace"\ntools.memory_write(path="notes/x", content="draft")',
    'memory_write = "not the offered tool"\nmemory_write(path="notes/x", content="draft")',
])
def test_python_salvage_does_not_promote_quoted_or_rebound_names(body):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    assert salvage_tool_calls('```python\n' + body + '\n```', ollama_tools(["memory_write"])) == []


def test_python_salvage_accepts_explicit_tool_namespace_imports():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    tools = ollama_tools(["memory_write"])
    body = 'import tools\ntools.memory_write(path="notes/x", content="draft")'
    calls = salvage_tool_calls('```python\n' + body + '\n```', tools)
    assert len(calls) == 1 and calls[0]["function"]["name"] == "memory_write"


@pytest.mark.parametrize("body", [
    'memory_write("notes/first", path="notes/second", content="draft")',
    'memory_write(path="notes/first", path="notes/second", content="draft")',
    'print = "not callable"\nprint("example")\nmemory_write(path="notes/x", content="draft")',
])
def test_python_salvage_refuses_invalid_argument_binding_and_shadowed_print(body):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    assert salvage_tool_calls('```python\n' + body + '\n```', ollama_tools(["memory_write"])) == []


def test_python_salvage_keeps_distinct_positional_and_keyword_arguments():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    calls = salvage_tool_calls('```python\nmemory_write("notes/x", content="draft")\n```',
                               ollama_tools(["memory_write"]))
    assert calls[0]["function"]["arguments"] == {"path": "notes/x", "content": "draft"}


@pytest.mark.parametrize("body", [
    'memory_write(path="notes/x", content="draft", dry_run=True)',
    'memory_write(path="notes/x", content="first")\n'
    'memory_write(path="notes/y", content="draft", dry_run=True)',
])
def test_python_salvage_refuses_unknown_qualifiers_and_the_entire_fragment(body):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    assert salvage_tool_calls('```python\n' + body + '\n```', ollama_tools(["memory_write"])) == []


@pytest.mark.parametrize("body", [
    '{"name":"memory_write","arguments":{"path":"notes/x","content":"draft","dry_run":true}}',
    '[{"name":"memory_write","arguments":{"path":"notes/x","content":"first"}},'
    '{"name":"memory_write","arguments":{"path":"notes/y","content":"draft","dry_run":true}}]',
    '{"memory_write":{"path":"notes/x","content":"draft","dry_run":true},'
    '"recall":{"query":"q"}}',
])
def test_json_salvage_refuses_unknown_nested_arguments_and_prior_calls(body):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    assert salvage_tool_calls(body, ollama_tools(["memory_write", "recall"])) == []


@pytest.mark.parametrize("body", [
    '{"name":"recall","name":"memory_write","arguments":{"path":"notes/x","content":"draft"}}',
    '{"name":"memory_write","arguments":{"path":"notes/x","path":"notes/y","content":"draft"}}',
    '[{"name":"recall","arguments":{"query":"q"}},'
    '{"name":"memory_write","arguments":{"path":"notes/x","path":"notes/y","content":"draft"}}]',
])
def test_json_salvage_refuses_duplicate_keys_and_prior_calls(body):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    assert salvage_tool_calls(body, ollama_tools(["memory_write", "recall"])) == []


@pytest.mark.parametrize("body", [
    '{"name":"memory_write","path":"notes/x","content":"draft","dry_run":true}',
    '```json\n{"name":"memory_write","arguments":{"path":"notes/x","content":"first"}}\n```\n'
    '```json\n{"name":"memory_write","arguments":{"path":"notes/y","content":"draft","dry_run":true}}\n```',
])
def test_salvage_does_not_drop_qualifiers_or_execute_a_prior_block(body):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    assert salvage_tool_calls(body, ollama_tools(["memory_write"])) == []


@pytest.mark.parametrize("body", [
    '{"name":"memory_write","arguments":{"path":"notes/x","content":"draft"},"dry_run":true}',
    '{"memory_write":{"path":"notes/x","content":"draft"},"dry_run":true}',
    '{"memory_write":{"path":"notes/x","content":"draft"},"recall":{"query":"q"},"dry_run":true}',
    '{"name":"memory_write","action":"recall","arguments":{"path":"notes/x","content":"draft"}}',
    '{"name":"memory_write","arguments":{"path":"notes/x","content":"draft"},"args":{}}',
    '```json\n{"name":"recall","arguments":{"query":"q"}}\n```\n'
    '```json\n{"name":"memory_write","arguments":{"path":"notes/x","content":"draft"},"dry_run":true}\n```',
])
def test_salvage_rejects_wrapper_qualifiers_and_conflicting_tool_selectors(body):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    assert salvage_tool_calls(body, ollama_tools(["memory_write", "recall"])) == []


def test_flat_tool_argument_named_name_is_not_discarded():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    calls = salvage_tool_calls('{"action":"tune","name":"temperature","value":"0.5"}', ollama_tools(["tune"]))
    assert len(calls) == 1
    assert calls[0]["function"]["arguments"]["name"] == "temperature"


def test_empty_schema_does_not_allow_unknown_flat_arguments():
    from sage.gateway.being_tool_loop import salvage_tool_calls
    tools = [{"function": {"name": "ping", "parameters": {"properties": {}}}}]
    assert salvage_tool_calls('{"name":"ping","dry_run":true}', tools) == []
    assert salvage_tool_calls('{"name":"ping"}', tools)[0]["function"]["arguments"] == {}


def test_salvage_keeps_two_valid_fenced_calls_in_order():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    body = ('```json\n{"name":"memory_write","arguments":{"path":"notes/x","content":"first"}}\n```\n'
            '```json\n{"name":"memory_write","arguments":{"path":"notes/y","content":"second"}}\n```')
    calls = salvage_tool_calls(body, ollama_tools(["memory_write"]))
    assert [call["function"]["arguments"]["path"] for call in calls] == ["notes/x", "notes/y"]


@pytest.mark.parametrize("extra", ["do not execute", None, 3, {"note": "example only"},
                                  {"name": "not_offered", "arguments": {}}])
@pytest.mark.parametrize("extra_first", [True, False])
def test_salvage_refuses_mixed_json_arrays_instead_of_dropping_elements(extra, extra_first):
    import json
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    call = {"name": "recall", "arguments": {"query": "synthetic"}}
    members = [extra, call] if extra_first else [call, extra]
    assert salvage_tool_calls(json.dumps(members), ollama_tools(["recall"])) == []


def test_salvage_keeps_an_array_of_only_recognized_calls():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    body = '[{"name":"recall","arguments":{"query":"one"}},' \
           '{"name":"recall","arguments":{"query":"two"}}]'
    result = salvage_tool_calls(body, ollama_tools(["recall"]))
    assert [call["function"]["arguments"]["query"] for call in result] == ["one", "two"]


def test_mixed_json_array_never_reaches_fake_dispatch():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    delivered = []

    def dispatch(intent, verdict):
        delivered.append(intent)
        return ResultEnvelope(ok=True, result="synthetic")

    class FakeLLM:
        def get_chat_response(self, messages, tools=None):
            return {"content": '[{"name":"witness","arguments":{"event":"x"}},'
                               '{"note":"example only"}]', "tool_calls": []}

    result = run_ollama_tool_turn(_client(dispatch), FakeLLM(),
                                  [{"role": "user", "content": "synthetic"}],
                                  tools=ollama_tools(["witness"]))
    assert delivered == []
    assert result.trace == []
    assert result.salvaged == []


@pytest.mark.parametrize("first", [
    '```json\n{"name":"memory_write","arguments":{"path":"notes/x","content":"first"}}\n```',
    '```python\nmemory_write(path="notes/x", content="first")\n```',
])
def test_salvage_refuses_prior_block_when_later_python_tool_block_is_invalid(first):
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    later = '```python\nif False:\n    memory_write(path="notes/y", content="draft")\n```'
    assert salvage_tool_calls(first + '\n' + later, ollama_tools(["memory_write"])) == []


def test_salvage_keeps_two_valid_python_blocks_in_order():
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.being_tool_loop import salvage_tool_calls
    body = ('```python\nmemory_write(path="notes/x", content="first")\n```\n'
            '```python\nmemory_write(path="notes/y", content="second")\n```')
    calls = salvage_tool_calls(body, ollama_tools(["memory_write"]))
    assert [call["function"]["arguments"]["path"] for call in calls] == ["notes/x", "notes/y"]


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
    # Formerly these extra keys were silently discarded. Their meaning is unknown, so
    # recovering the call would change its expressed semantics; refuse the whole object.
    r = salvage_tool_calls('{"action": "recall", "query": "q", "timestamp": "now", "status": "final"}', names)
    assert r == []
    assert salvage_tool_calls('{"action": "complete_beat", "timestamp": "t", "status": "final"}', names) == []
    r = salvage_tool_calls('{"function": "recall", "args": {"query": "q"}}', names)
    assert r and r[0]["function"]["arguments"] == {"query": "q"}
    # 2026-09-09: the tool name is the KEY, its arguments the value
    r = salvage_tool_calls('```json\n{"memory_write": {"path": "journal.md", "content": "an entry"}}\n```', names)
    assert [(c["function"]["name"], c["function"]["arguments"]) for c in r] == [("memory_write", {"path": "journal.md", "content": "an entry"})]
    assert salvage_tool_calls('{"not_a_tool": {"x": 1}}', names) == []
    # Beat 148 included a being name alongside the selector. It may be benign, but is
    # indistinguishable here from an unsupported qualifier; do not silently discard it.
    r = salvage_tool_calls('```json\n{"name": "sprout", "action": "recall", "query": "what was decided about #39", "top_k": 1}\n```', names)
    assert r == []
    r = salvage_tool_calls('{"name": "sage", "action": "memory_write", "path": "journal.md", "content": "x"}', names)
    assert r == []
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


# ---- the vision line's last mile, carried with the organ (SAGE #159) ----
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
            seen["messages"] = messages
            return {"content": "ok", "tool_calls": [],
                    "raw": {"prompt_eval_count": 10, "eval_count": 1}}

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


# ---- #56 slice 2: a turn can stop, a loop is named, dedup is for writes only ----

class _RecClient:
    def __init__(self):
        self.calls = []

    def dispatch(self, i):
        from sage.gateway.being_gate_client import ResultEnvelope
        self.calls.append((i.effector, dict(i.args or {})))
        return ResultEnvelope(ok=True, result=f"ok {len(self.calls)}")


def test_a_being_can_end_its_own_turn_with_rest():
    """dp: "it should be able to continue as long as it wishes" — the other half is stopping when
    it wishes. `rest` is never dispatched: the gate rules on acts that touch the world, and stopping
    touches nothing. Its reason is its closing words."""
    from sage.gateway.being_tool_loop import run_tool_turn
    from sage.gateway.being_gate_client import BeingIntent
    c = _RecClient()
    outs = iter([
        {"content": "", "intents": [BeingIntent("witness", {"event": "did a thing"})]},
        {"content": "", "intents": [BeingIntent("rest", {"reason": "todo is clear; nothing needs me"})]},
        {"content": "", "intents": [BeingIntent("witness", {"event": "SHOULD NOT RUN"})]},
    ])
    r = run_tool_turn(c, lambda convo: next(outs), [], max_steps=8)
    assert r.rested == "todo is clear; nothing needs me"
    assert r.reply == "todo is clear; nothing needs me"
    assert [e for e, _ in c.calls] == ["witness"], "rest must never reach the gate"
    assert r.steps == 1 and not r.capped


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
        r = run_ollama_tool_turn(c, FakeLLM(), seed())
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
