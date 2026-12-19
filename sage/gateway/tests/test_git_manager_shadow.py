"""git-manager M2: the being's pushes are asked about, in shadow, BEFORE they happen.

The manager (hestia tools/git_manager.py) answers what it would do with a push; in M2 it publishes
nothing, and the being's verbs push as they always have. What is pinned here:

  * the ask comes BEFORE the push (afterwards every commit is on the remote and the manager can only
    ever answer nothing_to_publish), with a bundle the manager can actually read;
  * the answer reaches the verb's result as one line the being can read, and the local journal in full;
  * the shadow is never in the way: unconfigured it does nothing, and an absent or silent manager
    still lets the verb succeed, saying it was not asked.
"""
import hashlib
import json
import os
import socket
import subprocess
import threading
import time

import pytest

from sage.gateway import git_manager_shadow as gms
from sage.gateway.being_gate_client import BeingIntent
from sage.gateway.tests.test_a_being_can_propose import _disp, _fake_gh, _repo


class FakeManager:
    """Reads one request per connection (header line + bundle) and answers `answer`. Records the header,
    the bundle's bytes, and whether the branch was already on origin when the question arrived."""

    def __init__(self, path, origin, answer=None, hang=False, checkout=None, worktree=None):
        self.path, self.origin, self.hang = str(path), str(origin), hang
        self.answer = answer or {"ok": False, "code": "unattributed", "predicate": "attributed",
                                 "reason": "commit abc has no Seat: or Being: trailer naming legion-being",
                                 "to_satisfy": "a trailer naming the caller"}
        # a checkout's answer, and the bundle bytes that follow it when it serves one (hestia #1862)
        self.checkout = checkout or ({"ok": False, "code": "law_denied", "predicate": "law",
                                      "reason": "the law does not let legion-being check out main"}, b"")
        self.worktree = worktree
        self.asked, self.checkouts = [], []
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(4)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with conn, conn.makefile("rb") as f:   # the file holds the fd open too: close both
                header = json.loads(f.readline())
                if header["verb"] == "checkout":
                    fetched = bool(self.worktree) and os.path.exists(os.path.join(self.worktree, ".git",
                                                                                  "FETCH_HEAD"))
                    self.checkouts.append({"header": header, "fetched_when_asked": fetched})
                    if self.hang:
                        time.sleep(30)
                        continue
                    answer, data = self.checkout
                    conn.sendall((json.dumps(answer) + "\n").encode() + data)
                    continue
                bundle = f.read(header["bundle_bytes"])
                branches = subprocess.run(["git", "-C", self.origin, "branch", "--list", header["branch"]],
                                          capture_output=True, text=True).stdout.strip()
                self.asked.append({"header": header, "bundle": bundle, "on_origin_when_asked": bool(branches)})
                if self.hang:
                    time.sleep(30)
                    continue
                conn.sendall((json.dumps(self.answer) + "\n").encode())

    def close(self):
        self.srv.close()


def _open(tmp_path, monkeypatch, socket_path=None):
    monkeypatch.setenv("SAGE_PR_BASE", "main")
    origin, wt, g = _repo(tmp_path)
    g("push", "-q", "origin", "HEAD:main")
    _fake_gh(tmp_path, monkeypatch)
    if socket_path:
        monkeypatch.setenv(gms.SOCKET_ENV, str(socket_path))
    (wt / "change.py").write_text("x = 1\n")
    d = _disp(tmp_path, wt)
    env = d._do_pr_open(BeingIntent("pr_open", {"slug": "shadowed", "title": "a change to ask about",
                                                "body": "VERIFIED: nothing yet."}))
    return origin, wt, g, d, env


