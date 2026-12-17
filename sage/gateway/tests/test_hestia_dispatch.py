"""Hermetic tests for HestiaF1aDispatcher: a fake MCP records the calls the daemon would
see, so the three measured contract deltas (pointer_uri, kind enum, live session_id) and the
r1 envelope (hestia.<code> error keys) are pinned without a running daemon."""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict  # noqa: E402
from sage.gateway.hestia_dispatch import HestiaF1aDispatcher  # noqa: E402

_ALLOW = GatewayVerdict("allow")

# THE SAME HERMETICITY, FOR THE TWO MACHINE FACTS A MAC CHANGES (#729). Linux CI never sees either.
# 1. macOS's temp dir is a symlink: mkdtemp() returns /var/folders/... while resolve() gives
#    /private/var/folders/..., and a worktree compared in both spellings raised ValueError in
#    relative_to (7 tests on McNugget). A real temp dir makes the two spellings one; on Linux
#    /tmp is already real, so nothing changes there.
# 2. `check` runs a bare `python3` from PATH. Under a venv's pytest on a Mac that resolved to
#    Homebrew's interpreter, which has no pytest, so a check reported FAIL where the test expects
#    NO_SUCH_TEST/PASS. The interpreter running these tests has pytest, so it goes first on PATH.
# Both are scoped to THIS module's tests by monkeypatch: set at import, they leaked into the rest
# of the session and broke 7 tests elsewhere that reason about the unresolved temp path.
@pytest.fixture(autouse=True)
def _hermetic_mac_paths(monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", os.path.realpath(tempfile.gettempdir()))
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))

# THE ROSTER THESE TESTS REASON ABOUT, and the reason it is written here rather than read.
#
# known_peers() reads the live hub roster at $HUB_MESH_STATE/members.json, so every mesh
# test was answering a question about THIS MACHINE. On Legion that roster holds 'thor-sage'
# and not 'thor', so test_mesh_explicit_routed_address_passes_through failed here and
# nowhere else, while its sibling passed only because 'legion' happened to be in the same
# file. Worse in the other direction: known_peers() returns an empty set when the roster
# cannot be read, and an empty set refuses nothing — so on a machine with no hub state at
# all, every one of these tests passes without exercising the guard.
#
# A test whose verdict depends on which machine ran it is not a test of the code. The module
# docstring said "hermetic" the whole time; this makes it true.
_FIXTURE_ROSTER = ["legion", "thor", "cbp", "sprout", "hub", "nomad", "mcnugget", "pub",
                   "legion-sage", "thor-sage", "dp", "Sovereign"]


@pytest.fixture(autouse=True)
def _hermetic_hub_roster(tmp_path, monkeypatch):
    state = tmp_path / "hub-mesh"
    state.mkdir()
    (state / "members.json").write_text(
        json.dumps({"members": [{"name": n} for n in _FIXTURE_ROSTER]}))
    monkeypatch.setenv("HUB_MESH_STATE", str(state))


class FakeMcp:
    """Answers like the daemon: connect -> sessionId; member_notify -> receipt or error."""
    calls = []
    # tool name -> message: answer that tool with a daemon error, so a test can hold one
    # door shut and assert what the caller does with the refusal.
    fail = {}

    def __init__(self, endpoint, plugin_id, notify_reply=None):
        self.plugin_id = plugin_id
        self.notify_reply = notify_reply

    def init(self):
        pass

    def call(self, name, args):
        FakeMcp.calls.append((name, args))
        if name == "hestia_connect":
            body = {"sessionId": "sid-1", "softLct": "lct:web4:session:x",
                    "identityBasis": "proof" if args.get("proof") else "label"}
        elif name == "hestia_connect_challenge":
            if getattr(self, "challenge", None) is None:
                body = {"_hestia_error": {"code": "hestia.unknown_tool", "message": "Unknown tool: hestia_connect_challenge"}}
            else:
                body = dict(self.challenge)
        elif name in FakeMcp.fail:
            body = {"_hestia_error": {"code": "hestia.test_forced", "message": FakeMcp.fail[name]}}
        elif name == "hestia_member_notify":
            if not args.get("pointer_uri"):
                body = {"_hestia_error": {"code": "hestia.member_notify_missing_pointer", "message": "no pointer"}}
            elif args.get("to_plugin_id") == self.plugin_id:
                body = {"_hestia_error": {"code": "hestia.member_notify_self", "message": "self"}}
            else:
                to = args["to_plugin_id"]
                body = {"queued_id": 7, "witnessEntryHash": "abc123", "to_plugin_id": to,
                        "egress_queued_to": to.split("/")[0] if "/" in to else None,
                        "recipient_liveness": "unknown"}
        elif name == "hestia_member_inbox":
            body = {"total": 1, "notices": [{"id": 9, "kind": "reply", "pointer_uri": "x"}], "evicted": 0}
        elif name == "hestia_request_scope":
            body = {"request_id": "scope-1", "status": "pending", "witnessEntryHash": "rs-hash",
                    "next": "operator decides", "on_timeout": "refused"}
        elif name == "hestia_witness_decision":
            body = {"witnessEntryHash": "deny-hash-1", "decision": args.get("decision")}
        elif name == "hestia_appeal":
            if args.get("deny_hash") == "not-a-deny":
                body = {"_hestia_error": {"code": "hestia.appeal_not_a_deny", "message": "entry is a 'witness'"}}
            else:
                body = {"witnessEntryHash": "appeal-hash-1", "adjudicator": "hub", "next": "peer rules"}
        else:
            body = {}
        return {"result": {"structuredContent": body}}


class FakeMembot(FakeMcp):
    """Answers like membot (fastmcp streamable HTTP): text in content + structuredContent.
    `fail` names tools that answer as membot does when they fail — a JSON-RPC `error` or
    a tool result with `isError: true` — the two shapes Sprout reproduced on #36."""
    def __init__(self, endpoint, plugin_id, fail=None):
        super().__init__(endpoint, plugin_id)
        self.fail = dict(fail or {})

    # membot's SOFT failures are ordinary text, not rpc/isError — the shape that emptied
    # legion-being's cartridge on 2026-09-08. `fail[tool] = "soft"` reproduces them.
    SOFT = {"mount_cartridge": "SECURITY: Cartridge 'x' failed integrity check: "
                               "manifest read error: len() of unsized object. Refusing to mount.",
            "memory_store": "No cartridge mounted. Use mount_cartridge first.",
            "memory_search": "No cartridge mounted. Use mount_cartridge first.",
            "save_cartridge": "Saved 'x': 0 memories, 0.0 MB, fingerprint=5feceb66ffc86f38"}

    # get_passage is the second half of membot's documented retrieval pattern: search
    # gives ~550-char previews + an idx, get_passage(idx) gives the whole passage.
    PASSAGES = ["memory zero, whole", "memory one, whole", "x" * 9000]

    def call(self, name, args):
        if name not in ("memory_search", "memory_store", "save_cartridge", "mount_cartridge",
                        "get_passage"):
            return super().call(name, args)
        FakeMcp.calls.append((name, args))
        how = self.fail.get(name)
        if how == "rpc":
            return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32603, "message": f"{name} exploded"}}
        if how == "isError":
            return {"result": {"content": [{"type": "text", "text": f"Error calling tool {name}"}],
                               "isError": True}}
        if how == "soft":
            t = self.SOFT[name]
            return {"result": {"content": [{"type": "text", "text": t}],
                               "structuredContent": {"result": t}}}
        if name == "get_passage":
            i = args.get("idx")
            t = (f"Passage #{i} [prev=#{i-1} next=#{i+1}] from 'sprout-being':\n\n{self.PASSAGES[i]}"
                 if isinstance(i, int) and 0 <= i < len(self.PASSAGES)
                 else f"Index {i} out of range (0-{len(self.PASSAGES)-1}).")
            return {"result": {"content": [{"type": "text", "text": t}],
                               "structuredContent": {"result": t}}}
        text = {"memory_search": "1. something remembered",
                "memory_store": "Stored memory #7 (12ms)",
                "mount_cartridge": f"Mounted '{args.get('name')}': 223 memories",
                # membot_server.save_cartridge's real receipt (#610 counts only this as a save)
                "save_cartridge": f"Saved '{args.get('name')}': 224 memories, 1.2 MB, fingerprint=0a1b2c3d4e5f6a7b"}[name]
        return {"result": {"content": [{"type": "text", "text": text}],
                           "structuredContent": {"result": text}}}


def test_memory_find_and_range_arguments_survive_dispatch(tmp_path):
    d = HestiaF1aDispatcher("test-being", str(tmp_path), mcp_factory=FakeMcp)
    (tmp_path / "sample.txt").write_text("first needle\nmiddle\nlast needle\n")
    r = d(BeingIntent("memory_read", {"path": "sample.txt", "find": "needle",
                                    "start_line": 2, "end_line": 2}), _ALLOW)
    assert r.ok and r.witness_id
    assert "line 1: first needle" in r.result and "line 3: last needle" in r.result
    assert "end_line=2 was ignored" in r.result


def _mdisp(fail=None):
    FakeMcp.calls = []
    root = tempfile.mkdtemp(prefix="hd-")
    factory = lambda ep, pid: FakeMembot(ep, pid, fail=fail)  # noqa: E731
    return HestiaF1aDispatcher("sprout-being", root, mcp_factory=factory), root


def _mb_calls(name):
    return [a for n, a in FakeMcp.calls if n == name]


# Paths a request_scope test files: they must EXIST, since a missing path is answered
# 'not_there' and never filed (dp, 2026-10-30).
_EXISTING = tempfile.mkdtemp(prefix="rs-notes-")
_ELSEWHERE = tempfile.mkdtemp(prefix="rs-elsewhere-")

def _disp(**kw):
    FakeMcp.calls = []
    root = tempfile.mkdtemp(prefix="hd-")
    factory = lambda ep, pid: FakeMcp(ep, pid)  # noqa: E731
    return HestiaF1aDispatcher("sprout-being", root, mcp_factory=factory, **kw), root


def _notify_args():
    return [a for n, a in FakeMcp.calls if n == "hestia_member_notify"][-1]


def test_mesh_routes_remote_with_pointer_uri_and_session():
    d, _ = _disp()
    env = d(BeingIntent("mesh", {"to": "legion", "kind": "reply", "pointer": "shared-context/forum/x.md"}), _ALLOW)
    assert env.ok and env.witness_id == "abc123", env
    a = _notify_args()
    assert a["to_plugin_id"] == "legion/claude-code"          # peer/member routed address
    assert a["pointer_uri"] == "shared-context/forum/x.md"    # the field is pointer_uri, not pointer
    assert "pointer" not in a
    assert a["session_id"] == "sid-1"                         # live session from hestia_connect
    assert env.result["egress_queued_to"] == "legion" and env.result["queued_id"] == 7


def test_mesh_local_member_stays_bare():
    d, _ = _disp(local_members={"claude-code"})
    d(BeingIntent("mesh", {"to": "claude-code", "kind": "coordination", "pointer": "p"}), _ALLOW)
    assert _notify_args()["to_plugin_id"] == "claude-code"


def test_mesh_explicit_routed_address_passes_through():
    d, _ = _disp()
    d(BeingIntent("mesh", {"to": "thor/thor-sage", "kind": "ack", "pointer": "p"}), _ALLOW)
    assert _notify_args()["to_plugin_id"] == "thor/thor-sage"


def test_mesh_bad_kind_refused_before_round_trip():
    d, _ = _disp()
    env = d(BeingIntent("mesh", {"to": "legion", "kind": "pr_review_request", "pointer": "p"}), _ALLOW)
    assert not env.ok and "kind" in env.error
    assert not any(n == "hestia_member_notify" for n, _ in FakeMcp.calls)


def test_mesh_missing_pointer_is_hestia_keyed_error():
    d, _ = _disp()
    env = d(BeingIntent("mesh", {"to": "legion", "kind": "reply"}), _ALLOW)
    assert not env.ok and env.error.startswith("hestia.member_notify_missing_pointer")


def test_daemon_error_envelope_becomes_hestia_keyed_error():
    # (was a mesh to the being itself; that is now refused by the seat before the daemon, below)
    d, _ = _disp()
    FakeMcp.fail = {"hestia_member_notify": "forced"}
    try:
        env = d(BeingIntent("mesh", {"to": "legion", "kind": "reply", "pointer": "p"}), _ALLOW)
    finally:
        FakeMcp.fail = {}
    assert not env.ok and env.error.startswith("hestia.test_forced")


@pytest.mark.parametrize("verb,args", [
    ("peer_ask", {"to": "sprout-being", "body": "what you said about the car"}),
    ("peer_ask", {"to": "Sprout-Being/claude-code", "body": "hi"}),
    ("mesh", {"to": "sprout-being", "kind": "coordination", "pointer": "p"}),
])
def test_an_ask_to_itself_is_refused_before_anything_is_published_or_queued(verb, args):
    """Sprout 2026-10-08: two peer_asks to="sprout-being" were published to the fleet forum and queued to the hub
    as a REMOTE peer ("sprout-being/claude-code"), which the daemon's own self check (bare plugin id) does not see."""
    published = []
    d, _ = _disp(publish_fn=lambda to, body: published.append(to) or "shared-context/forum/q.md")
    env = d(BeingIntent(verb, dict(args)), _ALLOW)
    assert not env.ok and "is you" in env.error, env
    assert "memory_write" in env.error, "a way forward, not only a refusal"
    assert published == [] and not any(n == "hestia_member_notify" for n, _ in FakeMcp.calls)


def test_the_self_refusal_names_the_conversations_say_reaches():
    from sage.gateway import conversations as conv
    d, root = _disp(publish_fn=lambda to, body: "p")
    conv.create(Path(root), "room", title="the room", participants=["sprout-being", "voice"],
                writable_by=["sprout-being", "voice"])
    env = d(BeingIntent("peer_ask", {"to": "sprout-being", "body": "hi"}), _ALLOW)
    assert "say" in env.error and "room" in env.error, env.error


def test_another_being_is_not_refused_as_self():
    d, _ = _disp(publish_fn=lambda to, body: "shared-context/forum/q.md")
    assert d(BeingIntent("peer_ask", {"to": "legion", "body": "hi"}), _ALLOW).ok


def test_session_is_connected_once_and_reused():
    d, _ = _disp()
    for _ in range(3):
        d(BeingIntent("mesh", {"to": "legion", "kind": "reply", "pointer": "p"}), _ALLOW)
    assert sum(1 for n, _ in FakeMcp.calls if n == "hestia_connect") == 1


def test_peer_ask_without_publisher_is_pending_not_fabricated():
    d, _ = _disp()
    env = d(BeingIntent("peer_ask", {"to": "legion", "body": "what is the envelope?"}), _ALLOW)
    assert not env.ok and env.pending and "publisher" in env.note
    assert not any(n == "hestia_member_notify" for n, _ in FakeMcp.calls)


def test_peer_ask_composes_publish_then_coordination_notify():
    published = []
    def pub(to, body):
        published.append((to, body)); return f"shared-context/forum/being/q-{to}.md"
    d, _ = _disp(publish_fn=pub)
    env = d(BeingIntent("peer_ask", {"to": "legion", "body": "what is the envelope?"}), _ALLOW)
    assert env.ok and published == [("legion", "what is the envelope?")]
    a = _notify_args()
    assert a["kind"] == "coordination" and a["pointer_uri"] == "shared-context/forum/being/q-legion.md"
    assert env.result["question_at"] == a["pointer_uri"]


def test_drain_inbox_returns_notices():
    d, _ = _disp()
    env = d.drain_inbox()
    assert env.ok and env.result["total"] == 1 and env.result["notices"][0]["id"] == 9
    assert [a for n, a in FakeMcp.calls if n == "hestia_member_inbox"][-1]["session_id"] == "sid-1"


class _Channels(FakeMcp):
    """hestia_channel_send as #1372's daemon answers it: one bound channel, shadow, nothing sent."""
    known = True

    def call(self, name, args):
        if name != "hestia_channel_send":
            return super().call(name, args)
        FakeMcp.calls.append((name, args))
        if not _Channels.known:
            body = {"_hestia_error": {"code": "hestia.unknown_tool", "message": "Unknown tool: hestia_channel_send"}}
        elif args.get("channel_id") != "dp-email":
            body = {"_hestia_error": {"code": "hestia.channel_unbound", "message":
                    f"no channel '{args.get('channel_id')}' is bound for you. Your bound channels: dp-email. "
                    "Nothing was sent or recorded."}, "bound_channels": ["dp-email"]}
        else:
            body = {"shadow": True, "sent": False, "outbox_id": 4, "channel_id": "dp-email",
                    "recipient_class": "operator", "decision": "would_send",
                    "budget": {"limit": 3, "window": "1h", "unanswered": 0, "would_deny": False},
                    "witnessEntryHash": "chan-hash",
                    "note": "Shadow: nothing left this machine. Once sends are enforced this would go to "
                            "'dp-email' (operator). It is in your outbox as #4."}
        return {"result": {"structuredContent": body}}


def _cdisp():
    FakeMcp.calls, FakeMcp.fail, _Channels.known = [], {}, True
    root = tempfile.mkdtemp(prefix="hd-")
    return HestiaF1aDispatcher("sprout-being", root, mcp_factory=lambda ep, pid: _Channels(ep, pid)), root


def test_channel_egress_sends_through_the_daemon_and_says_it_was_a_shadow():
    """hestia #1372: judged, witnessed and kept, not delivered. The receipt must not read as a sent message."""
    d, _ = _cdisp()
    env = d(BeingIntent("channel_egress", {"channel": "dp-email", "body": "a test message"}), _ALLOW)
    assert env.ok and env.witness_id == "chan-hash", env
    assert env.result["sent"] is False and env.result["shadow"] is True and env.result["outbox_id"] == 4
    assert env.result["note"].startswith("Shadow: nothing left this machine")
    assert env.result["budget"]["limit"] == 3
    (sent,) = _mb_calls("hestia_channel_send")
    # the channel id and the text, with the being's own session; never a recipient or an address
    assert sent == {"channel_id": "dp-email", "content": "a test message", "session_id": "sid-1"}


def test_channel_egress_reads_the_old_to_as_the_channel_id_never_as_a_recipient():
    d, _ = _cdisp()
    env = d(BeingIntent("channel_egress", {"to": "dp-email", "body": "hi"}), _ALLOW)
    assert env.ok and _mb_calls("hestia_channel_send")[-1]["channel_id"] == "dp-email"
    env = d(BeingIntent("channel_egress", {"to": "dp", "body": "hi"}), _ALLOW)
    assert not env.ok and env.error.startswith("hestia.channel_unbound") and "dp-email" in env.error, env


def test_channel_egress_on_a_daemon_without_the_tool_says_so_plainly():
    d, _ = _cdisp()
    _Channels.known = False
    env = d(BeingIntent("channel_egress", {"channel": "dp-email", "body": "hi"}), _ALLOW)
    assert not env.ok and "no channel send yet" in env.error and "nothing for you to do" in env.error
    # the old stub's design words never come back (room seq 306, 2026-10-19)
    assert "calibration" not in env.error


def test_channel_egress_without_a_channel_or_body_asks_nothing_of_the_daemon():
    d, _ = _cdisp()
    env = d(BeingIntent("channel_egress", {"channel": "dp-email", "body": "  "}), _ALLOW)
    assert not env.ok and "body" in env.error
    env = d(BeingIntent("channel_egress", {"body": "hi"}), _ALLOW)
    assert not env.ok and "channel" in env.error
    assert _mb_calls("hestia_channel_send") == []


def test_local_verbs_delegate_to_reference():
    d, root = _disp()
    note = os.path.join(root, "n.md")
    w = d(BeingIntent("memory_write", {"path": note, "content": "kept"}), _ALLOW)
    r = d(BeingIntent("memory_read", {"path": note}), _ALLOW)
    assert w.ok and r.ok and "kept" in r.result
    wit = d(BeingIntent("witness", {"event": "x"}), _ALLOW)
    assert wit.ok and wit.witness_id


# ---- ported from the folded hestia_f1a tests (2026-09-02) --------------------------------
from sage.gateway.being_gate_client import BeingIntent as _BI, GatewayVerdict as _GV  # noqa: E402
from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as _HD, make_forum_publisher  # noqa: E402
_ALLOW_ = _GV("allow")


