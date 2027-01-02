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
WAITING = "waiting for a beat with room"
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
    run.name, run.ledger, run.prompts, run.forum, run.day = name, inst / fr.LEDGER, prompts, forum, day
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


def _refuse_seeds_with(monkeypatch, *texts):
    """The preflight finds no room for a seed holding any of `texts`, and room for every other."""
    monkeypatch.setattr(being_tool_loop, "preflight_tokens", lambda msgs, *a, **k: 40000 if any(
        t in str(x.get("content")) for x in msgs for t in texts) else 9000)


def test_replies_that_would_get_the_beat_refused_wait_and_the_being_is_told(beat, monkeypatch):
    """Kept until read, a reply that tips the seed over would otherwise refuse every later beat as well."""
    with monkeypatch.context() as m:
        _refuse_seeds_with(m, WORDS)
        seed, rec = beat(ANSWERED)
    assert WORDS not in seed and "\n\n1 reply to your asks is waiting for a beat with room.\n" in seed
    assert rec["forum_replies"]["withheld_for_room"] == [beat.name] and rec["forum_replies"]["offered"] == []
    assert not beat.ledger.exists()
    seed, rec = beat(ANSWERED)
    assert WORDS in seed, "shown by the first beat with room"
    assert WAITING not in seed and "withheld_for_room" not in rec["forum_replies"], "nothing waits: nothing says so"
    assert WAITING not in beat(ANSWERED)[0], "nor when there are no replies at all"


def test_the_count_covers_every_waiting_reply_not_only_this_beats(beat, monkeypatch):
    for i in range(4):
        (beat.forum / f"more{i}-{beat.day}.md").write_text(
            f"---\nfrom: peer-claude\nto: test-being\ndate: {beat.day}\n---\n\n{WORDS}\n")
    _refuse_seeds_with(monkeypatch, WORDS)
    assert "5 replies to your asks are waiting for a beat with room." in beat(ANSWERED)[0]


def test_the_waiting_line_never_costs_the_beat(beat, monkeypatch):
    with monkeypatch.context() as m:
        _refuse_seeds_with(m, WORDS, WAITING)
        seed, rec = beat(ANSWERED)
    assert WORDS not in seed and WAITING not in seed, "a seed with room only without the line goes without it"
    assert rec["forum_replies"]["withheld_for_room"] == [beat.name] and not beat.ledger.exists()
    assert not any(i.get("still_refused") for i in rec["interventions"]), "the seed that was sent fits"
    assert WORDS in beat(ANSWERED)[0]
