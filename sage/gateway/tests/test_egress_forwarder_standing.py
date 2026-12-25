"""The drain's standing as this machine's mesh forwarder (hestia #1857), end to end.

The real `drain_once`, over its real MCP client and real `_forward` subprocess, against a stub
daemon on loopback and a stub hub-notify. Only the two far ends are fake. The payloads copy the
shapes hestia #1857 returns; hestia's own `egress_drain_forwarder_test.py` covers the shell drain
against the same three."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway import egress_drain as ed  # noqa: E402

CARRIER = "83810b44-0000-4000-8000-000000000002"
WARNING = ('No mesh forwarder is designated on this machine, so any member may list and settle other '
           'members\' outgoing mail. Name this machine\'s forwarder in "mesh_forwarders".')
REFUSAL = {"code": "hestia.egress_forwarder_undesignated",
           "message": 'no mesh forwarder is designated; name it in "mesh_forwarders"', "data": {}}
ROW = {"id": 7, "dest_peer": "thor", "dest_peer_lct": None, "forward_on": "thor", "forward_on_is_lct": False,
       "to_member": "claude-code", "from_plugin": "claude-code", "kind": "coordination",
       "pointer_uri": "shared-context/forum/x.md", "attempts": 0, "last_error": None, "transport": None}


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A machine with a seat identity, a hub-notify that records its calls, and a daemon."""
    identity = tmp_path / "seat-identity"
    identity.write_text(f"MY_LCT={CARRIER}\n")
    sent = tmp_path / "sent"
    notify = tmp_path / "hub-notify"
    notify.write_text(f'#!/usr/bin/env bash\necho "$@" >> "{sent}"\n'
                      f'echo "[hub-notify] -> $1 ({CARRIER}) kind=$2 ledger=41"\n')
    notify.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HUB_MESH_ENV", str(identity))
    monkeypatch.setattr(ed, "HUB_NOTIFY", str(notify))

    class Daemon(BaseHTTPRequestHandler):
        listing, marks = {}, []

        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            params, out = body.get("params") or {}, {}
            if params.get("name") == "hestia_connect":
                out = {"sessionId": "s-1"}
            elif params.get("name") == "hestia_egress_pending":
                args = params["arguments"]
                assert args["session_id"] == "s-1"
                if "mark_forwarded" in args or "mark_failed" in args:
                    Daemon.marks.append(args)
                    out = {"marked": args.get("mark_forwarded"), "witnessed": True}
                else:
                    out = Daemon.listing
            raw = json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": {
                "content": [{"type": "text", "text": json.dumps(out)}]}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = HTTPServer(("127.0.0.1", 0), Daemon)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def drain(listing):
        Daemon.listing, Daemon.marks = listing, []
        result = ed.drain_once(plugin_id="cbp-being", log=lambda *_: None,
                               endpoint=f"http://127.0.0.1:{server.server_port}/mcp")
        return result, sent.read_text().splitlines() if sent.exists() else [], Daemon.marks

    yield drain
    server.shutdown()
    server.server_close()


def listing(**extra):
    return {"pending": [ROW], "total": 1, "scope": "all", "drain_contract": {}, **extra}


def test_undesignated_the_mail_goes_and_the_operator_is_told(host, capsys):
    r, sent, marks = host(listing(forwarder_warning=WARNING))
    assert r["forwarded"] == 1 and r["error"] is None, r
    assert sent == ["thor coordination shared-context/forum/x.md"]
    assert [m["mark_forwarded"] for m in marks] == [7] and marks[0]["carrier_lct"] == CARRIER
    assert r["forwarder_warning"] == WARNING, "the beat record keeps it"
    assert "mesh_forwarders" in capsys.readouterr().err, "and it is said even with a silent log"


def test_undesignated_with_nothing_to_send_still_warns(host, capsys):
    r, sent, _ = host({"pending": [], "total": 0, "forwarder_warning": WARNING})
    assert r["empty"] and not sent
    assert r["forwarder_warning"] == WARNING and "mesh_forwarders" in capsys.readouterr().err


def test_refused_nothing_is_sent_and_it_is_not_an_empty_queue(host):
    r, sent, marks = host({"_hestia_error": REFUSAL})
    assert not sent and not marks
    assert r["error"]["code"] == REFUSAL["code"] and r["empty"] is False
    assert "mesh_forwarders" in r["error"]["message"], "the record names the setting to fix"
    assert r["forwarder_warning"] is None


def test_designated_the_mail_goes_without_a_warning(host, capsys):
    r, sent, marks = host(listing())
    assert r["forwarded"] == 1 and len(sent) == 1 and len(marks) == 1
    assert r["forwarder_warning"] is None and capsys.readouterr().err == ""
