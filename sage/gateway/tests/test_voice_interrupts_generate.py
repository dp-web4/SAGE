"""A person speaking cuts the being's routine generate short, prompt reading included (dp 2026-11-28).

On Sprout 2026-11-29 a voice arrived 1m41s into an explore generate whose prompt read alone took 2m42s; the
turn's yield point sat between generates, so the answer was spoken 3.5 min after the voice. These tests hold
the three pieces that close that gap: the adapter's should_stop (a watch on the socket from connect), the
turn's watch handed into its generates, and the record of a cut.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from sage.gateway import being_stream as bs
from sage.gateway.being_tool_loop import (ToolTurnResult, _YIELD_WATCH, _YieldWatch, generate_with_evidence,
                                          run_tool_turn)

REPLY = {"model": "m", "message": {"role": "assistant", "content": "hello"}, "done": True, "done_reason": "stop",
         "eval_count": 3, "prompt_eval_count": 9}


class _SlowOllama(BaseHTTPRequestHandler):
    """/api/chat that sends NOTHING for `prefill_s` (ollama reading a long prompt), then streams one reply.
    `seen` counts requests; `gone` records whether the client hung up before the reply was written."""
    prefill_s = 0.0
    seen = []
    gone = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _SlowOllama.seen.append(body)
        time.sleep(_SlowOllama.prefill_s)
        try:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(REPLY).encode() + b"\n")
            self.wfile.flush()
            _SlowOllama.gone.append(False)
        except OSError:
            _SlowOllama.gone.append(True)

    def log_message(self, *a):
        pass


def _serve(prefill_s):
    _SlowOllama.prefill_s, _SlowOllama.seen, _SlowOllama.gone = prefill_s, [], []
    srv = HTTPServer(("127.0.0.1", 0), _SlowOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _adapter(port):
    from sage.irp.plugins.ollama_irp import OllamaIRP
    llm = OllamaIRP.__new__(OllamaIRP)
    llm.ollama_host, llm.model_name, llm.think, llm.temperature, llm.num_ctx = f"http://127.0.0.1:{port}", "m", True, 0.7, 4096
    llm.timeout_seconds, llm._ollama_available = 30, True
    llm.resolve_num_predict = lambda: 100
    return llm


def _after(seconds, why="heard a voice: \"hey Sprout\""):
    t0 = time.time()
    return lambda: why if time.time() - t0 >= seconds else None


def test_a_stop_reaches_a_call_still_reading_its_prompt():
    srv = _serve(prefill_s=6.0)
    try:
        t0 = time.time()
        r = _adapter(srv.server_address[1]).get_chat_response(
            [{"role": "user", "content": "hi"}], on_chunk=lambda m: None, should_stop=_after(0.6))
        took = time.time() - t0
    finally:
        srv.shutdown()
    assert took < 3.0, f"the stop waited for the prompt read ({took:.1f}s)"
    assert r["content"] == "" and r["tool_calls"] == []
    assert r["interrupted"].startswith("heard a voice")
    assert r["raw"]["done_reason"] == "interrupted"


def test_no_stop_means_the_same_reply_as_before():
    srv = _serve(prefill_s=0.0)
    try:
        llm = _adapter(srv.server_address[1])
        with_watch = llm.get_chat_response([{"role": "user", "content": "hi"}], on_chunk=lambda m: None,
                                           should_stop=lambda: None)
        without = llm.get_chat_response([{"role": "user", "content": "hi"}], on_chunk=lambda m: None)
    finally:
        srv.shutdown()
    for k in ("content", "tool_calls", "role"):
        assert with_watch[k] == without[k], k
    assert with_watch["raw"]["done_reason"] == "stop" and "interrupted" not in with_watch


def test_a_stop_that_already_stands_sends_nothing():
    srv = _serve(prefill_s=0.0)
    try:
        r = _adapter(srv.server_address[1]).get_chat_response(
            [{"role": "user", "content": "hi"}], on_chunk=lambda m: None, should_stop=lambda: "a person")
    finally:
        srv.shutdown()
    assert r["interrupted"] == "a person" and _SlowOllama.seen == []


def test_a_server_that_is_down_is_still_a_connection_error_not_an_interruption():
    llm = _adapter(1)   # nothing listens on port 1
    r = llm.get_chat_response([{"role": "user", "content": "hi"}], on_chunk=lambda m: None, should_stop=lambda: None)
    assert r["content"].startswith("[OllamaIRP: Connection error") and "interrupted" not in r
    assert llm._ollama_available is False


def test_generate_with_evidence_hands_the_turns_watch_to_the_adapter(tmp_path):
    seen = {}

    class Streams:
        def get_chat_response(self, messages, tools=None, fmt=None, on_chunk=None, should_stop=None):
            seen["should_stop"] = should_stop
            return {"content": "ok", "tool_calls": [], "raw": {"done_reason": "stop"}}

    bs.start(tmp_path, "b")
    try:
        watch = _YieldWatch(lambda: None)
        token = _YIELD_WATCH.set(watch)
        try:
            generate_with_evidence(Streams(), [], phase="tools")
        finally:
            _YIELD_WATCH.reset(token)
        generate_with_evidence(Streams(), [], phase="tools")
    finally:
        bs.stop()
    assert seen["should_stop"] is None, "outside a turn with should_yield, nothing is watched"
    assert watch.fired is None


def test_a_retake_inside_a_cut_generate_is_not_sent(tmp_path):
    calls = []

    class Streams:
        def get_chat_response(self, messages, tools=None, fmt=None, on_chunk=None, should_stop=None):
            calls.append(1)
            return {"content": "ok", "tool_calls": [], "raw": {"done_reason": "stop"}}

    watch = _YieldWatch(lambda: "a person")
    token = _YIELD_WATCH.set(watch)
    try:
        r, attempt = generate_with_evidence(Streams(), [], phase="tools")
    finally:
        _YIELD_WATCH.reset(token)
    assert calls == [] and r["raw"]["not_sent"] and attempt["done_reason"] == "interrupted"
    assert attempt["transport_error"] is False


class _CutBy:
    """An adapter whose call is cut the moment a person is there (what OllamaIRP's should_stop does)."""
    def __init__(self, state):
        self.state = state

    def get_chat_response(self, messages, tools=None, fmt=None, on_chunk=None, should_stop=None):
        self.state["person"] = "heard a voice"      # arrives while the model is thinking
        why = should_stop() if should_stop else None
        if why:
            return {"content": "", "tool_calls": [], "interrupted": why,
                    "raw": {"done": True, "done_reason": "interrupted"}}
        return {"content": "a whole thought", "tool_calls": [], "raw": {"done_reason": "stop"}}


def test_a_turn_cut_mid_generate_yields_and_says_so():
    """The person arrives DURING the generate (the yield point before it saw nobody)."""
    state = {"person": None}
    llm = _CutBy(state)

    def generate(convo):
        r, _ = generate_with_evidence(llm, convo, phase="tools")
        return {"content": r["content"], "intents": []}

    r = run_tool_turn(client=None, generate=generate, messages=[{"role": "user", "content": "x"}],
                      max_steps=3, should_yield=lambda: state["person"])
    assert isinstance(r, ToolTurnResult)
    assert r.yielded == "heard a voice" and r.cut_mid_generate is True
    assert r.reply == "", "a cut thought is not spoken"


def test_a_turn_nobody_interrupts_is_unchanged():
    r = run_tool_turn(client=None, generate=lambda convo: {"content": "done", "intents": []},
                      messages=[{"role": "user", "content": "x"}], max_steps=3, should_yield=lambda: None)
    assert r.reply == "done" and r.yielded is None and r.cut_mid_generate is False


def test_without_should_yield_no_watch_is_set():
    def generate(convo):
        assert _YIELD_WATCH.get() is None
        return {"content": "done", "intents": []}
    assert run_tool_turn(client=None, generate=generate, messages=[], max_steps=1).reply == "done"


def test_a_stop_after_the_whole_reply_cuts_nothing():
    """legion + mcnugget on #849: the watch fired, but the reply had already arrived whole. It stands."""
    state = {"person": None}

    class Whole:
        def get_chat_response(self, messages, tools=None, fmt=None, on_chunk=None, should_stop=None):
            state["person"] = "heard a voice"
            should_stop()                          # the watcher fires after the last chunk
            return {"content": "a whole thought", "tool_calls": [], "raw": {"done_reason": "stop"}}

    def generate(convo):
        r, _ = generate_with_evidence(Whole(), convo, phase="tools")
        return {"content": r["content"], "intents": []}

    r = run_tool_turn(client=None, generate=generate, messages=[{"role": "user", "content": "x"}],
                      max_steps=3, should_yield=lambda: state["person"])
    assert r.reply == "a whole thought" and r.cut_mid_generate is False


def test_without_a_live_view_the_call_is_still_interruptible(tmp_path):
    """legion + mcnugget on #849: no stream sink (an output file that could not be opened) must not turn
    the interrupt off. The call streams to nowhere and still carries should_stop."""
    seen = {}

    class Streams:
        def get_chat_response(self, messages, tools=None, fmt=None, on_chunk=None, should_stop=None):
            seen["on_chunk"], seen["should_stop"] = on_chunk, should_stop
            return {"content": "ok", "tool_calls": [], "raw": {"done_reason": "stop"}}

    assert bs.current() is None
    watch = _YieldWatch(lambda: None)
    token = _YIELD_WATCH.set(watch)
    try:
        generate_with_evidence(Streams(), [], phase="tools")
    finally:
        _YIELD_WATCH.reset(token)
    assert callable(seen["on_chunk"]) and seen["should_stop"] == watch.check


class _Stalls(BaseHTTPRequestHandler):
    """Sends the status line, then nothing: a read that times out."""
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.end_headers()
        self.wfile.flush()
        time.sleep(4)

    def log_message(self, *a):
        pass


def test_a_read_timeout_is_not_a_connection_error():
    """mcnugget on #849: on the urlopen path a timed-out read was a plain error that left the server marked
    available; the interruptible path keeps that."""
    srv = HTTPServer(("127.0.0.1", 0), _Stalls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        llm = _adapter(srv.server_address[1])
        llm.timeout_seconds = 1
        r = llm.get_chat_response([{"role": "user", "content": "hi"}], on_chunk=lambda m: None,
                                  should_stop=lambda: None)
    finally:
        srv.shutdown()
    assert r["content"].startswith("[OllamaIRP: Error:") and "interrupted" not in r
    assert llm._ollama_available is True


def test_a_connect_timeout_is_a_connection_error(monkeypatch):
    """#851 review (mcnugget, legion): urlopen wraps h.request(), where the connection opens, in URLError,
    so a connect that times out marks the server unavailable. Only timeouts after the request went out
    stay plain errors."""
    import http.client

    def _times_out(self):
        raise TimeoutError("timed out")
    monkeypatch.setattr(http.client.HTTPConnection, "connect", _times_out)
    llm = _adapter(1)
    r = llm.get_chat_response([{"role": "user", "content": "hi"}], on_chunk=lambda m: None, should_stop=lambda: None)
    assert r["content"].startswith("[OllamaIRP: Connection error") and "interrupted" not in r
    assert llm._ollama_available is False
