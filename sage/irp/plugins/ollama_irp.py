"""
OllamaIRP — SAGE IRP plugin bridging to Ollama's HTTP API.

Enables any Ollama-served model (Gemma, Mistral, Llama, etc.) to
participate in the SAGE consciousness loop. Uses stdlib only — no
new dependencies beyond what ships with Python.

This is the portability layer: SAGE no longer requires PyTorch/CUDA
or Qwen-family models. Any machine with Ollama can run SAGE cognition.
"""

import json
import logging
import re
import time
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional

_log = logging.getLogger('sage.ollama_irp')


def _keep_alive():
    """How long ollama holds the model in VRAM, shared with the adapters.

    Resolved lazily and defensively: this module is loaded by file path through
    `llm_pool.py`, so a hard import at module scope would make the VRAM fix depend on that
    loader's sys.path being right. Falling back to the same literal default keeps the bound
    in force even then — the one outcome that must not happen is silently reverting to `-1`.
    """
    try:
        from sage.irp.adapters.model_adapter import OLLAMA_KEEP_ALIVE
        return OLLAMA_KEEP_ALIVE
    except Exception:
        return '5m'


# GEMMA4 RE-OPENS ITS THOUGHT CHANNEL WHEN IT MEANS TO END (mcnugget, 2026-11-21). Ollama 0.33.1
# passes the re-open through as text in `thinking`. Measured on mcnugget-being (gemma4:12b), 154
# calls, 11-20 13:40..23:56: 15 calls carry it. In 11 of them it is a single marker, the model
# goes on thinking and makes its tool call, so one marker is not a stop. In the other 4 (all
# reflect, after "call these tools, then stop", with the tools already called) the model said
# "I should just stop" and then opened the channel again and again with nothing between:
# 172, 188, 248 and 2,354 markers. The last one ran 42,364 chars to the 600s deadline and the
# beat ended in an error. A run of markers with nothing between them is the model's turn
# ending; the run is cut there and the reply closes as a clean stop. Origin:
# shared-context forum/mcnugget-reply-being-output-stream-2026-11-21.md, finding 2.
_THOUGHT_REOPEN = re.compile(r'<\|channel>(?:\s*thought)*')
THOUGHT_REOPEN_RUN_CUT = 3  # markers in a row with nothing between them
_THOUGHT_REOPEN_RUN = re.compile(r'(?:<\|channel>(?:\s*thought)*\s*){%d,}$' % THOUGHT_REOPEN_RUN_CUT)


def _strip_thought_reopens(thinking: str) -> str:
    """The thinking text with every re-opened channel marker taken out (a control token, not words)."""
    return _THOUGHT_REOPEN.sub('', thinking)