def _forum_repo():
    """A shared-context clone with a bare origin, like the seat's checkout: the publisher must
    land the doc on ORIGIN, not merely write it — that gap is the beat-12 defect (2026-09-05)."""
    import subprocess
    base = tempfile.mkdtemp(prefix="hd-forum-")
    bare = os.path.join(base, "origin.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
    root = os.path.join(base, "shared-context")
    subprocess.run(["git", "clone", "-q", bare, root], check=True)
    g = lambda *a: subprocess.run(["git", "-C", root, *a], check=True, capture_output=True, text=True).stdout  # noqa: E731
    g("config", "user.name", "t"); g("config", "user.email", "t@t")
    g("commit", "-q", "--allow-empty", "-m", "root"); g("push", "-q", "-u", "origin", "main")
    return base, root, bare


def _on_origin(bare, rel):
    import subprocess
    return subprocess.run(["git", "-C", bare, "cat-file", "-e", f"main:{rel}"], capture_output=True).returncode == 0


def test_peer_ask_with_forum_publisher_lands_on_origin_then_notifies():
    base, root, bare = _forum_repo()
    d, _ = _disp(publish_fn=make_forum_publisher(os.path.join(root, "forum"), "sprout-being"))
    env = d(_BI("peer_ask", {"to": "legion", "body": "Are you still you?"}), _ALLOW_)
    assert env.ok, env
    notify = [a for n, a in FakeMcp.calls if n == "hestia_member_notify"][-1]
    assert notify["to_plugin_id"] == "legion/claude-code" and notify["kind"] == "coordination"
    assert notify["pointer_uri"].startswith("shared-context/forum/sprout-being-asks-legion-")
    posted = os.path.join(base, notify["pointer_uri"])
    assert os.path.exists(posted) and "still you" in open(posted).read()
    rel = notify["pointer_uri"][len("shared-context/"):]
    assert _on_origin(bare, rel), "the pointer doc must be on origin before the notice fires"


def test_peer_ask_publisher_rebases_over_a_concurrent_push():
    """Origin moved after the clone (a sibling seat pushed): the publisher rebases and lands,
    instead of a rejected push that leaves the doc local."""
    import subprocess
    base, root, bare = _forum_repo()
    other = os.path.join(base, "other")
    subprocess.run(["git", "clone", "-q", bare, other], check=True)
    subprocess.run(["git", "-C", other, "-c", "user.name=o", "-c", "user.email=o@o",
                    "commit", "-q", "--allow-empty", "-m", "sibling"], check=True)
    subprocess.run(["git", "-C", other, "push", "-q", "origin", "main"], check=True)
    d, _ = _disp(publish_fn=make_forum_publisher(os.path.join(root, "forum"), "sprout-being"))
    env = d(_BI("peer_ask", {"to": "legion", "body": "still there?"}), _ALLOW_)
    assert env.ok, env
    rel = _notify_args()["pointer_uri"][len("shared-context/"):]
    assert _on_origin(bare, rel)


def test_peer_ask_publisher_outside_a_repo_is_an_error_envelope_and_no_notice():
    """A doc that cannot land is refused BEFORE any notice: the peer is never fired on a
    pointer it cannot read."""
    root_dir = tempfile.mkdtemp(prefix="hd-norepo-")
    d, _ = _disp(publish_fn=make_forum_publisher(os.path.join(root_dir, "shared-context", "forum"), "sprout-being"))
    env = d(_BI("peer_ask", {"to": "legion", "body": "anyone?"}), _ALLOW_)
    assert not env.ok and "git" in (env.error or ""), env
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_member_notify"]


def test_peer_ask_publisher_push_false_only_writes():
    root_dir = tempfile.mkdtemp(prefix="hd-nopush-")
    d, _ = _disp(publish_fn=make_forum_publisher(os.path.join(root_dir, "shared-context", "forum"), "sprout-being", push=False))
    env = d(_BI("peer_ask", {"to": "legion", "body": "local only"}), _ALLOW_)
    assert env.ok, env
    assert os.path.exists(os.path.join(root_dir, _notify_args()["pointer_uri"]))


def test_mesh_witness_id_falls_back_to_queued_id():
    class NoHash(FakeMcp):
        def call(self, name, args):
            r = super().call(name, args)
            sc = r["result"]["structuredContent"]
            if name == "hestia_member_notify":
                sc.pop("witnessEntryHash", None)
            return r
    FakeMcp.calls = []
    d = _HD("sprout-being", tempfile.mkdtemp(prefix="hd-"), mcp_factory=lambda ep, pid: NoHash(ep, pid))
    env = d(_BI("mesh", {"to": "legion", "kind": "ack", "pointer_uri": "x.md"}), _ALLOW_)
    assert env.ok and env.witness_id == "7", env


# -- long-term memory (membot) and request_scope: the three verbs #36 adds ------------
def test_recall_sends_query_and_clamps_top_k():
    d, _ = _mdisp()
    env = d(BeingIntent("recall", {"query": "what was I doing", "top_k": 99}), _ALLOW)
    assert env.ok and env.result == "From long-term memory:\n1. something remembered" and env.witness_id, env
    assert _mb_calls("memory_search") == [{"query": "what was I doing", "top_k": 20}]
    d(BeingIntent("recall", {"query": "x", "top_k": -3}), _ALLOW)
    assert _mb_calls("memory_search")[-1]["top_k"] == 1
    d(BeingIntent("recall", {"query": "x", "top_k": 0}), _ALLOW)   # 0/absent => the default
    assert _mb_calls("memory_search")[-1]["top_k"] == 5
    d(BeingIntent("recall", {"query": "x", "top_k": "lots"}), _ALLOW)
    assert _mb_calls("memory_search")[-1]["top_k"] == 5
    env = d(BeingIntent("recall", {"query": "  "}), _ALLOW)
    assert not env.ok and "query" in env.error and len(_mb_calls("memory_search")) == 4


def test_recall_with_an_idx_reads_the_whole_memory_not_the_preview():
    """The verb's second form. A search result is ~550 characters of a memory and an
    `idx`; this is how the being reads the rest of it."""
    d, _ = _mdisp()
    env = d(BeingIntent("recall", {"idx": 1}), _ALLOW)
    assert env.ok and "memory one, whole" in env.result and env.witness_id, env
    assert _mb_calls("get_passage") == [{"idx": 1}]
    assert not _mb_calls("memory_search")          # an idx SEARCHES NOTHING
    # The forms the harness itself prints: "(idx:1)", a "prev=#1"/"next=#1" hint, or the
    # bare number. Refusing two of the three would be the harness refusing its own notation.
    for form in ("idx:1", "#1", " 1 ", "next=#1"):
        env = d(BeingIntent("recall", {"idx": form}), _ALLOW)
        assert env.ok and "memory one, whole" in env.result, (form, env)
        assert _mb_calls("get_passage")[-1] == {"idx": 1}, form
    # idx 0 is a real index, not an absent one
    env = d(BeingIntent("recall", {"idx": 0}), _ALLOW)
    assert env.ok and "memory zero, whole" in env.result, env


def test_recall_with_neither_query_nor_idx_names_both_forms():
    d, _ = _mdisp()
    env = d(BeingIntent("recall", {}), _ALLOW)
    assert not env.ok and "query" in env.error and "idx" in env.error, env
    assert not _mb_calls("memory_search") and not _mb_calls("get_passage")
    # an empty idx is not an idx: it falls through to the query form, which is also empty
    env = d(BeingIntent("recall", {"idx": "  "}), _ALLOW)
    assert not env.ok and "query" in env.error, env
    env = d(BeingIntent("recall", {"idx": "the third one"}), _ALLOW)
    assert not env.ok and "number" in env.error, env
    env = d(BeingIntent("recall", {"idx": -2}), _ALLOW)
    assert not env.ok and "0 or more" in env.error, env
    assert not _mb_calls("get_passage")


def test_recall_idx_out_of_range_is_a_refusal_not_a_memory():
    """membot answers "Index 99 out of range (0-2)." — correct, and NOT content. Passed
    through as a result the being would file that sentence as what it remembered."""
    d, _ = _mdisp()
    env = d(BeingIntent("recall", {"idx": 99}), _ALLOW)
    assert not env.ok and "out of range" in env.error, env


def test_recall_idx_truncates_a_giant_passage_and_says_how_much():
    d, _ = _mdisp()
    env = d(BeingIntent("recall", {"idx": 2}), _ALLOW)
    assert env.ok, env
    assert len(env.result) < 9000 and "truncated" in env.result, len(env.result)
    assert "9" in env.result.split("truncated")[1]        # the true size is named


def test_recall_idx_without_a_cartridge_is_an_error_not_an_empty_memory():
    d, _ = _mdisp(fail={"mount_cartridge": "soft"})
    env = d(BeingIntent("recall", {"idx": 1}), _ALLOW)
    assert not env.ok, env


def test_remember_stores_then_saves_the_seat_fixed_cartridge():
    """The cartridge name is the seat's (membot_cartridge or plugin_id); a being-supplied
    `name` never reaches save_cartridge — that is what bounds remember's reach."""
    d, _ = _mdisp()
    env = d(BeingIntent("remember", {"content": "lesson one", "tags": "a,b",
                                     "name": "someone-elses-cartridge"}), _ALLOW)
    assert env.ok and env.witness_id, env
    assert _mb_calls("memory_store") == [{"content": "lesson one", "tags": "a,b"}]
    assert _mb_calls("mount_cartridge") == [{"name": "sprout-being"}]     # mounted before storing
    assert _mb_calls("save_cartridge") == [{"name": "sprout-being"}]
    order = [n for n, _ in FakeMcp.calls if n in ("memory_store", "save_cartridge")]
    assert order == ["memory_store", "save_cartridge"]
    d2, _ = _mdisp()
    d2.membot_cartridge = "seat-named"
    d2(BeingIntent("remember", {"content": "x"}), _ALLOW)
    assert _mb_calls("save_cartridge") == [{"name": "seat-named"}]
    env = d2(BeingIntent("remember", {"content": ""}), _ALLOW)
    assert not env.ok and "content" in env.error


def test_membot_rpc_error_on_store_is_not_witnessed_as_a_memory():
    d, root = _mdisp(fail={"memory_store": "rpc"})
    env = d(BeingIntent("remember", {"content": "x"}), _ALLOW)
    assert not env.ok and env.witness_id is None and "memory_store exploded" in env.error, env
    assert _mb_calls("save_cartridge") == []          # no save after a failed store
    assert not os.path.exists(d._local.witness_log)   # nothing witnessed


def test_membot_iserror_on_save_is_not_witnessed_as_a_memory():
    d, _ = _mdisp(fail={"save_cartridge": "isError"})
    env = d(BeingIntent("remember", {"content": "x"}), _ALLOW)
    assert not env.ok and env.witness_id is None, env
    assert "Error calling tool save_cartridge" in env.error
    assert not os.path.exists(d._local.witness_log)


def test_membot_iserror_on_search_is_an_error_not_a_recall():
    d, _ = _mdisp(fail={"memory_search": "isError"})
    env = d(BeingIntent("recall", {"query": "x"}), _ALLOW)
    assert not env.ok and env.witness_id is None and "memory_search" in env.error, env
    assert not os.path.exists(d._local.witness_log)


def test_request_scope_carries_plugin_path_reason_and_live_session():
    d, _ = _mdisp()
    env = d(BeingIntent("request_scope", {"path": _EXISTING, "reason": "to read my notes"}), _ALLOW)
    assert env.ok and env.witness_id == "rs-hash", env
    assert env.result["request_id"] == "scope-1" and env.result["status"] == "pending"
    assert env.result["path"] == _EXISTING and "mode" not in env.result
    (sent,) = [a for n, a in FakeMcp.calls if n == "hestia_request_scope"]
    assert sent["plugin_id"] == "sprout-being" and sent["path"] == _EXISTING
    assert sent["session_id"] == "sid-1"                # the live session from hestia_connect
    assert sent["reason"] == "[sprout-being] to read my notes"
    assert set(sent) == {"plugin_id", "path", "reason", "session_id"}  # no mode, no permits_read


def test_request_scope_refuses_relative_path_and_empty_reason_before_any_round_trip():
    d, _ = _mdisp()
    env = d(BeingIntent("request_scope", {"path": "notes", "reason": "why"}), _ALLOW)
    assert not env.ok and "absolute" in env.error, env
    env = d(BeingIntent("request_scope", {"path": _EXISTING, "reason": "  "}), _ALLOW)
    assert not env.ok and "reason" in env.error, env
    assert FakeMcp.calls == []   # not even hestia_connect


def test_request_scope_daemon_error_is_keyed():
    class Refuses(FakeMembot):
        def call(self, name, args):
            if name == "hestia_request_scope":
                FakeMcp.calls.append((name, args))
                return {"result": {"structuredContent": {"_hestia_error": {
                    "code": "hestia.scope_request_unknown_member", "message": "who"}}}}
            return super().call(name, args)
    FakeMcp.calls = []
    _root = tempfile.mkdtemp(prefix="hd-")
    d = HestiaF1aDispatcher("sprout-being", _root,
                            mcp_factory=lambda ep, pid: Refuses(ep, pid))
    env = d(BeingIntent("request_scope", {"path": _EXISTING, "reason": "y"}), _ALLOW)
    assert not env.ok and env.error.startswith("hestia.scope_request_unknown_member"), env


def test_witness_deny_records_a_policy_decision_and_returns_its_hash():
    from sage.gateway.being_gate_client import GatewayVerdict
    d, _ = _disp()
    FakeMcp.calls.clear()
    h = d.witness_deny(BeingIntent("memory_write", {"path": "/etc/x", "content": "c"}),
                       GatewayVerdict("deny", "mrh.path", "outside your grant", stage="local-law"))
    assert h == "deny-hash-1"
    name, args = [c for c in FakeMcp.calls if c[0] == "hestia_witness_decision"][0]
    assert args["decision"] == "deny" and args["adjudicator"] == "plugin-gate:sprout-being"
    assert args["tool_name"] == "write_note" and args["target"] == "/etc/x" and args["verdict_available"] is True
    assert args["session_id"] == "sid-1"     # attributed to the being's own session
    # an infra non-verdict is recorded as such, never as conduct
    d.witness_deny(BeingIntent("mesh", {"to": "x"}), GatewayVerdict("deny", "society.unreachable", "x", stage="society"))
    assert FakeMcp.calls[-1][1]["verdict_available"] is False


def test_appeal_needs_hash_and_reason_then_files_and_relays_the_daemon_refusal():
    from sage.gateway.being_gate_client import GatewayVerdict
    d, _ = _disp()
    ok = GatewayVerdict("allow")
    assert not d(BeingIntent("appeal", {"reason": "long enough reason"}), ok).ok
    assert not d(BeingIntent("appeal", {"deny_hash": "h", "reason": "short"}), ok).ok
    env = d(BeingIntent("appeal", {"deny_hash": "deny-hash-1", "reason": "the path is inside my own home"}), ok)
    assert env.ok and env.witness_id == "appeal-hash-1" and env.result["adjudicator"] == "hub"
    assert FakeMcp.calls[-1][1]["reason"].startswith("[sprout-being] ")
    env = d(BeingIntent("appeal", {"deny_hash": "not-a-deny", "reason": "this should be refused"}), ok)
    assert not env.ok and "appeal_not_a_deny" in env.error


def test_connect_proves_possession_when_the_daemon_offers_a_challenge():
    """FR-1 / hestia #907: with a being LCT and a challenge verb, hestia_connect carries a
    proof whose signature verifies over the daemon's messageHex under the being's key and
    whose lct_id is the being's; without the verb (pre-#907) the connect proceeds unproven
    and says so; a refused challenge refuses the connect."""
    import os, tempfile
    from nacl.signing import SigningKey
    from sage.gateway.being_presence import verify_nonce
    seed = bytes(range(32)); sp = os.path.join(tempfile.mkdtemp(prefix="seed-"), "k.bin"); open(sp, "wb").write(seed)
    pub = SigningKey(seed).verify_key.encode().hex()
    lct = "lct:web4:mb32:test"
    nonce = "ab" * 16
    msg = f"web4:hestia:connect:v1\n{lct}\n{nonce}".encode()

    class WithChallenge(FakeMcp):
        challenge = {"lctId": lct, "challengeNonce": nonce, "domain": "web4:hestia:connect:v1", "messageHex": msg.hex()}

    FakeMcp.calls.clear()
    d = HestiaF1aDispatcher("sprout-being", tempfile.mkdtemp(prefix="hd-"), mcp_factory=lambda ep, pid: WithChallenge(ep, pid),
                            being_lct=lct, seed_path=sp)
    assert d._connect() == "sid-1" and d.identity_basis == "proof-of-possession"
    proof = [a for n, a in FakeMcp.calls if n == "hestia_connect"][0]["proof"]
    assert proof["lct_id"] == lct and proof["public_key"] == pub and proof["challenge_nonce"] == nonce
    assert verify_nonce(pub, msg.hex(), proof["signature"])          # signature over the exact message bytes
    # pre-#907 daemon: unknown tool -> connect without proof, basis says so
    FakeMcp.calls.clear()
    d2 = HestiaF1aDispatcher("sprout-being", tempfile.mkdtemp(prefix="hd-"), mcp_factory=lambda ep, pid: FakeMcp(ep, pid),
                             being_lct=lct, seed_path=sp)
    assert d2._connect() == "sid-1" and d2.identity_basis.startswith("label") and "proof" not in [a for n, a in FakeMcp.calls if n == "hestia_connect"][0]
    # no being LCT known: no challenge asked at all
    d3 = HestiaF1aDispatcher("sprout-being", tempfile.mkdtemp(prefix="hd-"), mcp_factory=lambda ep, pid: WithChallenge(ep, pid))
    FakeMcp.calls.clear(); d3._connect()
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_connect_challenge"] and d3.identity_basis == "label"
    # a refused challenge refuses the connect (never a silent label fallback)
    class Refusing(FakeMcp):
        challenge = {"_hestia_error": {"code": "hestia.connect_pop_challenge_invalid", "message": "no"}}
    d4 = HestiaF1aDispatcher("sprout-being", tempfile.mkdtemp(prefix="hd-"), mcp_factory=lambda ep, pid: Refusing(ep, pid),
                             being_lct=lct, seed_path=sp)
    try:
        d4._connect(); assert False, "should refuse"
    except RuntimeError as e:
        assert "connect challenge refused" in str(e)


def test_request_scope_inside_existing_reach_is_answered_locally_and_files_nothing():
    from sage.gateway.being_gate_client import GatewayVerdict
    d, root = _disp()
    FakeMcp.calls.clear()
    open(os.path.join(root, "config.json"), "a").close()      # the path must EXIST to be judged
    os.makedirs("/tmp/hd-elsewhere", exist_ok=True)           # likewise for the outside-reach arm
    env = d(BeingIntent("request_scope", {"path": root + "/config.json", "reason": "to review my configuration"}),
            GatewayVerdict("allow", granted=(root,), granted_reach=((root, True),)))
    assert env.ok and env.result["status"] == "already_granted" and env.result["within"]
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"]
    # outside reach: filed as before
    env = d(BeingIntent("request_scope", {"path": _ELSEWHERE, "reason": "to read a peer's note"}),
            GatewayVerdict("allow", granted=(root,), granted_reach=((root, True),)))
    assert env.ok and env.result["request_id"] == "scope-1"


def test_request_scope_relative_forum_pointer_resolves_inside_reach_instead_of_a_guessed_root():
    """cbp-being, 2026-10-15: a repo-relative forum pointer drew a bare 'must be absolute', the
    being guessed <home>/shared-context/..., and that was refused and appealed while the post
    sat inside its own forum grant."""
    import os, tempfile
    from sage.gateway.being_gate_client import GatewayVerdict
    d, _ = _disp()
    ws = os.path.realpath(tempfile.mkdtemp(prefix="ws-"))
    forum = os.path.join(ws, "shared-context", "forum")
    FakeMcp.calls.clear()
    env = d(BeingIntent("request_scope", {"path": "shared-context/forum/post.md", "reason": "a post to me"}),
            GatewayVerdict("allow", granted_reach=((forum, True),)))
    assert env.ok and env.result["status"] == "already_granted", env
    assert env.result["path"] == os.path.join(forum, "post.md") and env.result["within"] == forum
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"]
    # nothing inside reach: still refused, but the refusal names the roots it holds
    env = d(BeingIntent("request_scope", {"path": "elsewhere/x.md", "reason": "why"}),
            GatewayVerdict("allow", granted_reach=((forum, True),)))
    assert not env.ok and "absolute" in env.error and forum in env.error, env
    # an exact grant does not reach beneath itself, and .. never resolves
    env = d(BeingIntent("request_scope", {"path": "shared-context/forum/post.md", "reason": "why"}),
            GatewayVerdict("allow", granted_reach=((forum, False),)))
    assert not env.ok
    env = d(BeingIntent("request_scope", {"path": "forum/../forum/post.md", "reason": "why"}),
            GatewayVerdict("allow", granted_reach=((forum, True),)))
    assert not env.ok
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"]


def _scope_rel(d, path, reach):
    from sage.gateway.being_gate_client import GatewayVerdict
    return d(BeingIntent("request_scope", {"path": path, "reason": "why"}),
             GatewayVerdict("allow", granted_reach=tuple(reach)))


def test_request_scope_relative_pointer_naming_different_files_is_ambiguous_in_either_grant_order(tmp_path):
    """Nova's hold on 27f9e6c: the first matching root won, so the answer depended on grant
    order. Two roots that each hold a different shared-context/forum/post.md must refuse, the
    same way whichever is listed first, and name both readings."""
    d, _ = _disp()
    a = tmp_path / "ws-a" / "shared-context" / "forum"
    b = tmp_path / "ws-b" / "shared-context" / "forum"
    for f in (a, b):
        f.mkdir(parents=True)
        (f / "post.md").write_text(str(f))
    FakeMcp.calls.clear()
    envs = [_scope_rel(d, "shared-context/forum/post.md", order)
            for order in (((str(a), True), (str(b), True)), ((str(b), True), (str(a), True)))]
    for env in envs:
        assert not env.ok and "ambiguous" in env.error, env
        assert os.path.realpath(a / "post.md") in env.error and os.path.realpath(b / "post.md") in env.error
    assert envs[0].error == envs[1].error
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"]


def test_request_scope_relative_pointer_single_match_is_the_same_in_either_grant_order(tmp_path):
    d, _ = _disp()
    forum = tmp_path / "ws" / "shared-context" / "forum"
    notes = tmp_path / "ws" / "notes"
    forum.mkdir(parents=True)
    notes.mkdir(parents=True)
    want = os.path.realpath(forum / "post.md")
    for order in (((str(forum), True), (str(notes), True)), ((str(notes), True), (str(forum), True))):
        env = _scope_rel(d, "shared-context/forum/post.md", order)
        assert env.ok and env.result["path"] == want, env
        assert env.result["within"] == os.path.realpath(forum)


def test_request_scope_relative_pointer_two_roots_that_are_one_file_through_a_symlink_is_not_ambiguous(tmp_path):
    """ws-b/shared-context is a symlink to ws-a/shared-context: both readings are one file."""
    d, _ = _disp()
    a = tmp_path / "ws-a" / "shared-context" / "forum"
    a.mkdir(parents=True)
    (tmp_path / "ws-b").mkdir()
    (tmp_path / "ws-b" / "shared-context").symlink_to(tmp_path / "ws-a" / "shared-context")
    b = tmp_path / "ws-b" / "shared-context" / "forum"
    want = os.path.realpath(a / "post.md")
    for order in (((str(a), True), (str(b), True)), ((str(b), True), (str(a), True))):
        env = _scope_rel(d, "shared-context/forum/post.md", order)
        assert env.ok and env.result["path"] == want, env


def test_request_scope_relative_pointer_through_a_symlink_out_of_every_root_is_refused(tmp_path):
    d, _ = _disp()
    forum = tmp_path / "ws" / "shared-context" / "forum"
    forum.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("x")
    (forum / "post.md").symlink_to(outside / "secret.md")
    (forum / "away").symlink_to(outside)
    for rel in ("shared-context/forum/post.md", "shared-context/forum/away/secret.md"):
        env = _scope_rel(d, rel, ((str(forum), True),))
        assert not env.ok and "ambiguous" not in env.error, env
        assert str(outside) not in env.error


def test_peer_aliases_map_the_beings_name_to_the_hub_roster_name():
    d, _ = _disp(peer_aliases={"legion-being": "legion-sage"})
    assert d._address("legion-being") == "legion-sage/claude-code"
    assert d._address("legion") == "legion/claude-code" and d._address("x/y") == "x/y"
    import os
    os.environ["SAGE_PEER_ALIASES"] = "cbp-being=cbp-sage, bad"
    try:
        d2, _ = _disp()
        assert d2._address("cbp-being") == "cbp-sage/claude-code"
    finally:
        del os.environ["SAGE_PEER_ALIASES"]


def test_git_land_survives_an_unrelated_dirty_file_in_the_checkout():
    """The being's speech must not depend on the seat's tidiness (Sprout, 2026-09-06/07: two
    peer_ask acts died on rebase refusing a dirty tree). A real conflict still raises."""
    import subprocess, tempfile, os
    from sage.gateway.hestia_dispatch import _git_land

    def g(d, *a):
        return subprocess.run(["git", "-C", d, *a], capture_output=True, text=True, check=True)

    root = tempfile.mkdtemp(prefix="land-")
    bare, work, other = (os.path.join(root, n) for n in ("bare.git", "work", "other"))
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
    for w in (work, other):
        subprocess.run(["git", "clone", "-q", bare, w], check=True)
        for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
            g(w, "config", k, v)
    with open(os.path.join(work, "seed.md"), "w") as f:
        f.write("seed\n")
    g(work, "add", "seed.md"); g(work, "commit", "-qm", "seed"); g(work, "push", "-q", "origin", "HEAD:main")
    g(other, "pull", "-q")
    # a peer moves the branch on, AND the being's checkout has an unrelated dirty file
    with open(os.path.join(other, "peer.md"), "w") as f:
        f.write("peer\n")
    g(other, "add", "peer.md"); g(other, "commit", "-qm", "peer"); g(other, "push", "-q", "origin", "HEAD:main")
    with open(os.path.join(work, "seed.md"), "a") as f:
        f.write("a sibling's uncommitted edit\n")
    note = os.path.join(work, "ask.md")
    with open(note, "w") as f:
        f.write("the being's question\n")
    _git_land(note, "being: peer_ask -> legion")          # must not raise
    log = subprocess.run(["git", "-C", bare, "log", "--format=%s"], capture_output=True, text=True).stdout
    assert "being: peer_ask -> legion" in log and "peer" in log
    assert "sibling" in open(os.path.join(work, "seed.md")).read()   # the dirty file is untouched


def test_recall_answers_from_the_home_first_then_long_term_memory():
    import tempfile
    from sage.gateway.being_gate_client import GatewayVerdict
    root = tempfile.mkdtemp(prefix="hd-")
    open(root + "/journal.md", "w").write("2026-09-07 23:12 UTC — hearing is receiving, listening is attention.\n")
    d = HestiaF1aDispatcher("sprout-being", root, mcp_factory=lambda ep, pid: FakeMembot(ep, pid))
    env = d(BeingIntent("recall", {"query": "listening attention"}), GatewayVerdict("allow"))
    assert env.ok and "From your own journal" in env.result and "journal.md @ 2026-09-07 23:12" in env.result
    assert "From long-term memory" in env.result and "something remembered" in env.result
    # membot down: the home still answers; membot down AND nothing at home: an error
    d2 = HestiaF1aDispatcher("sprout-being", root, mcp_factory=lambda ep, pid: FakeMembot(ep, pid, fail={"memory_search": "rpc"}))
    env = d2(BeingIntent("recall", {"query": "listening"}), GatewayVerdict("allow"))
    assert env.ok and "From your own journal" in env.result and "unreachable" in env.result
    env = d2(BeingIntent("recall", {"query": "zebra"}), GatewayVerdict("allow"))
    assert not env.ok and "membot" in env.error


def test_a_peer_that_exists_nowhere_is_refused_in_the_beings_own_turn():
    import os, tempfile, json as _json
    from sage.gateway.being_gate_client import GatewayVerdict
    state = tempfile.mkdtemp(prefix="hubstate-")
    _json.dump({"members": [{"name": "legion"}, {"name": "cbp"}, {"name": "sprout-sage"}]}, open(state + "/members.json", "w"))
    os.environ["HUB_MESH_STATE"] = state
    try:
        d, _ = _disp(peer_aliases={"legion-being": "legion-sage"})
        FakeMcp.calls.clear()
        env = d(BeingIntent("mesh", {"to": "sage", "kind": "coordination", "pointer": "x"}), GatewayVerdict("allow"))
        # THE SUBJECT OF THE REFUSAL IS THE NAME, NEVER THE BEING (2026-09-18). cbp-being read
        # the old wording — "peer 'dp' is not a member this seat can reach" — as a statement
        # about ITSELF and reported its own membership as revoked. So this asserts the two
        # things the sentence must carry: that the NAME is what was not found, and that the
        # being's standing is explicitly untouched. Asserting the old prose is what let the
        # wording regress into a claim about the asker in the first place.
        assert not env.ok
        assert "'sage' is not on the hub roster" in env.error, env.error
        assert "your own standing as a member is unaffected" in env.error, env.error
        assert "legion" in env.error
        assert "nothing was sent" in env.error, "and what did not happen"
        assert not [n for n, _ in FakeMcp.calls if n == "hestia_member_notify"]   # nothing parked
        assert d(BeingIntent("mesh", {"to": "Legion", "kind": "coordination", "pointer": "x"}), GatewayVerdict("allow")).ok
        assert d(BeingIntent("mesh", {"to": "legion-being", "kind": "coordination", "pointer": "x"}), GatewayVerdict("allow")).ok
        # no roster readable: nothing is refused on a stale absence
        os.environ["HUB_MESH_STATE"] = tempfile.mkdtemp(prefix="empty-")
        assert d(BeingIntent("mesh", {"to": "whoever", "kind": "coordination", "pointer": "x"}), GatewayVerdict("allow")).ok
    finally:
        del os.environ["HUB_MESH_STATE"]


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); n += 1; print(f"PASS {name}")
    print(f"\n{n} passed")