def test_pr_open_asks_before_it_pushes_and_the_answer_reaches_the_being(tmp_path, monkeypatch):
    sock = tmp_path / "gm.sock"
    origin = tmp_path / "origin.git"
    mgr = FakeManager(sock, origin)
    try:
        origin, wt, g, d, env = _open(tmp_path, monkeypatch, sock)
    finally:
        mgr.close()
    assert env.ok, env.error
    assert len(mgr.asked) == 1, mgr.asked
    q = mgr.asked[0]
    assert q["header"]["verb"] == "push" and q["header"]["repo"] == "SAGE", q["header"]
    assert q["header"]["branch"] == "legion-being/shadowed" and q["header"]["force"] is False
    assert q["on_origin_when_asked"] is False, "asked after the push: the answer would be nothing_to_publish"
    # the bundle is real: a copy of the base can verify it and sees the being's commit as its head
    probe = tmp_path / "probe.bundle"
    probe.write_bytes(q["bundle"])
    v = subprocess.run(["git", "-C", str(wt), "bundle", "verify", str(probe)], capture_output=True, text=True)
    assert v.returncode == 0, v.stderr
    head = g("rev-parse", "HEAD").stdout.strip()
    assert head in subprocess.run(["git", "bundle", "list-heads", str(probe)],
                                  capture_output=True, text=True).stdout
    line = env.result["git_manager"]
    assert line.startswith("would refuse: unattributed [attributed]"), line
    assert "to satisfy: a trailer naming the caller" in line and len(line) < 400, line
    rec = [json.loads(x) for x in (tmp_path / "home" / gms.JOURNAL).read_text().splitlines()]
    assert rec[-1]["answer"]["code"] == "unattributed" and rec[-1]["verb"] == "pr_open", rec
    assert rec[-1]["base"] == "origin/main", rec


def test_a_would_publish_answer_says_nothing_was_published(tmp_path, monkeypatch):
    sock = tmp_path / "gm.sock"
    mgr = FakeManager(sock, tmp_path / "origin.git", answer={"ok": True, "published": False})
    try:
        _, _, _, _, env = _open(tmp_path, monkeypatch, sock)
    finally:
        mgr.close()
    assert env.ok and env.result["git_manager"] == "would publish (advisory: the manager published nothing)"


def test_unconfigured_the_shadow_does_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv(gms.SOCKET_ENV, raising=False)
    _, _, _, _, env = _open(tmp_path, monkeypatch)
    assert env.ok, env.error
    assert "git_manager" not in env.result
    assert not (tmp_path / "home" / gms.JOURNAL).exists()


def test_an_absent_manager_never_fails_the_verb(tmp_path, monkeypatch):
    origin, _, _, _, env = _open(tmp_path, monkeypatch, tmp_path / "nobody-home.sock")
    assert env.ok, env.error
    assert env.result["git_manager"].startswith("not asked:"), env.result
    assert "legion-being/shadowed" in subprocess.run(["git", "-C", str(origin), "branch"],
                                                      capture_output=True, text=True).stdout, "it still pushed"


def test_a_silent_manager_is_bounded_by_the_timeout(tmp_path, monkeypatch):
    monkeypatch.setenv(gms.TIMEOUT_ENV, "5")
    sock = tmp_path / "gm.sock"
    mgr = FakeManager(sock, tmp_path / "origin.git", hang=True)
    started = time.monotonic()
    try:
        _, _, _, _, env = _open(tmp_path, monkeypatch, sock)
    finally:
        mgr.close()
    assert env.ok, env.error
    assert time.monotonic() - started < 25, "the shadow held the verb past its timeout"
    assert env.result["git_manager"].startswith("not asked: TimeoutError") or \
        env.result["git_manager"].startswith("not asked: timeout"), env.result


def test_pr_amend_asks_about_the_new_commit_against_the_branch_already_pushed(tmp_path, monkeypatch):
    sock = tmp_path / "gm.sock"
    mgr = FakeManager(sock, tmp_path / "origin.git", answer={"ok": True})
    try:
        origin, wt, g, d, env = _open(tmp_path, monkeypatch, sock)
        assert env.ok, env.error
        first = g("rev-parse", "HEAD").stdout.strip()
        (wt / "change.py").write_text("x = 2\n")
        env2 = d._do_pr_amend(BeingIntent("pr_amend", {"title": "the review asked for two",
                                                       "message": "x is 2 now"}))
    finally:
        mgr.close()
    assert env2.ok, env2.error
    assert env2.result["git_manager"].startswith("would publish"), env2.result
    q = mgr.asked[-1]
    assert q["header"]["branch"] == "legion-being/shadowed" and q["on_origin_when_asked"] is True
    probe = tmp_path / "amend.bundle"
    probe.write_bytes(q["bundle"])
    v = subprocess.run(["git", "bundle", "verify", str(probe)], cwd=str(wt), capture_output=True, text=True)
    assert v.returncode == 0 and first in (v.stdout + v.stderr), "the bundle carries only the new commit"
    rec = [json.loads(x) for x in (tmp_path / "home" / gms.JOURNAL).read_text().splitlines()]
    assert rec[-1]["verb"] == "pr_amend" and rec[-1]["base"] == "origin/legion-being/shadowed", rec


