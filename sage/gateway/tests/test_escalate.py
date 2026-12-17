"""Hermetic tests for refusal routing: classification, scope-path derivation, the note's protocol."""
import json, os, sys, tempfile
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict, ResultEnvelope  # noqa: E402
from sage.gateway import escalate as e  # noqa: E402

def _ref(rule, reason=""):
    return ResultEnvelope(ok=False, refused=True, error=f"{rule}: {reason}", verdict=GatewayVerdict("deny", rule, reason, stage="local-law"))

def test_classify():
    assert e.classify(_ref("registry.unbounded")) == "registry"
    assert e.classify(_ref("mrh.path", "outside your granted scope")) == "scope"
    assert e.classify(_ref("society.unsafe")) == "society"
    assert e.classify(_ref("gate.escalated", "escalation id: esc-abc123def")) == "governance"

def test_registry_refusal_is_never_escalated():
    r = e.escalate("b", BeingIntent("shell", {"command": "rm -rf /"}), _ref("registry.unbounded"), "/tmp", wake=False)
    assert r["escalated"] is False and "final" in r["why"]

def test_scope_path_is_the_home_when_inside_it_else_the_targets_directory():
    root = "/x/instances/b"
    # inside the home the ask is always the home itself (one standing grant covers every subpath)
    assert e._scope_path(BeingIntent("memory_write", {"path": "notes/a.md"}), root) == "/x/instances/b"
    assert e._scope_path(BeingIntent("memory_write", {"path": "journal.md"}), root) == "/x/instances/b"
    assert e._scope_path(BeingIntent("memory_write", {"path": "notes"}), root) == "/x/instances/b"
    # a sibling instance is NOT inside (prefix must end at a path separator)
    assert e._scope_path(BeingIntent("memory_write", {"path": "/x/instances/bb/a.md"}), root) == "/x/instances/bb"
    assert e._scope_path(BeingIntent("memory_write", {"path": "../c/a.md"}), root) == "/x/instances/c"
    assert e._scope_path(BeingIntent("memory_write", {"path": "/other/dir/f.txt"}), root) == "/other/dir"

def test_note_carries_verdict_and_arbiter_protocol(monkeypatch=None):
    d = tempfile.mkdtemp(); e.NOTE_DIR = d
    p = e.write_note("b", BeingIntent("memory_write", {"path": "/o/f.md"}), _ref("mrh.path", "outside"), "scope", {"scope_request": {"request_id": "scope-1"}})
    t = open(p).read()
    assert "mrh.path" in t and "scope-1" in t and "Arbiter protocol" in t and "STANDING" in t

def test_the_note_says_where_the_call_pointed_and_never_what_it_would_have_written():
    # The note is committed and pushed; a being's journal, todo and notes stay on its machine (dp, 2026-12-16).
    e.NOTE_DIR = tempfile.mkdtemp()
    secret = "MADE-UP PRIVATE LINE"
    calls = [
        ("memory_write", {"path": "journal.md", "content": secret}, ["journal.md"]),
        ("memory_edit", {"path": "scratch/a.py", "start_line": "58", "end_line": "61", "old": secret, "new": secret,
                         "why": secret}, ["scratch/a.py", "58", "61"]),
        ("memory_read", {"path": "todo.md", "find": secret}, ["todo.md"]),
        ("remember", {"content": secret, "tags": [secret]}, []),
        ("settle", {"question": secret, "answer": secret}, []),
        ("skill", {"name": secret, "body": secret}, []),
        ("retire_note", {"path": "todo.md", "reason": secret}, ["todo.md"]),
        ("recall", {"query": secret, "top_k": "5"}, ["5"]),
        ("say", {"to": "seat", "text": secret}, ["seat"]),
        ("memory_write", {"path": "todo.md", "an_argument_added_next_year": secret}, ["todo.md"]),
    ]
    for kind, rule in (("society", "society.unreachable"), ("society", "society.unsafe"), ("scope", "mrh.path")):
        for eff, args, shown in calls:
            t = open(e.write_note("b", BeingIntent(eff, args), _ref(rule, "x"), kind, {})).read()
            assert secret not in t, (kind, eff)
            assert f"<{len(secret)} chars" in t, (kind, eff)      # withheld, and said to be
            intent = [l for l in t.splitlines() if l.startswith("**intent**")][0]
            assert all(x in intent for x in shown), (kind, eff, intent)