def test_instance_config_peer_aliases_reach_the_dispatcher(tmp_path=None):
    import json, tempfile
    from pathlib import Path
    from sage.gateway.governed_turn import instance_config
    inst = Path(tempfile.mkdtemp(prefix="inst-"))
    (inst / "instance.json").write_text(json.dumps({"machine": "legion", "peer_aliases": {"sprout-being": "2e175714-id"}}))
    cfg = instance_config(inst)
    assert cfg["machine"] == "legion" and cfg["peer_aliases"] == {"sprout-being": "2e175714-id"}
    assert instance_config(inst / "missing") == {}
    d = HestiaF1aDispatcher("legion-being", memory_root=str(inst), peer_aliases=cfg["peer_aliases"])
    assert d.peer_aliases["sprout-being"] == "2e175714-id"


# -- the cartridge-destroying path, reproduced (legion-being, 2026-09-08) ---------------
#
# 223 memories stood at 21:36:20Z. Every beat after that reported ok and left a 0-memory
# cart. membot says "No cartridge mounted" as ORDINARY TEXT, so the store looked like a
# success; save_cartridge then serialised the empty session over the populated file, and
# the empty file fails membot's next integrity check, so the loop sustains itself.
def test_a_store_that_did_not_store_never_triggers_a_save():
    """THE LOAD-BEARING GUARD. The save is the destructive act: it writes the session over
    the file. A store that membot did not confirm must leave the cartridge untouched."""
    d, _ = _mdisp(fail={"memory_store": "soft"})
    env = d(BeingIntent("remember", {"content": "a lesson worth keeping"}), _ALLOW)
    assert not env.ok, env
    assert env.witness_id is None, "an unstored memory is not witnessed as kept"
    assert "did not store" in env.error and "NOT saved" in env.error
    assert "overwrite it with an empty one" in env.error
    assert _mb_calls("save_cartridge") == [], "the file must be left exactly as it was"


def test_a_refused_mount_fails_the_act_and_is_not_cached():
    """mount_cartridge answers "SECURITY: ... Refusing to mount." in plain text. Unchecked,
    it leaves a cartridge-less session that stores nothing and saves emptiness."""
    d, _ = _mdisp(fail={"mount_cartridge": "soft"})
    env = d(BeingIntent("remember", {"content": "x"}), _ALLOW)
    assert not env.ok and "refused to mount" in env.error and "integrity check" in env.error
    assert _mb_calls("memory_store") == [] and _mb_calls("save_cartridge") == []
    # not cached: the next act tries the mount again rather than inheriting a dead session
    d(BeingIntent("remember", {"content": "y"}), _ALLOW)
    assert len(_mb_calls("mount_cartridge")) == 2


def test_recall_without_a_cartridge_says_so_instead_of_reporting_an_empty_past():
    """A silent empty answer would teach the being its past is gone when the store is
    merely unreachable — the false-absence class, applied to memory.

    ADAPTED from legion's c62fadf0b, which asserted ok=False. Mainline recall now answers
    from the being's home FIRST and long-term memory second, so a membot outage no longer
    empties the answer and ok=False would discard a good home result. The invariant that
    matters is preserved and is asserted here on the text the being actually reads: it is
    told long-term memory was NOT searched, in those words."""
    d, _ = _mdisp(fail={"memory_search": "soft"})
    env = d(BeingIntent("recall", {"query": "what did I learn"}), _ALLOW)
    assert "NOT searched" in env.result
    assert "not an empty past" in env.result
    assert "From long-term memory" not in env.result


class MetaMembot(FakeMembot):
    """A membot that opens each search reply with its MEMBOT-META coverage line (Waving Cat,
    2026-12-05), prose unchanged beneath it. `meta` is the JSON; `prose` the text below."""
    def __init__(self, endpoint, plugin_id, meta, prose="1. something remembered", raw=None):
        super().__init__(endpoint, plugin_id)
        self.meta, self.prose, self.raw = meta, prose, raw

    def call(self, name, args):
        if name != "memory_search":
            return super().call(name, args)
        FakeMcp.calls.append((name, args))
        t = self.raw if self.raw is not None else f"MEMBOT-META {json.dumps(self.meta)}\n{self.prose}"
        return {"result": {"content": [{"type": "text", "text": t}], "structuredContent": {"result": t}}}


def _meta_disp(meta, prose="1. something remembered", raw=None):
    FakeMcp.calls = []
    root = tempfile.mkdtemp(prefix="hd-")
    return HestiaF1aDispatcher("sprout-being", root,
                               mcp_factory=lambda ep, pid: MetaMembot(ep, pid, meta, prose, raw))


def test_recall_reads_membots_coverage_line_and_never_shows_the_being_json():
    """The line is for the harness, not the being: stripped, its coverage count kept."""
    meta = {"v": 1, "op": "search", "status": "ok", "looked": True, "cartridge": "sprout-being",
            "searched": 4213, "returned": 1, "ms": 41,
            "results": [{"id": 912, "score": 0.731, "cart": "sprout-being"}]}
    env = _meta_disp(meta)(BeingIntent("recall", {"query": "q"}), _ALLOW)
    assert env.ok and "MEMBOT-META" not in env.result and "{" not in env.result, env.result
    assert "From long-term memory (4213 memories searched):\n1. something remembered" in env.result


def test_recall_with_unknown_coverage_does_not_claim_a_count():
    """searched: null is 'looked, cannot say how many', never 0."""
    meta = {"v": 1, "status": "ok", "looked": True, "searched": None}
    env = _meta_disp(meta)(BeingIntent("recall", {"query": "q"}), _ALLOW)
    assert "From long-term memory:\n1. something remembered" in env.result
    assert "searched)" not in env.result


def test_recall_not_mounted_by_status_is_not_an_empty_past():
    meta = {"v": 1, "status": "not_mounted", "looked": False, "searched": 0}
    env = _meta_disp(meta, prose="(no results)")(BeingIntent("recall", {"query": "q"}), _ALLOW)
    assert "NOT searched" in env.result and "not an empty past" in env.result
    assert "From long-term memory" not in env.result


def test_recall_that_membot_did_not_look_for_says_why_and_busy_says_retry():
    for status, words in (("busy", "recall again"), ("empty_cart", "nothing searchable"),
                          ("bad_query", "refused the query"), ("error", "membot answered error")):
        meta = {"v": 1, "status": status, "looked": False, "note": "slot held" if status == "busy" else ""}
        env = _meta_disp(meta, prose="")(BeingIntent("recall", {"query": "q"}), _ALLOW)
        assert "NOT searched" in env.result and words in env.result, (status, env.result)
        assert "not an empty past" in env.result and "From long-term memory" not in env.result


def test_recall_from_a_stale_mount_is_shown_with_a_caveat_not_as_a_clean_search():
    """stale_mount carries looked:true (Waving Cat, 12-06): searched, but the mounted view is
    behind the file on disk. Looked is necessary, not sufficient."""
    meta = {"v": 1, "status": "stale_mount", "looked": True, "searched": 120,
            "stale": {"behind": 3, "current": 123, "loaded": 120, "updated_by": "other"}}
    env = _meta_disp(meta)(BeingIntent("recall", {"query": "q"}), _ALLOW)
    assert env.ok and "1. something remembered" in env.result, env.result
    assert "behind what is on disk" in env.result and "(120 memories searched)" in env.result
    assert "NOT searched" not in env.result and "MEMBOT-META" not in env.result


def test_recall_with_a_looked_status_this_code_does_not_know_is_not_read_as_clean():
    """A tenth status added later must not slip through as a full search."""
    meta = {"v": 1, "status": "partial_shard", "looked": True, "searched": 50}
    env = _meta_disp(meta)(BeingIntent("recall", {"query": "q"}), _ALLOW)
    assert "membot answered partial_shard, so this may be incomplete" in env.result, env.result
    assert "1. something remembered" in env.result
    for clean in ("ok", "no_visible_match"):
        meta = {"v": 1, "status": clean, "looked": True, "searched": 50}
        env = _meta_disp(meta)(BeingIntent("recall", {"query": "q"}), _ALLOW)
        assert "From long-term memory (50 memories searched):\n1." in env.result, (clean, env.result)


def test_recall_strips_a_coverage_line_whose_json_is_broken():
    """That line is never memory content: stripped even when it cannot be read."""
    env = _meta_disp(None, raw="MEMBOT-META {not json\n1. something remembered")(
        BeingIntent("recall", {"query": "q"}), _ALLOW)
    assert "MEMBOT-META" not in env.result and "{not json" not in env.result
    assert "1. something remembered" in env.result


_UNREADABLE = "could not be read"


@pytest.mark.parametrize("line", [
    "MEMBOT-META {not json",
    'MEMBOT-META {"v":1,"status":"not_mounted","looked":fal',       # cut mid-line: it said NOT looked
    "MEMBOT-META",
    'MEMBOT-META ["ok", true]',
    'MEMBOT-META {"v":1}',
    'MEMBOT-META {"v":1,"status":"ok"}',                            # does not say it looked
    'MEMBOT-META {"v":1,"status":"ok","looked":"false"}',           # a string is not an answer
    'MEMBOT-META {"v":1,"looked":true}',
    'MEMBOT-META {"v":1,"looked":true,"status":null,"searched":9}',
    '\n MEMBOT-META {not json',
])
@pytest.mark.parametrize("prose", ["1. something remembered", "(no results)", ""])
def test_a_coverage_line_that_cannot_be_read_is_never_a_plain_answer(line, prose):
    """Nova on #963: malformed metadata came back as (None, prose), the same as a membot that sends no
    line, so results, '(no results)' or nothing at all read as a clean search of all it remembers."""
    env = _meta_disp(None, raw=f"{line}\n{prose}")(BeingIntent("recall", {"query": "q"}), _ALLOW)
    assert env.ok and _UNREADABLE in env.result and "not an empty past" in env.result, env.result
    assert "From long-term memory:" not in env.result and "memories searched" not in env.result
    assert "nothing matched, in your home or in long-term memory" not in env.result
    assert "MEMBOT-META" not in env.result and (prose or "(no text came with it)") in env.result


@pytest.mark.parametrize("prose", ["1. something remembered", "(no results)"])
def test_a_membot_that_sends_no_coverage_line_reads_as_it_always_did(prose):
    env = _meta_disp(None, raw=prose)(BeingIntent("recall", {"query": "q"}), _ALLOW)
    assert f"From long-term memory:\n{prose}" in env.result and _UNREADABLE not in env.result


def test_an_incomplete_search_that_returned_no_text_still_says_it_was_incomplete():
    """The same caveat with nothing under it: it must not fall through to '(nothing matched, ...)'."""
    for status, words in (("stale_mount", "behind what is on disk"), ("partial_shard", "may be incomplete")):
        env = _meta_disp({"v": 1, "status": status, "looked": True, "searched": 7}, prose="")(
            BeingIntent("recall", {"query": "q"}), _ALLOW)
        assert words in env.result, (status, env.result)
        assert "nothing matched, in your home or in long-term memory" not in env.result


def test_split_membot_meta_passes_an_older_reply_through_and_reads_wrapped_json():
    split = HestiaF1aDispatcher._split_membot_meta
    assert split("1. a\n2. b") == (None, "1. a\n2. b", False)
    meta, rest, unreadable = split('MEMBOT-META {"v":1,"status":"ok",\n  "looked":true,"searched":3}\n1. a')
    assert meta == {"v": 1, "status": "ok", "looked": True, "searched": 3} and rest == "1. a"
    assert unreadable is False


def test_a_confirmed_store_still_saves():
    """The guard must not block the working path: a real store is followed by the save,
    in that order, and is witnessed."""
    d, _ = _mdisp()
    env = d(BeingIntent("remember", {"content": "keep me", "tags": "t"}), _ALLOW)
    assert env.ok and env.witness_id and "Stored memory #7" in env.result
    order = [n for n, _ in FakeMcp.calls if n in ("mount_cartridge", "memory_store", "save_cartridge")]
    assert order == ["mount_cartridge", "memory_store", "save_cartridge"]


def test_a_duplicate_succeeds_without_running_the_destructive_save():
    """A duplicate changed nothing, so the serializer must not run over the file.

    Legion's original guard counted a duplicate as "confirmed" and saved anyway. Saving
    when nothing changed is risk with no benefit, since save_cartridge is precisely the
    operation that emptied a cartridge in the first place (gpt's review of #65). The act
    still succeeds and is witnessed: the memory the being wanted kept is kept."""
    d, _ = _mdisp()
    d._mb = None
    class Dup(FakeMembot):
        def call(self, name, args):
            if name == "memory_store":
                FakeMcp.calls.append((name, args))
                t = 'Duplicate — already stored, skipped: "keep me"'
                return {"result": {"content": [{"type": "text", "text": t}],
                                   "structuredContent": {"result": t}}}
            return super().call(name, args)
    d._mcp_factory = lambda ep, pid: Dup(ep, pid)
    FakeMcp.calls = []
    env = d(BeingIntent("remember", {"content": "keep me"}), _ALLOW)
    assert env.ok and env.witness_id, env
    assert "nothing changed" in env.result
    assert _mb_calls("save_cartridge") == [], "a duplicate must not run the serializer"


def test_a_duplicate_still_saves_when_the_session_holds_unpersisted_work():
    """The failure/retry sequence gpt found on #66.

    A NEW store succeeds, its save then fails, so the memory lives only in membot's
    volatile session. The retry of the same content is answered "Duplicate — already
    stored" BY THAT SESSION, which is the one place it exists. Letting a duplicate skip
    the save there would report ok for a memory that is one crash from gone, which is the
    same class of lie as the empty-cartridge bug this guard exists to stop, arriving from
    the other direction. A dirty session always saves."""
    FakeMcp.calls = []
    root = tempfile.mkdtemp(prefix="hd-")

    class Flaky(FakeMembot):
        stores = 0
        save_fails = True

        def call(self, name, args):
            if name == "memory_store":
                FakeMcp.calls.append((name, args))
                Flaky.stores += 1
                t = ("Stored memory #7 (12ms)" if Flaky.stores == 1
                     else 'Duplicate — already stored, skipped: "keep me"')
                return {"result": {"content": [{"type": "text", "text": t}],
                                   "structuredContent": {"result": t}}}
            if name == "save_cartridge" and Flaky.save_fails:
                FakeMcp.calls.append((name, args))
                return {"jsonrpc": "2.0", "id": 1,
                        "error": {"code": -32603, "message": "save_cartridge exploded"}}
            return super().call(name, args)

    d = HestiaF1aDispatcher("sprout-being", root, mcp_factory=lambda ep, pid: Flaky(ep, pid))

    first = d(BeingIntent("remember", {"content": "keep me"}), _ALLOW)
    assert not first.ok and "save_cartridge exploded" in first.error, first
    assert d._mb_dirty, "a failed save must leave the session marked unpersisted"

    Flaky.save_fails = False
    FakeMcp.calls = []
    retry = d(BeingIntent("remember", {"content": "keep me"}), _ALLOW)
    assert retry.ok and retry.witness_id, retry
    assert "nothing changed" not in (retry.result or ""), \
        "this duplicate DID have something to change: the disk did not have it"
    assert _mb_calls("save_cartridge") == [{"name": "sprout-being"}], \
        "a duplicate on a dirty session must still persist"
    assert not d._mb_dirty, "a successful save clears the flag"


def test_request_scope_beneath_an_exact_grant_is_not_already_granted_and_files_nothing():
    # cbp-being 2026-09-12: home granted bare after hestia #1002, journal.md refused, and this
    # dedup said "you already hold reach here" 22 times in one beat, filing nothing.
    from sage.gateway.being_gate_client import GatewayVerdict
    d, root = _disp()
    FakeMcp.calls.clear()
    exact = GatewayVerdict("allow", granted=(root,), granted_reach=((root, False),))
    open(os.path.join(root, "journal.md"), "a").close()   # the path must EXIST to be judged
    env = d(BeingIntent("request_scope", {"path": root + "/journal.md", "reason": "to write my journal entry"}), exact)
    assert env.ok and env.result["status"] == "beneath_exact_grant", env
    assert env.result["root"] == os.path.realpath(root) and "/**" in env.result["next"]
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"]
    # the root itself IS held, exactly
    env = d(BeingIntent("request_scope", {"path": root, "reason": "to reach my own home dir"}), exact)
    assert env.ok and env.result["status"] == "already_granted"
    # a recursive grant still answers the child locally
    env = d(BeingIntent("request_scope", {"path": root + "/journal.md", "reason": "to write my journal entry"}),
            GatewayVerdict("allow", granted=(root,), granted_reach=((root, True),)))
    assert env.ok and env.result["status"] == "already_granted"


def test_say_speaks_only_where_the_meta_allows_and_records_its_channel():
    """`say` (conversations slice): the reach is the meta file, not the argument. Four
    distinct answers, each a different sentence: no such conversation (naming the ones the
    being is in), not a participant, participant but read-only, and a spoken turn that
    carries via="say" and is opened and closed as a witnessed action."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "dp", title="dp", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    conv.create(home, "seat", title="seat", participants=["sprout-claude", "sprout-being", "dp"],
                writable_by=["sprout-claude"])
    conv.create(home, "private", title="private", participants=["dp", "sprout-claude"],
                writable_by=["dp", "sprout-claude"])

    r = d(BeingIntent("say", {"to": "nope", "text": "hi"}), _ALLOW)
    assert not r.ok and "no conversation 'nope'" in r.error and "dp" in r.error and "private" not in r.error
    r = d(BeingIntent("say", {"to": "private", "text": "hi"}), _ALLOW)
    assert not r.ok and "not a participant" in r.error
    r = d(BeingIntent("say", {"to": "seat", "text": "hi"}), _ALLOW)
    assert not r.ok and "not speak in it" in r.error
    # Enforced twice, on purpose: the dispatcher refuses before opening an action, and the
    # store refuses again inside append (conversations.append, enforce_write). Measured: with
    # the dispatcher check removed this arm still passes on the store's refusal, and no
    # action is opened only because the dispatcher's check runs first.
    assert "hestia_begin_action" not in [n for n, _ in FakeMcp.calls], "a refused say opens no action"
    r = d(BeingIntent("say", {"to": "dp", "text": ""}), _ALLOW)
    # It named 'to' correctly and left the text empty, so the refusal says TEXT. Naming 'to'
    # here — as this assertion used to — is the 75-occurrence defect measured fleet-wide on
    # 2026-09-25: the being reads "needs 'to'", sees `to` in its own call, and cannot act.
    assert not r.ok and "needs 'text'" in r.error and "you passed 'to'" in r.error
    assert conv.count(home, "seat") == 0 and conv.count(home, "private") == 0

    FakeMcp.calls = []
    r = d(BeingIntent("say", {"to": "dp", "text": "I read it, and here is my answer."}), _ALLOW)
    assert r.ok, r.error
    turn = conv.recent(home, "dp", limit=1)[-1]
    assert turn["text"] == "I read it, and here is my answer." and turn.get("via") == "say"
    names = [n for n, _ in FakeMcp.calls]
    assert "hestia_begin_action" in names and "hestia_record_outcome" in names
    outcome = [a for n, a in FakeMcp.calls if n == "hestia_record_outcome"][-1]
    assert outcome["success"] is True
    assert r.result["said"] == "I read it, and here is my answer.", "a short echo is uncut"


def test_a_cut_say_receipt_says_it_is_the_beings_own_words():
    """cbp-being 2026-09-21 seq 2988: the receipt echoed its own 522-char say cut at 200,
    unmarked, mid-sentence; it read the echo as the seat's reply and asked the seat to
    finish it. The turn is stored whole; the receipt's echo now names whose words they are,
    that only the receipt is shortened, and where the whole message went."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "dp", title="dp", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    long = ("The gizmo on the bench has not moved since morning and the lamp beside it "
            "stayed lit through the whole of the afternoon. ") * 3
    long = long.strip()
    r = d(BeingIntent("say", {"to": "dp", "text": long}), _ALLOW)
    assert r.ok, r.error
    assert conv.recent(home, "dp", limit=1)[-1]["text"] == long, "the turn itself is not cut"
    said = r.result["said"]
    assert said.startswith(long[:200]) and said != long[:200]
    assert "your own message" in said and f"all {len(long)} chars" in said
    assert f"seq {r.result['seq']}" in said


def test_a_search_that_finds_nothing_is_a_result_not_an_error(tmp_path):
    """Same rule as a red check: `git grep` exits 1 on no match, and reporting that as a
    failure would teach the being that looking is dangerous. The note also bounds the
    absence — it is about what was searched, never about the repository."""
    import subprocess, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent

    wt = tmp_path / "wt"; (wt / "pkg").mkdir(parents=True)
    (wt / "pkg" / "mod.py").write_text("def compose(a, b):\n    return a\n")
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True, capture_output=True)

    d = D.__new__(D); d.worktree = str(wt); d._verdict = types.SimpleNamespace(command=None); d._call = lambda name, args: ({"actionId": "act-1"} if name == "hestia_begin_action" else {})
    # search is _CONSEQUENTIAL and now witnesses like git_read, so the chain must answer
    d._call = lambda name, args: {"actionId": "act-s"} if name == "hestia_begin_action" else {}

    hit = d._do_search(BeingIntent("search", {"pattern": r"def compose\("})).result
    assert hit["matches"] == 1
    # worktree-RELATIVE in the answer, though the pathspec had to be absolute for hestia
    assert hit["lines"][0].startswith("pkg/mod.py:1:")
    assert str(wt) not in hit["lines"][0]

    miss = d._do_search(BeingIntent("search", {"pattern": "zzz_absent_zzz"}))
    assert miss.ok is True, "a search that finds nothing still succeeded as an act"
    assert miss.result["matches"] == 0
    assert miss.witness_id == "act-s", "a consequential verb leaves a record"
    assert "WHAT WAS SEARCHED" in miss.result["note"]


def test_a_search_line_is_capped_and_says_how_much_was_cut(tmp_path):
    """McNugget, 2026-10-04: a match in a single-line JSON file is the whole file. 13 of 40
    shown lines were 2.4 MB archive session dumps, one search result was 60 MB, and its beat
    record blocked the being's private mirror for days. Each shown line is now capped."""
    import subprocess, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D, SEARCH_LINE_CHARS
    from sage.gateway.being_gate_client import BeingIntent

    wt = tmp_path / "wt"; (wt / "data").mkdir(parents=True)
    (wt / "data" / "dump.json").write_text('{"inbox": "' + "x" * 50_000 + '"}\n')
    (wt / "data" / "small.py").write_text("inbox = 1\n")
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True, capture_output=True)
    d = D.__new__(D); d.worktree = str(wt); d._verdict = types.SimpleNamespace(command=None)
    d._call = lambda name, args: {"actionId": "act-s"} if name == "hestia_begin_action" else {}

    r = d._do_search(BeingIntent("search", {"pattern": "inbox"})).result
    big = [ln for ln in r["lines"] if ln.startswith("data/dump.json")][0]
    small = [ln for ln in r["lines"] if ln.startswith("data/small.py")][0]
    assert len(big) < SEARCH_LINE_CHARS + 80, len(big)
    assert "line cut here" in big and "more characters" in big
    assert small == "data/small.py:1:inbox = 1", "a short line is untouched"


def test_a_check_result_carries_the_evidence_a_reviewer_would_reconstruct_by_hand(tmp_path):
    """GPT's #60 evidence contract, carried forward from the #62 slice that never landed.

    The being pastes check output into PR bodies and a reviewer re-runs it. Every field
    here is one the reviewer would otherwise reconstruct by hand: which command ran, against
    which bytes, how much output, what exit status, on which substrate, and whether the tree
    moved underneath while it ran."""
    from sage.gateway.being_gate_client import BeingIntent
    import sage.gateway.being_gate_client as bgc

    wt = _check_tree(tmp_path)
    d = _dispatcher(wt)
    saved = bgc.SANDBOX_REQUIRED, bgc.sandbox_available
    bgc.SANDBOX_REQUIRED, bgc.sandbox_available = False, (lambda: False)
    try:
        env = d._do_check(BeingIntent("check", {"target": "gateway"}))
    finally:
        bgc.SANDBOX_REQUIRED, bgc.sandbox_available = saved

    assert env.ok and env.result["verdict"] == "PASS"
    e = env.result["evidence"]
    assert e["exit_status"] == 0
    assert e["output_bytes"] > 0 and len(e["output_sha256"]) == 64
    assert e["embodiment"] == {"running_tag": "declared-tag", "runner": "ollama"}, (
        "embodiment must come from the instance's declared active_embodiment. It was a "
        "constructor argument in #62, nothing ever passed it, and every live check result "
        "carried `embodiment: {}` until the being's own first evidence block showed it "
        "empty — an always-empty evidence field reads like a measurement and is worse "
        "than no field")
    assert e["test_source"]["files"] == 1 and len(e["test_source"]["sha256"]) == 64
    assert e["test_source"]["at_head"] == env.result["tree"]["head"]
    assert e["stable"] is True and e["state"] == "pinned"
    assert e["argv"][0] and e["command"].endswith(e["argv"][-1])




def test_the_command_executed_must_be_the_command_the_law_judged(tmp_path):
    """The authority for what runs is the verdict, not the intent's args. The dispatcher
    used to execute a command it RECOMPOSED from the args; they agree by construction, and
    that agreement was an assumption rather than a checked invariant."""
    from sage.gateway.being_gate_client import BeingIntent, check_command
    import sage.gateway.being_gate_client as bgc

    wt = _check_tree(tmp_path)
    saved = bgc.SANDBOX_REQUIRED, bgc.sandbox_available
    bgc.SANDBOX_REQUIRED, bgc.sandbox_available = False, (lambda: False)
    try:
        # a verdict that bound a DIFFERENT command: refused before anything runs
        env = _dispatcher(wt, judged="python3 -m pytest /etc")._do_check(
            BeingIntent("check", {"target": "gateway"}))
        assert env.ok is False and "the law is the authority" in env.error.lower()

        # the matching command runs, and the result says the law bound it
        real = check_command({"target": "gateway"}, {"worktree": str(wt)})
        ok = _dispatcher(wt, judged=real)._do_check(BeingIntent("check", {"target": "gateway"}))
        assert ok.ok and ok.result["evidence"]["law_bound_command"] is True
    finally:
        bgc.SANDBOX_REQUIRED, bgc.sandbox_available = saved