class Interrupted(Exception):
    """The caller's should_stop said to stop: the reply was cut on purpose, not lost."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


INTERRUPT_POLL_S = 0.5


def _watch_for_stop(sock, should_stop, state: dict):
    """Ask should_stop every INTERRUPT_POLL_S on a thread; the first time it gives a reason, record it in
    state["why"] and shut the socket. Returns the function that ends the watch.

    WHY A THREAD ON THE SOCKET, NOT A CHECK PER CHUNK: ollama sends nothing, not even the status line,
    while it reads the prompt, and on Sprout that read took 2m42s (2026-11-29 03:25Z, a 40k-char explore
    prompt). A check made as chunks arrive would see a person only after it. Shutting the connection is
    how a client cancels a request; the blocked read in the calling thread then returns or raises."""
    import socket as _socket
    import threading as _threading
    done = _threading.Event()

    def _run():
        while not done.wait(INTERRUPT_POLL_S):
            try:
                why = should_stop()
            except Exception:
                why = None
            if why:
                state["why"] = str(why)
                try:
                    sock.shutdown(_socket.SHUT_RDWR)
                except Exception:
                    pass
                return

    _threading.Thread(target=_run, name="irp-interrupt", daemon=True).start()
    return done.set


def _read_stream(resp, on_chunk, timeout_s) -> Dict[str, Any]:
    """A streamed /api/chat reply, joined into the shape of a non-streamed one.

    Each line is a JSON chunk; its message's content and thinking are pieces to join, its tool_calls are
    added to the list, and the last chunk (done: true) carries done_reason and the counts. A chunk with
    "error" (ollama reports a failure after the status line was sent) raises, as the HTTP error would
    have. The deadline is checked as each line arrives, and each read also has the socket's timeout_s, so a
    call that stops sending ends within about twice timeout_s; one that keeps sending ends at timeout_s
    (legion on #799)."""
    import time as _time
    deadline = _time.time() + float(timeout_s or 0) if timeout_s else None
    content, thinking, tool_calls = [], [], []
    role, final = 'assistant', {}
    think_tail = ''  # last 400 chars of thinking, kept rolling so the run check is O(chunk), not O(reply)
    for line in resp:
        if deadline is not None and _time.time() > deadline:
            raise TimeoutError(f'streamed reply ran past {timeout_s}s')
        line = line.strip()
        if not line:
            continue
        chunk = json.loads(line)
        if chunk.get('error'):
            raise RuntimeError(f"ollama: {chunk['error']}")
        msg = chunk.get('message') or {}
        role = msg.get('role') or role
        content.append(msg.get('content') or '')
        thinking.append(msg.get('thinking') or '')
        tool_calls.extend(msg.get('tool_calls') or [])
        try:
            on_chunk(msg)
        except Exception:
            pass
        if chunk.get('done'):
            final = chunk
            break
        if msg.get('thinking'):
            think_tail = (think_tail + msg['thinking'])[-400:]
        if msg.get('thinking') and not tool_calls and not any(content):
            if _THOUGHT_REOPEN_RUN.search(think_tail):
                # closing the response ends the generation server-side
                final = {'done': True, 'done_reason': 'stop', 'sage_cut': 'thought_reopen_run'}
                _log.info('streamed reply: thought channel re-opened %d times in a row; closed as a stop',
                          THOUGHT_REOPEN_RUN_CUT)
                break
    if not final:
        # the unstreamed read would have failed on a cut connection; a half reply is not a reply
        raise RuntimeError('streamed reply ended before its last chunk')
    message = {'role': role, 'content': ''.join(content)}
    joined_thinking = _strip_thought_reopens(''.join(thinking))
    if joined_thinking:
        message['thinking'] = joined_thinking
    if tool_calls:
        message['tool_calls'] = tool_calls
    result = dict(final)
    result['message'] = message
    return result


def ollama_can_think(model: str, host: str = 'http://localhost:11434', timeout: float = 5) -> Optional[bool]:
    """Whether the server lists `thinking` among this model's capabilities (/api/show); None when
    it can't say (unreachable, unknown model, an older server with no capability list).

    Asked only when no model config declares a think_default. Without it, every model with no
    config of its own (gemma4: mcnugget, nomad, thor, legion) fell back to default.json's
    thinking_supported=False and ran without thinking even though it could think. dp,
    2026-10-30: "we should be, whenever that's an option"."""
    try:
        req = urllib.request.Request(f'{host}/api/show', data=json.dumps({'model': model}).encode(),
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            caps = json.loads(resp.read()).get('capabilities')
    except Exception:
        return None
    return ('thinking' in caps) if isinstance(caps, list) else None


def resolve_think(model: str, host: str = 'http://localhost:11434') -> bool:
    """Thinking on or off when the caller doesn't say: a config's declared think_default wins
    (a measured per-size exception); then the server's capability list; then the config's
    thinking_supported."""
    from sage.irp.adapters.model_capabilities import load_capabilities
    caps = load_capabilities(model)
    declared = caps.declared_think(model)
    if declared is not None:
        return declared
    can = ollama_can_think(model, host)
    return can if can is not None else bool(caps.thinking_supported)

# Import base directly to avoid sage.irp.__init__ pulling in torch-dependent plugins.
# This keeps OllamaIRP runnable on machines without PyTorch (e.g. McNugget).
import importlib.util as _ilu
from pathlib import Path as _Path
_base_path = str(_Path(__file__).parent.parent / 'base.py')
_spec = _ilu.spec_from_file_location('sage.irp.base', _base_path)
_base = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_base)
IRPPlugin = _base.IRPPlugin
IRPState = _base.IRPState


class OllamaIRP(IRPPlugin):
    """
    IRP-compliant plugin for Ollama-served language models.

    Implements get_response(prompt) for direct consciousness loop
    integration (Style 1 in sage_consciousness._generate_llm_response),
    plus the full IRP contract for orchestrator compatibility.

    Tool use support (v0.4):
        - get_chat_response(): Uses /api/chat with optional tools parameter
        - Supports T1 native tool calling via structured messages
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        config = config or {}
        super().__init__(config)

        self.model_name = config.get('model_name', 'gemma3:12b')
        self.ollama_host = config.get('ollama_host', 'http://localhost:11434')
        self.max_response_tokens = config.get('max_response_tokens', 250)
        # A per-request num_predict that wins over the model config. None = resolve from
        # the config as usual. Exists for the tool loop's once-retry of a length-stopped
        # turn: the config's num_predict_think is the FIRST attempt's budget, so a retry
        # that only raises max_response_tokens re-sends the same number (measured: every
        # think-on retry 2026-09-03..05 was a re-roll at 6000, not more room).
        self.num_predict_override = None
        self.temperature = config.get('temperature', 0.8)
        self.timeout_seconds = config.get('timeout_seconds', 120)
        self._think_cfg = config.get('think')  # None = resolve from the model's config (below)
        # Context window sent as options.num_ctx. Ollama's per-request default is 4096
        # regardless of what the model supports: a heartbeat prompt (posture + own state +
        # fleet digest + tool schemas) measured 4324 tokens on Sprout 2026-09-05 and 400'd.
        # None = leave Ollama's default.
        self.num_ctx = config.get('num_ctx')
        self.last_counters: dict = {}

        # Conversation memory (last N turns)
        self.conversation_memory: List[Dict[str, str]] = []
        self.max_memory_turns = config.get('max_memory_turns', 10)

        # Model-specific adapter (prompt format + stop sequences)
        from sage.irp.adapters.model_adapter import get_adapter
        self._adapter = get_adapter(self.model_name)
        print(f"  [OllamaIRP] Adapter: {type(self._adapter).__name__} for '{self.model_name}'")
        # Read by the tool loop: which prompts carry the tool schemas (model_capabilities).
        self.tools_on_last_user_only = bool(getattr(self._adapter.capabilities, 'tools_on_last_user_only', False))
        # Thinking: the caller's explicit choice wins; otherwise the model config decides
        # (ModelCapabilities.resolve_think: per size). Was a hard False since 2026-03.
        if self._think_cfg is None:
            self.think = resolve_think(self.model_name, self.ollama_host)
            print(f"  [OllamaIRP] think={self.think} (model config, else the server's capabilities)")
        else:
            self.think = bool(self._think_cfg)

        # Capabilities-declared timeout_seconds overrides caller default when larger.
        # Thinking models with large num_predict (qwen3.5:27b: 16384) need more
        # wall-clock headroom than the generic 120s caller default; S78 hit this
        # at 3/8 turns timing out.
        cap_timeout = self._adapter.capabilities.timeout_seconds
        if cap_timeout is not None and cap_timeout > self.timeout_seconds:
            print(f"  [OllamaIRP] Capability override: timeout_seconds {self.timeout_seconds}s -> {cap_timeout}s")
            self.timeout_seconds = cap_timeout

        # Verify Ollama is reachable
        self._ollama_available = self._check_ollama()

    def resolve_num_predict(self) -> int:
        """The num_predict this request will send: the override when set, else the
        model config's per-(size, think) value, else the caller's max_response_tokens.
        Callers that record the budget should record this, not max_response_tokens:
        with thinking on the config's num_predict_think replaces the caller value."""
        if self.num_predict_override is not None:
            return int(self.num_predict_override)
        num_predict = self._adapter.capabilities.resolve_num_predict(
            self.model_name, self.think, self.max_response_tokens)
        if num_predict is None:
            num_predict = self.max_response_tokens
        return num_predict

    def _check_ollama(self) -> bool:
        """Check if Ollama is reachable."""
        try:
            req = urllib.request.Request(f'{self.ollama_host}/api/tags')
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                models = [m['name'] for m in data.get('models', [])]
                if self.model_name in models:
                    print(f"  [OllamaIRP] Model '{self.model_name}' available")
                else:
                    # Check partial match (e.g. "gemma3:12b" matches "gemma3:12b")
                    base = self.model_name.split(':')[0]
                    matching = [m for m in models if base in m]
                    if matching:
                        print(f"  [OllamaIRP] Model '{self.model_name}' found (variants: {matching})")
                    else:
                        print(f"  [WARN] OllamaIRP: Model '{self.model_name}' not found. "
                              f"Available: {models}")
                return True
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            print(f"  [WARN] OllamaIRP: Ollama not reachable at {self.ollama_host}: {e}")
            return False

    def health_check(self) -> bool:
        """Public health check — returns True if Ollama is reachable and model available."""
        return self._check_ollama()

    # ----- Style 1: Direct get_response (used by consciousness loop) -----

    def get_response(self, prompt: str) -> str:
        """
        Generate a response from the Ollama model.

        This is the primary interface called by SAGEConsciousness._generate_llm_response().
        Uses the model-specific adapter to select prompt format, stop sequences,
        and API endpoint (/api/generate or /api/chat).
        """
        # Cleared before anything can fail: every failure path below RETURNS a string rather
        # than raising, so a caller that records last_counters after a failed call would
        # otherwise copy the previous reply's counters under a generate that never happened
        # (CBP's review of 98688aef7, 2026-09-13). {} means "no reply stood".
        self.last_counters = {}
        if not self._ollama_available:
            self._ollama_available = self._check_ollama()
            if not self._ollama_available:
                return "[OllamaIRP: Ollama service not reachable]"

        # Resolve num_predict per (family, size, think). The 27B needs the full
        # think+response envelope even with think disabled; the 0.8B/2B need a
        # tight response budget. Per-size resolution keeps these independent.
        num_predict = self.resolve_num_predict()

        base_options = {
            'num_predict': num_predict,
            'temperature': self.temperature,
        }
        if self.num_ctx:
            base_options['num_ctx'] = int(self.num_ctx)

        endpoint, payload = self._adapter.format_payload(prompt, base_options, self.ollama_host)
        payload['model'] = self.model_name
        payload['think'] = self.think

        try:
            data = json.dumps(payload).encode('utf-8')
            req = urllib.request.Request(
                f'{self.ollama_host}{endpoint}',
                data=data,
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                result = json.loads(resp.read())
                # The window counters of THIS reply, for callers that record them (the
                # raising session, per CBP's review of the one-being PRD, 2026-09-12: the
                # UPTAKE read is on the heartbeat->raising channel, and that channel had no
                # window instrumentation at all).
                self.last_counters = {k: result.get(k) for k in ("prompt_eval_count", "eval_count", "done_reason")}
                self.last_counters["num_ctx"] = int(self.num_ctx) if self.num_ctx else None
                response_text = self._adapter.extract_response(result, endpoint)

                if not response_text or not response_text.strip():
                    raw_content = result.get('message', {}).get('content', '') if endpoint == '/api/chat' else result.get('response', '')
                    _log.warning(
                        "Empty response from Ollama. endpoint=%s, "
                        "raw_len=%d, raw_preview=%.500s",
                        endpoint, len(raw_content or ''), raw_content or '(none)'
                    )

                self._update_memory(prompt, response_text)

                return response_text

        except urllib.error.URLError as e:
            self._ollama_available = False
            return f"[OllamaIRP: Connection error: {e}]"
        except json.JSONDecodeError as e:
            return f"[OllamaIRP: Invalid response from Ollama: {e}]"
        except Exception as e:
            return f"[OllamaIRP: Unexpected error: {e}]"

    def get_chat_response(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Dict[str, Any]]] = None,
        fmt: Optional[Any] = None,
        on_chunk: Optional[Any] = None,
        should_stop: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Generate a response using Ollama /api/chat endpoint.

        should_stop: with on_chunk (a streamed call), a callable asked about twice a second for as long as
        the call runs, prompt reading included. The first time it returns a reason the connection is shut
        and the call returns at once: no words, 'interrupted' set to that reason, raw done_reason
        "interrupted". A person speaking to the being uses it, so the routine thought in progress gives way
        (dp 2026-11-28: "biology prioritizes response to noise/auditory input"). Asked before sending too:
        a stop that already stands sends nothing.

        on_chunk: when given, the reply is STREAMED and on_chunk(message) is called with each
        piece's "message" ({"content", "thinking", "tool_calls"}) as it arrives (being_stream:
        the live view of what the being is producing). The return value is the same either way:
        the pieces are joined into one message, and 'raw' is the final chunk with that message,
        which is the shape of a non-streamed reply. timeout_seconds still bounds the call: a reply
        still arriving stops at it, one that goes silent within about twice it (_read_stream). on_chunk never affects the result:
        an exception from it is swallowed.

        Supports structured messages and native tool calling (T1).

        Args:
            messages: List of {"role": "system"|"user"|"assistant"|"tool", "content": "..."}
            tools: Optional list of Ollama tool definitions (T1 native tools)

        Returns:
            Dict with keys: 'content' (str), 'tool_calls' (list, may be empty),
            'role' (str), 'raw' (full Ollama response)
        """
        if not self._ollama_available:
            self._ollama_available = self._check_ollama()
            if not self._ollama_available:
                return {'content': '[OllamaIRP: Ollama not reachable]', 'tool_calls': [], 'role': 'assistant', 'raw': {}}

        payload = self.chat_payload(messages, tools=tools, fmt=fmt)
        if on_chunk is not None:
            payload['stream'] = True

        try:
            data = json.dumps(payload).encode('utf-8')
            req = urllib.request.Request(
                f'{self.ollama_host}/api/chat',
                data=data,
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            if on_chunk is not None and should_stop is not None:
                result = self._stream_interruptible(data, on_chunk, should_stop)
            else:
                with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                    if on_chunk is None:
                        result = json.loads(resp.read())
                    else:
                        result = _read_stream(resp, on_chunk, self.timeout_seconds)

            message = result.get('message', {})
            content = message.get('content', '').strip()
            tool_calls = message.get('tool_calls', [])

            return {
                'content': content,
                'tool_calls': tool_calls,
                'role': message.get('role', 'assistant'),
                'raw': result,
            }

        except Interrupted as e:
            return {'content': '', 'tool_calls': [], 'role': 'assistant', 'interrupted': e.why,
                    'raw': {'done': True, 'done_reason': 'interrupted', 'sage_interrupted': e.why}}
        except urllib.error.URLError as e:
            self._ollama_available = False
            # an HTTP error carries Ollama's own reason in the body (template raise,
            # tool-call parse failure, ...): surface it, the status code alone hides the cause
            detail = ''
            try:
                detail = e.read().decode('utf-8', errors='replace')[:300] if hasattr(e, 'read') else ''
            except Exception:
                detail = ''
            return {'content': f'[OllamaIRP: Connection error: {e}{" — " + detail if detail else ""}]',
                    'tool_calls': [], 'role': 'assistant', 'raw': {}}
        except Exception as e:
            return {'content': f'[OllamaIRP: Error: {e}]', 'tool_calls': [], 'role': 'assistant', 'raw': {}}

    def _stream_interruptible(self, data: bytes, on_chunk, should_stop) -> Dict[str, Any]:
        """The streamed /api/chat call with should_stop watching its socket from before the request is sent.

        http.client rather than urlopen because the socket must exist, and be watched, before the
        response does (_watch_for_stop). Errors come out as urlopen's would: an HTTP status >= 400 as
        HTTPError, a refused or dropped connection as URLError. A stop raises Interrupted."""
        import http.client
        import urllib.parse
        why = should_stop()
        if why:
            raise Interrupted(str(why))
        u = urllib.parse.urlsplit(self.ollama_host)
        conn_cls = http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection
        conn = conn_cls(u.hostname, u.port, timeout=self.timeout_seconds)
        state: Dict[str, Any] = {}
        stop_watch = None
        url = f'{self.ollama_host}/api/chat'
        sent = False
        try:
            try:
                conn.connect()
                stop_watch = _watch_for_stop(conn.sock, should_stop, state)
                conn.request('POST', (u.path.rstrip('/') or '') + '/api/chat', body=data,
                             headers={'Content-Type': 'application/json'})
                sent = True
                resp = conn.getresponse()
                if resp.status >= 400:
                    raise urllib.error.HTTPError(url, resp.status, resp.reason, resp.headers, resp)
                result = _read_stream(resp, on_chunk, self.timeout_seconds)
            except urllib.error.URLError:
                if state.get('why'):
                    raise Interrupted(state['why'])
                raise
            except Exception as e:
                if state.get('why'):
                    raise Interrupted(state['why'])
                # A refused or dropped connection reads as urlopen's URLError. A read that timed out after
                # the request went out does not (mcnugget on #849): urlopen wraps only h.request() in
                # URLError, so a timeout there (connecting) marks the server unavailable, while one from
                # getresponse() onward was a plain error that left it available (#851 review).
                if (isinstance(e, (OSError, http.client.HTTPException))
                        and not (sent and isinstance(e, TimeoutError))):
                    raise urllib.error.URLError(e)
                raise
            # A stop that landed after the whole reply arrived cuts nothing: the reply is kept, and the
            # turn's own yield point (before its next generate) gives way to the person as it always has.
            return result
        finally:
            if stop_watch is not None:
                stop_watch()
            try:
                conn.close()
            except Exception:
                pass

    def chat_payload(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Dict[str, Any]]] = None,
        fmt: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """The /api/chat body get_chat_response sends for these messages, built in one place.

        The heartbeat's seed-count probe (heartbeat.probe_seed_count, SAGE #582) builds its
        request from this too and changes only num_predict and the truncation flags, so its
        count is of the prompt step 1 will send: same model, template, think, tools, num_ctx.
        """
        num_predict = self.resolve_num_predict()

        payload: Dict[str, Any] = {
            'model': self.model_name,
            'messages': messages,
            'stream': False,
            # Bounded, not `-1`. See OLLAMA_KEEP_ALIVE in sage/irp/adapters/model_adapter.py
            # for the measurement: pinning the model held ~89% of an 8 GiB card that also
            # drives two displays, and cost CBP a 0x116 VIDEO_TDR_ERROR on 2026-09-18.
            # Imported rather than re-spelled so the two call paths cannot drift apart —
            # this one is reached dynamically through llm_pool.py, which is exactly how a
            # second copy survives a fix applied to the first.
            'keep_alive': _keep_alive(),
            'think': self.think,
            'options': {
                'num_predict': num_predict,
                'temperature': self.temperature,
                **({'num_ctx': int(self.num_ctx)} if self.num_ctx else {}),
            },
        }

        if tools:
            payload['tools'] = tools
        if fmt is not None:
            # Ollama structured output: "json" or a JSON schema. The reply's content is then
            # constrained to that shape (the answer turn uses it, heartbeat.answer_turn_json).
            payload['format'] = fmt
        return payload

    def _update_memory(self, prompt: str, response: str):
        """Update conversation memory for context."""
        self.conversation_memory.append({'speaker': 'Human', 'message': prompt})
        self.conversation_memory.append({'speaker': 'SAGE', 'message': response})
        # Keep last N turns (each turn = 2 entries)
        max_entries = self.max_memory_turns * 2
        if len(self.conversation_memory) > max_entries:
            self.conversation_memory = self.conversation_memory[-max_entries:]

    # ----- Full IRP Contract (for orchestrator compatibility) -----

    def init_state(self, x0: Any, task_ctx: Dict[str, Any]) -> IRPState:
        """Initialize refinement state from prompt input."""
        prompt = x0 if isinstance(x0, str) else x0.get('prompt', str(x0))
        return IRPState(
            x={'prompt': prompt, 'response': '', 'memory': list(self.conversation_memory)},
            step_idx=0,
            energy_val=1.0,
            meta={'model': self.model_name, 'task_ctx': task_ctx},
        )

    def step(self, state: IRPState) -> IRPState:
        """Execute one refinement step — generate response from Ollama."""
        prompt = state.x['prompt']
        response = self.get_response(prompt)
        state.x['response'] = response
        state.step_idx += 1
        state.energy_val = self.energy(state)
        return state

    def energy(self, state: IRPState) -> float:
        """
        Compute energy for current state.

        Simple heuristic: energy decreases when we have a non-empty,
        non-error response. Further refinement steps yield diminishing
        returns for single-turn generation.
        """
        response = state.x.get('response', '')
        if not response or response.startswith('[OllamaIRP:'):
            return 1.0  # High energy = not converged
        # After first successful generation, energy is low
        return max(0.1, 1.0 / (1.0 + state.step_idx))

    def project(self, state: IRPState) -> Any:
        """Project state to output space — extract response text."""
        return state.x.get('response', '')

    def halt(self, state: IRPState) -> bool:
        """Check if refinement should stop."""
        # Single-turn generation: halt after first successful response
        response = state.x.get('response', '')
        if response and not response.startswith('[OllamaIRP:'):
            return True
        # Also halt after max iterations
        max_iter = self.config.get('max_iterations', 3)
        return state.step_idx >= max_iter

    # ----- Utility -----

    def list_models(self) -> List[str]:
        """List available models on the Ollama instance."""
        try:
            req = urllib.request.Request(f'{self.ollama_host}/api/tags')
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
                return [m['name'] for m in data.get('models', [])]
        except Exception:
            return []

    def switch_model(self, model_name: str):
        """Switch to a different Ollama model at runtime."""
        self.model_name = model_name
        self._ollama_available = self._check_ollama()


if __name__ == '__main__':
    # Quick self-test
    print("OllamaIRP self-test")
    print("=" * 40)

    irp = OllamaIRP({'model_name': 'gemma3:12b'})

    if irp._ollama_available:
        print(f"\nAvailable models: {irp.list_models()}")

        print(f"\n--- get_response test ---")
        response = irp.get_response("Hello. Who are you? Reply in one sentence.")
        print(f"Response: {response}")

        print(f"\n--- IRP contract test ---")
        state = irp.init_state("What is consciousness?", {})
        print(f"Initial energy: {state.energy_val}")
        state = irp.step(state)
        print(f"After step: energy={state.energy_val}, halt={irp.halt(state)}")
        print(f"Response: {irp.project(state)}")
    else:
        print("Ollama not available. Start with: ollama serve")