def test_an_argument_is_shown_only_on_the_tool_it_locates_something_for():
    # kimi, SAGE #1012: one list for every tool let a memory_write carry private text out in `context`.
    e.NOTE_DIR = tempfile.mkdtemp()
    secret = "MADE-UP PRIVATE LINE"
    every_name = sorted({a for shown in e._NOTE_ARGS.values() for a in shown})
    for eff in sorted(set(e._REGISTRY) | set(e._NOTE_ARGS)):
        shown = e._NOTE_ARGS.get(eff, {})
        args = {a: secret for a in every_name if shown.get(a) != "said"}
        t = open(e.write_note("b", BeingIntent(eff, args), _ref("society.unreachable", "x"), "society", {})).read()
        assert secret not in t, eff
        assert t.count(f"<{len(secret)} chars") >= 10, eff


def test_a_listed_argument_with_the_wrong_shape_is_withheld():
    e.NOTE_DIR = tempfile.mkdtemp()
    secret = "MADE-UP PRIVATE LINE"
    for eff, args in (("search", {"pattern": "x", "context": secret, "names": [secret], "n": {"a": secret}}),
                      ("search", {"pattern": [secret]}),
                      ("request_scope", {"path": "/o/d", "reason": {"why": secret}}),
                      ("memory_read", {"path": [secret], "start_line": secret}),
                      ("memory_write", {"path": "journal.md\n" + secret}),
                      ("memory_write", {secret: "x"})):
        t = open(e.write_note("b", BeingIntent(eff, args), _ref("mrh.path", "outside"), "scope", {})).read()
        assert secret not in t, (eff, list(args))


def test_the_verdict_line_never_copies_the_gates_sentence():
    # kimi, SAGE #1012, second review: the deny quotes the RESOLVED target, so neither a short path nor a
    # `../` one is found by looking for the argument's own spelling.
    e.NOTE_DIR = tempfile.mkdtemp()
    for path, reason, private in (
            ("my diary", "'write_note' -> /home/b/my diary is outside your granted scope", "my diary"),
            ("../my private diary", "'write_note' targets '/home/my private diary' outside", "my private diary"),
            ("a b", "'a b' is not granted", "a b' is"),
            ("journal.md", "ValueError: MADE-UP PRIVATE LINE", "PRIVATE"),
            ("journal.md", "does not exist; did you mean /home/b/notes/made-up-name.md", "made-up-name")):
        for kind, rule in (("scope", "mrh.path"), ("society", "society.unsafe"), ("society", "society.no_verdict")):
            t = open(e.write_note("b", BeingIntent("memory_write", {"path": path}), _ref(rule, reason), kind, {})).read()
            assert private not in t, (path, rule)
            assert f"{rule} — reason: {len(reason)} chars, not copied here" in t, (path, rule)
        # no verdict object: the line falls back to env.error, which is the same sentence
        env = ResultEnvelope(ok=False, refused=True, error=reason, verdict=None)
        assert private not in open(e.write_note("b", BeingIntent("memory_write", {"path": path}), env, "scope", {})).read()


def test_the_verdict_line_keeps_the_escalation_id_and_the_no_verdict_cause():
    e.NOTE_DIR = tempfile.mkdtemp()
    i = BeingIntent("memory_write", {"path": "journal.md"})
    for said, shown in (("filed as esc-abc123def for x", "esc-abc123def"),
                        ("refused; escalation_id: b8228e52 for x", "b8228e52")):
        t = open(e.write_note("b", i, _ref("gate.escalated", said), "governance", {})).read()
        assert shown in t and "for x" not in t
    t = open(e.write_note("b", i, _ref("society.no_verdict", "no usable decision (x; cause=timeout)."), "society", {})).read()
    assert "cause=timeout" in t


def test_the_routing_line_withholds_the_daemons_sentences():
    e.NOTE_DIR = tempfile.mkdtemp()
    i = BeingIntent("memory_write", {"path": "my diary"})
    for req in ({"error": "cannot file /home/my diary"},
                {"request_id": None, "status": "exact_grant", "root": "/home/my diary", "needs": "operator: x"},
                {"request_id": "scope-1", "a_field_added_next_year": "my diary"}):
        t = open(e.write_note("b", i, _ref("mrh.path", "x"), "scope", {"scope_request": req, "other": "my diary"})).read()
        assert "my diary" not in t, req
    t = open(e.write_note("b", i, _ref("mrh.path", "x"), "scope",
                          {"scope_request": {"request_id": "scope-1", "status": "pending",
                                             "expires_at": "2026-12-18T05:56:32+00:00"}})).read()
    assert "scope-1" in t and "pending" in t and "2026-12-18T05:56:32+00:00" in t


