"""Through heartbeat.main: a reply to the being's ask counts as delivered only if the prompt carrying it reached the
model (SAGE #1064). A seed the preflight refuses leaves an entry in `generates`, and counting entries consumed replies
the being never saw. Synthetic home and forum; no model, daemon or git remote."""
import json
import time
from types import SimpleNamespace as NS

import pytest

from sage.gateway import being_tool_loop, egress_drain, forum_replies as fr, governed_turn, heartbeat as hb
from sage.gateway.being_gate_client import ResultEnvelope
from sage.gateway.being_tool_loop import ToolTurnResult

WORDS = "The synthetic answer is forty-two."
REFUSED = [{"window_full": "preflight", "estimated_prompt": 40000, "num_ctx": 32768}]
ANSWERED = [{"done_reason": "stop", "prompt_eval_count": 9000, "eval_count": 5}]


class _Disp:
    endpoint = membot_endpoint = "http://127.0.0.1:9/mcp"

    def drain_inbox(self, peek=False):
        return ResultEnvelope(ok=True, result={"notices": []})


@pytest.fixture
def beat(tmp_path, monkeypatch):
    """beat(explore) -> (explore's prompt, record). `explore` is its `generates`, or an exception to raise."""
    inst, forum = tmp_path / "inst", tmp_path / "forum"
    inst.mkdir()
    forum.mkdir()
    (inst / "identity.json").write_text(json.dumps({"identity": {"name": "t", "machine": "testbox"}}))
    (inst / "instance.json").write_text(json.dumps({"machine": "testbox"}))
    day = time.strftime("%Y-%m-%d", time.gmtime())
    name = f"peer-re-test-being-{day}.md"
    (forum / name).write_text(f"---\nfrom: peer-claude\nto: test-being\ndate: {day}\n---\n\n{WORDS}\n")
    llm = NS(num_ctx=32768, get_chat_response=lambda msgs: {"content": "", "raw": {}})
    monkeypatch.setattr(governed_turn, "build_client", lambda *a, **k: (NS(_dispatcher=_Disp()), llm))
    monkeypatch.setattr(hb, "fleet_digest", lambda *a, **k: "(no digest)")
    monkeypatch.setattr(egress_drain, "drain_once", lambda **k: {"drained": 0})
    prompts, script = [], {}

    def fake_turn(client, llm_, messages, *a, **kw):
        prompts.append("\n".join(str(m.get("content") or "") for m in messages))
        if len(prompts) > 1:
            return ToolTurnResult(reply="", trace=[], steps=0)
        if isinstance(script["explore"], BaseException):
            raise script["explore"]
        return ToolTurnResult(reply="", trace=[], steps=1, generates=list(script["explore"]))
    monkeypatch.setattr(being_tool_loop, "run_ollama_tool_turn", fake_turn)

    def run(explore):
        prompts.clear()
        script["explore"] = explore
        assert hb.main(["--member", "test-being", "--model", "qwen3.8-distill:4b", "--instance", str(inst),
                        "--forum-dir", str(forum), "--repos", "", "--no-hub-drain", "--no-escalate"]) == 0
        return prompts[0], json.loads((inst / "heartbeats.jsonl").read_text().strip().splitlines()[-1])
    run.name, run.ledger, run.prompts = name, inst / fr.LEDGER, prompts
    return run


def test_a_refused_beat_keeps_the_reply_for_the_next_one_which_shows_it_once(beat):
    seed, rec = beat(REFUSED)
    assert WORDS in seed, "it was composed into the window"
    assert rec["forum_replies"]["offered"] == [beat.name] and rec["forum_replies"]["delivered"] is False
    assert not beat.ledger.exists()

    seed, rec = beat(ANSWERED)
    assert WORDS in seed, "the refused beat did not consume it"
    assert rec["forum_replies"]["delivered"] is True
    assert beat.ledger.read_text().split() == [beat.name]

    seed, rec = beat(ANSWERED)
    assert WORDS not in seed and rec["forum_replies"]["offered"] == [], "shown once only"


@pytest.mark.parametrize("unread", [[{"window_full": "server_cut", "prompt_eval_count": 4000, "done_reason": "stop"}],
                                    [{"done_reason": None, "prompt_eval_count": None}], []],
                         ids=["cut by the server", "no answer from the server", "no generate"])
def test_other_ways_the_model_never_read_it(beat, unread):
    assert beat(unread)[1]["forum_replies"]["delivered"] is False
    assert WORDS in beat(ANSWERED)[0]


def test_a_crash_between_compose_and_delivery_does_not_lose_it(beat):
    with pytest.raises(RuntimeError):
        beat(RuntimeError("the process died"))
    assert WORDS in beat.prompts[0] and not beat.ledger.exists()
    assert beat(hb.BeatKilled("timeout"))[1]["forum_replies"]["delivered"] is False
    assert WORDS in beat(ANSWERED)[0]


def test_replies_that_would_get_the_beat_refused_wait_instead(beat, monkeypatch):
    """Kept until read, a reply that tips the seed over would otherwise refuse every later beat as well."""
    real = being_tool_loop.preflight_tokens
    with monkeypatch.context() as m:
        m.setattr(being_tool_loop, "preflight_tokens",
                  lambda msgs, *a, **k: 40000 if any(WORDS in str(x.get("content")) for x in msgs) else 9000)
        seed, rec = beat(ANSWERED)
    assert WORDS not in seed
    assert rec["forum_replies"]["withheld_for_room"] == [beat.name] and rec["forum_replies"]["offered"] == []
    assert not beat.ledger.exists()
    assert being_tool_loop.preflight_tokens is real
    assert WORDS in beat(ANSWERED)[0], "shown by the first beat with room"