def _slow_git(tmp_path, seconds):
    """A `git` on PATH that sleeps before `git bundle` (packaging that is slow) and is the real git otherwise."""
    import shutil
    real = shutil.which("git")
    bindir = tmp_path / "slowbin"
    bindir.mkdir()
    (bindir / "git").write_text(f'#!/bin/sh\n[ "$1" = bundle ] && sleep {seconds}\nexec {real} "$@"\n')
    (bindir / "git").chmod(0o755)
    return {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}"}


def _committed(tmp_path):
    _, wt, g = _repo(tmp_path)
    (wt / "change.py").write_text("x = 1\n")
    g("add", "-A")
    g("commit", "-q", "-m", "a change")
    return wt


def test_slow_packaging_spends_the_one_budget_and_stops_the_shadow(tmp_path, monkeypatch):
    """NOVA, SAGE #973 @74dea3f4: packaging had its own fixed 120 s, so a 5 s budget could hold the verb for two
    minutes before the manager wait even began. Packaging now draws on the same deadline, and its whole process
    group is killed when it runs out."""
    monkeypatch.setenv(gms.TIMEOUT_ENV, "5")
    sock = tmp_path / "gm.sock"
    mgr = FakeManager(sock, tmp_path / "origin.git", answer={"ok": True})
    monkeypatch.setenv(gms.SOCKET_ENV, str(sock))
    try:
        wt = _committed(tmp_path)
        started = time.monotonic()
        out = gms.ask(str(wt), "legion-being/work", "origin/legion/some-integration-target", "pr_open",
                      memory_root=str(tmp_path), env=_slow_git(tmp_path, 60))
        spent = time.monotonic() - started
    finally:
        mgr.close()
    assert spent < 8, f"the shadow held the verb {spent:.1f} s on a 5 s budget"
    assert out["asked"] is False and mgr.asked == [], out
    assert out["summary"].startswith("not asked: timeout") and "packaging" in out["summary"], out["summary"]


def test_packaging_and_the_manager_wait_share_one_deadline(tmp_path, monkeypatch):
    """3 s of packaging then a silent manager, on a 5 s budget: the ask ends near 5 s, not 3 + 5."""
    monkeypatch.setenv(gms.TIMEOUT_ENV, "5")
    sock = tmp_path / "gm.sock"
    mgr = FakeManager(sock, tmp_path / "origin.git", hang=True)
    monkeypatch.setenv(gms.SOCKET_ENV, str(sock))
    try:
        wt = _committed(tmp_path)
        started = time.monotonic()
        out = gms.ask(str(wt), "legion-being/work", "origin/legion/some-integration-target", "pr_open",
                      memory_root=str(tmp_path), env=_slow_git(tmp_path, 3))
        spent = time.monotonic() - started
    finally:
        mgr.close()
    assert len(mgr.asked) == 1, "packaging fit in the budget, so the manager was asked"
    assert spent < 6.5, f"packaging and the wait each got a budget of their own: {spent:.1f} s"
    assert out["summary"].startswith("not asked: timeout") and "waiting" in out["summary"], out["summary"]


# ── fetches: the manager's `checkout`, asked in shadow (hestia #1862) ───────────────────────────────────────
def test_pr_open_asks_about_its_fetch_before_it_fetches_and_the_refusal_reaches_the_being(tmp_path, monkeypatch):
    sock = tmp_path / "gm.sock"
    mgr = FakeManager(sock, tmp_path / "origin.git", answer={"ok": True}, worktree=str(tmp_path / "wt"))
    try:
        origin, wt, g, d, env = _open(tmp_path, monkeypatch, sock)
    finally:
        mgr.close()
    assert env.ok, env.error
    assert len(mgr.checkouts) == 1 and len(mgr.asked) == 1, (mgr.checkouts, mgr.asked)
    q = mgr.checkouts[0]
    assert q["header"]["ref"] == "main" and q["header"]["repo"] == "SAGE" and q["header"]["bundle_bytes"] == 0
    assert q["fetched_when_asked"] is False, "asked after the fetch: the answer would always be up to date"
    haves = q["header"]["haves"]
    assert haves and all(len(h) == 40 and int(h, 16) >= 0 for h in haves), haves
    line = env.result["git_manager_fetch"]
    assert line.startswith("would refuse: law_denied [law]") and len(line) < 400, line
    assert env.result["git_manager"] == "would publish (advisory: the manager published nothing)"
    rec = [json.loads(x) for x in (tmp_path / "home" / gms.JOURNAL).read_text().splitlines()]
    fetch = [r for r in rec if r.get("kind") == "checkout"]
    assert len(fetch) == 1 and fetch[0]["verb"] == "pr_open" and fetch[0]["ref"] == "main", rec
    assert fetch[0]["answer"]["code"] == "law_denied" and fetch[0]["haves"] == len(haves), fetch