def test_every_listed_tool_exists():
    assert not set(e._NOTE_ARGS) - set(e._REGISTRY)


def test_the_note_keeps_what_the_arbiter_rules_on():
    e.NOTE_DIR = tempfile.mkdtemp()
    for eff, args in (("request_scope", {"path": "/o/d", "reason": "to read the build log"}),
                      ("request_run", {"path": "scratch/a.py", "why": "to see the loss"}),
                      ("search", {"path": "/o/d", "pattern": "def main", "n": 5})):
        t = open(e.write_note("b", BeingIntent(eff, args), _ref("mrh.path", "outside"), "scope", {})).read()
        assert all(json.dumps(v) in t for v in args.values()), (eff, t)


def test_a_referee_that_never_answered_is_not_noted_as_a_law_verdict():
    # cbp-being 2026-09-29: a memory_edit refused society.no_verdict (daemon timeout) reached the seat as
    # "A law verdict ... Approve ONLY if all hold". There was no verdict and nothing to approve.
    d = tempfile.mkdtemp(); e.NOTE_DIR = d
    for rule in ("society.no_verdict", "society.unreachable", "society.unavailable"):
        t = open(e.write_note("b", BeingIntent("memory_edit", {"path": "scratch/a.py"}), _ref(rule, "no verdict [fail-closed]"), "society", {})).read()
        assert rule in t and "NOT a law verdict" in t
        # SAGE #577: the note never sends a seat to a path outside its grant
        assert "$HESTIA_HOME" not in t and "telemetry/" not in t and "heartbeats.jsonl" in t
        assert "A law verdict." not in t and "Arbiter protocol" not in t and "Approve ONLY" not in t
    # a decided society deny is still a law verdict, with the protocol
    t = open(e.write_note("b", BeingIntent("memory_edit", {"path": "scratch/a.py"}), _ref("society.unsafe", "denied"), "society", {})).read()
    assert "A law verdict." in t and "Arbiter protocol" in t and "NOT a law verdict" not in t

def test_no_wake_files_the_request_but_writes_no_note():
    # the heartbeat's 2nd..9th refusal of a kind in one beat: the request is (re)filed and deduped
    # by the daemon; a note only exists to be pointed at by a wake, so none is written
    d = tempfile.mkdtemp(); e.NOTE_DIR = d
    filed = []
    orig = e._file_scope_request
    e._file_scope_request = lambda member, path, why, endpoint, **kw: (filed.append(path) or {"request_id": "scope-x", "status": "pending"})
    try:
        r = e.escalate("b", BeingIntent("memory_write", {"path": "notes/a.md"}), _ref("mrh.path", "outside"), "/x/instances/b", wake=False)
    finally:
        e._file_scope_request = orig
    assert r["escalated"] is True and r["scope_request"]["request_id"] == "scope-x" and filed
    assert "note" not in r and "wake" not in r and os.listdir(d) == []

def test_reask_on_an_already_pending_request_writes_no_note_and_wakes_no_one():
    # the being re-asking the same path beat after beat must not fire a seat session per beat
    d = tempfile.mkdtemp(); e.NOTE_DIR = d
    woke = []
    orig_f, orig_w = e._file_scope_request, e.wake_seat
    e._file_scope_request = lambda *a, **kw: {"request_id": "scope-x", "status": "already_pending"}
    e.wake_seat = lambda *a, **k: woke.append(a) or {"sent": True}
    try:
        r = e.escalate("b", BeingIntent("memory_read", {"path": "/var/log/x/daemon.log"}), _ref("mrh.path", "outside"), "/x/instances/b")
    finally:
        e._file_scope_request, e.wake_seat = orig_f, orig_w
    assert r["escalated"] is True and r["scope_request"]["status"] == "already_pending"
    assert woke == [] and "note" not in r and "skipped" in r["wake"] and os.listdir(d) == []