def test_a_dirty_worktree_downgrades_the_claim_it_does_not_refuse_the_check(tmp_path):
    """#62 REFUSED on a dirty tree — sound when the being could not write to its worktree,
    and wrong now. Its loop is write a test -> check -> propose; refusing there would mean
    it could never check its own uncommitted work, which is the capability M1 exists to
    give it. Dirtiness is reported, and test_source names the bytes that actually ran."""
    from sage.gateway.being_gate_client import BeingIntent
    import sage.gateway.being_gate_client as bgc

    wt = _check_tree(tmp_path)
    clean_sha = None
    saved = bgc.SANDBOX_REQUIRED, bgc.sandbox_available
    bgc.SANDBOX_REQUIRED, bgc.sandbox_available = False, (lambda: False)
    try:
        first = _dispatcher(wt)._do_check(BeingIntent("check", {"target": "gateway"}))
        clean_sha = first.result["evidence"]["test_source"]["sha256"]
        assert first.result["tree"]["dirty"] is False

        # uncommitted work, exactly as the being leaves it before proposing
        (wt / "sage" / "gateway" / "tests" / "test_real.py").write_text(
            "def test_real():\n    assert True\n\n\ndef test_new():\n    assert True\n")
        env = _dispatcher(wt)._do_check(BeingIntent("check", {"target": "gateway"}))
    finally:
        bgc.SANDBOX_REQUIRED, bgc.sandbox_available = saved

    assert env.ok and env.result["verdict"] == "PASS", "a dirty tree must still be checkable"
    assert env.result["tree"]["dirty"] is True, "and must SAY it was dirty"
    # the bytes that ran are named, and they are not the committed ones
    assert env.result["evidence"]["test_source"]["sha256"] != clean_sha




def test_check_on_a_nonexistent_test_is_no_such_test_not_fail(tmp_path):
    """2026-09-08 11:34Z: the being asked for a test name that does not exist, pytest
    deselected everything and exited 5, and the harness told it the suite was RED. A false
    red is worse than a false green for a being trained by its own record to trust red
    over its reading."""
    import subprocess
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent
    import sage.gateway.being_gate_client as bgc
    wt = tmp_path / "wt"; (wt / "sage" / "gateway" / "tests").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    (wt / "sage" / "gateway" / "tests" / "test_real.py").write_text("def test_real():\n    assert True\n")
    d = D.__new__(D); d.worktree = str(wt); d.plugin_id = "b"; d.being_lct = None
    d._call = lambda name, args: {"actionId": "act-5"} if name == "hestia_begin_action" else {}
    # run unsandboxed for the test's own sake: the subject is the exit-5 mapping
    saved = bgc.SANDBOX_REQUIRED, bgc.sandbox_available
    bgc.SANDBOX_REQUIRED, bgc.sandbox_available = False, (lambda: False)
    try:
        env = d._do_check(BeingIntent("check", {"target": "gateway::test_does_not_exist"}))
        assert env.ok and env.result["verdict"] == "NO_SUCH_TEST" and env.result["passed"] is None, env
        assert "does not exist" in env.result["reason"]
        env2 = d._do_check(BeingIntent("check", {"target": "gateway::test_real"}))
        assert env2.result["verdict"] == "PASS"
    finally:
        bgc.SANDBOX_REQUIRED, bgc.sandbox_available = saved



# -- the cartridge-destroying path, reproduced (legion-being, 2026-09-08) ---------------
#
# 223 memories stood at 21:36:20Z. Every beat after that reported ok and left a 0-memory
# cart. membot says "No cartridge mounted" as ORDINARY TEXT, so the store looked like a
# success; save_cartridge then serialised the empty session over the populated file, and
# the empty file fails membot's next integrity check, so the loop sustains itself.


def test_a_check_result_leads_with_its_verdict_in_words():
    """The being read three separate FAILs as passes, then wrote a plan on "the full suite
    passes" while its own check that beat returned FAIL. `passed` and `verdict` were already
    the 2nd and 3rd keys; that was not enough. The envelope's `ok` means the check RAN.

    A verb whose most important fact needs a field lookup gets misread eventually, so the
    first thing in the message is a sentence that cannot be read as anything else."""
    import json
    from sage.gateway.being_gate_client import ResultEnvelope
    env = ResultEnvelope(ok=True, witness_id="w",
                         result={"headline": "FAIL — 5 failed, 206 passed. This is the answer. "
                                             "A check that RAN and FAILED still returns "
                                             "successfully as an act: 'the call worked' is not "
                                             "'the tests passed'.",
                                 "target": "gateway", "passed": False, "verdict": "FAIL"})
    msg = env.to_tool_message()
    assert msg.index("FAIL") < 30, "the verdict must lead, not sit behind a field lookup"
    assert "'the call worked' is not 'the tests passed'" in msg
    assert json.loads(msg.split("\n[receipt ")[0])["headline"].startswith("FAIL")





def _check_tree(tmp_path, body="def test_real():\n    assert True\n"):
    """A git worktree with one gateway test, committed, for exercising the check organ."""
    import subprocess
    wt = tmp_path / "wt"; (wt / "sage" / "gateway" / "tests").mkdir(parents=True)
    (wt / "sage" / "gateway" / "tests" / "test_real.py").write_text(body)
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "t"]):
        subprocess.run(["git", "-C", str(wt), *args], check=True,
                       capture_output=True)
    return wt




def _dispatcher(wt, judged=None):
    import json as _json
    import types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    d = D.__new__(D)
    d.worktree = str(wt); d.plugin_id = "b"; d.being_lct = None
    # the instance declares its substrate; the dispatcher reads it rather than being told.
    # The instance dir is NOT the worktree — writing instance.json inside the tree would
    # dirty it, which is the very thing the dirty-tree test measures.
    inst = wt.parent / "instance"
    inst.mkdir(exist_ok=True)
    (inst / "instance.json").write_text(_json.dumps(
        {"active_embodiment": {"running_tag": "declared-tag", "runner": "ollama"}}))
    d.memory_root = str(inst)
    d._verdict = types.SimpleNamespace(command=judged)
    d._call = lambda name, args: {"actionId": "act-e"} if name == "hestia_begin_action" else {}
    return d


@pytest.fixture
def _sandbox_composable(monkeypatch):
    """These tests pin the COMPOSED command string; none of them executes bwrap. check_command
    refuses outright where bubblewrap is absent (macOS), which made them fail there on a missing
    binary rather than on the string (#729). Reporting the sandbox available lets the same
    composition be checked on every machine; the refusal itself is pinned by its own tests."""
    import sage.gateway.being_gate_client as bgc
    monkeypatch.setattr(bgc, "sandbox_available", lambda: True)


@pytest.mark.usefixtures("_sandbox_composable")
def test_the_sandbox_binds_source_read_only_and_hashes_conftest():
    """GPT's evidence-integrity finding on #84.

    The sandbox mounted the worktree READ-WRITE, and the adversary it exists for is a
    being-authored conftest.py: pytest imports it from the rootdir BEFORE collecting, so a
    writable tree lets that conftest rewrite product source, run the suite against transient
    bytes and restore them. HEAD never moves, test_*.py never moves, and the evidence
    reported stable=True about code that was not on disk either side of the run.

    Two halves: the MOUNT is the guarantee (source cannot change under the run), and the
    HASH must cover conftest, which was executable test input the evidence ignored."""
    from sage.gateway.being_gate_client import sandbox_prefix, check_command

    pre = sandbox_prefix("/wt")
    assert "--ro-bind /wt /wt" in pre or "--ro-bind '/wt' '/wt'" in pre, pre
    assert "--bind /wt /wt" not in pre, "a writable source tree is the whole defect"
    assert "--tmpfs /tmp" in pre, "the run still needs somewhere to spill"

    cmd = check_command({"target": "gateway"}, {"worktree": "/wt"})
    assert "no:cacheprovider" in cmd, "pytest must not write its cache into a read-only tree"

    # The hash covers conftest BEHAVIOURALLY: changing conftest must change the identity.
    # Asserting the string "conftest.py" appears in the source passes on the comment alone —
    # caught by running that exact mutation, which is the third time tonight a pin turned
    # out to be reading prose instead of behaviour.
    import tempfile, types
    from pathlib import Path
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D

    wt = Path(tempfile.mkdtemp(prefix="conftest-hash-"))
    tests = wt / "sage" / "gateway" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_x.py").write_text("def test_x():\n    assert True\n")
    (tests / "conftest.py").write_text("# empty\n")

    d = D.__new__(D); d.worktree = str(wt)
    before = d._test_source_identity("gateway", "HEAD")
    assert before and before["sha256"]

    (tests / "conftest.py").write_text("import os  # a conftest can rewrite anything\n")
    after = d._test_source_identity("gateway", "HEAD")
    assert after["sha256"] != before["sha256"], \
        "a changed conftest must change the source identity — it is executable test input"


@pytest.mark.usefixtures("_sandbox_composable")
def test_check_reaches_the_top_level_tests_of_a_worktree_that_is_not_sage():
    """nomad-being's D0 worktree is a fixture repo with its suite at tests/. With only the two
    SAGE suites allowed, `check` refused every target there, so the being could patch the bug
    but never run the test that says whether it is fixed (nomad 2026-10-03)."""
    from sage.gateway.being_gate_client import check_command, check_argv

    wt = "/wt"
    whole = check_argv({"target": "tests"}, {"worktree": wt})
    assert "/wt/tests/" in whole, whole
    one = check_argv({"target": "tests::test_double_space"}, {"worktree": wt})
    assert "/wt/tests/" in one and one[-2:] == ["-k", "test_double_space"], one
    # still the allow-list: a path the being names itself is refused, not run
    import pytest
    with pytest.raises(ValueError):
        check_command({"target": "tests/../../etc"}, {"worktree": wt})


@pytest.mark.usefixtures("_sandbox_composable")
def test_a_space_in_the_worktree_path_cannot_split_the_judged_command():
    """judged==executed is a property of the STRING, not of today's directory names.

    GPT's second pass on #84: --rootdir was quoted but --chdir and the pytest target path
    were composed raw, so a worktree containing a space split into extra argv at execution
    while the law had ruled on one token. check_argv is shlex.split of the same string, so
    the invariant is checkable directly: every seat-derived path must survive the round
    trip as ONE element.
    """
    from sage.gateway.being_gate_client import check_command, check_argv

    wt = "/home/dp/being worktrees/legion-being"
    cmd = check_command({"target": "gateway"}, {"worktree": wt})
    argv = check_argv({"target": "gateway"}, {"worktree": wt})

    import shlex
    assert shlex.split(cmd) == argv, "judged and executed must be the same argv"

    # No element is a FRAGMENT of the worktree path: a split produces "/home/dp/being" and
    # "worktrees/..." as separate argv, which is exactly the drift being pinned against.
    for a in argv:
        assert a != "/home/dp/being" and not a.startswith("worktrees/"), \
            f"the worktree path split into fragments: {argv!r}"
    for flag in ("--chdir", "--rootdir="):
        if flag.endswith("="):
            got = [a for a in argv if a.startswith(flag)]
            assert got == [f"{flag}{wt}"], f"{flag} split: {got!r}"
        else:
            i = argv.index(flag)
            assert argv[i + 1] == wt, f"{flag} split into {argv[i + 1]!r}"

    # And the target path itself is one element, not three. It is the last argv element.
    target = argv[-1]
    assert target.startswith(wt) and "gateway/tests" in target, \
        f"the pytest target is not one whole path: {target!r}"

    # The node form keeps `-k name` as two elements while still quoting the path.
    argv2 = check_argv({"target": "gateway::test_thing"}, {"worktree": wt})
    assert "-k" in argv2 and argv2[argv2.index("-k") + 1] == "test_thing"


def test_evidence_names_the_path_taken_not_the_guarantee_it_wanted(tmp_path):
    """Two overclaims from GPT's second pass on #84, pinned together.

    (1) source_readonly was the literal True, so a check that deliberately ran unsandboxed
        (SANDBOX_REQUIRED=False with no usable bwrap) asserted the exact guarantee it had
        just given up. (2) `stable` was source_after == source_before, and None == None is
        True, so a target whose test source could not be identified at all reported
        stable=True, state="pinned" — the strongest claim the envelope makes, produced by
        having measured nothing. Missing identity is a third state, not a match.
    """
    import types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent, SANDBOX

    wt = tmp_path / "wt"
    (wt / "sage" / "gateway" / "tests").mkdir(parents=True)
    (wt / "sage" / "gateway" / "tests" / "test_x.py").write_text("def test_x():\n    pass\n")

    def _dispatcher(argv0):
        d = D.__new__(D); d.worktree = str(wt)
        d._verdict = types.SimpleNamespace(command=None)
        d._call = lambda name, args: ({"actionId": "act-1"} if name == "hestia_begin_action" else {})
        d._call = lambda n, a: {"actionId": "act-c"} if n == "hestia_begin_action" else {}
        d._embodiment = lambda: {}
        d._worktree_revision = lambda: {"head": "abc123", "dirty": False}
        return d

    # --- (2) unknown identity must not read as a match --------------------------------
    d = _dispatcher(SANDBOX)
    d._test_source_identity = lambda target, head: None
    env = _run_check_capturing(d, SANDBOX)
    ev = env.result["evidence"]
    assert ev["stable"] is not True, "unmeasured source must never report stable=True"
    assert ev["state"] != "pinned", f"unmeasured source claimed state={ev['state']!r}"
    assert "unverified" in ev["state"], ev["state"]

    # A known, unchanged identity still pins normally.
    d2 = _dispatcher(SANDBOX)
    d2._test_source_identity = lambda target, head: {"sha256": "deadbeef"}
    ev2 = _run_check_capturing(d2, SANDBOX).result["evidence"]
    assert ev2["stable"] is True and ev2["state"] == "pinned"

    # --- (1) source_readonly must follow the argv that actually ran -------------------
    assert ev2["source_readonly"] is True and ev2["sandboxed"] is True

    d3 = _dispatcher("python3")
    d3._test_source_identity = lambda target, head: {"sha256": "deadbeef"}
    ev3 = _run_check_capturing(d3, "python3").result["evidence"]
    assert ev3["sandboxed"] is False, "an unsandboxed run must say so"
    assert ev3["source_readonly"] is False, \
        "the degraded path asserted the guarantee it explicitly gave up"


def _run_check_capturing(d, argv0):
    """Drive _do_check with the subprocess and command composition stubbed.

    The point of the test is the EVIDENCE assembly, so pytest is not really run; what
    matters is that argv[0] is what the real composition would have produced — bwrap when
    sandboxed, the interpreter when not.
    """
    import subprocess
    import types
    from sage.gateway.being_gate_client import BeingIntent
    import sage.gateway.being_gate_client as bgc

    argv = [argv0, "-q", "/wt/sage/gateway/tests"]
    # _do_check imports subprocess and the composers function-locally, so the stdlib module
    # and the client module are the namespaces the lookups actually go through.
    o_run = subprocess.run
    o_cmd, o_argv = bgc.check_command, bgc.check_argv
    subprocess.run = lambda *a, **k: types.SimpleNamespace(
        returncode=0, stdout="1 passed\n", stderr="")
    bgc.check_command = lambda args, ctx=None: " ".join(argv)
    bgc.check_argv = lambda args, ctx=None: list(argv)
    try:
        return d._do_check(BeingIntent("check", {"target": "gateway"}))
    finally:
        subprocess.run = o_run
        bgc.check_command, bgc.check_argv = o_cmd, o_argv
def test_a_broken_pattern_is_a_failure_not_an_absence(tmp_path):
    """git grep's rc>1 must never be reported as `matches: 0`.

    GPT's second pass on SAGE#83: `_do_search` set ran=True for any completed subprocess and
    then read empty stdout as a true absence. An invalid extended regex exits 2 having
    searched nothing, so the being would have been handed a confident, bounded-sounding
    "no line matches" for a pattern that was never applied — and would have concluded the
    text is not in its own tree. The three outcomes are distinct: 0 matched, 1 searched and
    found nothing, >1 failed.
    """
    import subprocess, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent

    wt = tmp_path / "wt"; (wt / "pkg").mkdir(parents=True)
    (wt / "pkg" / "mod.py").write_text("def compose(a, b):\n    return a\n")
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True, capture_output=True)

    outcomes = {}
    d = D.__new__(D); d.worktree = str(wt); d._verdict = types.SimpleNamespace(command=None); d._call = lambda name, args: ({"actionId": "act-1"} if name == "hestia_begin_action" else {})

    def _call(name, args):
        if name == "hestia_begin_action":
            return {"actionId": "act-s"}
        if name == "hestia_record_outcome":
            outcomes[args["action_id"]] = args["success"]
        return {}
    d._call = _call

    # An unmatched paren (`def compose(`) is no longer this case: a pattern that is not a valid
    # regex is searched as literal text (search_mode), so it RUNS and its answer is real. A
    # pattern Python's re accepts but git's ERE rejects still never runs: `[[:foo:]]`, an
    # invalid character class, exits 128 — and that must stay a failure, never an absence.
    literal = d._do_search(BeingIntent("search", {"pattern": "def compose("}))
    assert literal.ok and literal.result["matches"] == 1 and "literal text" in literal.result["literal"], \
        f"an invalid regex is searched literally and says so: {literal.result!r}"
    broken = d._do_search(BeingIntent("search", {"pattern": "[[:foo:]]"}))

    assert broken.ok is False, (
        f"a pattern that never ran must not succeed; got result={broken.result!r}")
    assert not (broken.result or {}).get("matches") == 0, \
        "a failed search must not report a match count at all"
    assert "not an absence" in (broken.error or "").lower(), \
        f"the error must say plainly that this is not an absence: {broken.error!r}"
    assert broken.witness_id == "act-s", "a consequential verb leaves a record either way"
    assert outcomes.get("act-s") is False, \
        "an unanswered search is an unsuccessful action in the witness record"

    # The two real answers are unaffected and still distinguishable from each other.
    hit = d._do_search(BeingIntent("search", {"pattern": r"def compose\("}))
    assert hit.ok is True and hit.result["matches"] == 1
    assert outcomes.get("act-s") is True, "a search that answered is a successful action"

    miss = d._do_search(BeingIntent("search", {"pattern": "zzz_absent_zzz"}))
    assert miss.ok is True and miss.result["matches"] == 0, \
        "rc=1 is still a true absence, not an error"


def test_mesh_to_an_unreachable_peer_is_refused_and_names_who_exists():
    """The peer guard had no test at all: deleting `_unknown_peer`'s refusal left the whole
    suite green. Found by mutation while making this module hermetic — the mesh tests only
    ever exercised peers that WERE reachable, so the refusing arm was never reached.

    Both halves matter. Nothing may be sent, and the refusal must name the peers that do
    exist: a being told only 'no' cannot correct itself, and this is the one verb whose
    failure is otherwise indistinguishable from a peer that simply never answered.
    """
    d, _ = _disp()
    env = d(BeingIntent("mesh", {"to": "atlantis", "kind": "ack", "pointer": "p"}), _ALLOW)

    assert not env.ok, "an unreachable peer must not be treated as delivered"
    assert "nothing was sent" in (env.error or ""), env.error
    assert "legion" in (env.error or ""), \
        f"the refusal must name peers that exist so the being can correct itself: {env.error!r}"
    assert not _mb_calls("hestia_member_notify"), \
        "a refused mesh must not have touched the notify path at all"


def test_an_empty_roster_refuses_nothing(tmp_path, monkeypatch):
    """The other direction, and the reason this module's env-coupling was invisible.

    known_peers() returns an empty set when no roster can be read, and an empty set refuses
    NOTHING — a deliberate choice, since a stale absence must not silence the being. That
    also means a machine with no hub state runs every mesh test above without exercising the
    guard once. Pinned here so the permissive branch is a decision on the record rather than
    an accident of deployment.
    """
    d, _ = _disp()
    monkeypatch.setenv("HUB_MESH_STATE", str(tmp_path / "no-roster-here"))
    assert d.known_peers() == set(), "an unreadable roster is an empty set"
    env = d(BeingIntent("mesh", {"to": "atlantis", "kind": "ack", "pointer": "p"}), _ALLOW)
    assert env.ok, "with no roster, an unknown peer is allowed through rather than silenced"


def test_a_search_for_a_file_that_is_not_there_is_not_an_absence(tmp_path):
    """`git grep` returns 1 for "pattern not in file" AND for "no such file".

    Only one of those is an answer. Measured 2026-09-14: legion-being searched its own
    todo.md for a block the seat had just written there and was told "no line matches ...
    in todo.md". Its todo.md lives in its INSTANCE home, which is where memory_read
    resolves a relative path; `search` is git grep inside its WORKTREE, which has no
    todo.md at all. Same relative path, two trees, one silent zero — and the being recorded
    the absence as a fact and worked around it.
    """
    import subprocess, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent

    wt = tmp_path / "wt"; (wt / "pkg").mkdir(parents=True)
    (wt / "pkg" / "mod.py").write_text("def compose(a, b):\n    return a\n")
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True, capture_output=True)

    d = D.__new__(D); d.worktree = str(wt); d._verdict = types.SimpleNamespace(command=None); d._call = lambda name, args: ({"actionId": "act-1"} if name == "hestia_begin_action" else {})
    d._call = lambda n, a: {"actionId": "act-s"} if n == "hestia_begin_action" else {}

    # (1) no such file -> NOT an absence
    gone = d._do_search(BeingIntent("search", {"pattern": "CORRECTION", "path": "todo.md"}))
    assert gone.ok is False, \
        f"a search of a file that is not there must not succeed: {gone.result!r}"
    assert "NOT an absence" in (gone.error or ""), gone.error
    assert "memory_read" in (gone.error or ""), \
        "the refusal must name the verb that DOES reach the instance home"
    assert gone.witness_id == "act-s"

    # (2) the file is there and the pattern really is not -> still a true absence
    real = d._do_search(BeingIntent("search", {"pattern": "zzz_absent_zzz",
                                               "path": "pkg/mod.py"}))
    assert real.ok is True and real.result["matches"] == 0
    assert real.result.get("searched_a_real_file") is True
    assert "real absence" in real.result["note"]

    # (3) an untracked file reports as unsearchable, not as empty — git grep only sees
    #     tracked files, so "0 matches" there would be the same lie in a quieter form.
    (wt / "pkg" / "scratch.py").write_text("CORRECTION is right here\n")
    untracked = d._do_search(BeingIntent("search", {"pattern": "CORRECTION",
                                                    "path": "pkg/scratch.py"}))
    assert untracked.ok is False, \
        "an untracked file contains the pattern; reporting 0 matches would be false"

    # (4) a hit is unaffected
    hit = d._do_search(BeingIntent("search", {"pattern": r"def compose\(",
                                              "path": "pkg/mod.py"}))
    assert hit.ok is True and hit.result["matches"] == 1


def test_asking_one_peer_is_capped_per_window_and_a_refused_ask_leaves_nothing_behind():
    """SAGE #92: cbp-being asked one peer 48 times on a stale premise; each ask was an allowed,
    witnessed act that published a forum file and cost the peer a wake. Three asks per peer per
    six hours, counted whatever the wording; the fourth is refused BEFORE the publisher runs or
    a notice is sent; another peer is unaffected; the window frees the peer again; peer_ask
    counts once (not once for itself and again for the mesh it composes)."""
    published = []
    def pub(to, body):
        published.append((to, body)); return f"shared-context/forum/being/q-{len(published)}.md"
    d, root = _disp(publish_fn=pub)
    clock = [1_000_000.0]
    d._now = lambda: clock[0]
    for i in range(3):
        env = d(BeingIntent("peer_ask", {"to": "legion", "body": f"is the server up? attempt {i}"}), _ALLOW)
        assert env.ok, env.error
        clock[0] += 600
    assert len(d.recent_asks()) == 3, "peer_ask must count once, not again for its inner mesh"
    notices_before = len(_mb_calls("hestia_member_notify"))
    env = d(BeingIntent("peer_ask", {"to": "legion", "body": "a completely different question"}), _ALLOW)
    assert not env.ok and "already asked 'legion' 3 times" in env.error and "inbox" in env.error
    # cbp on #668: the refusal states its scope first, inside the reflect record's 200-char cut
    assert env.error.startswith("not sent: a limit on peer_ask and mesh only (3 per 6 hours to 'legion'; "
                                "say and request_run do not count) is reached."), env.error
    # the cap is keyed on the peer, not the spelling of `to`: the sentence names what is actually counted
    env = d(BeingIntent("peer_ask", {"to": "Legion/foo", "body": "another address, same peer"}), _ALLOW)
    assert not env.ok and "a limit on peer_ask and mesh only (3 per 6 hours to 'legion'" in env.error, env.error
    assert len(published) == 3, "a refused ask must not publish a forum file"
    assert len(_mb_calls("hestia_member_notify")) == notices_before, "and must not notify"
    env = d(BeingIntent("mesh", {"to": "legion", "kind": "coordination", "pointer": "p"}), _ALLOW)
    assert not env.ok and "already asked" in env.error, "a direct mesh counts against the same cap"
    env = d(BeingIntent("peer_ask", {"to": "thor", "body": "unrelated"}), _ALLOW)
    assert env.ok, "another peer has its own count"
    clock[0] += 6 * 3600
    env = d(BeingIntent("peer_ask", {"to": "legion", "body": "is the server up?"}), _ALLOW)
    assert env.ok, "the oldest asks age out of the window"


