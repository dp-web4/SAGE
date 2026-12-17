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
    ("  ", "http://localhost:11434"),
    ("http://127.0.0.1:11435", "http://127.0.0.1:11435"),
    ("http://127.0.0.1:11435/", "http://127.0.0.1:11435"),
    ("127.0.0.1:11435", "http://127.0.0.1:11435"),
    ("0.0.0.0", "http://0.0.0.0:11434"),
    ("models.example", "http://models.example:11434"),
    ("models.example/ollama/", "http://models.example:11434/ollama"),
    ("http://models.example", "http://models.example:80"),
    ("https://models.example", "https://models.example:443"),
    ("https://models.example/ollama/", "https://models.example:443/ollama"),
    ("https://models.example:8443/tenant:one/ollama/", "https://models.example:8443/tenant:one/ollama"),
    ("http://[::1]:11435", "http://[::1]:11435"),
    ("http://[::1]", "http://[::1]:80"),
    ("[::1]", "http://[::1]:11434"),
    ("::1", "http://[::1]:11434"),
    ("http://::1", "http://[::1]:80"),
    ("[2001:db8::1]:11435/ollama", "http://[2001:db8::1]:11435/ollama"),
    ("https://[2001:db8::1]/ollama", "https://[2001:db8::1]:443/ollama"),
    ("http://models.example:0", "http://models.example:0"),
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


@pytest.mark.parametrize("env, want", [
    (None, "http://localhost:11434"),
    ("http://127.0.0.1:11435", "http://127.0.0.1:11435"),
    ("http://models.example", "http://models.example:80"),
    ("https://models.example", "https://models.example:443"),
    ("https://models.example/ollama/", "https://models.example:443/ollama"),
    ("https://models.example:8443/tenant:one/ollama/", "https://models.example:8443/tenant:one/ollama"),
    ("models.example/ollama", "http://models.example:11434/ollama"),
    ("[2001:db8::1]/ollama", "http://[2001:db8::1]:11434/ollama"),
    ("::1", "http://[::1]:11434"),
])
def test_build_client_sends_every_request_to_that_host(tmp_path, monkeypatch, env, want):
    if env is None:
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_HOST", env)
    seen = _record(monkeypatch)
    (tmp_path / "identity.json").write_text(json.dumps({"lct": "lct:widget", "name": "widget"}))
    client, llm = gt.build_client("widget-being", tmp_path, "some-model:4b", str(tmp_path), None, "session-1",
                                  0.4, 300, gate_only=True)
    assert client._dispatcher is None
    llm.get_chat_response([{"role": "user", "content": "hi"}])
    llm.list_models()
    # Assert the transport's complete URLs: a correct-looking authority is not enough
    # if normalization moved the port into the path or dropped a reverse-proxy prefix.
    assert set(seen) == {f"{want}/api/{kind}" for kind in ("show", "tags", "chat")}, seen
    assert llm.ollama_host == want