def test_two_notes_in_one_second_get_distinct_files():
    d = tempfile.mkdtemp(); e.NOTE_DIR = d
    orig = e.time.strftime
    e.time.strftime = lambda *_: "2026-09-05-000000"
    try:
        i, v = BeingIntent("memory_write", {"path": "/o/f.md"}), _ref("mrh.path", "outside")
        a = e.write_note("b", i, v, "scope", {}); b = e.write_note("b", i, v, "scope", {}); c = e.write_note("b", i, v, "scope", {})
    finally:
        e.time.strftime = orig
    assert len({a, b, c}) == 3 and a.endswith("-000000.md") and b.endswith("-000000-2.md") and c.endswith("-000000-3.md")

def test_seat_is_the_beings_own_machine_not_sprout():
    # identity.json names the machine -> that seat; no file -> the member prefix
    d = tempfile.mkdtemp()
    assert e.seat_for("legion-being", d) == "legion"
    assert e.seat_for("sprout-being", d) == "sprout"
    assert e.seat_for("cbp-being") == "cbp"
    import json
    open(os.path.join(d, "identity.json"), "w").write(json.dumps({"identity": {"machine": "Thor"}}))
    assert e.seat_for("legion-being", d) == "thor"
    # the gate workspace is this checkout, whatever its name (Legion: ~/ai-workspace/SAGE)
    assert os.path.isdir(os.path.join(e.WORKSPACE, "sage", "gateway"))

def test_heartbeat_routes_refusals_by_default():
    import sage.gateway.heartbeat as hb, inspect
    src = inspect.getsource(hb.main)
    assert "--no-escalate" in src and "_esc.escalate(" in src
    assert "egress_drain.drain_once(" in src   # the being's parked mesh acts leave every beat

def test_home_file_mis_rooted_gets_a_hint_not_an_operator_request():
    import os, tempfile
    from sage.gateway.escalate import escalate, home_hint
    from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict, ResultEnvelope
    root = tempfile.mkdtemp(prefix="home-")
    deny = ResultEnvelope(ok=False, refused=True, verdict=GatewayVerdict("deny", "mrh.path", "outside"),
                          error="mrh.path: outside your granted scope")
    i = BeingIntent("memory_write", {"path": "/repo/sage/journal.md", "content": "x"})
    assert home_hint(i, root) == os.path.join(os.path.realpath(root), "journal.md")
    r = escalate("sprout-being", i, deny, root, wake=False)
    assert r["escalated"] is False and "no grant needed" in r["hint"] and "scope_request" not in r
    # the home file itself, and a path that is not a home file, are real asks
    assert home_hint(BeingIntent("memory_write", {"path": os.path.join(root, "journal.md")}), root) is None
    assert home_hint(BeingIntent("memory_read", {"path": "/repo/shared/notes.txt"}), root) is None


def test_bare_home_filename_is_the_home_file_and_a_real_ask(monkeypatch=None):
    # cbp-being's first beat (2026-09-12): every write was `path: "journal.md"`, the gate rooted
    # it in the home and refused on an EMPTY grant, and the router read the bare name against
    # the process cwd, called it mis-rooted, and filed nothing. A bare home filename IS the
    # home file: no hint, and the refusal escalates as a scope ask on the home dir.
    import os, tempfile
    import sage.gateway.escalate as esc
    from sage.gateway.escalate import escalate, home_hint
    from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict, ResultEnvelope, _home_hint
    from sage.gateway import block_census
    root = tempfile.mkdtemp(prefix="home-")
    for rel in ("journal.md", "./todo.md", "notes/../journal.md"):
        assert home_hint(BeingIntent("memory_write", {"path": rel, "content": "x"}), root) is None, rel
    class _D:  # what the client's hint sees: a dispatcher that knows the memory root
        memory_root = root
    assert _home_hint(BeingIntent("memory_write", {"path": "journal.md", "content": "x"}), _D()) == ""
    assert "no grant is needed" in _home_hint(BeingIntent("memory_write", {"path": "/repo/sage/journal.md", "content": "x"}), _D())
    from pathlib import Path
    assert block_census.classify("memory_write", "mrh.path", "journal.md", Path(root)) != "mis-rooted-home"
    assert block_census.classify("memory_write", "mrh.path", "/repo/sage/journal.md", Path(root)) == "mis-rooted-home"
    filed = {}
    def _fake_file(member, path, why, endpoint, **kw):
        filed.update({"member": member, "path": path}); return {"request_id": "scope-test", "status": "filed"}
    orig = esc._file_scope_request; esc._file_scope_request = _fake_file
    try:
        deny = ResultEnvelope(ok=False, refused=True, verdict=GatewayVerdict("deny", "mrh.path", "outside"),
                              error="mrh.path: outside your granted scope: 'sage' is not granted (granted: )")
        r = escalate("cbp-being", BeingIntent("memory_write", {"path": "journal.md", "content": "x"}), deny, root, wake=False)
    finally:
        esc._file_scope_request = orig
    assert filed.get("path") == os.path.abspath(root), (filed, r)
    assert r.get("escalated") is not False or "hint" not in r, r