def test_a_served_checkout_is_counted_and_dropped_never_taken(tmp_path, monkeypatch):
    blob = os.urandom(300_000)       # many reads past the answer line: every one of them must be drained
    served = ({"ok": True, "up_to_date": False, "commits": 3, "bundle_bytes": len(blob),
               "bundle_sha256": hashlib.sha256(blob).hexdigest(), "head": "a" * 40}, blob)
    sock = tmp_path / "gm.sock"
    mgr = FakeManager(sock, tmp_path / "origin.git", answer={"ok": True}, checkout=served,
                      worktree=str(tmp_path / "wt"))
    try:
        origin, wt, g, d, env = _open(tmp_path, monkeypatch, sock)
    finally:
        mgr.close()
    assert env.ok, env.error
    assert env.result["git_manager_fetch"] == \
        f"would serve 3 commit(s), {len(blob)} bytes (advisory: the fetch still went to origin)", env.result
    rec = [json.loads(x) for x in (tmp_path / "home" / gms.JOURNAL).read_text().splitlines()]
    fetch = [r for r in rec if r.get("kind") == "checkout"][0]
    assert fetch["answer"]["received_bytes"] == len(blob), fetch      # drained, all of it, and counted
    assert fetch["answer"]["delivery"] == "complete", fetch
    assert g("for-each-ref", "refs/remotes/git-manager").stdout == "", "a shadow takes nothing"
    up = gms.summarize({"asked": True, "kind": "checkout", "answer": {"ok": True, "up_to_date": True}})
    assert up == "would answer: already up to date (advisory: the fetch still went to origin)"


def test_pr_sync_asks_about_its_fetch_too(tmp_path, monkeypatch):
    from sage.gateway.tests.test_pr_sync import BASE, _disp as _sync_disp, _setup, _sync
    origin, seat, wt = _setup(tmp_path)
    sock = tmp_path / "gm.sock"
    mgr = FakeManager(sock, origin, answer={"ok": True}, worktree=str(wt))
    monkeypatch.setenv(gms.SOCKET_ENV, str(sock))
    try:
        env = _sync(_sync_disp(tmp_path, wt), op="start")
    finally:
        mgr.close()
    assert env.ok and env.result["state"] == "up_to_date", (env.error, env.result)
    assert [c["header"]["ref"] for c in mgr.checkouts] == [BASE], mgr.checkouts
    assert env.result["git_manager_fetch"].startswith("would refuse: law_denied"), env.result


def test_unconfigured_a_fetch_is_not_asked_about(tmp_path, monkeypatch):
    monkeypatch.delenv(gms.SOCKET_ENV, raising=False)
    assert gms.ask_checkout(str(tmp_path), "main", "pr_open") is None
    _, _, _, _, env = _open(tmp_path, monkeypatch)
    assert env.ok and "git_manager_fetch" not in env.result, env.result


class _ScriptedSocket:
    """Stands in for the unix socket: what the manager 'sends' is a script of byte chunks, an exception
    (a reset mid-stream), and then EOF. Exercises the exact reader, as NOVA's control did (SAGE #1007)."""
    script: list = []

    def __init__(self, *a):
        self.feed = list(type(self).script)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def settimeout(self, t):
        pass

    def connect(self, path):
        pass

    def sendall(self, b):
        pass

    def shutdown(self, how):
        pass

    def recv(self, n):
        if not self.feed:
            return b""
        x = self.feed.pop(0)
        if isinstance(x, BaseException):
            raise x
        return x


BLOB = b"PACK" * 25          # 100 bytes


def _served(**over):
    a = {"ok": True, "up_to_date": False, "commits": 1, "bundle_bytes": len(BLOB),
         "bundle_sha256": hashlib.sha256(BLOB).hexdigest()}
    return (json.dumps({**a, **over}) + "\n").encode()


