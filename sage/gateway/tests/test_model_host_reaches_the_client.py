"""The server a being's unit names (OLLAMA_HOST) is the one its governed turn calls (Thor, 2026-12-03).

The units wrote OLLAMA_HOST from --model-url and nothing read it: every request went to localhost:11434.
"""
from __future__ import annotations

import json

import pytest

from sage.gateway import governed_turn as gt
from sage.irp.plugins import ollama_irp


@pytest.mark.parametrize("env, want", [
    (None, "http://localhost:11434"),
    ("", "http://localhost:11434"),
    ("http://127.0.0.1:11435", "http://127.0.0.1:11435"),
    ("http://127.0.0.1:11435/", "http://127.0.0.1:11435"),
    ("127.0.0.1:11435", "http://127.0.0.1:11435"),
    ("0.0.0.0", "http://0.0.0.0:11434"),
    ("https://models.example", "https://models.example:11434"),
    ("http://[::1]:11435", "http://[::1]:11435"),
    ("[::1]", "http://[::1]:11434"),
])
def test_the_host_is_the_environments_or_the_default(monkeypatch, env, want):
    if env is None:
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_HOST", env)
    assert gt.model_host() == want
    assert gt.model_host("http://given:1") == "http://given:1"          # an explicit host wins


class _Reply:
    def __init__(self, body):
        self._b = json.dumps(body).encode()

    def read(self, *a):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _record(monkeypatch):
    seen = []

    def fake(req, *a, **k):
        url = req if isinstance(req, str) else req.full_url
        seen.append(url)
        if url.endswith("/api/show"):
            return _Reply({"capabilities": ["completion", "tools"]})
        if url.endswith("/api/tags"):
            return _Reply({"models": [{"name": "some-model:4b"}]})
        return _Reply({"message": {"role": "assistant", "content": "ok"}, "done": True})
    monkeypatch.setattr(ollama_irp.urllib.request, "urlopen", fake)
    return seen


@pytest.mark.parametrize("env, want", [(None, "http://localhost:11434"),
                                       ("http://127.0.0.1:11435", "http://127.0.0.1:11435")])
def test_build_client_sends_every_request_to_that_host(tmp_path, monkeypatch, env, want):
    if env is None:
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_HOST", env)
    seen = _record(monkeypatch)
    (tmp_path / "identity.json").write_text(json.dumps({"lct": "lct:widget", "name": "widget"}))
    client, llm = gt.build_client("widget-being", tmp_path, "some-model:4b", str(tmp_path), None, "session-1",
                                  0.4, 300, gate_only=True)
    assert client._dispatcher is None and llm.ollama_host == want
    llm.get_chat_response([{"role": "user", "content": "hi"}])
    llm.list_models()
    kinds = {u.rsplit("/api/", 1)[-1] for u in seen}
    assert {"show", "tags", "chat"} <= kinds, seen          # the think probe, the health check, the turn
    assert all(u.startswith(want + "/") for u in seen), seen