def test_an_ask_a_grant_could_not_help_is_flagged_not_filed():
    """dp, 2026-09-18, reading the console: "it shows mrh, a non-existent directory/file
    should be flagged as such, not mrh scope."

    Specimen scope-017afe902e2c (sprout-being, 10:52:06Z): retire_note on
    <repo>/sage/journal-2026-09-18.md. The gate said mrh.path, so a request went to dp asking
    for reach over the shared SAGE package root — for a file that does not exist, through a
    verb bounded to the being's own notes/ and scratch/ whatever is granted."""
    import os, tempfile
    from sage.gateway.escalate import escalate, ungrantable
    from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict, ResultEnvelope
    root = tempfile.mkdtemp(prefix="ungrantable-")
    # a real, readable directory standing in for the shared repo root, so absence is
    # observable the way it was on the live request
    repo = tempfile.mkdtemp(prefix="repo-")
    deny = ResultEnvelope(ok=False, refused=True, verdict=GatewayVerdict("deny", "mrh.path", "outside"),
                          error="mrh.path: outside your granted scope")
    i = BeingIntent("retire_note", {"path": os.path.join(repo, "journal-2026-09-18.md"), "reason": "r"})
    why = ungrantable(i, root)
    assert why and len(why["reasons"]) == 2, "both blocks are named, not just the first"
    assert any("does not exist" in r or "nothing exists" in r for r in why["reasons"])
    assert any("notes/" in r and "whatever scope is granted" in r for r in why["reasons"])
    r = escalate("sprout-being", i, deny, root, wake=False)
    assert r["escalated"] is False and "scope_request" not in r, "nothing reaches the operator"
    assert "memory_write is the verb" in r["hint"], "and the being is told the way forward"


def test_a_real_ask_still_reaches_the_operator():
    """The check must not swallow a genuine request for reach. A write to a path the being
    does not hold is exactly what the scope queue is for."""
    import os, tempfile
    from sage.gateway.escalate import ungrantable
    from sage.gateway.being_gate_client import BeingIntent
    root = tempfile.mkdtemp(prefix="realask-")
    # memory_write CREATES; a target that is not there yet is normal, never a reason to refuse
    assert ungrantable(BeingIntent("memory_write", {"path": "/shared/plan.md", "content": "x"}), root) is None
    # a peer's real file the being cannot reach
    peer = tempfile.mkdtemp(prefix="peer-")
    open(os.path.join(peer, "notes.md"), "w").write("x")
    assert ungrantable(BeingIntent("memory_read", {"path": os.path.join(peer, "notes.md")}), root) is None
    # no path at all: not this check's business
    assert ungrantable(BeingIntent("peer_ask", {"to": "legion"}), root) is None


def test_retire_note_on_a_real_note_in_its_own_home_is_grantable():
    import os, tempfile
    from sage.gateway.escalate import ungrantable
    from sage.gateway.being_gate_client import BeingIntent
    root = tempfile.mkdtemp(prefix="ownhome-")
    os.makedirs(os.path.join(root, "notes"))
    open(os.path.join(root, "notes", "a.md"), "w").write("x")
    assert ungrantable(BeingIntent("retire_note", {"path": "notes/a.md", "reason": "r"}), root) is None
    # the same name one level deeper is outside the verb's bound, whatever scope says
    os.makedirs(os.path.join(root, "notes", "sub"))
    open(os.path.join(root, "notes", "sub", "a.md"), "w").write("x")
    assert ungrantable(BeingIntent("retire_note", {"path": "notes/sub/a.md", "reason": "r"}), root)



