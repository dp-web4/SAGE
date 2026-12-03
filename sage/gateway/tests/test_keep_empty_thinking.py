"""An empty turn's whole thinking is kept where it can be read (being_tool_loop.keep_empty_thinking)."""
import os
import time
import pytest

from sage.gateway import being_tool_loop as btl


def test_keeps_the_whole_thinking_with_its_counts(tmp_path):
    thinking = "Wait — " + "x" * 30_000          # far past the 200 / 4,000 char views
    rel = btl.keep_empty_thinking(str(tmp_path),
                                  {"done_reason": "length", "prompt_eval_count": 24938,
                                   "eval_count": 7830},
                                  {"thinking": thinking, "content": ""})
    assert rel and rel.startswith(btl.EMPTY_THINKING_DIR + "/")
    body = (tmp_path / rel).read_text(encoding="utf-8")
    assert body.startswith("done_reason=length prompt_eval=24938 eval=7830 chars=30007\n")
    assert body.endswith(thinking)


def test_nothing_to_keep_or_nowhere_to_keep_it(tmp_path):
    assert btl.keep_empty_thinking(None, {}, {"thinking": "t"}) is None
    assert btl.keep_empty_thinking(str(tmp_path), {}, {"thinking": "  "}) is None
    assert not (tmp_path / btl.EMPTY_THINKING_DIR).exists()


def test_old_files_age_out_new_ones_stay(tmp_path):
    d = tmp_path / btl.EMPTY_THINKING_DIR
    d.mkdir(parents=True)
    old, fresh = d / "old.txt", d / "fresh.txt"
    old.write_text("o"); fresh.write_text("f")
    t = time.time() - btl.EMPTY_THINKING_KEEP_S - 60
    os.utime(old, (t, t))
    btl.keep_empty_thinking(str(tmp_path), {}, {"thinking": "new"})
    assert not old.exists() and fresh.exists()


def test_a_failed_write_never_raises(tmp_path):
    blocker = tmp_path / "scratch"
    blocker.write_text("a file where the directory should be")
    assert btl.keep_empty_thinking(str(tmp_path), {}, {"thinking": "t"}) is None


def test_the_loop_calls_it_on_an_empty_turn():
    # Anchored on the branch, not on a log line's wording: #603 made the print conditional
    # ('WINDOW-CUT reply' / 'EMPTY turn'), the old anchor vanished, and main went red with the behaviour intact.
    src = open(btl.__file__, encoding="utf-8").read()
    i = src.index("if (not content and not calls) or cut_reply:")
    branch = src[i:i + 2000]
    assert "keep_empty_thinking(" in branch
    assert "None if cut_reply else" in branch, "a window-cut reply has content, not a kept deliberation (#603)"


