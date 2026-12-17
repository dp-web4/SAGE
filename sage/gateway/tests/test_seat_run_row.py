"""Readiness asks whether the being's own files can be run outside the sandbox at all (thor-being 2026-12-05).

Its first request_run was allowed by law and came back "no seat conversation is configured on this instance", with
every readiness row ok. Two halves, asked the way the act goes: the dispatcher hands the file to
conversations.seat_conversation (the row uses the same function), and the seat runs it through the account's
runner socket (seat_run_requests.seat_route refuses when none listens).
"""
import ast
import inspect
import json
import os
import shutil
import socket
import tempfile
from pathlib import Path

import pytest

from sage.gateway import conversations as conv
from sage.gateway import entity_units as eu
from sage.gateway import hestia_dispatch

ME = "thor-being"


@pytest.fixture
def lay():
    # short, because an AF_UNIX path is limited to ~108 bytes
    home = Path(tempfile.mkdtemp(prefix="sr"))
    inst = home / "instance"
    (inst / "conversations").mkdir(parents=True)
    (home / ".local" / "state" / "sage").mkdir(parents=True)
    yield {"instance": str(inst), "member": ME, "home": str(home), "uid": os.getuid(), "seat_uids": [os.getuid()]}
    shutil.rmtree(home, ignore_errors=True)


def meta(lay, cid, **extra):
    m = {"id": cid, "title": cid, "participants": ["thor-claude", ME], "writable_by": ["thor-claude", ME], **extra}
    (Path(lay["instance"]) / "conversations" / f"{cid}.meta.json").write_text(json.dumps(m))


def rows(lay):
    out = {}
    for r in eu.seat_run_rows(lay):
        out.setdefault(r["what"], r)
    return out


def sock_path(lay):
    return os.path.join(lay["home"], ".local", "state", "sage", "seat-run.sock")


def bound(lay, listening):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(sock_path(lay))
    os.chmod(sock_path(lay), 0o660)
    if listening:
        s.listen(4)
    return s


def test_no_notify_map_is_the_named_block_request_run_hit(lay):
    """thor-being's 12-04 state: a conversation with the seat, and no one named to wake."""
    meta(lay, "thor-claude")
    r = rows(lay)[eu.SEAT_CONV_ROW]
    assert not r["ok"] and not r.get("unknown")
    assert "no seat conversation is configured" in r["why"] and "notify" in r["fix"]


def test_a_notify_map_on_a_conversation_with_it_passes(lay):
    meta(lay, "thor-claude", notify={"thor-claude": "claude-code"})
    r = rows(lay)[eu.SEAT_CONV_ROW]
    assert r["ok"] and r["where"].endswith("/thor-claude")


def test_a_notify_map_on_a_conversation_without_it_does_not(lay):
    m = {"id": "other", "title": "x", "participants": ["thor-claude", "dp"], "writable_by": ["dp"],
         "notify": {"thor-claude": "claude-code"}}
    (Path(lay["instance"]) / "conversations" / "other.meta.json").write_text(json.dumps(m))
    assert not rows(lay)[eu.SEAT_CONV_ROW]["ok"]


def test_unreadable_conversations_are_unknown_not_a_pass_or_a_block(lay, monkeypatch):
    def denied(instance, member):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(conv, "seat_conversation", denied)
    r = rows(lay)[eu.SEAT_CONV_ROW]
    assert r["ok"] and r["unknown"] and "cannot be read" in r["why"]


def test_a_listening_runner_passes_and_its_absence_blocks(lay):
    assert not rows(lay)[eu.SEAT_RUNNER_ROW]["ok"]                      # nothing at the path
    s = bound(lay, listening=True)
    try:
        assert rows(lay)[eu.SEAT_RUNNER_ROW]["ok"]
    finally:
        s.close()


def test_a_bound_but_not_listening_socket_blocks(lay):
    """NOVA on #941: the earlier fixture only bound, and the row said ok."""
    s = bound(lay, listening=False)
    try:
        r = rows(lay)[eu.SEAT_RUNNER_ROW]
        assert not r["ok"] and "nothing accepts a connection" in r["why"]
    finally:
        s.close()


def test_a_stale_socket_left_by_a_dead_runner_blocks(lay):
    bound(lay, listening=True).close()                                  # the file stays, nobody listens
    assert os.path.exists(sock_path(lay))
    r = rows(lay)[eu.SEAT_RUNNER_ROW]
    assert not r["ok"] and "stale" in r["why"]


def test_the_liveness_connect_runs_nothing_on_the_real_runner(lay, monkeypatch):
    """entity_runner.serve, given the check's empty connection, answers "not a request" and never calls handle."""
    import threading
    from sage.gateway import entity_runner as er
    monkeypatch.setattr(er, "handle", lambda *a, **k: pytest.fail("the liveness check made the runner run something"))
    t = threading.Thread(target=er.serve, args=(sock_path(lay), lay["instance"], [os.getuid()]), kwargs={"once": True},
                         daemon=True)
    t.start()
    for _ in range(200):
        if os.path.exists(sock_path(lay)):
            break
        import time
        time.sleep(0.01)
    assert rows(lay)[eu.SEAT_RUNNER_ROW]["ok"]
    t.join(5)
    assert not t.is_alive(), "serve(once=True) should have answered the one empty connection and returned"


def test_a_plain_file_at_the_runner_path_is_not_a_runner(lay):
    p = Path(lay["home"]) / ".local" / "state" / "sage" / "seat-run.sock"
    p.write_text("")
    os.chmod(p, 0o660)
    r = rows(lay)[eu.SEAT_RUNNER_ROW]
    assert not r["ok"] and "not a socket" in r["why"]


def test_no_seat_uid_names_no_one_to_run_it(lay):
    r = rows({**lay, "seat_uids": []})[eu.SEAT_RUNNER_ROW]
    assert not r["ok"] and "--seat-uid" in r["why"]


def test_the_dispatcher_and_the_row_use_one_definition():
    """request_run picks its seat with conversations.seat_conversation, the function the row asks."""
    src = inspect.getsource(hestia_dispatch)
    calls = [n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)
             and ast.unparse(n.func) == "conv.seat_conversation"]
    assert calls, "request_run no longer selects its seat with conversations.seat_conversation"
    assert "seat_conversation" in inspect.getsource(eu.seat_run_rows)