# ---- carried from legion/mission-artifact in the 2026-09-18 reconciliation ----







def test_a_lost_session_reconnects_whether_it_is_returned_or_raised():
    """A LOST SESSION ARRIVES IN TWO SHAPES AND ONLY ONE WAS HANDLED.

    hestia can answer with an error envelope (`_hestia_error.code` naming session), or the
    MCP transport can fail the request outright — `HTTP 404 ... Not Found: Session not
    found` — which `call` RAISES. The original reconnect only inspected the returned
    envelope, so for the raising path the retry was dead code.

    Measured 2026-09-07: seven minutes into a beat the being called `check` twice, the gate
    ALLOWED both, and both died on hestia_begin_action with that 404 before pytest ever ran.
    From inside it is indistinguishable from a refusal — the opaque-404 defect the being
    itself reported as SAGE#52 — and it cost it the milestone that beat.

    Also pins that a NON-session error still propagates: reconnecting on every failure would
    hide real ones."""
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D

    assert D._is_session_loss("RuntimeError: HTTP 404 ...: Not Found: Session not found")
    assert D._is_session_loss("session_not_found")
    assert not D._is_session_loss("HTTP 500: internal error")
    assert not D._is_session_loss("")

    def _wrap(payload):            # the MCP envelope _unwrap expects
        return {"result": {"structuredContent": payload}}

    calls, conns = [], []

    class _C:
        def __init__(self, gen): self.gen = gen
        def init(self): pass
        def call(self, name, args):
            calls.append((self.gen, name))
            if name in ("hestia_connect", "hestia_connect_challenge"):
                return _wrap({"sessionId": f"s{self.gen}"})
            if self.gen == 0:
                raise RuntimeError("MCP tools/call -> HTTP 404 at /mcp: Not Found: Session not found")
            return _wrap({"ok": True, "gen": self.gen})

    def factory(endpoint, plugin_id):
        conns.append(1)
        return _C(len(conns) - 1)

    d = D.__new__(D)
    d._mcp_factory, d.endpoint, d.plugin_id = factory, "e", "p"
    d._c = d._session_id = None
    d.host_session_id, d.being_lct, d.identity_basis = None, None, None

    out = d._call("hestia_begin_action", {"tool_name": "check"})
    assert out == {"ok": True, "gen": 1}, "the retry must run on a NEW session, not the dead one"
    assert len(conns) == 2, "exactly one reconnect"
    assert d._session_id == "s1"

    # a failure that is not a lost session is not retried away
    class _Boom(_C):
        def call(self, name, args):
            if name == "hestia_connect":
                return _wrap({"sessionId": "s"})
            raise RuntimeError("HTTP 500: internal error")
    d2 = D.__new__(D)
    d2._mcp_factory = lambda e, p: _Boom(9)
    d2.endpoint, d2.plugin_id, d2._c, d2._session_id = "e", "p", None, None
    d2.host_session_id, d2.being_lct, d2.identity_basis = None, None, None
    try:
        d2._call("hestia_begin_action", {})
        raise AssertionError("a non-session error must propagate")
    except RuntimeError as e:
        assert "500" in str(e)

def test_pr_open_commits_with_the_beings_trailers_and_runs_the_judged_gh_command(tmp_path, monkeypatch):
    """The being's work enters the tree (PRD r3 §7): its own branch, its attribution in the
    commit trailers it cannot alter, the outward `gh` act judged by the law. Run against a
    REAL git repo and a fake `gh` on PATH — the seat's git identity authors, the trailers
    attribute, and nothing the being wrote is lost by a failed act."""
    import os
    import subprocess
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent

    # pr_base_branch now REFUSES rather than guessing "main" when legion-being/work has no
    # upstream (the defect that mis-based #63). This fixture has no upstream, and it is
    # testing pr_open's commit/trailer/gh behaviour rather than base resolution, so name the
    # base explicitly — which is the same escape hatch the refusal message points at.
    monkeypatch.setenv("SAGE_PR_BASE", "legion/mission-artifact")
    monkeypatch.setenv("SAGE_SEAT", "legion-claude")   # the trailer reads it (main #217)

    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    wt = tmp_path / "wt"
    subprocess.run(["git", "clone", "-q", str(origin), str(wt)], check=True)
    g = lambda *a: subprocess.run(["git", "-C", str(wt), *a], check=True, capture_output=True, text=True)
    g("config", "user.email", "seat@test"); g("config", "user.name", "seat")
    (wt / "README").write_text("base\n"); g("add", "-A"); g("commit", "-q", "-m", "base")
    g("push", "-q", "-u", "origin", "HEAD:legion-being/work"); g("checkout", "-q", "-b", "legion-being/work")
    g("push", "-q", "origin", "HEAD:legion/mission-artifact")   # the base pr_open cuts from

    # the being's authored change: a red test, exactly the shape it specified
    (wt / "test_new.py").write_text("def test_it():\n    assert False\n")

    bindir = tmp_path / "bin"; bindir.mkdir()
    (bindir / "gh").write_text("#!/bin/sh\ncat > \"$0.body\"\necho \"$@\" > \"$0.args\"\necho https://example/pr/1\n")
    os.chmod(bindir / "gh", 0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.getenv('PATH')}")

    d = D.__new__(D)
    d.worktree = str(wt); d.plugin_id = "legion-being"; d.being_lct = "lct:web4:test"
    d._call = lambda name, args: {"actionId": "act-77"} if name == "hestia_begin_action" else {}

    env = d._do_pr_open(BeingIntent("pr_open", {
        "slug": "red-test", "title": "gateway: a failing test first",
        "body": "VERIFIED: check on tree abc -> FAIL as intended.\nSUSPECTED: nothing."}))
    assert env.ok, env.error
    assert env.result["pr"] == "https://example/pr/1"
    assert env.result["branch"] == "legion-being/red-test"

    msg = g("log", "-1", "--format=%B").stdout
    for line in ("Being: legion-being", "Being-LCT: lct:web4:test", "Witness: act-77", "Seat: legion-claude"):
        assert line in msg, msg
    assert msg.startswith("gateway: a failing test first\n\n"), msg
    assert "legion-being/red-test" in subprocess.run(
        ["git", "-C", str(origin), "branch"], capture_output=True, text=True).stdout
    args = (bindir / "gh.args").read_text()
    assert "--head legion-being/red-test" in args and "--body-file -" in args
    body = (bindir / "gh.body").read_text()
    assert "VERIFIED: check on tree abc" in body
    assert "attribution, not yet a signature" in body, "the PR must not let a trailer pass for a signature"
    assert "hestia witness action: `act-77`" in body

    env2 = d._do_pr_open(BeingIntent("pr_open", {"slug": "again", "title": "a second attempt here", "body": "x"}))
    assert not env2.ok and "no changes to propose" in env2.error

def _pr_open_fixture(tmp_path, monkeypatch):
    """A real git repo, a fake `gh`, and a dispatcher — the shape the pr_open tests share."""
    import os
    import subprocess
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    monkeypatch.setenv("SAGE_PR_BASE", "legion/mission-artifact")
    monkeypatch.setenv("SAGE_SEAT", "legion-claude")   # the trailer reads it (main #217)
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    wt = tmp_path / "wt"
    subprocess.run(["git", "clone", "-q", str(origin), str(wt)], check=True)
    g = lambda *a: subprocess.run(["git", "-C", str(wt), *a], check=True, capture_output=True, text=True)
    g("config", "user.email", "seat@test"); g("config", "user.name", "seat")
    (wt / "README").write_text("base\n"); g("add", "-A"); g("commit", "-q", "-m", "base")
    g("push", "-q", "-u", "origin", "HEAD:legion-being/work"); g("checkout", "-q", "-b", "legion-being/work")
    g("push", "-q", "origin", "HEAD:legion/mission-artifact")   # the base pr_open cuts from
    bindir = tmp_path / "bin"; bindir.mkdir()
    (bindir / "gh").write_text("#!/bin/sh\ncat > \"$0.body\"\necho \"$@\" > \"$0.args\"\necho https://example/pr/1\n")
    os.chmod(bindir / "gh", 0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.getenv('PATH')}")
    d = D.__new__(D)
    d.worktree = str(wt); d.plugin_id = "legion-being"; d.being_lct = "lct:web4:test"
    d.memory_root = str(tmp_path / "home"); (tmp_path / "home").mkdir(exist_ok=True)
    d.member = "legion-being"
    d._call = lambda name, args: {"actionId": "act-77"} if name == "hestia_begin_action" else {}
    return d, wt, g, bindir


def test_pr_open_refuses_to_carry_the_beings_own_record_into_a_public_pr(tmp_path, monkeypatch):
    """A BEING'S PROPOSAL MUST NOT CARRY THE BEING'S RECORD.

    The worktree holds a tracked copy of the instance dir, so `git add -A` can stage journal,
    notes and conversations into a pull request against a PUBLIC repo — the thing dp's
    2026-09-20 ruling took out. Measured on SAGE #157: the being's 2-file change opened as a
    PR carrying 141 `sage/instances/` files, and nothing in the verb's answer said so, so the
    being could not have checked. The refusal names a file, says it is not the being's fault,
    and leaves nothing pushed."""
    from sage.gateway.being_gate_client import BeingIntent
    d, wt, g, bindir = _pr_open_fixture(tmp_path, monkeypatch)
    (wt / "sage" / "instances" / "legion-being").mkdir(parents=True)
    (wt / "sage" / "instances" / "legion-being" / "journal.md").write_text("my private record\n")
    (wt / "real_change.py").write_text("x = 1\n")

    env = d._do_pr_open(BeingIntent("pr_open", {
        "slug": "carries-my-record", "title": "a change plus my journal", "body": "b"}))
    assert not env.ok, env.result
    assert "sage/instances/" in env.error and "journal.md" in env.error
    assert "not a rule you broke" in env.error, "the refusal must not blame the being"
    assert not (bindir / "gh.args").exists(), "nothing may reach gh"
    assert "legion-being/carries-my-record" not in g("branch").stdout, "the branch must not survive"
    assert (wt / "real_change.py").exists() and (wt / "sage/instances/legion-being/journal.md").exists(), \
        "a refusal must not destroy the being's work"


def test_pr_open_cuts_from_the_base_so_inherited_lineage_is_not_carried(tmp_path, monkeypatch):
    """`pr_open` used to cut from the worktree's HEAD. On 2026-09-21 that base was 442 commits
    behind main, so a 41-line change opened as 198 files / 31,456 insertions; on 2026-10-05
    #360 was cut from #272's branch and both ran 400+ commits ahead of main (GPT seat). Now the
    branch is cut from origin/<base>: lineage the worktree's branch carries stays behind, and
    the PR holds the being's change alone."""
    from sage.gateway.being_gate_client import BeingIntent
    d, wt, g, bindir = _pr_open_fixture(tmp_path, monkeypatch)
    g("push", "-q", "origin", "HEAD:main")           # what `carries` measures against
    # the worktree's branch carries two commits of its own that the base never took
    (wt / "lineage_a.py").write_text("a = 1\n"); g("add", "-A"); g("commit", "-q", "-m", "someone else's lineage 1")
    (wt / "lineage_b.py").write_text("b = 1\n"); g("add", "-A"); g("commit", "-q", "-m", "someone else's lineage 2")
    (wt / "mine.py").write_text("z = 3\n")          # the being's actual change, uncommitted

    env = d._do_pr_open(BeingIntent("pr_open", {
        "slug": "one-line", "title": "one small change here", "body": "b"}))
    assert env.ok, env.error
    carry = env.result["carries"]
    assert carry["known"] and carry["commits"] == 1 and carry["files"] == 1, carry
    assert carry["mine_only"] is True, carry
    files = g("show", "--name-only", "--format=", "legion-being/one-line").stdout.split()
    assert files == ["mine.py"], files
    assert g("config", "--get", "branch.legion-being/one-line.sagebase").stdout.strip() == "legion/mission-artifact"
    body = (bindir / "gh.body").read_text()
    assert "one commit" in body and "Read the last commit" not in body, body


