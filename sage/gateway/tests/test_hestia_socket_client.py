"""The gate client reaches hestia over its unix socket when HESTIA_SOCKET names one (SAGE #834).

A small HTTP server on a unix socket stands in for hestia. It answers each request with the uid the kernel
reports for the caller, which is the thing the socket exists to carry.
"""
import http.server
import json
import os
import socket
import socketserver
import struct
import threading

import pytest

from sage.gateway import hestia_witness as hw

pytestmark = pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="SO_PEERCRED is Linux's")


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        cred = self.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", cred)
        out = json.dumps({"jsonrpc": "2.0", "id": body.get("id"),
                          "result": {"structuredContent": {"peer_uid": uid, "path": self.path,
                                                           "method": body.get("method")}}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("mcp-session-id", "sess-1")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def address_string(self):
        return "unix"

    def log_message(self, *a):
        pass


@pytest.fixture
def hestia_socket(tmp_path):
    path = str(tmp_path / "h.sock")
    srv = socketserver.UnixStreamServer(path, _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield path
    srv.shutdown()
    srv.server_close()


def test_with_the_socket_named_hestias_calls_go_through_it_and_carry_the_callers_uid(hestia_socket, monkeypatch):
    monkeypatch.setenv("HESTIA_SOCKET", hestia_socket)
    c = hw._Mcp(hw._ENDPOINT, "widget-being")
    c.init()
    got = hw._unwrap(c.call("hestia_connect", {"plugin_id": "widget-being"}))
    assert got == {"peer_uid": os.getuid(), "path": "/mcp", "method": "tools/call"}
    assert c.sid == "sess-1" and c.socket_path == hestia_socket and "unix socket" in c.where


def test_a_named_socket_that_cannot_be_reached_fails_and_never_falls_back_to_tcp(tmp_path, monkeypatch):
    gone = str(tmp_path / "absent.sock")
    monkeypatch.setenv("HESTIA_SOCKET", gone)
    tcp = []
    monkeypatch.setattr(hw.urllib.request, "urlopen", lambda *a, **k: tcp.append(a))
    c = hw._Mcp(hw._ENDPOINT, "widget-being")
    with pytest.raises(RuntimeError) as e:
        c.init()
    assert gone in str(e.value) and "unix socket" in str(e.value) and "widget-being" in str(e.value)
    assert not tcp
    assert hw.make_hestia_witness_fn("widget-being")("did a thing") is None      # the witness stays fail-safe


def test_only_hestias_endpoint_is_rerouted(hestia_socket, monkeypatch):
    monkeypatch.setenv("HESTIA_SOCKET", hestia_socket)
    membot = hw._Mcp("http://127.0.0.1:1/mcp", "widget-being")        # the memory server keeps its own endpoint
    assert membot.socket_path == "" and membot._opener is None and membot.where == "http://127.0.0.1:1/mcp"
    with pytest.raises(RuntimeError, match="unreachable at http://127.0.0.1:1/mcp"):
        membot.init()


def test_without_the_variable_nothing_changes(monkeypatch):
    monkeypatch.delenv("HESTIA_SOCKET", raising=False)
    c = hw._Mcp(hw._ENDPOINT, "widget-being")
    assert c.socket_path == "" and c._opener is None and c.where == hw._ENDPOINT
    monkeypatch.setenv("HESTIA_SOCKET", "   ")
    assert hw._Mcp(hw._ENDPOINT, "widget-being")._opener is None


def test_a_proxy_in_the_environment_does_not_change_what_the_socket_receives(hestia_socket, monkeypatch):
    """legion on #877: with http_proxy set, the default opener sent the request in proxy form."""
    monkeypatch.setenv("HESTIA_SOCKET", hestia_socket)
    monkeypatch.setenv("http_proxy", "http://proxy.invalid:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    c = hw._Mcp(hw._ENDPOINT, "widget-being")
    assert hw._unwrap(c.call("hestia_connect", {}))["path"] == "/mcp"


def test_the_beats_service_line_probes_the_socket_it_uses(hestia_socket, tmp_path):
    from sage.gateway.heartbeat import measure_service
    up = measure_service("governance daemon (hestia)", "unix:" + hestia_socket)
    assert f"(unix socket {hestia_socket}): reachable" in up
    gone = measure_service("governance daemon (hestia)", "unix:" + str(tmp_path / "absent.sock"))
    assert "NOT reachable" in gone and "absent.sock" in gone
    assert "(127.0.0.1:1): NOT reachable" in measure_service("x", "http://127.0.0.1:1/mcp")      # TCP as before