@pytest.mark.parametrize("name,script,delivery", [
    ("whole", [_served(), BLOB[:40], BLOB[40:]], "complete"),
    ("truncated", [_served(), BLOB[:3]], "short"),                          # NOVA's control: 3 of 100, then EOF
    ("extra", [_served(), BLOB + b"junk"], "extra"),
    ("reset after header", [_served(), ConnectionResetError()], "reset"),
    ("reset mid-bundle", [_served(), BLOB[:50], ConnectionResetError()], "reset"),
    ("reset after all bytes", [_served(), BLOB, ConnectionResetError()], "reset"),
    ("wrong bytes", [_served(), b"x" * len(BLOB)], "sha256_mismatch"),
    ("bundle_bytes not a count", [_served(bundle_bytes="100"), BLOB], "bad_framing"),
    ("bundle_bytes negative", [_served(bundle_bytes=-1)], "bad_framing"),
    ("bundle_bytes a bool", [_served(bundle_bytes=True), b"x"], "bad_framing"),
])
def test_only_a_bundle_delivered_as_announced_is_a_measured_serve(monkeypatch, tmp_path, name, script, delivery):
    monkeypatch.setattr(gms.socket, "socket", type("S", (_ScriptedSocket,), {"script": script}))
    monkeypatch.setenv(gms.SOCKET_ENV, str(tmp_path / "gm.sock"))
    out = gms.ask_checkout(str(tmp_path), "main", "pr_open")
    assert out["asked"] is True and out["answer"]["delivery"] == delivery, out
    if delivery == "complete":
        assert out["summary"] == "would serve 1 commit(s), 100 bytes (advisory: the fetch still went to origin)"
    else:
        assert out["summary"].startswith(f"incomplete transport: {delivery} — "), out["summary"]
        assert "would serve" not in out["summary"], out["summary"]


@pytest.mark.parametrize("script,expect", [
    ([b"[1, 2]\n"], "ValueError"),                     # an answer line that is not an object
    ([b'{"ok": tr'], "JSONDecodeError"),               # cut inside the answer line
    ([ConnectionResetError()], "RuntimeError"),        # reset before any answer
])
def test_a_stream_that_is_not_the_protocol_is_not_asked(monkeypatch, tmp_path, script, expect):
    monkeypatch.setattr(gms.socket, "socket", type("S", (_ScriptedSocket,), {"script": script}))
    monkeypatch.setenv(gms.SOCKET_ENV, str(tmp_path / "gm.sock"))
    out = gms.ask_checkout(str(tmp_path), "main", "pr_open")
    assert out["asked"] is False and out["why"].startswith(expect), out


def test_bytes_after_a_refusal_or_up_to_date_are_flagged_not_counted_as_a_serve(monkeypatch, tmp_path):
    for answer in ({"ok": False, "code": "law_denied"}, {"ok": True, "up_to_date": True}):
        script = [(json.dumps(answer) + "\n").encode(), b"stray"]
        monkeypatch.setattr(gms.socket, "socket", type("S", (_ScriptedSocket,), {"script": script}))
        monkeypatch.setenv(gms.SOCKET_ENV, str(tmp_path / "gm.sock"))
        out = gms.ask_checkout(str(tmp_path), "main", "pr_open")
        assert out["answer"]["delivery"] == "extra", out
        assert "already up to date" not in out["summary"], out["summary"]


def test_an_older_manager_without_the_verb_is_no_decision_never_a_refusal(monkeypatch, tmp_path):
    old = {"ok": False, "code": "unknown_verb", "reason": "'checkout' is not a verb this manager has."}
    monkeypatch.setattr(gms.socket, "socket",
                        type("S", (_ScriptedSocket,), {"script": [(json.dumps(old) + "\n").encode()]}))
    monkeypatch.setenv(gms.SOCKET_ENV, str(tmp_path / "gm.sock"))
    out = gms.ask_checkout(str(tmp_path), "main", "pr_open")
    assert out["summary"] == "no decision: unknown_verb (this manager does not have the checkout verb)", out
    assert "refuse" not in out["summary"]


@pytest.mark.parametrize("answer,expect", [
    ({"asked": False, "why": "no socket"}, "not asked: no socket"),
    ({"asked": True, "answer": {"ok": False, "code": "law.unavailable"}},
     "no decision: law.unavailable (the manager could not consult the law)"),
    ({"asked": True, "answer": {"ok": False, "code": "law_denied", "predicate": "law"}},
     "would refuse: law_denied [law]"),
])
def test_summary_reads_in_one_line(answer, expect):
    assert gms.summarize(answer) == expect