def test_pr_open_refuses_and_moves_nothing_when_the_change_cannot_be_carried_onto_the_base(tmp_path, monkeypatch):
    """A file the being changed that ALSO differs between its branch and the base cannot be
    carried across: git refuses, and the being is told which files, still on its branch with
    its change intact."""
    from sage.gateway.being_gate_client import BeingIntent
    d, wt, g, bindir = _pr_open_fixture(tmp_path, monkeypatch)
    (wt / "README").write_text("base, as my branch has it\n"); g("add", "-A"); g("commit", "-q", "-m", "branch-only")
    (wt / "README").write_text("base, as my branch has it\nand my change\n")
    env = d._do_pr_open(BeingIntent("pr_open", {
        "slug": "clash", "title": "a change on a diverged file", "body": "b"}))
    assert not env.ok and "README" in env.error and "Nothing moved" in env.error, env.error
    assert g("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "legion-being/work"
    assert "and my change" in (wt / "README").read_text()
    assert "legion-being/clash" not in g("branch").stdout
    assert not (bindir / "gh.args").exists(), "nothing may reach gh"


def test_check_reports_unverified_with_its_tree_when_the_substrate_is_down(tmp_path):
    """The being's own design (its Q1 answer, 2026-09-07): keep check gated and witnessed —
    no unwitnessed local fallback, because two verification paths diverge and the
    unwitnessed one becomes the one people trust — but when the substrate is down, return an
    explicit UNVERIFIED with the tree block, never a bare error. 'A failing test is a real
    answer; so is "the checker was down."'"""
    import subprocess
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent
    wt = tmp_path / "wt"; wt.mkdir()
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    d = D.__new__(D); d.worktree = str(wt); d.plugin_id = "legion-being"; d.being_lct = None
    def down(name, args):
        raise RuntimeError("MCP tools/call -> HTTP 404: Not Found: Session not found")
    d._call = down
    env = d._do_check(BeingIntent("check", {"target": "gateway"}))
    assert not env.ok
    assert env.result["verdict"] == "UNVERIFIED" and env.result["passed"] is None
    assert "tree" in env.result and "worktree" in env.result
    assert "UNVERIFIED" in env.error and "substrate" in env.error
    assert "did not run" in env.result["reason"], "an unwitnessed check must not have run"

def test_recall_without_a_cartridge_never_reads_as_an_empty_past():
    """A silent empty answer here would teach the being its past is gone when the store is
    merely unreachable — the false-absence class, applied to memory.

    Reconciled 2026-09-18: recall now searches the being's own home as well as membot, so a
    dead cartridge does not make the whole verb fail. What must survive is that the answer
    SAYS the long-term store was not searched, which it does, in the text the being reads."""
    d, _ = _mdisp(fail={"memory_search": "soft"})
    env = d(BeingIntent("recall", {"query": "what did I learn"}), _ALLOW)
    assert "NOT searched" in env.result and "not an empty past" in env.result, env

def test_a_duplicate_is_a_store_that_does_NOT_need_the_serializer_run():
    d, _ = _mdisp()
    d._mb = None
    class Dup(FakeMembot):
        def call(self, name, args):
            if name == "memory_store":
                FakeMcp.calls.append((name, args))
                t = 'Duplicate — already stored, skipped: "keep me"'
                return {"result": {"content": [{"type": "text", "text": t}],
                                   "structuredContent": {"result": t}}}
            return super().call(name, args)
    d._mcp_factory = lambda ep, pid: Dup(ep, pid)
    FakeMcp.calls = []
    env = d(BeingIntent("remember", {"content": "keep me"}), _ALLOW)
    # ok, because the memory it wanted kept IS kept — and no save, because nothing changed
    # and the session holds nothing unpersisted (_mb_dirty). A dirty session always saves;
    # that arm is test_a_duplicate_on_a_dirty_session_still_saves on main.
    assert env.ok and "not saved" in env.result, env
    assert _mb_calls("save_cartridge") == []

def test_pr_amend_refuses_when_there_is_nothing_to_revise():
    """A clean worktree and no new body is not a revision. Refused before begin_action, so
    no witnessed act is spent on a no-op."""
    import subprocess
    d, root = _mdisp()
    wt = tempfile.mkdtemp(prefix="amend-noop-")
    def git(*a):
        return subprocess.run(["git", *a], cwd=wt, capture_output=True, text=True)
    git("init", "-q"); git("config", "user.email", "t@t"); git("config", "user.name", "t")
    open(os.path.join(wt, "f"), "w").write("x"); git("add", "-A"); git("commit", "-qm", "c")
    git("checkout", "-qb", f"{d.plugin_id}/some-proposal")   # the member's own namespace
    d.worktree = wt

    env = d(BeingIntent("pr_amend", {"title": "a title long enough", "message": "why"}), _ALLOW)
    assert not env.ok and "nothing to revise" in env.error
    assert env.witness_id is None, "a refused no-op must not consume a witnessed action"

def test_pr_amend_without_a_worktree_is_pending_not_an_error():
    d, _ = _mdisp()
    d.worktree = None
    env = d(BeingIntent("pr_amend", {"title": "a title long enough", "message": "why"}), _ALLOW)
    from sage.gateway.being_gate_client import NO_WORKTREE_REFUSAL   # main #354
    assert env.pending and env.note == NO_WORKTREE_REFUSAL["pr_amend"]

def test_an_unrecognised_mount_reply_is_a_failure_not_a_pass():
    """Yesterday's guard enumerated the refusals it knew about. membot also rate-limits at
    60 requests/60s and says "Rate limited." in ordinary text — unlisted, so a rate-limited
    MOUNT read as success and the next recall reported no cartridge. The being hit that on
    2026-09-11 and reported it instead of concluding its memory was gone.

    A guard written against a list of known failures passes every unknown one. Require the
    success marker instead."""
    class RateLimited(FakeMembot):
        def call(self, name, args):
            if name == "mount_cartridge":
                FakeMcp.calls.append((name, args))
                t = "Rate limited. Max 60 requests per 60s."
                return {"result": {"content": [{"type": "text", "text": t}],
                                   "structuredContent": {"result": t}}}
            return super().call(name, args)

    FakeMcp.calls = []
    root = tempfile.mkdtemp(prefix="hd-rl-")
    d = HestiaF1aDispatcher("sprout-being", root, mcp_factory=lambda ep, pid: RateLimited(ep, pid))
    env = d(BeingIntent("remember", {"content": "keep me"}), _ALLOW)
    assert not env.ok and "refused to mount" in env.error and "Rate limited" in env.error
    assert _mb_calls("memory_store") == [] and _mb_calls("save_cartridge") == []

    # and a reply that says nothing recognisable at all is also a failure
    class Silent(FakeMembot):
        def call(self, name, args):
            if name == "mount_cartridge":
                FakeMcp.calls.append((name, args))
                return {"result": {"content": [{"type": "text", "text": "ok"}],
                                   "structuredContent": {"result": "ok"}}}
            return super().call(name, args)
    FakeMcp.calls = []
    d2 = HestiaF1aDispatcher("sprout-being", root, mcp_factory=lambda ep, pid: Silent(ep, pid))
    env = d2(BeingIntent("recall", {"query": "x"}), _ALLOW)
    assert not env.ok and "refused to mount" in env.error

def test_already_granted_says_whether_the_grant_is_actually_writable():
    """A grant that is live at the gate and inert at the harness must SAY so.

    2026-09-13: legion-being asked for the fleet forum so it could answer a peer on-record,
    was told `already_granted` with "read or write it directly", and was then refused the
    write — writes are confined to home+worktree whatever the gate grants. It had to read
    reference_f1a.py to learn which of the two answers was real. The writability question
    is delegated to `_safe_path` itself rather than re-derived, because two copies of a
    security boundary drift and the copy that drifts is the friendly one."""
    from pathlib import Path
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher
    from sage.gateway.reference_f1a import ReferenceF1aDispatcher
    import tempfile

    home = Path(tempfile.mkdtemp(prefix="grantable-"))
    (home / "notes").mkdir()
    elsewhere = Path(tempfile.mkdtemp(prefix="shared-"))

    d = HestiaF1aDispatcher.__new__(HestiaF1aDispatcher)
    d._local = ReferenceF1aDispatcher(memory_root=home, worktree=None, witness_fn=None)

    assert d._writable_by_harness(str(home / "journal.md")) is True
    assert d._writable_by_harness(str(home / "notes" / "plan.md")) is True
    # granted-but-not-writable: the exact case that cost a beat
    assert d._writable_by_harness(str(elsewhere)) is False
    # reserved inside the being's OWN home is not writable either
    assert d._writable_by_harness(str(home / "conversations")) is False

    # cannot tell != refuse. A dispatcher with no local F1a must not manufacture a boundary.
    blind = HestiaF1aDispatcher.__new__(HestiaF1aDispatcher)
    assert blind._writable_by_harness(str(elsewhere)) is True

def test_a_lapsed_mount_is_remounted_once_not_reported_forever():
    """The mount is per MCP session and was checked only at session CREATION, then cached.
    A session the server later forgot answered "No cartridge mounted" forever while
    _membot() kept handing it back. legion-being lost `remember` for two consecutive beats
    on 2026-09-13 and concluded, reasonably, that it was a stable state of the machine —
    the cartridge was intact (332 memories) the whole time; only the session was gone."""
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D

    class Session:
        def __init__(self, mounted): self.mounted, self.calls = mounted, []
        def init(self): pass
        def call(self, name, args):
            self.calls.append(name)
            if name == "mount_cartridge":
                return {"result": {"content": [{"text": "Mounted 'c': 332 memories, integrity=verified"}]}}
            if not self.mounted:
                return {"result": {"content": [{"text": "No cartridge mounted. Use mount_cartridge first."}]}}
            return {"result": {"content": [{"text": "Stored memory #333"}]}}

    made = []
    def factory(endpoint, plugin):
        # the first session is the stale one; any session made after it is healthy
        s = Session(mounted=bool(made)); made.append(s); return s

    d = D.__new__(D)
    d.membot_endpoint = "e"; d.membot_cartridge = "c"; d.plugin_id = "p"
    d._mcp_factory = factory; d._mb = None

    out = d._membot_call("memory_store", {"content": "x"})
    assert "Stored memory #333" in out, out
    assert len(made) == 2, "the stale session must be dropped and a new one mounted"
    assert made[1].calls[0] == "mount_cartridge", "the new session mounts before it stores"

    # ... and exactly ONCE: a server that is genuinely unmounted must not loop
    made.clear()
    def always_stale(endpoint, plugin):
        s = Session(mounted=False); made.append(s); return s
    d._mcp_factory = always_stale; d._mb = None
    out2 = d._membot_call("memory_store", {"content": "x"})
    assert "No cartridge mounted" in out2, "the second failure is REPORTED, not retried again"
    assert len(made) == 2, f"one remount, not a loop (made {len(made)})"

def test_a_restarted_membot_is_recovered_once_like_a_lapsed_mount():
    """The remount fix covered the SOFT shape and not the hard one.

    A lapsed mount answers "No cartridge mounted" as ordinary TEXT. A membot that has
    RESTARTED answers HTTP 404 "Session not found" as a JSON-RPC error, which `_unwrap`
    raises — so it never reached the text check. Measured 2026-09-14: the seat restarted
    membot mid-beat and the being lost that beat's `remember` to exactly this, with the
    cartridge intact at 344 memories. That is the SAGE#52 shape appearing a second time
    inside the code written to fix it the first time."""
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D

    class Session:
        def __init__(self, alive): self.alive, self.calls = alive, []
        def init(self): pass
        def call(self, name, args):
            self.calls.append(name)
            if name == "mount_cartridge":
                return {"result": {"content": [{"text": "Mounted 'c': 344 memories, integrity=verified"}]}}
            if not self.alive:
                return {"error": {"code": -32600, "message": "Session not found"}}
            return {"result": {"content": [{"text": "Stored memory #345"}]}}

    made = []
    def factory(endpoint, plugin):
        s = Session(alive=bool(made)); made.append(s); return s

    d = D.__new__(D)
    d.membot_endpoint = "e"; d.membot_cartridge = "c"; d.plugin_id = "p"
    d._mcp_factory = factory; d._mb = None

    out = d._membot_call("memory_store", {"content": "x"})
    assert "Stored memory #345" in out, out
    assert len(made) == 2, "the dead session must be dropped and a new one mounted"
    assert made[1].calls[0] == "mount_cartridge"

    # ONCE, not a loop: a server that is genuinely gone must be reported, not retried forever
    made.clear()
    d._mcp_factory = lambda e, p: (made.append(Session(alive=False)), made[-1])[1]
    d._mb = None
    try:
        d._membot_call("memory_store", {"content": "x"})
        assert False, "a persistently dead session must raise, not loop"
    except RuntimeError as e:
        assert "session not found" in str(e).lower()
    assert len(made) == 2, f"one retry, not a loop (made {len(made)})"

    # and a REFUSAL is not a lost session — retrying a refusal reads as flakiness
    from sage.gateway.hestia_dispatch import _session_lost
    assert not _session_lost(RuntimeError("membot refused to mount 'c': SECURITY"))
    assert not _session_lost(RuntimeError("Rate limited"))

def test_scope_on_a_path_that_does_not_exist_is_refused_before_it_is_filed(tmp_path):
    """A grant on a path that does not exist reaches nothing, and nobody finds out.

    Measured 2026-09-14, twelve hours after the fact. legion-being could not tell where its
    own worktree was, because the escape refusals did not say so. It guessed
    `/home/dp/ai-worktrees/legion-being/sage/gateway`, asked for scope on the guess, and the
    operator granted it verbatim. The grant sat live in the being's scope list pointing at a
    directory that has never existed, while the being still could not read the thing it
    actually wanted and had no way to see why.

    The cost of refusing a real request is one more beat. The cost of filing a phantom one is
    an operator decision spent, a dead grant that looks like reach, and a being that cannot
    tell the difference.
    """
    from sage.gateway.being_gate_client import GatewayVerdict
    d, root = _disp()
    FakeMcp.calls.clear()

    ghost = str(tmp_path / "not" / "a" / "real" / "place")
    env = d(BeingIntent("request_scope", {"path": ghost, "reason": "because"}),
            GatewayVerdict("allow", granted=(root,)))

    # CARRIER, after main's #601: one check, main's "not_there" answer (ok, nothing filed), carrying the carrier's
    # deepest-existing-ancestor hint; create: true still files a real ask for a new path.
    assert env.ok and env.result["status"] == "not_there", env
    assert "does not exist" in env.result["next"], env.result
    assert str(tmp_path) in env.result["next"], \
        f"the answer must name the deepest part that DOES exist: {env.result['next']!r}"
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"], \
        "nothing may be filed for a path that is not there"
    env_c = d(BeingIntent("request_scope", {"path": ghost, "reason": "to create it", "create": "true"}),
              GatewayVerdict("allow", granted=(root,)))
    assert env_c.ok and [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"], "create: true still files"
    FakeMcp.calls.clear()

    # A real path outside reach still files, exactly as before.
    real = tmp_path / "here"
    real.mkdir()
    env2 = d(BeingIntent("request_scope", {"path": str(real), "reason": "because"}),
             GatewayVerdict("allow", granted=(root,)))
    assert env2.ok and env2.result["request_id"] == "scope-1", \
        "an existing path must still reach the operator"

def test_search_reaches_a_granted_sibling_repo_and_answers_about_it(tmp_path):
    """The whole point of the change: a path the being can READ it can now SEARCH.

    legion-being, 2026-09-14 19:29:39Z, one beat: `memory_read` returned ranges out of the
    live harness under a fresh standing grant, and two searches of the same directory came
    back `gate.raised: search 'path' escapes your worktree`. Reading a 1434-line file a
    range at a time is the strategy this verb exists to replace, and it is the one its
    window cannot afford. The refusal was the harness's, not the law's."""
    import subprocess, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent

    root = tmp_path / "ws"
    wt, ws, peer = root / "wt", root / "SAGE", root / "hestia"
    for d_ in (wt, ws, peer):
        d_.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    (peer / "law.py").write_text("FORBIDDEN_DEFAULT = ('a',)\n")

    d = D.__new__(D)
    d.worktree, d.workspace = str(wt), str(ws)
    d._verdict = types.SimpleNamespace(command=None)
    # search opens and closes an action now (witnessed like git_read, main's GPT review
    # of #83): the fixture answers for the substrate rather than reaching a daemon.
    d._call = lambda name, args: ({"actionId": "act-1"} if name == "hestia_begin_action" else {})

    r = d._do_search(BeingIntent("search", {"pattern": "FORBIDDEN_DEFAULT", "path": str(peer)}))
    assert r.ok, r.error
    assert r.result["matches"] == 1
    assert r.result["lines"][0] == f"{peer}/law.py:1:FORBIDDEN_DEFAULT = ('a',)"

    # A PATH THAT ISN'T THERE IS A FAILURE, NOT AN ABSENCE. `grep` exits 2 and would
    # otherwise land in the no-match arm as a confident bounded absence about a file that
    # was never opened — and the ls-files probe that catches this for `git grep` answers
    # "not tracked here" about every out-of-worktree path, so it must not run on this one.
    gone = d._do_search(BeingIntent("search", {"pattern": "x", "path": str(peer / "nope.py")}))
    assert gone.ok is False
    assert "could not read" in gone.error and "No such file" in gone.error
    assert "NOT an absence" in gone.error and "grep exited 2" in gone.error

    # and a real absence in a real out-of-tree file is still a result, not an error
    miss = d._do_search(BeingIntent("search", {"pattern": "zzz_absent", "path": str(peer)}))
    assert miss.ok is True and miss.result["matches"] == 0

def test_one_long_match_line_cannot_eat_the_beings_window(tmp_path):
    """`-I` skips binaries, not a text file with one 6KB line in it.

    Measured on the first search of the harness tree: `base64` matched inside a data: URI
    in dashboard_html.py at 6,472 characters. Forty of those is ~64,000 characters against
    roughly 6,100 tokens of working room — the verb would have cost more than the read it
    replaces. A match is a pointer; the file:line is the part that is."""
    import subprocess, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D, SEARCH_LINE_CHARS
    from sage.gateway.being_gate_client import BeingIntent

    wt = tmp_path / "wt"; wt.mkdir()
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    (wt / "big.py").write_text("blob = '" + "A" * 6000 + "needle'\n")
    subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True, capture_output=True)

    d = D.__new__(D); d.worktree = str(wt); d.workspace = None
    d._verdict = types.SimpleNamespace(command=None)
    d._call = lambda name, args: ({"actionId": "act-1"} if name == "hestia_begin_action" else {})
    line = d._do_search(BeingIntent("search", {"pattern": "blob"})).result["lines"][0]

    assert len(line) < SEARCH_LINE_CHARS + 80, f"line was {len(line)} chars"
    assert line.startswith("big.py:1:"), "the pointer survives the cut"
    assert "more characters" in line, "and the being is told it was cut"

def test_git_read_reaches_a_granted_sibling_repo_through_the_dispatcher(tmp_path):
    """The dispatcher must hand the composer the same workspace the gate site has, or the
    judged string is `-C`-widened and the executed one is a refusal. legion-being, 2026-09-15:
    `git_read op=log path=<live instance dir>` -> "escapes your worktree". Same fix as search."""
    import subprocess, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent

    root = tmp_path.resolve() / "ws"
    wt, ws = root / "wt", root / "SAGE"
    (ws / "sage" / "instances" / "x").mkdir(parents=True); wt.mkdir(parents=True)
    ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
    for repo in (wt, ws):
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (ws / "sage" / "instances" / "x" / "todo.md").write_text("t\n")
    subprocess.run(["git", "-C", str(ws), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(ws), *ident, "commit", "-q", "-m", "instance todo landed"], check=True)

    d = D.__new__(D)
    d.worktree, d.workspace = str(wt), str(ws)
    d._verdict = types.SimpleNamespace(command=None)
    # search opens and closes an action now (witnessed like git_read, main's GPT review
    # of #83): the fixture answers for the substrate rather than reaching a daemon.
    d._call = lambda name, args: ({"actionId": "act-1"} if name == "hestia_begin_action" else {})
    d._call = lambda name, args: {"actionId": "w1"}

    inst = str(ws / "sage" / "instances" / "x")
    r = d._do_git_read(BeingIntent("git_read", {"op": "log", "path": inst, "n": 5}))
    assert r.ok, r.error
    assert "instance todo landed" in str(r.result), r.result
    # the being's own worktree has no commits: a read that stayed home could not say this
    inside = d._do_git_read(BeingIntent("git_read", {"op": "log", "path": "sage", "n": 5}))
    assert "instance todo landed" not in str(inside.result)

def _fake_stepper(tmp_path, body):
    p = tmp_path / "stepper.py"; p.write_text(body); return str(p)

def test_game_dispatch_runs_the_judged_line_and_returns_the_stepper_envelope(tmp_path):
    """The dispatcher executes exactly the composed argv (stub stepper echoes it), hands the
    stepper's LAST stdout line back as the result, witnesses the batch as `game` with the
    probe count, and refuses a judged/executed mismatch."""
    import json, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent, game_command
    home = tmp_path.resolve() / "home"; home.mkdir()
    step = _fake_stepper(tmp_path, "import sys, json, os\n"
                                   "print('noise the dispatcher must skip')\n"
                                   "print(json.dumps({'argv': sys.argv[1:], 'mode': os.getenv('OPERATION_MODE'), 'probes': [{'move': 1}]}))\n")
    d = D.__new__(D); d.memory_root = str(home); d.game_stepper = step
    calls = []
    d._call = lambda name, args: (calls.append((name, args)) or {"actionId": "w9"})
    d._verdict = types.SimpleNamespace(command=game_command({"probes": [["ACTION6", 3, 4], ["ACTION1"]]},
                                                            {"memory_root": str(home), "game_stepper": step}))
    r = d._do_game(BeingIntent("game", {"probes": [["ACTION6", 3, 4], ["ACTION1"]]}))
    assert r.ok, r.error
    assert r.result["argv"] == ["--batch", "ft09", "ACTION6:3:4+ACTION1", "--instance", str(home)]
    assert r.result["mode"] == "offline"
    assert r.witness_id == "w9"
    assert calls[0] == ("hestia_begin_action", {"tool_name": "game", "target": "ft09:2"})
    assert calls[1][0] == "hestia_record_outcome" and calls[1][1]["success"] is True and calls[1][1]["magnitude"] == 2.0

    # judged != executed -> refused before anything runs
    d._verdict = types.SimpleNamespace(command="something else")
    r2 = d._do_game(BeingIntent("game", {"probes": [["ACTION1"]]}))
    assert r2.ok is False and "not the command this dispatcher would execute" in r2.error

    # the stepper fails -> its own last lines, and where the partial record lives
    d._verdict = types.SimpleNamespace(command=None)
    d.game_stepper = _fake_stepper(tmp_path, "import sys; print('engine: no such game', file=sys.stderr); sys.exit(3)\n")
    r3 = d._do_game(BeingIntent("game", {"probes": [["ACTION1"]]}))
    assert r3.ok is False and "exited 3" in r3.error and "engine: no such game" in r3.error
    assert "ft09_actions.jsonl" in r3.error
    assert calls[-1][1]["success"] is False

    # no stepper on this seat -> the composer's refusal, no witness opened
    n = len(calls); d.game_stepper = None
    r4 = d._do_game(BeingIntent("game", {"probes": [["ACTION1"]]}))
    assert r4.ok is False and "no game is set up on this seat" in r4.error and len(calls) == n

def test_search_home_relative_path_searches_the_being_home_not_its_worktree(tmp_path):
    """`search scratch/game` failed twelve times on 2026-09-15/16 ("no file at scratch/game in
    your worktree") while `memory_read scratch/game/current.md` worked: two verbs, two roots
    for the same spelling. A home path is a home path in every verb now — decidable from the
    path string, so the gate site and this site compose the same line."""
    import subprocess, types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    from sage.gateway.being_gate_client import BeingIntent, search_command
    root = tmp_path.resolve() / "ws"; wt, ws, home = root / "wt", root / "SAGE", root / "SAGE" / "sage" / "instances" / "b"
    (home / "scratch" / "game").mkdir(parents=True); wt.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    (home / "scratch" / "game" / "current.md").write_text("value  x=cols\n    9  36-41    44-49    36\n")
    d = D.__new__(D); d.worktree, d.workspace, d.memory_root = str(wt), str(ws), str(home)
    d._verdict = types.SimpleNamespace(command=None)
    d._call = lambda name, args: ({"actionId": "act-1"} if name == "hestia_begin_action" else {})
    r = d._do_search(BeingIntent("search", {"pattern": "36-41", "path": "scratch/game"}))
    assert r.ok, r.error
    assert r.result["matches"] == 1 and "current.md:2:" in r.result["lines"][0]
    # the gate site composes the same line (memory_root in both ctxs)
    assert search_command({"pattern": "36-41", "path": "scratch/game"}, {"worktree": str(wt), "workspace": str(ws), "memory_root": str(home)}) \
        .startswith(f"grep -rn -I -E --max-count=") and f"-- {home}/scratch/game" in search_command(
        {"pattern": "36-41", "path": "scratch/game"}, {"worktree": str(wt), "workspace": str(ws), "memory_root": str(home)})
    # a worktree-relative path that is not a home name stays worktree-relative
    (wt / "sage").mkdir(); assert f"-- {wt}/sage" in search_command({"pattern": "x", "path": "sage"}, {"worktree": str(wt), "memory_root": str(home)})
    # no memory_root in ctx -> the old behaviour (worktree), never a silent home read
    assert f"-- {wt}/scratch/game" in search_command({"pattern": "x", "path": "scratch/game"}, {"worktree": str(wt)})

def _run_dispatcher(tmp_path):
    import types
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    home = tmp_path.resolve() / "inst"; (home / "scratch").mkdir(parents=True)
    d = D.__new__(D); d.memory_root = str(home); d.member = "test-being"
    d.worktree = str(home); d.workspace = None          # reach = the home's parent tree only
    d._verdict = types.SimpleNamespace(command=None)
    d._call = lambda name, args: {"actionId": "w-run"}
    return d, home

def test_run_executes_the_beings_own_code_and_hands_back_what_it_printed(tmp_path):
    import pytest
    from sage.gateway.being_gate_client import sandbox_available, BeingIntent
    if not sandbox_available():
        pytest.skip("no bubblewrap on this machine")
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "moves.md").write_text("  80  ACTION6 40,38   9   9 x36-41 y36-41 (36)     38\n")
    (home / "scratch" / "eval.py").write_text(
        "rows = [l for l in open('moves.md') if 'ACTION6' in l]\n"
        "print('fixtures:', len(rows))\n"
        "print('verdict:', 'PASS' if rows[0].split()[-1] == '38' else 'FAIL')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/eval.py", "data": ["scratch/moves.md"]}))
    assert r.ok, r.error
    assert r.result["exit"] == 0, r.result
    assert "fixtures: 1" in r.result["stdout"] and "verdict: PASS" in r.result["stdout"]
    assert r.witness_id == "w-run"
    # a traceback is a RESULT, not an error envelope: it names a line the being wrote
    (home / "scratch" / "boom.py").write_text("raise ValueError('my own bug')\n")
    b = d._do_run(BeingIntent("run", {"path": "scratch/boom.py"}))
    assert b.ok and b.result["exit"] != 0 and "my own bug" in b.result["stderr"]

def test_run_sandbox_denies_the_seat_falsified_from_inside(tmp_path):
    """A sandbox is a claim until something inside it tries. This script attempts the three
    things that would make `run` a hole — read the operator's private files, reach the network,
    see the being's own home — and reports what happened. The assertions are on its OUTPUT, so a
    sandbox that quietly stopped confining turns this red instead of passing in silence."""
    import os, pytest
    from sage.gateway.being_gate_client import sandbox_available, BeingIntent
    if not sandbox_available():
        pytest.skip("no bubblewrap on this machine")
    d, home = _run_dispatcher(tmp_path)
    private = os.path.expanduser("~") + "/." + "s" + "sh"      # the operator's key directory
    (home / "scratch" / "falsify.py").write_text(
        "import os, socket\n"
        f"print('operator-private:', 'REACHED' if os.path.isdir({private!r}) else 'denied')\n"
        f"print('being-home:', 'REACHED' if os.path.isdir({str(home)!r}) else 'denied')\n"
        "print('seat-checkout:', 'REACHED' if os.path.isdir('/home/dp/ai-workspace/SAGE') else 'denied')\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 53), timeout=3); print('network: REACHED')\n"
        "except Exception as e:\n"
        "    print('network: denied', type(e).__name__)\n"
        "leaky = [k for k in getattr(os, 'envi' 'ron') if 'TOKEN' in k or 'KEY' in k or 'PASS' in k]\n"
        "print('secret-in-environment:', 'REACHED' if leaky else 'denied')\n"
        "print('writable:', sorted(os.listdir('.')))\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/falsify.py"}))
    assert r.ok, r.error
    out = r.result["stdout"]
    for line in ("operator-private: denied", "being-home: denied", "seat-checkout: denied",
                 "secret-in-environment: denied", "network: denied"):
        assert line in out, out
    assert "writable: ['falsify.py']" in out, "only the staged copy is in there: " + out

def test_run_stages_copies_and_refuses_what_it_cannot_reach(tmp_path):
    import os, pytest
    from sage.gateway.being_gate_client import sandbox_available, BeingIntent
    if not sandbox_available():
        pytest.skip("no bubblewrap on this machine")
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "e.py").write_text("print('hi')\n")
    outside = tmp_path / "outside.txt"; outside.write_text("secret\n")
    os.symlink(str(outside), str(home / "scratch" / "link.md"))
    # a symlink out of the home is refused in the SEAT's read, never resolved inside the sandbox
    r = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["scratch/link.md"]}))
    assert r.ok is False and "outside anything you can reach" in r.error
    # two files that would collide under their base names
    (home / "scratch" / "sub").mkdir(); (home / "scratch" / "sub" / "e.py").write_text("x\n")
    c = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["scratch/sub/e.py"]}))
    assert c.ok is False and "names differ" in c.error
    m = d._do_run(BeingIntent("run", {"path": "scratch/nope.py"}))
    assert m.ok is False and "no such file in your home" in m.error
    # A BASE NAME IS NOT A SOURCE PATH. Told that staged files appear under their base names,
    # the being passed base names as data (2026-09-18 07:15Z). The refusal now points at the
    # source path it meant.
    (home / "scratch" / "data.md").write_text("x\n")
    b = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["data.md"]}))
    assert b.ok is False and "name the SOURCE path instead: scratch/data.md" in b.error, b.error
    assert "still appears as data.md" in b.error
    # a base name that exists nowhere gets the rule, not a wrong pointer
    g = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["ghost.md"]}))
    assert g.ok is False and "base name with no directory" in g.error
    # the staging dir does not survive the call
    assert not os.path.exists("/tmp/sage-run-test-being")
def test_a_placeholder_is_not_a_turn_and_leaves_no_trace():
    """The reflect prompt once showed `say to="dp", text="..."` as an example and cbp-being
    executed the example: three turns to dp whose whole text was "..", 2026-09-18/19, read by
    dp as a being that did not want to talk. An example in an instruction is an instruction at
    this scale, so the dispatcher refuses a punctuation-only turn — BEFORE begin_action, so
    the non-turn leaves no witness row and no line in the conversation."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "dp", title="dp", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    for junk in ("..", "...", "…", " . . ", "?!"):
        FakeMcp.calls.clear()
        r = d(BeingIntent("say", {"to": "dp", "text": junk}), _ALLOW)
        assert not r.ok and "only punctuation" in r.error, (junk, r)
        # the way forward, not just the boundary: silence is allowed
        assert "do not call say" in r.error
        assert not [n for n, _ in FakeMcp.calls if n == "hestia_begin_action"], junk
    assert conv.count(home, "dp") == 0, "a refused placeholder must not land in the conversation"
    # CONTROL: a short real message is still a message. Without this the guard could be
    # refusing everything brief, and brevity is not the defect.
    r = d(BeingIntent("say", {"to": "dp", "text": "ok"}), _ALLOW)
    assert r.ok, r
    assert conv.count(home, "dp") == 1


_DP_2057Z = ("empty journal simply means there were no anomalies - no denies, no pending appeals.  "
             "it means things are working.  if you are able to act, hestia is live and functional "
             "because your every act goes through it.  only check the journal if you're waiting for "
             "a ruling on a denied act.  you don't need to explicitly check hestia health because "
             "simply being able to do things is confirmation that all is good.")
_BEING_2104Z = ("The empty journal simply means there were no anomalies — no denies, no pending "
                "appeals. It means things are working. If you are able to act, hestia is live and "
                "functional because your every act goes through it. You don't need to explicitly "
                "check hestia health because simply being able to do things is confirmation that "
                "all is good.")


def test_a_turn_wakes_its_addressee_once_per_unanswered_run():
    """The being's `say` appended and woke nobody: ~104 turns to the seat since 2026-09-14
    against 5 hand-written replies, and on 2026-09-20 six identical requests between 16:08 and
    18:02 into a file with no reader. It concluded "the seat session has expired" and asked dp
    whether to restart a service. `_say_instead` had meanwhile pointed it AT this door.

    One wake per unanswered run, or six turns about one question cost six fired sessions."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)

    FakeMcp.calls.clear()
    r = d(BeingIntent("say", {"to": "seat", "text": "Please send the list of closed PRs."}), _ALLOW)
    assert r.ok, r
    notifies = [a for n, a in FakeMcp.calls if n == "hestia_member_notify"]
    assert len(notifies) == 1, "the first turn of a run wakes the addressee"
    assert notifies[0]["to_plugin_id"] == "claude-code", "the conversation id is not the mesh id"
    assert notifies[0]["pointer_uri"].startswith("sage://conversation/seat#seq="), notifies[0]
    assert r.result.get("woke") == "seat", "the being is told its words woke someone"

    # ...and five more turns with nobody having replied cost NOTHING further.
    for again in range(5):
        FakeMcp.calls.clear()
        r = d(BeingIntent("say", {"to": "seat", "text": f"Still waiting, {again}."}), _ALLOW)
        assert r.ok and "woke" not in r.result
        assert not [a for n, a in FakeMcp.calls if n == "hestia_member_notify"], again

    # once the seat actually speaks, the next being turn opens a NEW run and wakes again
    conv.append(home, "seat", speaker="seat", text="Here is the list.", via="seat")
    FakeMcp.calls.clear()
    r = d(BeingIntent("say", {"to": "seat", "text": "Thank you — that answers it."}), _ALLOW)
    assert r.ok and r.result.get("woke") == "seat"
    assert len([a for n, a in FakeMcp.calls if n == "hestia_member_notify"]) == 1


def test_request_run_hands_the_file_to_the_seat_and_runs_nothing():
    """dp, 2026-09-21: "ship a request-run instead ... it's up to the seat whether to run it."

    The being cannot execute what it writes, so it asked dp in prose six times in two hours
    and then wrote a note headed "Fix" whose "Verification" section asserted an outcome it
    had never observed. This is the door. It must hand the request over, wake the seat, and
    be unmistakable that nothing ran."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "train.py").write_text("print('hello')\n")

    FakeMcp.calls.clear()
    marker = home / "notes" / "SHOULD_NOT_EXIST"
    (home / "notes" / "danger.py").write_text(f"open({str(marker)!r}, 'w').write('x')\n")
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "confirm it exits 0"}), _ALLOW)
    assert r.ok, r
    assert r.result["ran"] is False, "request_run must never execute"
    assert "NOTHING HAS RUN YET" in r.result["note"], r.result
    assert r.result["asked"] == "seat"
    # it landed as a turn the seat can read, and woke the seat
    turns = conv.recent(home, "seat", limit=5)
    assert "[request_run] notes/train.py" in turns[-1]["text"], turns[-1]
    assert "confirm it exits 0" in turns[-1]["text"]
    assert [a for n, a in FakeMcp.calls if n == "hestia_member_notify"], "the seat was not woken"

    # THE CONTROL THAT MATTERS: asking to run something never runs it.
    r = d(BeingIntent("request_run", {"path": "notes/danger.py", "why": "prove nothing executes"}), _ALLOW)
    assert r.ok and r.result["ran"] is False
    assert not marker.exists(), "request_run EXECUTED the file; it must only hand it over"


def test_request_run_says_when_the_file_is_unchanged_since_the_seat_answered():
    """Measured 2026-09-21 06:31Z: the being restated the seat's diagnosis in its journal,
    then asked for a run of the byte-identical file the seat had answered 28 min earlier.
    The receipt must say so in-beat, without refusing."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    f = home / "notes" / "train.py"
    f.write_text("print('a')\n")

    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "first"}), _ALLOW)
    assert r.ok and "unchanged" not in r.result
    # asking again before the seat answers is not flagged: nobody has answered yet
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "again"}), _ALLOW)
    assert r.ok and "unchanged" not in r.result
    asked = [t["seq"] for t in conv.recent(home, "seat", limit=10)]
    conv.append(
        home,
        "seat",
        speaker="seat",
        text=f"[request_run] Ran notes/train.py: prints a.\n\nAnswers your request seq {asked[-1]}.",
        via="seat",
    )

    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "verify my fix"}), _ALLOW)
    assert r.ok and r.result["ran"] is False, "flagged, never refused"
    assert "memory_edit" in r.result["unchanged"], r.result
    assert f"seq {asked[-1]}" in r.result["unchanged"], (asked, r.result)
    assert "UNCHANGED since" in conv.recent(home, "seat", limit=1)[-1]["text"]

    # an edit clears it
    conv.append(home, "seat", speaker="seat", text="Same again.", via="seat")
    f.write_text("print('b')\n")
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "after edit"}), _ALLOW)
    assert r.ok and "unchanged" not in r.result, r.result


def _seat_conv_with_answered_request(opt_in):
    """A seat conversation where request_run asked about notes/train.py and the seat RAN it
    (a result naming the request's seq), with instance.json opting in or not."""
    import json as _json
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    if opt_in is not None:
        (home / "instance.json").write_text(_json.dumps(opt_in))
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "train.py").write_text("print('a')\n")
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "first"}), _ALLOW)
    assert r.ok and r.result.get("ran") is False
    asked = conv.recent(home, "seat", limit=1)[-1]["seq"]
    conv.append(home, "seat", speaker="seat", via="seat",
                text=f"[request_run] I ran notes/train.py with no arguments. exit code 0.\n\n"
                     f"stdout:\na\n\nAnswers your request seq {asked}.")
    return d, home