def test_the_retry_names_where_the_deliberation_was_kept(tmp_path):
    """legion-being 2026-10-05: six of six kept empty turns drafted the code it meant to write,
    18-28k chars, cut before the write; the retry said 'act now' and nothing about the draft."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    from sage.gateway.tests.test_being_tool_loop import _client, OK_DISPATCH
    seen = []
    # distinct lines, as a drafted function is: one block repeated 400 times is a loop, not a
    # draft, and is no longer named (2026-11-30)
    draft = "".join(f"def parse_entries_{i}(text):\n    return text[{i}:]\n" for i in range(400))

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 32768
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append(str(messages[-1].get("content", "")))
            if len(seen) == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 25739,
                                "eval_count": 7029,
                                "message": {"content": "", "thinking": draft}}}
            return {"content": "done", "tool_calls": [],
                    "raw": {"done_reason": "stop", "prompt_eval_count": 14146,
                            "eval_count": 12, "message": {}}}

    client = _client(OK_DISPATCH)
    client.memory_root = str(tmp_path)
    run_ollama_tool_turn(client, FakeLLM(), [{"role": "user", "content": "hi"}])
    assert len(seen) == 2
    kept = sorted((tmp_path / btl.EMPTY_THINKING_DIR).iterdir())
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8").endswith(draft)
    rel = f"{btl.EMPTY_THINKING_DIR}/{kept[0].name}"
    assert rel in seen[1] and "memory_read" in seen[1], seen[1]
    assert "one tool call" in seen[1]


def test_no_root_no_claim(tmp_path):
    """Without a memory root nothing is kept, and the nudge must not name a file."""
    from sage.gateway.being_tool_loop import run_ollama_tool_turn
    from sage.gateway.tests.test_being_tool_loop import _client, OK_DISPATCH
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 32768
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append(str(messages[-1].get("content", "")))
            if len(seen) == 1:
                return {"content": "", "tool_calls": [],
                        "raw": {"done_reason": "length", "prompt_eval_count": 25000,
                                "eval_count": 7000,
                                "message": {"content": "", "thinking": "a long draft"}}}
            return {"content": "done", "tool_calls": [], "raw": {"done_reason": "stop", "message": {}}}

    client = _client(OK_DISPATCH)
    client.memory_root = None
    run_ollama_tool_turn(client, FakeLLM(), [{"role": "user", "content": "hi"}])
    assert "saved as" not in seen[1] and "one tool call" in seen[1]


@pytest.mark.parametrize("token_count", [6000, None])
def test_recovery_distinguishes_provider_token_count_from_returned_thinking(tmp_path, token_count):
    """A large reported token count does not prove a long deliberation was returned."""
    from sage.gateway.tests.test_being_tool_loop import _client, OK_DISPATCH
    seen = []
    draft = "x" * 149

    class FakeLLM:
        max_response_tokens = 6000
        num_ctx = 32768
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append(messages[-1]["content"])
            if len(seen) == 1:
                return {"content": "", "tool_calls": [], "raw": {
                    "done_reason": "length", "prompt_eval_count": 10045, "eval_count": token_count,
                    "message": {"thinking": draft, "content": ""}}}
            return {"content": "done", "tool_calls": [], "raw": {"done_reason": "stop"}}

    client = _client(OK_DISPATCH)
    client.memory_root = str(tmp_path)
    result = btl.run_ollama_tool_turn(client, FakeLLM(), [{"role": "user", "content": "continue"}])
    nudge = seen[1]
    assert ("provider reported 6000 output tokens" if token_count is not None else
            "provider did not report an output token count") in nudge
    assert "149 thinking characters were returned" in nudge
    assert "whole budget deliberating" not in nudge and "whole deliberation" not in nudge
    # still kept on disk, but 149 returned chars are not offered as a draft (cbp-being 11-16)
    assert "saved as" not in nudge and "one tool call" in nudge
    saved = list((tmp_path / btl.EMPTY_THINKING_DIR).iterdir())
    assert len(saved) == 1 and saved[0].read_text().endswith(draft)
    assert len(seen) == 2 and result.reply == "done" and result.trace == []


@pytest.mark.parametrize("thinking,named", [
    ("The user has ended the beat and instructed me to call specific tools.", False),  # nomad-being, #602
    ("x" * btl.EMPTY_THINKING_NAME_MIN_CHARS, True),                                   # long deliberation
    # a short clean stop that quotes the file it just read is not a draft (#602: 14 of 49)
    ("The code I read is:\n```python\ndef _tokens(text):\n    return text.split(\" \")\n```", False),
])
def test_stopped_thinking_nudge_names_the_file_only_when_worth_reusing(tmp_path, thinking, named):
    """#602: a short clean stop is kept but not offered as a draft; reading it became the act."""
    from sage.gateway.tests.test_being_tool_loop import _client, OK_DISPATCH
    seen = []

    class FakeLLM:
        max_response_tokens = 3000
        num_ctx = 16384
        num_predict_override = None
        think = True

        def get_chat_response(self, messages, tools=None):
            seen.append(str(messages[-1].get("content", "")))
            if len(seen) == 1:
                return {"content": "", "tool_calls": [], "raw": {
                    "done_reason": "stop", "prompt_eval_count": 9000, "eval_count": 400,
                    "message": {"thinking": thinking, "content": ""}}}
            return {"content": "done", "tool_calls": [], "raw": {"done_reason": "stop"}}

    client = _client(OK_DISPATCH)
    client.memory_root = str(tmp_path)
    btl.run_ollama_tool_turn(client, FakeLLM(), [{"role": "user", "content": "continue"}])
    assert ("saved as" in seen[1]) is named
    assert "one tool call" in seen[1]
    assert len(list((tmp_path / btl.EMPTY_THINKING_DIR).iterdir())) == 1  # kept either way


@pytest.mark.parametrize("chars,named", [(704, False), (3999, False), (4000, True), (12320, True)])
def test_length_cut_is_named_by_returned_size_not_by_the_cut(chars, named):
    """cbp-being 2026-11-16 02:25Z: a 704-char `length` cut restated an unrun claim as a premise;
    named as a draft, it was read back and journaled as a result."""
    raw = {"done_reason": "length", "eval_count": 6000}
    assert btl.empty_thinking_worth_naming(raw, "x" * chars) is named


def test_a_repeated_line_loop_is_not_named_as_a_draft():
    """cbp-being 2026-11-30 19:43Z: 7,880 chars of a `length` cut, ~95 of them alternating invented
    "Predicted: ..." lines; named as a draft, the being answered a seat question with that line."""
    raw = {"done_reason": "length", "eval_count": 6000}
    loop = ("The last run printed:\n"
            + '"Predicted: 0.0000000000000000"\n"Predicted: 1.0000000000000000"\n' * 120)
    assert len(loop) >= btl.EMPTY_THINKING_NAME_MIN_CHARS
    assert btl.empty_thinking_worth_naming(raw, loop) is False
    # a real draft of the same size, its lines distinct, is still named
    draft = "".join(f"    total_{i} = compute(step={i})\n" for i in range(200))
    assert len(draft) >= btl.EMPTY_THINKING_NAME_MIN_CHARS
    assert btl.empty_thinking_worth_naming(raw, draft) is True