def test_a_path_the_seat_cannot_see_is_unknown_not_absent():
    """An unreadable or missing parent means we cannot tell, and an unknown must not silence a
    real ask. cbp-being asking for /var/log/hestia/policy/daemon.log is the case this
    protects — a genuine request for reach over a file this process has no business
    resolving."""
    import tempfile
    from sage.gateway.escalate import ungrantable
    from sage.gateway.being_gate_client import BeingIntent
    root = tempfile.mkdtemp(prefix="unknown-")
    assert ungrantable(BeingIntent("memory_read", {"path": "/var/log/nowhere/daemon.log"}), root) is None
    # but a missing file in a directory we CAN read is genuinely absent
    import os
    seen = tempfile.mkdtemp(prefix="visible-")
    why = ungrantable(BeingIntent("memory_read", {"path": os.path.join(seen, "gone.md")}), root)
    assert why and "nothing exists at" in why["reasons"][0]



def test_a_readable_but_unsearchable_parent_is_unknown_not_absent():
    """GPT review of SAGE#126, finding 4. `exists()` needs search (x) permission on the parent;
    with r-- only, an EXISTING child stats as absent. That must not suppress the ask."""
    import os, stat, tempfile
    import pytest
    from sage.gateway.escalate import ungrantable
    from sage.gateway.being_gate_client import BeingIntent
    if os.geteuid() == 0:
        pytest.skip("root bypasses directory permissions")
    root = tempfile.mkdtemp(prefix="perm-home-")
    parent = tempfile.mkdtemp(prefix="perm-parent-")
    child = os.path.join(parent, "real.md")
    open(child, "w").write("it exists")
    os.chmod(parent, stat.S_IRUSR)                      # r-- : listable, not traversable
    try:
        assert not os.path.exists(child), "precondition: the existing child looks absent"
        assert ungrantable(BeingIntent("memory_read", {"path": child}), root) is None, \
            "unknown must not be reported as absent"
    finally:
        os.chmod(parent, stat.S_IRWXU)


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); n += 1; print(f"PASS {name}")
    print(f"\n{n} passed")


def test_refusal_beneath_an_exact_home_grant_routes_to_the_operator_and_files_nothing():
    # cbp-being 2026-09-12 (first beat on the new mind): home granted bare after hestia #1002,
    # journal.md refused, and this module asked the daemon for the home root the being already
    # held — `already_granted`, request_id null, 22 escalations in one beat, nothing to rule on.
    root = tempfile.mkdtemp(); d = tempfile.mkdtemp(); e.NOTE_DIR = d
    real = os.path.realpath(root)
    i = BeingIntent("memory_write", {"path": "journal.md", "content": "x"})
    hint = (f"'sage' is not granted (granted: path:{real}); note: your grant path:{real} is EXACT — "
            f"it reaches that path itself and nothing beneath it.")
    env = ResultEnvelope(ok=False, refused=True, error=hint,
                         verdict=GatewayVerdict("deny", "mrh.path", hint, stage="local-law",
                                                granted=(real,), granted_reach=((real, False),)))
    assert e.exact_root_above(env, os.path.join(real, "journal.md")) == real
    # reach absent from the verdict: the gate's own hint names the root
    assert e.exact_root_above(_ref("mrh.path", hint), os.path.join(real, "journal.md")) == real
    # a recursive grant is not this case
    rec = ResultEnvelope(ok=False, refused=True, error="x",
                         verdict=GatewayVerdict("deny", "mrh.path", "x", granted_reach=((real, True),)))
    assert e.exact_root_above(rec, os.path.join(real, "journal.md")) is None
    filed = []
    orig = e._file_scope_request
    e._file_scope_request = lambda *a, **kw: (filed.append(a) or {"request_id": "scope-x", "status": "pending"})
    try:
        r = e.escalate("cbp-being", i, env, root, wake=False)
    finally:
        e._file_scope_request = orig
    assert r["escalated"] is True and not filed, r
    assert r["scope_request"] == {"request_id": None, "status": "exact_grant", "root": real,
                                  "needs": "operator: make the standing grant recursive"}
    t = open(e.write_note("cbp-being", i, env, "scope", r)).read()
    assert "NO request_id" in t and "standing/recursive" in t and real in t and "Arbiter protocol" in t