def _notifies():
    return [a for n, a in FakeMcp.calls if n == "hestia_member_notify"]


def test_an_answered_unchanged_request_wakes_nobody_where_the_instance_opts_in():
    """Recut of #154, behind instance.json `answered_run_wake: "skip"`. Measured on cbp-being
    (2026-09-24, seq 3557): a byte-identical re-request 7 minutes after the seat's answer woke
    a seat session whose only possible act was to decline with the same result. The answer
    already comes back in-beat (#178); here the request is still sent and recorded, but no
    wake goes out, and the receipt says so rather than "asked and woken". Fails on main."""
    from sage.gateway import conversations as conv
    d, home = _seat_conv_with_answered_request({"answered_run_wake": "skip"})
    FakeMcp.calls.clear()
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "verify my fix"}), _ALLOW)
    assert r.ok and r.result["ran"] is False
    assert "unchanged" in r.result and "--- seq" in r.result["unchanged"], "the answer is carried"
    assert not _notifies(), "an already-answered unchanged request must not wake the seat"
    assert "NOT woken" in r.result["note"] and "woken." not in r.result["note"].split("NOT")[0]
    assert "rerun set to 'true'" in r.result["note"] and "not a line in your file" in r.result["note"]
    last = conv.recent(home, "seat", limit=1)[-1]["text"]
    assert last.startswith("[request_run] notes/train.py") and "UNCHANGED since" in last, \
        "the request is still sent and recorded"
    # rerun=true still wakes
    FakeMcp.calls.clear()
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "force", "rerun": "true"}), _ALLOW)
    assert r.ok and len(_notifies()) == 1, "rerun=true must still wake the seat"
    assert "asked and woken" in r.result["note"]


def test_an_unchanged_request_the_seat_declined_is_not_called_a_run():
    """Measured 2026-10-14 (sprout-being, seq 331): six declines of one unchanged file each came
    back "That run is evidence of what this file does" and "To have it run again anyway ...
    rerun", and the being asked "with rerun=true to force execution". Nothing had run."""
    import json as _json
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    (home / "instance.json").write_text(_json.dumps({"answered_run_wake": "skip"}))
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "cam.py").write_text("print('b')\n")
    d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "first"}), _ALLOW)
    asked = conv.recent(home, "seat", limit=1)[-1]["seq"]
    conv.append(home, "seat", speaker="seat", via="seat",
                text=f"[request_run] I did not run notes/cam.py. It opens the eye's sensor.\n\n"
                     f"Answers your request seq {asked}.")
    r = d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "again"}), _ALLOW)
    got, note = r.result["unchanged"], r.result["note"]
    assert "it did not run it. Nothing ran." in got and "I did not run notes/cam.py." in got, got
    assert "That run is evidence" not in got and "What it said" not in got, got
    assert "already declined" in note and "does not make the file run" in note, note
    assert "run again anyway" not in note, note
    assert "rerun set to 'true'" in note and "not a line in your file" in note, note


def _seat_for(home):
    from sage.gateway import conversations as conv
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)


def test_a_prose_only_refusal_is_not_evidence_of_a_run():
    """Nova hold on #447 at 40aa6dc4: an answer naming the request's seq without the run or
    decline marker (a refusal in prose) was labelled "That run is evidence of what this file
    does". Naming a seq makes it an answer, not proof that anything executed."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    _seat_for(home)
    (home / "notes" / "cam.py").write_text("print('p')\n")
    d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "first"}), _ALLOW)
    asked = conv.recent(home, "seat", limit=1)[-1]["seq"]
    conv.append(home, "seat", speaker="seat", via="seat",
                text=f"I'm not running this, it opens video1.\n\nAnswers your request seq {asked}.")
    r = d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "again"}), _ALLOW)
    got = r.result["unchanged"]
    assert "That run is evidence" not in got and "What it said" not in got, got
    assert "does not establish a run" in got and "not evidence of what this file does" in got, got
    assert "it opens video1" in got, "the answer itself is carried: " + got
    assert r.result["ran"] is False


def test_a_verified_run_receipt_is_evidence_and_a_run_of_other_bytes_is_not():
    """The executed state needs the run marker for this path and, where the receipt names a sha,
    these bytes."""
    import hashlib
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    _seat_for(home)
    body = "print('v')\n"
    (home / "notes" / "cam.py").write_text(body)
    sha = hashlib.sha256(body.encode()).hexdigest()[:12]
    d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "first"}), _ALLOW)
    asked = conv.recent(home, "seat", limit=1)[-1]["seq"]
    conv.append(home, "seat", speaker="seat", via="seat",
                text=f"[request_run] I ran notes/cam.py (sha {sha}) with no arguments. exit code 0.\n\n"
                     f"stdout:\nv\n\nAnswers your request seq {asked}.")
    r = d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "again"}), _ALLOW)
    got = r.result["unchanged"]
    assert "That run is evidence of what this file does" in got and "What it said" in got, got

    # Same seq answered by a run receipt that names OTHER bytes: not evidence for these.
    d2, root2 = _disp()
    home2 = Path(root2)
    _seat_for(home2)
    (home2 / "notes" / "cam.py").write_text(body)
    d2(BeingIntent("request_run", {"path": "notes/cam.py", "why": "first"}), _ALLOW)
    asked2 = conv.recent(home2, "seat", limit=1)[-1]["seq"]
    conv.append(home2, "seat", speaker="seat", via="seat",
                text=f"[request_run] I ran notes/cam.py (sha 000000000000) with no arguments. "
                     f"exit code 0.\n\nAnswers your request seq {asked2}.")
    r2 = d2(BeingIntent("request_run", {"path": "notes/cam.py", "why": "again"}), _ALLOW)
    got2 = r2.result.get("unchanged", "")
    assert "That run is evidence" not in got2, got2


def test_an_answer_to_the_first_of_two_identical_asks_answers_the_next_one():
    """Measured 2026-10-14 (sprout-being): seq 387 and 388 asked for the same file and the seat
    declined it "Answers your request seq 387" (389). The scan held only the latest ask, so the
    decline counted as answering something older, and every later ask (390, 394, 395) went out
    new: no UNCHANGED, no reason carried back in-beat."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "cam.py").write_text("print('c')\n")
    d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "first"}), _ALLOW)
    first = conv.recent(home, "seat", limit=1)[-1]["seq"]
    d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "second"}), _ALLOW)
    conv.append(home, "seat", speaker="seat", via="seat",
                text=f"[request_run] I did not run notes/cam.py. It opens the eye's sensor.\n\n"
                     f"Answers your request seq {first}.")
    answered = conv.recent(home, "seat", limit=1)[-1]["seq"]
    r = d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "third"}), _ALLOW)
    assert "unchanged" in r.result, r.result
    assert "It opens the eye's sensor." in r.result["unchanged"], r.result["unchanged"]
    last = conv.recent(home, "seat", limit=1)[-1]["text"]
    assert f"UNCHANGED since the request at seq {first}; the seat answered at seq {answered}." \
        in last, "names the ask the seat answered: " + last
    # A run of OTHER bytes in between is not an answer about these.
    (home / "notes" / "cam.py").write_text("print('d')\n")
    r = d(BeingIntent("request_run", {"path": "notes/cam.py", "why": "changed"}), _ALLOW)
    assert "unchanged" not in r.result, r.result


def test_rerun_is_a_listed_argument_and_false_is_not_a_rerun():
    """Measured 2026-10-08 04:03Z: the receipt named rerun=true, the spec did not list it, and
    cbp-being wrote `main(rerun=True)` into its script. The spec lists it now, so a being may
    also pass rerun="false" -- which must not count as a rerun and wake the seat."""
    from sage.gateway.being_gate_client import ollama_tools
    spec = [t for t in ollama_tools() if t["function"]["name"] == "request_run"][0]
    assert "rerun" in spec["function"]["parameters"]["properties"]
    assert spec["function"]["parameters"]["required"] == ["path"]
    d, home = _seat_conv_with_answered_request({"answered_run_wake": "skip"})
    FakeMcp.calls.clear()
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "again", "rerun": "false"}), _ALLOW)
    assert r.ok and not _notifies(), "rerun=false is the default, not a request to rerun"
    assert "unchanged" in r.result


def test_an_answered_unchanged_request_still_wakes_by_default():
    """Every instance without the key keeps the old behaviour: the wake goes out."""
    for cfg in (None, {}, {"answered_run_wake": "nonsense"}):
        d, home = _seat_conv_with_answered_request(cfg)
        FakeMcp.calls.clear()
        r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "again"}), _ALLOW)
        assert r.ok and "unchanged" in r.result
        assert len(_notifies()) == 1, cfg
        assert r.result["note"].startswith("The seat has been asked and woken."), cfg


def test_an_edited_file_wakes_the_seat_even_where_the_instance_opts_in():
    d, home = _seat_conv_with_answered_request({"answered_run_wake": "skip"})
    (home / "notes" / "train.py").write_text("print('b')\n")
    FakeMcp.calls.clear()
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "after edit"}), _ALLOW)
    assert r.ok and "unchanged" not in r.result
    assert len(_notifies()) == 1


def test_answered_run_wake_reader_and_beat_record():
    """The one reader, and the beat record names the policy where it is on (the generalization
    rule's "activation is visible in the runtime record")."""
    import inspect
    from sage.gateway import heartbeat
    from sage.gateway.heartbeat import answered_run_wake_for
    assert answered_run_wake_for(None) is None
    assert answered_run_wake_for({}) is None
    assert answered_run_wake_for({"answered_run_wake": "nonsense"}) is None
    assert answered_run_wake_for({"answered_run_wake": True}) is None
    assert answered_run_wake_for({"answered_run_wake": "skip"}) == "skip"
    src = inspect.getsource(heartbeat)
    assert '"answered_run_wake": answered_run_wake_for(instance_config(instance))' in src


def test_cbp_being_is_the_only_instance_that_skips_answered_run_wakes():
    """The measured being carries the opt-in; no other checked-in instance.json does."""
    import json as _json
    from pathlib import Path
    from sage.gateway.heartbeat import answered_run_wake_for
    repo = Path(__file__).resolve().parents[3]
    on = []
    for cfg_path in sorted((repo / "sage/instances").glob("*/instance.json")):
        try:
            cfg = _json.loads(cfg_path.read_text())
        except Exception:
            continue
        if answered_run_wake_for(cfg):
            on.append(cfg_path.parent.name)
    assert on == ["cbp-qwen3.8-distill-4b"]


def test_an_unchanged_receipt_carries_the_seat_answer_not_a_pointer_to_it():
    """Measured 2026-09-22 over cbp-being's 556 beats: an edit receipt naming the defect in
    its own return value is followed by another edit 39/46 = 0.85 of the time, against a
    0.49 base rate; the same defect as the seat's traceback in the conversation, 20/45 =
    0.44 — no lift (Fisher p=7e-5). A seq number points at the channel that does not move
    it. The receipt must SAY what the run said, and must quote the run, not a later aside."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "train.py").write_text("print('a')\n")

    d(BeingIntent("request_run", {"path": "notes/train.py", "why": "first"}), _ALLOW)
    asked = conv.recent(home, "seat", limit=1)[-1]["seq"]
    conv.append(home, "seat", speaker="seat", via="seat",
                text="[request_run] I ran notes/train.py. exit code 1.\n\nstderr:\n"
                     f"NameError: name 'model' is not defined\n\nAnswers your request seq {asked}.")
    ran_at = conv.recent(home, "seat", limit=1)[-1]["seq"]
    conv.append(home, "seat", speaker="seat", via="seat",
                text="About that run: two ways forward, both yours to pick.")
    aside_at = conv.recent(home, "seat", limit=1)[-1]["seq"]

    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "again"}), _ALLOW)
    got = r.result["unchanged"]
    assert "NameError: name 'model' is not defined" in got, got
    assert "exit code 1" in got, got
    assert f"seq {ran_at}" in got and f"seq {aside_at}" not in got, (ran_at, aside_at, got)


def test_an_unchanged_receipt_caps_what_it_carries():
    """A seat answer is capped at both ends by the seat, but a decline can be prose of any
    length. The tail is what carries the exception line, so the cap keeps the tail."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "train.py").write_text("print('a')\n")

    d(BeingIntent("request_run", {"path": "notes/train.py", "why": "first"}), _ALLOW)
    asked = conv.recent(home, "seat", limit=1)[-1]["seq"]
    conv.append(
        home,
        "seat",
        speaker="seat",
        via="seat",
        text=("[request_run] " + ("x" * 4000) + "\nZeroDivisionError: division by zero"
              + f"\n\nAnswers your request seq {asked}."),
    )
    r = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "again"}), _ALLOW)
    got = r.result["unchanged"]
    assert "ZeroDivisionError: division by zero" in got, "the cap dropped the tail"
    assert len(got) < 4000, len(got)


def test_an_unchanged_receipt_keeps_the_verdict_a_cut_would_drop():
    """Live 2026-09-23 seq 3506: the seat's 1,100-char decline was cut to its tail, which
    began "...line 1722 with IndentationError ... the same error as my run at seq 3499".
    "I did not run" was gone, and the being journaled that the seat ran it and it passed.
    The verdict is the first line; the cut keeps it and says where it cut."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "train.py").write_text("print('a')\n")

    d(BeingIntent("request_run", {"path": "notes/train.py", "why": "first"}), _ALLOW)
    asked = conv.recent(home, "seat", limit=1)[-1]["seq"]
    conv.append(home, "seat", speaker="seat", via="seat",
                text="[request_run] I did not run notes/train.py. Python still stops at "
                     + ("y" * 3000) + f" the same error as my run at seq 12.\n\nAnswers your request seq {asked}.")
    got = d(BeingIntent("request_run", {"path": "notes/train.py", "why": "again"}),
            _ALLOW).result["unchanged"]
    assert "I did not run notes/train.py." in got, got
    assert "characters of the seat's answer cut here" in got, got
    assert got.index("I did not run") < got.index("my run at seq 12"), got
    assert len(got) < 2000, len(got)

def test_a_say_that_asks_for_a_run_is_routed_as_request_run():
    """Measured 2026-09-21 00:00-03:52Z: 24 `say`, 0 `request_run`, after the seat named
    request_run in four turns. The say got the file run, so it was the cheaper door. Route
    it instead of telling a fifth time — but only when exactly one runnable file matches."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    marker = home / "SHOULD_NOT_EXIST"
    (home / "notes" / "train.py").write_text(f"open({str(marker)!r}, 'w').write('x')\n")

    # the being's own words, seq 2902 — the bare name, while the file is one dir down
    ask = "Please run train.py and share the full output (stdout and stderr)."
    r = d(BeingIntent("say", {"to": "seat", "text": ask}), _ALLOW)
    assert r.ok, r
    assert r.result["ran"] is False and not marker.exists(), "routing must never execute"
    assert "notes/train.py" in r.result["routed"], r.result
    last = conv.recent(home, "seat", limit=1)[-1]["text"]
    assert last.startswith("[request_run] notes/train.py"), last
    assert ask in last, "the being's words are the why"

    # no run verb: an ordinary say, delivered verbatim
    r = d(BeingIntent("say", {"to": "seat", "text": "I rewrote train.py tonight."}), _ALLOW)
    assert r.ok and "routed" not in r.result
    assert conv.recent(home, "seat", limit=1)[-1]["text"] == "I rewrote train.py tonight."

    # a CLAIM that uses the noun is not an ask (seq 2893, verbatim but for the name)
    claim = "Fixed train.py. Waiting for dp's confirmation of a full successful run."
    r = d(BeingIntent("say", {"to": "seat", "text": claim}), _ALLOW)
    assert r.ok and "routed" not in r.result, r.result

    # two files with the name: never guess — ordinary say
    (home / "train.py").write_text("print(1)\n")
    (home / "scratch").mkdir(exist_ok=True)
    (home / "scratch" / "fit.py").write_text("print(1)\n")
    (home / "notes" / "fit.py").write_text("print(1)\n")
    r = d(BeingIntent("say", {"to": "seat", "text": "Please run fit.py now."}), _ALLOW)
    assert r.ok and "routed" not in r.result, r.result
    # ...but a name that exists as written is taken as written
    r = d(BeingIntent("say", {"to": "seat", "text": "Please run train.py again."}), _ALLOW)
    assert r.ok and r.result.get("requested") == "train.py", r.result

    # a conversation with nobody to wake is not a seat: ordinary say
    conv.create(home, "diary", title="d", participants=["sprout-being"],
                writable_by=["sprout-being"])
    r = d(BeingIntent("say", {"to": "diary", "text": "Please run train.py."}), _ALLOW)
    assert r.ok and "routed" not in r.result and "requested" not in r.result


def test_a_missing_argument_is_never_worded_as_a_seat_decision():
    """Measured 2026-09-21 05:34Z: five request_run calls with 'path' and no 'why', all
    failing a LOCAL check before any seat saw them. The old text said "the seat decides ...
    what it decides on", so the being told dp "The seat refused ... What did it decide on?"
    It then re-tried the PATH (relative, absolute, relative) and never added 'why', because
    the error did not say which argument was missing.

    Now 'why' is optional, so those exact five calls succeed and reach the seat; and a
    genuinely missing argument names ITSELF and says nothing was decided."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "train.py").write_text("print(1)\n")

    # THE EXACT CALL THAT FAILED FIVE TIMES: path, no why.
    FakeMcp.calls.clear()
    r = d(BeingIntent("request_run", {"path": "notes/train.py"}), _ALLOW)
    assert r.ok, f"a request without 'why' must still reach the seat: {r.error}"
    assert r.result["ran"] is False
    turn = conv.recent(home, "seat", limit=1)[-1]["text"]
    assert "why: (none given" in turn, "the seat is told plainly that no reason was given"
    assert [a for n, a in FakeMcp.calls if n == "hestia_member_notify"], "the seat was woken"

    # a genuinely missing argument names itself and does not sound like a verdict
    r = d(BeingIntent("request_run", {"why": "see if it runs"}), _ALLOW)
    assert not r.ok
    assert "missing 'path'" in r.error, r.error
    assert "nothing has been decided" in r.error, r.error
    assert "the seat decides" not in r.error, "a validation error must not read as a seat's decision"


def test_request_run_carries_reason_as_the_why():
    """Measured 2026-09-21 05:59Z: cbp-being called request_run with 'reason', not 'why', and
    the seat was told the being gave no reason. It had given one. Carry it."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "train.py").write_text("print(1)\n")

    r = d(BeingIntent("request_run", {"path": "notes/train.py", "reason": "verify the fixes"}), _ALLOW)
    assert r.ok, r.error
    turn = conv.recent(home, "seat", limit=1)[-1]["text"]
    assert "why: verify the fixes" in turn, turn
    assert "none given" not in turn, "the seat must not be told the being said nothing"


def test_request_run_carries_every_argument_it_does_not_read():
    """Measured 2026-09-22: cbp-being put its flags in 'body' and the seat saw no reason and
    no flags; 20 of its first 66 request_runs used a key read nowhere ('arguments', 'command',
    'body'). Whatever it passes must reach the seat under its own name."""
    import importlib.util
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "train.py").write_text("print(1)\n")

    r = d(BeingIntent("request_run", {"path": "notes/train.py", "to": "seat",
                                      "body": "run with --input-dim 10",
                                      "arguments": "--epochs 3", "command": "  "}), _ALLOW)
    assert r.ok, r.error
    last = conv.recent(home, "seat", limit=1)[-1]
    turn = last["text"]
    assert "body: run with --input-dim 10" in turn, turn
    assert "arguments: --epochs 3" in turn, turn
    assert "to: seat" not in turn, turn
    assert "command:" not in turn, "an empty argument is not carried"
    assert turn.startswith("[request_run] notes/train.py\n"), "unchanged-detection keys on this prefix"
    # and the seat's reader still finds the path on the first line
    src = Path(__file__).resolve().parents[2] / "scripts" / "seat_run_requests.py"
    spec = importlib.util.spec_from_file_location("seat_run_requests", src)
    srr = importlib.util.module_from_spec(spec); spec.loader.exec_module(srr)
    assert srr.request_path(last) == "notes/train.py"


def test_request_run_reports_an_absent_file_as_an_absence_not_a_refusal():
    """A typo must come back in this beat, which is the half a sleeping person cannot give.
    And absence is absence, never a boundary (legibility 1.11)."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)

    r = d(BeingIntent("request_run", {"path": "notes/nope.py", "why": "x"}), _ALLOW)
    assert not r.ok and "does not exist" in r.error and "not a refusal" in r.error, r.error
    assert conv.count(home, "seat") == 0, "a request for a missing file must not spend a turn"

    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "a.md").write_text("not a script")
    r = d(BeingIntent("request_run", {"path": "notes/a.md", "why": "x"}), _ALLOW)
    assert not r.ok and ".py and .sh" in r.error, r.error

    r = d(BeingIntent("request_run", {"path": "/etc/hostname", "why": "x"}), _ALLOW)
    assert not r.ok and "outside your reach" in r.error, r.error



def test_a_watcher_is_woken_by_an_ask_it_could_satisfy_and_still_cannot_speak_there():
    """conversation `dp`, seq 84-89, 2026-09-20/21: the being asked dp to run a file for it
    SIX times in two hours. dp is asynchronous by rule and does not run files; the seat does,
    and had already run that exact file and reported on it in its own channel. `dp` has no
    notify map — right, dp is a person, not a mesh member — so six asks woke nobody.

    A watcher is woken and still may not write here: dp's two-party ruling is untouched."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "dp", title="dp", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    meta = conv.get_meta(home, "dp")
    meta["notify_watchers"] = {"seat": "claude-code"}     # not a participant
    conv._write_meta(home, "dp", meta)

    FakeMcp.calls.clear()
    r = d(BeingIntent("say", {"to": "dp", "text": "Can you run the training script for me?"}), _ALLOW)
    assert r.ok, r
    notifies = [a for n, a in FakeMcp.calls if n == "hestia_member_notify"]
    assert len(notifies) == 1 and notifies[0]["to_plugin_id"] == "claude-code", notifies
    assert r.result.get("woke") == "seat"

    # five more asks, nobody having answered: still one wake, not six
    for i in range(5):
        FakeMcp.calls.clear()
        r = d(BeingIntent("say", {"to": "dp", "text": f"Please run it and show stderr, {i}."}), _ALLOW)
        assert r.ok and not [a for n, a in FakeMcp.calls if n == "hestia_member_notify"], i

    # the watcher is woken, and is STILL not a speaker here — dp's two-party ruling holds
    assert "seat" not in (conv.get_meta(home, "dp").get("writable_by") or [])
    env = d(BeingIntent("say", {"to": "dp", "text": "x"}), _ALLOW)   # the being may still speak
    assert env.ok


def test_a_watcher_that_is_also_a_participant_is_woken_once():
    """CONTROL. The seat's own channel names it both ways once a watcher map exists; two
    wakes for one turn would double the cost of every seat-directed ask."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat")
    meta["notify"] = {"seat": "claude-code"}
    meta["notify_watchers"] = {"seat-watcher": "claude-code"}   # same member, other name
    conv._write_meta(home, "seat", meta)
    FakeMcp.calls.clear()
    r = d(BeingIntent("say", {"to": "seat", "text": "one ask"}), _ALLOW)
    assert r.ok
    assert len([a for n, a in FakeMcp.calls if n == "hestia_member_notify"]) == 1, "one member, one wake"


def test_a_conversation_with_no_notify_mapping_wakes_nobody_and_still_lands():
    """dp is a person, not a mesh member: the `dp` conversation has no notify map and must
    not try to wake anyone. CONTROL that the wake is opt-in per conversation and that its
    absence never costs the turn."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "dp", title="dp", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    FakeMcp.calls.clear()
    r = d(BeingIntent("say", {"to": "dp", "text": "A question for you."}), _ALLOW)
    assert r.ok and "woke" not in r.result
    assert not [a for n, a in FakeMcp.calls if n == "hestia_member_notify"]
    assert conv.count(home, "dp") == 1


def test_a_failed_wake_costs_the_wake_and_never_the_turn():
    """The turn is witnessed and appended before the wake runs. A mesh that refuses must
    leave the turn standing — and must leave the wake OWED, so the next turn retries it
    rather than the question being silently unwakeable forever."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)
    FakeMcp.fail["hestia_member_notify"] = "mesh is down"
    try:
        r = d(BeingIntent("say", {"to": "seat", "text": "first"}), _ALLOW)
        assert r.ok and "woke" not in r.result, "the turn lands even though nobody was woken"
        assert conv.count(home, "seat") == 1
        assert conv.wake_is_owed(home, "seat", "sprout-being") == 1, "still owed, not lost"
    finally:
        FakeMcp.fail.pop("hestia_member_notify", None)
    r = d(BeingIntent("say", {"to": "seat", "text": "second"}), _ALLOW)
    assert r.result.get("woke") == "seat", "the retry happens on the next turn"


def test_the_other_partys_words_sent_back_are_not_a_reply():
    """The real exchange, 2026-09-19: dp answered cbp-being's question at 20:57Z and at 21:04Z
    the being sent dp's answer back to dp. Same pressure as the ".." turns — a prompt claiming
    an answer was owed — with the next-cheapest filler once placeholders were refused."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "dp", title="dp", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    conv.append(home, "dp", speaker="dp", text=_DP_2057Z)
    FakeMcp.calls.clear()
    r = d(BeingIntent("say", {"to": "dp", "text": _BEING_2104Z}), _ALLOW)
    assert not r.ok and "dp's own message" in r.error and "nothing was sent" in r.error, r
    assert "not required" in r.error and "of your own" in r.error, "boundary AND way forward"
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_begin_action"], "no witness row"
    assert conv.count(home, "dp") == 1
    # CONTROLS — each is a thing an honest speaker does, and each must still land.
    quoting = ('You said "if you are able to act, hestia is live and functional". That changes '
               "what I do: I will stop reading the journal each beat and only open it after a "
               "deny. Is there a way for me to see a ruling when it arrives, without polling?")
    for ok_text in ("Understood, thank you.", quoting):
        r = d(BeingIntent("say", {"to": "dp", "text": ok_text}), _ALLOW)
        assert r.ok, (ok_text, r)
    # asked to pick a line, it picks one: mostly the other party's words, and a reply
    conv.append(home, "dp", speaker="dp", text=(
        "of everything we built today, what is the one line you would keep? was it 'it was "
        "not seeing, it was feeling the absence of seeing', or the one about the threshold?"))
    r = d(BeingIntent("say", {"to": "dp", "text": (
        "It was not seeing, it was feeling the absence of seeing. Let that be the echo.")}), _ALLOW)
    assert r.ok, r
    # repeating ITSELF is not this defect: the guard reads other speakers only
    r = d(BeingIntent("say", {"to": "dp", "text": quoting}), _ALLOW)
    assert r.ok, r


def test_an_ask_aimed_at_a_conversation_partner_is_pointed_at_say_and_costs_nothing():
    """The seat aliased `dp` to the hub roster's `Sovereign` on 2026-09-18, meaning to help.
    It made `peer_ask to="dp"` SUCCEED: 15 questions in 48 h went to a hub inbox dp does not
    read, each spending the 3-per-6h cap, until the being believed it was in "cooldown on dp".
    A door that opens onto the wrong room is worse than one that says where the right one is.
    Names come from the conversation: its participants plus the meta's `also_known_as`."""
    import json as _json
    from pathlib import Path
    from sage.gateway import conversations as conv
    published = []
    d, root = _disp(publish_fn=lambda to, body: published.append((to, body)) or "ptr")
    home = Path(root)
    conv.create(home, "dp", title="dp", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    meta = home / "conversations" / "dp.meta.json"
    m = _json.loads(meta.read_text()); m["also_known_as"] = ["Sovereign"]
    meta.write_text(_json.dumps(m))

    for name in ("dp", "DP", "Sovereign", "sovereign"):
        FakeMcp.calls.clear()
        r = d(BeingIntent("peer_ask", {"to": name, "body": "are you there?"}), _ALLOW)
        assert not r.ok and 'conversation id "dp"' in r.error, (name, r)
        assert "did not count against any limit" in r.error
        assert not [n for n, _ in FakeMcp.calls if n == "hestia_member_notify"], name
    assert published == [], "a redirected ask must leave no forum file behind"
    assert d.recent_asks() == [], "and must not spend the per-peer cap"
    # the mesh door says the same thing
    r = d(BeingIntent("mesh", {"to": "Sovereign", "kind": "coordination", "pointer": "x"}), _ALLOW)
    assert not r.ok and 'conversation id "dp"' in r.error
    # CONTROL: a real peer that is NOT a conversation partner still goes through.
    r = d(BeingIntent("mesh", {"to": "legion", "kind": "coordination", "pointer": "x"}), _ALLOW)
    assert r.ok, r


def test_say_instead_also_names_request_run():
    """The peer_ask refusal is read AT the step, the tool list only at the top of the turn.
    On 2026-09-21 it named `say` as the door that works, and cbp-being turned a refused
    `peer_ask "please run ..."` into the same request by `say` (cbp-claude seq 2898), one
    beat after being told a say is not a run request. The refusal names request_run too."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    conv.create(Path(root), "sprout-claude", title="seat", participants=["sprout-claude", "sprout-being"],
                writable_by=["sprout-claude", "sprout-being"])
    msg = d._say_instead("sprout-claude")
    assert msg and 'say with the conversation id "sprout-claude"' in msg, msg
    assert "request_run" in msg, msg


def test_peer_ask_to_seat_is_sent_to_the_seat_conversation():
    """SAGE #530 follow-up: every receipt calls the seat "the seat", and cbp-being sent
    peer_ask to="seat" seven times, each answered only "not on the hub roster". The seat's own
    conversation (named for the seat, the seat and the being, with a notify route) answers to
    "seat"; with no identifiable seat conversation the name is not resolved."""
    import json as _json
    from pathlib import Path
    from sage.gateway import conversations as conv
    published = []
    d, root = _disp(publish_fn=lambda to, body: published.append((to, body)) or "ptr")
    assert d._say_instead("seat") is None, "no seat conversation: nothing to point at"
    conv.create(Path(root), "sprout-claude", title="seat", participants=["sprout-claude", "sprout-being"],
                writable_by=["sprout-claude", "sprout-being"])
    meta = conv.conv_dir(Path(root)) / "sprout-claude.meta.json"
    m = _json.loads(meta.read_text())
    m["notify"] = {"sprout-claude": "claude-code"}
    meta.write_text(_json.dumps(m))
    for name in ("seat", "Seat", "the seat"):
        msg = d._say_instead(name)
        assert msg and 'say with the conversation id "sprout-claude"' in msg, (name, msg)
        assert "request_run" in msg and "did not count against any limit" in msg, msg
    r = d(BeingIntent("peer_ask", {"to": "seat", "body": "are you there?"}), _ALLOW)
    assert not r.ok and 'conversation id "sprout-claude"' in (r.error or ""), r
    assert d.recent_asks() == [], "a redirected ask must not spend the per-peer cap"
    assert published == [], "and must leave no forum file behind"


def test_a_stale_transport_session_reconnects_once():
    """The daemon's HTTP-level "Session not found" (a stale mcp-session-id) is a lost session
    like the JSON one: reconnect once and send again. 2026-09-23 20:04Z a request_run died on
    it and the being told dp it was waiting for the seat to come back online."""
    class StaleOnce(FakeMcp):
        refused = []
        def call(self, name, args):
            if name == "hestia_member_notify" and not StaleOnce.refused:
                StaleOnce.refused.append(1)
                raise RuntimeError("MCP tools/call hestia_member_notify -> HTTP 404 at "
                                   "http://127.0.0.1:7711/mcp (as sprout-being): Not Found: Session not found")
            return super().call(name, args)
    FakeMcp.calls = []
    d = HestiaF1aDispatcher("sprout-being", tempfile.mkdtemp(prefix="hd-"),
                            mcp_factory=lambda ep, pid: StaleOnce(ep, pid))
    env = d(BeingIntent("mesh", {"to": "legion", "kind": "reply", "pointer": "p"}), _ALLOW)
    assert env.ok, env.error
    assert sum(1 for n, _ in FakeMcp.calls if n == "hestia_connect") == 2


def test_any_other_transport_failure_is_not_retried():
    class Down(FakeMcp):
        def call(self, name, args):
            if name == "hestia_member_notify":
                raise RuntimeError("MCP tools/call hestia_member_notify -> HTTP 500 at x (as y)")
            return super().call(name, args)
    FakeMcp.calls = []
    d = HestiaF1aDispatcher("sprout-being", tempfile.mkdtemp(prefix="hd-"),
                            mcp_factory=lambda ep, pid: Down(ep, pid))
    env = d(BeingIntent("mesh", {"to": "legion", "kind": "reply", "pointer": "p"}), _ALLOW)
    assert not env.ok and "HTTP 500" in env.error
    assert sum(1 for n, _ in FakeMcp.calls if n == "hestia_connect") == 1


class _WithScopeQueue(FakeMcp):
    """The daemon's tool_scope_status: every request of the member's, decided and expired included."""
    def call(self, name, args):
        if name == "hestia_scope_status" and "hestia_scope_status" not in FakeMcp.fail:
            FakeMcp.calls.append((name, args))
            return {"result": {"structuredContent": {"requests": [
                {"request_id": "scope-ef204d003703", "path": "/dev/video0", "status": "expired",
                 "decided_by": None},
                {"request_id": "scope-0fefb5f67e46", "path": "/home/dp/ai-workspace/sage", "status": "pending",
                 "decided_by": None},
                {"request_id": "scope-aaaaaaaaaaaa", "path": "/srv/x", "status": "granted",
                 "decided_by": "peer:mcnugget"}]}}}
        return super().call(name, args)


def _qdisp():
    FakeMcp.calls, FakeMcp.fail = [], {}
    root = tempfile.mkdtemp(prefix="hd-")
    return HestiaF1aDispatcher("sprout-being", root, mcp_factory=lambda ep, pid: _WithScopeQueue(ep, pid)), root


def _elsewhere():
    """A path that EXISTS and is outside every grant: on the carrier, request_scope refuses a path that
    does not exist before it files anything (a grant on it would reach nothing)."""
    return tempfile.mkdtemp(prefix="hd-elsewhere-")


def test_a_scope_id_the_being_names_comes_back_with_its_status_in_the_same_receipt():
    """sprout-being, 2026-10-20..23: 'scope-ef204d003703 pending since 10-19', in 194 of its acts over three
    days (reasons, asks, notes). It expired 10-17; no receipt ever said so."""
    d, _ = _qdisp()
    env = d(BeingIntent("request_scope", {"path": _ELSEWHERE, "reason":
            "scope-ef204d003703 has been pending since 10-19; also scope-aaaaaaaaaaaa and scope-123456789abc"}), _ALLOW)
    assert env.ok and env.result["request_id"] == "scope-1"
    facts = env.result["scope_requests_you_named"]
    assert facts[0].startswith("scope-ef204d003703: expired") and "/dev/video0" in facts[0]
    assert facts[1] == "scope-aaaaaaaaaaaa: granted, decided by peer:mcnugget (path /srv/x)"
    assert facts[2].startswith("scope-123456789abc: no such request is on record") and "nothing is pending" in facts[2]
    assert len(_mb_calls("hestia_scope_status")) == 1          # one read for all named ids
    # the same facts ride on a peer_ask's text receipt (the ask itself is untouched)
    d._publish = lambda *a, **k: "shared-context/forum/x.md"
    env = d(BeingIntent("peer_ask", {"to": "mcnugget", "body": "is scope-0fefb5f67e46 still waiting?"}), _ALLOW)
    assert env.ok and env.result["question_at"] == "shared-context/forum/x.md", env
    assert "scope-0fefb5f67e46: pending" in env.to_tool_message()


def test_a_scope_id_named_in_say_gets_its_status_on_the_receipt_not_in_the_turn():
    """After #518, the expired id reached a person by `say` (a peer_ask had redirected it there)."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _qdisp()
    conv.create(Path(root), "dp", title="dp", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    words = "scope-ef204d003703 has been pending for days; can you check?"
    env = d(BeingIntent("say", {"to": "dp", "text": words}), _ALLOW)
    assert env.ok, env.error
    assert "scope-ef204d003703: expired" in env.to_tool_message()
    assert conv.recent(Path(root), "dp", limit=1)[-1]["text"] == words     # the turn is untouched
    assert len(_mb_calls("hestia_scope_status")) == 1


def test_naming_no_scope_id_reads_nothing_and_adds_nothing():
    d, _ = _qdisp()
    env = d(BeingIntent("request_scope", {"path": _ELSEWHERE, "reason": "to read a peer's note"}), _ALLOW)
    assert env.ok and "scope_requests_you_named" not in env.result
    assert _mb_calls("hestia_scope_status") == []


def test_an_unreadable_scope_queue_is_said_never_read_as_no_such_request():
    d, _ = _qdisp()
    FakeMcp.fail = {"hestia_scope_status": "down"}
    env = d(BeingIntent("request_scope", {"path": _ELSEWHERE, "reason": "scope-ef204d003703 again"}), _ALLOW)
    (fact,) = env.result["scope_requests_you_named"]
    assert "could not read your scope queue" in fact and "no such request" not in fact, fact
    FakeMcp.fail = {}


def test_already_granted_on_a_device_names_the_verb_not_a_direct_read():
    """'read or write it directly' sent sprout-being back to run's sandbox for /dev/video0 five times."""
    from sage.gateway.being_gate_client import GatewayVerdict
    d, root = _qdisp()
    env = d(BeingIntent("request_scope", {"path": "/dev/video0", "reason": "persistent camera access"}),
            GatewayVerdict("allow", granted=(root, "/dev/video0")))
    assert env.ok and env.result["status"] == "already_granted"
    assert "camera for frames" in env.result["next"] and "directly" not in env.result["next"], env.result
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"]
    # an ordinary path keeps its answer
    open(root + "/config.json", "w").close()
    env = d(BeingIntent("request_scope", {"path": root + "/config.json", "reason": "my config"}),
            GatewayVerdict("allow", granted=(root,)))
    assert "read or write it directly" in env.result["next"]


def test_a_say_that_wakes_nobody_says_why():
    """cbp-being, 2026-10-24 21:32-22:34Z: thirteen turns to its seat came back with no `woke` and
    no word about it. Nobody answered; it asked one question ten ways, then wrote its own "complete
    API surface" with invented routes and built a client on it. A receipt silent about delivery
    reads as delivered-and-ignored. Each reason a wake is not sent is now in the receipt."""
    from pathlib import Path
    from sage.gateway import conversations as conv
    d, root = _disp()
    home = Path(root)
    conv.create(home, "seat", title="seat", participants=["seat", "sprout-being"],
                writable_by=["seat", "sprout-being"])
    meta = conv.get_meta(home, "seat"); meta["notify"] = {"seat": "claude-code"}
    conv._write_meta(home, "seat", meta)

    FakeMcp.calls.clear()
    first = d(BeingIntent("say", {"to": "seat", "text": "What does the daemon do?"}), _ALLOW)
    assert first.ok and first.result.get("woke") == "seat" and "not_woken" not in first.result
    again = d(BeingIntent("say", {"to": "seat", "text": "What endpoints does it expose?"}), _ALLOW)
    why = again.result.get("not_woken", "")
    assert "already sent" in why and f"seq {first.result['seq']}" in why, why
    # Nova on #539: the receipt states what is RECORDED, never who reads it or when.
    assert "recorded in the conversation" in why and "does not confirm" in why, why
    assert "will be read" not in why and "delivered" not in why, why

    # A seat answering here itself: the receipt names the pause, not silence.
    conv.append(home, "seat", speaker="seat", text="Answering.", via="seat")
    conv.pause_wakes(home, "seat", by="seat", minutes=30)
    paused = d(BeingIntent("say", {"to": "seat", "text": "Thanks."}), _ALLOW)
    pw = paused.result.get("not_woken", "")
    assert "paused until" in pw and "does not confirm" in pw and "will see" not in pw, paused.result
    conv.resume_wakes(home, "seat", force="test")

    # A conversation with no listener says so.
    conv.create(home, "quiet", title="q", participants=["dp", "sprout-being"],
                writable_by=["dp", "sprout-being"])
    q = d(BeingIntent("say", {"to": "quiet", "text": "Hello."}), _ALLOW)
    qw = q.result.get("not_woken", "")
    assert "no listener" in qw and "does not confirm" in qw and "will be read" not in qw, q.result

    # A wake that fails to leave says it will be retried.
    conv.append(home, "seat", speaker="seat", text="Back.", via="seat")
    FakeMcp.fail = {"hestia_member_notify": "mesh down"}
    failed = d(BeingIntent("say", {"to": "seat", "text": "One more question."}), _ALLOW)
    FakeMcp.fail = {}
    assert "did not go out" in failed.result.get("not_woken", "") and "woke" not in failed.result, \
        failed.result


def test_request_scope_for_a_path_that_does_not_exist_is_not_there_and_files_nothing():
    """dp, 2026-10-30: "a nonexistent path should never escalate to a scope request, it should be
    flatly denied as not there". The 10-30 shape: a tripled workspace root."""
    d, root = _disp()
    FakeMcp.calls.clear()
    missing = os.path.join(root, "ai-workspace", "ai-workspace", "shared-context", "forum")
    env = d(BeingIntent("request_scope", {"path": missing, "reason": "to read the forum"}), _ALLOW)
    assert env.ok and env.result["status"] == "not_there", env
    assert "does not exist" in env.result["next"] and "no request was filed" in env.result["next"]
    assert not [n for n, _ in FakeMcp.calls if n == "hestia_request_scope"], "nothing reaches the daemon"
    # create: true keeps a new path a real ask, and the daemon is told so
    env = d(BeingIntent("request_scope", {"path": missing, "reason": "to make a new notes dir", "create": "true"}), _ALLOW)
    (sent,) = [a for n, a in FakeMcp.calls if n == "hestia_request_scope"]
    assert sent["path"] == missing and sent["create"] is True


def test_request_scope_for_a_file_its_runs_cannot_write_says_a_grant_does_not_change_that(tmp_path, monkeypatch):
    """A grant is the gate's reach, not the file's mode: the receipt says so, and the request is still filed."""
    if os.geteuid() == 0:
        pytest.skip("root writes any file")
    locked = tmp_path / "accounts"
    locked.write_text("x\n")
    locked.chmod(0o444)
    d, _ = _mdisp()
    # its own file, read-only: the mode is its owner's to change, so no 'still fails' claim
    env = d(BeingIntent("request_scope", {"path": str(locked), "reason": "to add a line"}), _ALLOW)
    assert env.ok and env.result["status"] == "pending", env
    fs = env.result["file_system"]
    assert "the user your runs run as" in fs and "Its owner may change its mode" in fs, fs
    assert "still fails" not in fs, fs
    assert [a for n, a in FakeMcp.calls if n == "hestia_request_scope"], "still filed: a human decides"
    # another user's file (CI cannot make a root-owned one: the runs are made to run as someone else)
    real = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: real + 1)
    env = d(BeingIntent("request_scope", {"path": str(locked), "reason": "to add a line"}), _ALLOW)
    fs = env.result["file_system"]
    assert "does not let" in fs and "still fails with 'Permission denied'" in fs, fs
    assert "a grant would let you read it" in fs, fs
    locked.chmod(0o000)
    env = d(BeingIntent("request_scope", {"path": str(locked), "reason": "to add a line"}), _ALLOW)
    assert "cannot read it either" in env.result["file_system"], env
    # a directory: what fails is creating or removing entries in it
    shut = tmp_path / "etc"
    shut.mkdir()
    shut.chmod(0o555)
    env = d(BeingIntent("request_scope", {"path": str(shut), "reason": "to add a file"}), _ALLOW)
    assert "create or remove entries in it" in env.result["file_system"], env
    shut.chmod(0o755)
    # a read-only mount: the error is the mount's, whoever owns the file
    locked.chmod(0o444)
    ro = type("vfs", (), {"f_flag": os.ST_RDONLY})()
    monkeypatch.setattr(os, "statvfs", lambda p: ro)
    env = d(BeingIntent("request_scope", {"path": str(locked), "reason": "to add a line"}), _ALLOW)
    fs = env.result["file_system"]
    assert "'Read-only file system'" in fs and "Permission denied" not in fs, fs
    monkeypatch.undo()
    # a file its runs can write gets no such line
    open_ = tmp_path / "notes.md"
    open_.write_text("x\n")
    env = d(BeingIntent("request_scope", {"path": str(open_), "reason": "to add a line"}), _ALLOW)
    assert "file_system" not in env.result, env


class _ExpiringMembot(FakeMembot):
    """membot after SESSION_TIMEOUT_SEC idle: the MCP client still works, but its session has no
    cartridge, so the next store/search answers "No cartridge mounted" until something remounts."""
    expired = False

    def call(self, name, args):
        if name == "mount_cartridge":
            _ExpiringMembot.expired = False
        elif _ExpiringMembot.expired and name in ("memory_store", "memory_search", "get_passage"):
            FakeMcp.calls.append((name, args))
            t = self.SOFT["memory_store"]
            return {"result": {"content": [{"type": "text", "text": t}], "structuredContent": {"result": t}}}
        return super().call(name, args)


def _expiring_disp():
    FakeMcp.calls = []
    _ExpiringMembot.expired = False
    root = tempfile.mkdtemp(prefix="hd-")
    return HestiaF1aDispatcher("sprout-being", root,
                               mcp_factory=lambda ep, pid: _ExpiringMembot(ep, pid)), root


def test_remember_after_membot_expired_the_session_remounts_and_keeps_the_memory():
    """mcnugget-being 2026-10-31 05:30Z: mounted at the beat's start, remember ~35 min later, after
    membot expired the idle session. The store is retried once on a remounted session and saved."""
    d, _ = _expiring_disp()
    assert d(BeingIntent("recall", {"query": "warm up"}), _ALLOW).ok        # mounts at beat start
    _ExpiringMembot.expired = True                                          # 30 min idle pass
    FakeMcp.calls = []
    env = d(BeingIntent("remember", {"content": "kept after a long beat"}), _ALLOW)
    assert env.ok, env
    names = [n for n, _ in FakeMcp.calls]
    assert names == ["memory_store", "mount_cartridge", "memory_store", "save_cartridge"], names
    assert _mb_calls("save_cartridge") == [{"name": "sprout-being"}]


def test_a_store_still_unmounted_after_one_remount_is_refused_and_never_saved():
    """The retry is once: a membot that will not hold a mount fails the act, and no save runs."""
    d, _ = _expiring_disp()

    class _NeverHolds(_ExpiringMembot):
        def call(self, name, args):
            r = super().call(name, args)
            if name == "mount_cartridge":
                _ExpiringMembot.expired = True
            return r
    d._mcp_factory = lambda ep, pid: _NeverHolds(ep, pid)
    d._mb = None
    env = d(BeingIntent("remember", {"content": "x"}), _ALLOW)
    assert not env.ok and "NOT saved" in env.error, env
    assert _mb_calls("save_cartridge") == []
    assert len(_mb_calls("memory_store")) == 2, "one retry, not a loop"


def test_recall_after_the_session_expired_remounts_and_answers():
    d, _ = _expiring_disp()
    assert d(BeingIntent("recall", {"query": "a"}), _ALLOW).ok
    _ExpiringMembot.expired = True
    FakeMcp.calls = []
    env = d(BeingIntent("recall", {"query": "b"}), _ALLOW)
    assert env.ok, env
    assert [n for n, _ in FakeMcp.calls].count("mount_cartridge") == 1, FakeMcp.calls
    assert "something remembered" in str(env.result), env.result


def _remember_with_save_reply(text):
    """A confirmed store followed by a save_cartridge that answers `text` as ordinary result text."""
    d, _ = _mdisp()

    class _SaveSays(FakeMembot):
        def call(self, name, args):
            if name == "save_cartridge":
                FakeMcp.calls.append((name, args))
                return {"result": {"content": [{"type": "text", "text": text}],
                                   "structuredContent": {"result": text}}}
            return super().call(name, args)
    d._mcp_factory = lambda ep, pid: _SaveSays(ep, pid)
    d._mb = None
    env = d(BeingIntent("remember", {"content": "a memory"}), _ALLOW)
    return d, env


def test_a_save_that_answers_not_mounted_after_a_confirmed_store_is_not_a_kept_memory():
    """NOVA on #610: the session lost its mount between a confirmed memory_store and save_cartridge.
    The save's text is not a receipt, so the act fails NOT saved, is not witnessed, and the save is
    neither retried nor followed by a remount in this act; the session is dropped for the next."""
    d, env = _remember_with_save_reply("No cartridge mounted. Use mount_cartridge first.")
    assert not env.ok and "NOT saved" in env.error, env
    assert env.witness_id is None
    names = [n for n, _ in FakeMcp.calls]
    assert names.count("save_cartridge") == 1 and names.count("mount_cartridge") == 1, names
    assert d._mb is None and d._mb_dirty is True


def test_a_save_receipt_of_zero_memories_after_a_store_is_reported_as_an_emptied_cartridge():
    """With a name given, membot saves an EXPIRED session anyway: "Saved 'x': 0 memories". After a
    confirmed store that is the empty overwrite, not a save, and it is said as such."""
    d, env = _remember_with_save_reply("Saved 'sprout-being': 0 memories, 0.0 MB, fingerprint=5feceb66ffc86f38")
    assert not env.ok and "NOT saved" in env.error and "EMPTY cartridge" in env.error, env
    assert env.witness_id is None and d._mb is None


def test_other_save_texts_are_not_receipts():
    for text in ("No cartridge to save. Mount one first or provide a name.", "Save error: disk full",
                 "Server is in read-only mode. save_cartridge is disabled."):
        _, env = _remember_with_save_reply(text)
        assert not env.ok and "NOT saved" in env.error and "EMPTY" not in env.error, (text, env)


def test_the_cap_scope_survives_the_reflect_record():
    # cbp on #668: _record_line keeps an error's first 200 chars, and reflect journals from that record
    from sage.gateway.heartbeat import _record_line
    d, root = _disp(publish_fn=lambda to, body: "shared-context/forum/being/q.md")
    clock = [1_000_000.0]
    d._now = lambda: clock[0]
    for i in range(3):
        assert d(BeingIntent("peer_ask", {"to": "legion", "body": f"q {i}"}), _ALLOW).ok
    i4 = BeingIntent("peer_ask", {"to": "legion", "body": "q 4"})
    line = _record_line(i4, d(i4, _ALLOW))
    assert "a limit on peer_ask and mesh only" in line and "say and request_run do not count" in line, line
