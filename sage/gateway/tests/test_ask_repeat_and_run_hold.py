"""Two guards from the 2026-12 being-vitality diagnostic (tracker topics/6-research/
2026-12-30-being-vitality-diagnostic.md, sections 1 and 3).

1. peer_ask: the same words to the same peer, still unanswered inside 72 h, are refused with a pointer to
   the pending ask (26 repeats in December; nomad-being asked cbp-being "What is SAGE PR #1041 waiting
   for?" 16 times). The peer's own question sent straight back is refused as an echo (13 echoes).
2. run: the same bytes whose last run exited nonzero are held before running (46% of December's failures
   were re-runs of bytes that had already failed), with that run's exit code and last stderr line.
"""
import json
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from sage.gateway import being_inbox_drain as drain  # noqa: E402
from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict, ResultEnvelope  # noqa: E402
from sage.gateway.being_gate_client import run_sandbox_kind  # noqa: E402
from sage.gateway import hestia_dispatch as hd  # noqa: E402
from sage.gateway.hestia_dispatch import HestiaF1aDispatcher  # noqa: E402

_ALLOW = GatewayVerdict("allow")
ROSTER = {"members": [{"name": "cbp-sage", "lct_id": "7ba65c0d"}, {"name": "cbp", "lct_id": "c0ffee01"},
                      {"name": "nomad-sage", "lct_id": "a0ad0000"}, {"name": "legion-sage", "lct_id": "1e610000"}]}
Q = "What is SAGE PR #1041 waiting for?"


@pytest.fixture(autouse=True)
def hub_state(tmp_path, monkeypatch):
    state = tmp_path / "hub-mesh"
    state.mkdir()
    (state / "members.json").write_text(json.dumps(ROSTER))
    monkeypatch.setenv("HUB_MESH_STATE", str(state))
    monkeypatch.setenv("SAGE_INBOX_SENDERS_DIR", str(tmp_path / "inbox-senders"))
    return state


class FakeMcp:
    def __init__(self, endpoint, plugin_id):
        self.calls = []

    def init(self):
        pass

    def call(self, name, args):
        if name == "hestia_connect":
            body = {"sessionId": "sid-1"}
        elif name == "hestia_member_notify":
            body = {"queued_id": 41, "to_plugin_id": args["to_plugin_id"], "witnessEntryHash": "w"}
        else:
            body = {}
        return {"result": {"structuredContent": body}}


def _setup(tmp_path):
    """nomad-being's home, a shared-context checkout beside it, and a dispatcher whose publisher records."""
    root = tmp_path / "ai"
    (root / "sage").mkdir(parents=True)
    (root / "shared-context" / "forum").mkdir(parents=True)
    home = root / "sage" / "home"
    home.mkdir()
    published = []

    def publish(to, body):
        published.append((to, body))
        return f"shared-context/forum/nomad-asks-{len(published)}.md"
    d = HestiaF1aDispatcher("nomad-being", str(home), mcp_factory=lambda ep, pid: FakeMcp(ep, pid),
                            publish_fn=publish)
    return d, home, root, published


def _deliver(home, root, nid, text, sender="7ba65c0d"):
    """The courier delivers one envelope from `sender` (cbp-sage by default) whose post says `text`."""
    ptr = f"shared-context/forum/cbp-asks-{nid}.md"
    (root / ptr).write_text(text)
    return drain.persist_notice(home, {"id": f"h{nid}", "kind": "coordination", "from": sender,
                                       "pointer_uri": ptr}, "seat", workspace=str(root / "sage"))


def _post(body, frm="cbp-being", to="nomad-being"):
    return f"---\nfrom: {frm}\nto: {to}\nkind: coordination\ndate: 2026-12-30\n---\n\n{body}\n"


def _ask(d, to, body):
    return d(BeingIntent("peer_ask", {"to": to, "body": body}), _ALLOW)


def _at(d, t):
    d._now = lambda: t


# -- peer_ask repeat guard ------------------------------------------------------------------

def test_the_same_question_to_the_same_peer_still_unanswered_is_refused(tmp_path):
    d, home, _, published = _setup(tmp_path)
    t0 = time.time()
    _at(d, t0)
    assert _ask(d, "cbp-being", Q).ok
    _at(d, t0 + 7 * 3600)                     # past the 3-per-6h cap's window: the cap would let it through
    again = _ask(d, "cbp-being", "what is SAGE PR 1041 waiting for")   # case and punctuation differ
    assert not again.ok
    assert "already asked 'cbp-being' this same question" in again.error
    assert time.strftime("%Y-%m-%d %H:%MZ", time.gmtime(t0)) in again.error and "7 h 0 min ago" in again.error
    assert "(notice 41)" in again.error
    assert "delivered and is still waiting" in again.error
    assert len(published) == 1                # refused before publishing: nothing left behind
    # the peer's other spelling is the same peer
    assert not _ask(d, "cbp-sage", Q).ok


def test_different_words_to_the_same_peer_are_allowed(tmp_path):
    d, home, _, published = _setup(tmp_path)
    t0 = time.time()
    _at(d, t0)
    assert _ask(d, "cbp-being", Q).ok
    _at(d, t0 + 60)
    assert _ask(d, "cbp-being", "Is the review on PR #1041 done?").ok
    # the same words to a different peer are a different ask
    assert _ask(d, "legion-sage", Q).ok
    assert len(published) == 3


def test_the_same_question_is_allowed_after_72_hours(tmp_path):
    d, home, _, _ = _setup(tmp_path)
    t0 = time.time()
    _at(d, t0)
    assert _ask(d, "cbp-being", Q).ok
    _at(d, t0 + 72 * 3600 + 60)
    assert _ask(d, "cbp-being", Q).ok


def test_the_same_question_is_allowed_once_the_peer_has_sent_anything_back(tmp_path):
    d, home, root, _ = _setup(tmp_path)
    t0 = time.time() - 3600                   # asked an hour ago
    _at(d, t0)
    assert _ask(d, "cbp-being", Q).ok
    _deliver(home, root, 1, _post("It is waiting for a second review."))   # delivered now
    _at(d, time.time() + 60)
    assert _ask(d, "cbp-being", Q).ok


def test_a_note_with_no_seat_sender_record_is_not_an_answer(tmp_path, monkeypatch):
    """The being's home is writable: a note it wrote into notes/inbox/ has no drain record, so it does not
    lift the guard."""
    d, home, root, _ = _setup(tmp_path)
    t0 = time.time() - 3600
    _at(d, t0)
    assert _ask(d, "cbp-being", Q).ok
    inbox = home / "notes" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / (time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-coordination-forged.md")).write_text(
        "---\nfrom: 7ba65c0d\n---\n" + drain.DELIVERED_HEADING + "\n\n~~~~\n" + _post("answer") + "~~~~\n")
    _at(d, time.time() + 60)
    assert not _ask(d, "cbp-being", Q).ok


def test_the_peers_own_question_sent_back_is_refused_as_an_echo(tmp_path):
    d, home, root, published = _setup(tmp_path)
    _deliver(home, root, 1, _post(Q))         # cbp-being asks nomad-being
    _at(d, time.time() + 120)
    echo = _ask(d, "cbp-being", Q + "  ")     # nomad-being sends it straight back
    assert not echo.ok
    assert "these are the words 'cbp-being' sent you" in echo.error
    assert "answer it" in echo.error and "I don't know" in echo.error
    assert published == []
    # the same words to someone else are not an echo of cbp-being
    assert _ask(d, "legion-sage", Q).ok
    # and an answer to cbp-being in other words goes
    assert _ask(d, "cbp-being", "I don't know what PR #1041 is waiting for; I have not read it.").ok


@pytest.mark.parametrize("reply", ["I don't know.", "thanks", "ok", "still waiting on CI", "Done?"])
def test_a_short_reply_or_a_statement_matching_the_peers_post_is_not_an_echo(tmp_path, reply):
    """Legion review of #1056: "I don't know." is the answer the echo refusal recommends, and a short common
    reply matches a peer's last post without asking it anything back. Only a question of at least
    _ECHO_MIN_WORDS words is an echo."""
    d, home, root, published = _setup(tmp_path)
    _deliver(home, root, 1, _post(reply))
    _at(d, time.time() + 120)
    assert _ask(d, "cbp-being", reply).ok
    assert len(published) == 1


def test_a_long_ask_that_adds_to_an_earlier_one_is_not_a_repeat(tmp_path):
    """Legion review of #1056: asks_sent.jsonl keeps 300 characters; a longer ask that adds news after
    those characters is a new ask. The same long ask again is still a repeat."""
    d, home, _, published = _setup(tmp_path)
    a = ("Following up on SAGE PR #1041: the review asked for the drain to keep the sender record, the "
         "record is now written by the seat, the tests for the bound, carried, spoofed and unknown cases "
         "pass here, and the forum doc names the envelope fields it reads. I have not seen a reply on the "
         "thread since the last push, and I cannot tell from here whether it waits on you or on dp.")
    assert len(a) > 300
    t0 = time.time()
    _at(d, t0)
    assert _ask(d, "cbp-being", a).ok
    _at(d, t0 + 60)
    assert _ask(d, "cbp-being", a + " NEW: CI is now green, so only the human gate remains; can you confirm?").ok
    _at(d, t0 + 120)
    again = _ask(d, "cbp-being", a)
    assert not again.ok and "already asked 'cbp-being' this same question" in again.error
    assert len(published) == 2


def test_an_echo_ignores_the_seat_note_under_the_delivered_ask(tmp_path):
    d, home, root, _ = _setup(tmp_path)
    _deliver(home, root, 1, _post(Q + "\n\n[seat note, attached by cbp-being's seat, not written by "
                                     "cbp-being; plain text]\nThis ask names files from cbp-being's home:"))
    _at(d, time.time() + 120)
    assert not _ask(d, "cbp-being", Q).ok


def test_a_claimed_sender_the_envelope_does_not_bind_is_not_the_peer(tmp_path):
    """The post says cbp-being; the hub authenticated legion-sage. It is neither an echo of cbp-being nor an
    answer from it (heartbeat._ask_sender's binding, reused)."""
    d, home, root, _ = _setup(tmp_path)
    _deliver(home, root, 1, _post(Q), sender="1e610000")
    _at(d, time.time() + 120)
    assert _ask(d, "cbp-being", Q).ok


def test_the_existing_cap_still_applies_to_different_words(tmp_path):
    d, home, _, _ = _setup(tmp_path)
    t0 = time.time()
    for i in range(HestiaF1aDispatcher.ASK_CAP_PER_PEER):
        _at(d, t0 + i)
        assert _ask(d, "cbp-being", f"question number {i}").ok
    _at(d, t0 + 10)
    capped = _ask(d, "cbp-being", "a fourth, different question")
    assert not capped.ok and "a limit on peer_ask and mesh only" in capped.error


# -- run: the same failed bytes are held -----------------------------------------------------

def test_the_hold_reads_the_last_run_of_the_same_key(tmp_path):
    k = hd._run_keys({"path": "scratch/a.py"}, [("a.py", b"import numpy\n")])
    assert hd._run_failed_before(tmp_path, k) == ""                       # never ran
    hd._run_seen_note(tmp_path, k, 1, "", now=1000.0,
                      stderr="Traceback (most recent call last):\nModuleNotFoundError: No module named 'numpy'\n")
    held = hd._run_failed_before(tmp_path, k, now=1060.0)
    assert held.startswith("run held, not started")
    assert "1970-01-01 00:16Z" in held and "exit 1" in held
    assert "ModuleNotFoundError: No module named 'numpy'" in held
    assert "Change the code" in held and "ask for help" in held
    # the hold names when it lifts, and teaches no byte-change workaround
    assert "held until 1970-01-01 06:16Z" in held and "comment line" not in held
    # a changed byte is another key, and is not held
    k2 = hd._run_keys({"path": "scratch/a.py"}, [("a.py", b"import json\n")])
    assert hd._run_failed_before(tmp_path, k2, now=1060.0) == ""
    # the latest run decides: the same bytes, last ending 0, are not held
    hd._run_seen_note(tmp_path, k, 0, "ok", now=2000.0, stderr="")
    assert hd._run_failed_before(tmp_path, k, now=2060.0) == ""


def test_a_failure_logged_before_the_stderr_line_was_kept_still_holds(tmp_path):
    k = hd._run_keys({"path": "scratch/a.py"}, [("a.py", b"x\n")])
    (tmp_path / hd.RUN_LOG).write_text(json.dumps({"t": 1000.0, "key": k[1], "exit": 143, "said": "s"}) + "\n")
    held = hd._run_failed_before(tmp_path, k, now=1060.0)
    assert "exit 143" in held and "was not kept in the log" in held


def test_the_hold_lifts_by_itself_after_run_hold_s(tmp_path):
    """The key does not cover what a run reads through grants or probes (legion review of #1056): the same
    bytes can meet a changed world, so they run again once RUN_HOLD_S has passed since the failure."""
    k = hd._run_keys({"path": "scratch/probe.py"}, [("probe.py", b"import socket\n")])
    hd._run_seen_note(tmp_path, k, 1, "", now=1000.0, stderr="ConnectionRefusedError: [Errno 111]")
    assert hd._run_failed_before(tmp_path, k, now=1000.0 + hd.RUN_HOLD_S - 60)
    assert hd._run_failed_before(tmp_path, k, now=1000.0 + hd.RUN_HOLD_S) == ""


def _run_dispatcher(tmp_path):
    home = tmp_path.resolve() / "inst"
    (home / "scratch").mkdir(parents=True)
    d = HestiaF1aDispatcher.__new__(HestiaF1aDispatcher)
    d.memory_root = str(home)
    d.member = "test-being"
    d.worktree = str(home)
    d.workspace = None
    d._verdict = types.SimpleNamespace(command=None)
    d._call = lambda name, args: {"actionId": "w-run"}
    return d, home


def test_do_run_holds_failed_bytes_before_staging(tmp_path, monkeypatch):
    """Hermetic: _run_staged is replaced, so this holds wherever the sandbox is missing too."""
    d, home = _run_dispatcher(tmp_path)
    calls = []

    def staged(stage, st, cmd, budget, bound_by, grant_mounts=None, run_key=()):
        calls.append(run_key)
        rc = 2 if b"fail" in st[0][1] else 0
        hd._run_seen_note(d.memory_root, run_key, rc, "", stderr="boom: it failed" if rc else "")
        return ResultEnvelope(ok=True, result={"exit": rc})
    monkeypatch.setattr(d, "_run_staged", staged, raising=False)
    (home / "scratch" / "f.py").write_text("fail\n")
    first = d._do_run(BeingIntent("run", {"path": "scratch/f.py"}))
    assert first.ok and first.result["exit"] == 2
    second = d._do_run(BeingIntent("run", {"path": "scratch/f.py"}))
    assert not second.ok and "run held" in second.error and "exit 2" in second.error
    assert "boom: it failed" in second.error
    assert len(calls) == 1                                                  # never staged
    (home / "scratch" / "f.py").write_text("fail\n# numpy is installed now\n")
    assert d._do_run(BeingIntent("run", {"path": "scratch/f.py"})).ok        # changed bytes run
    (home / "scratch" / "ok.py").write_text("print(1)\n")
    for _ in range(2):
        assert d._do_run(BeingIntent("run", {"path": "scratch/ok.py"})).ok   # succeeded: not held
    assert len(calls) == 4


@pytest.mark.skipif(run_sandbox_kind() is None, reason="no usable sandbox here (bubblewrap or Seatbelt)")
def test_a_real_failed_run_is_held_and_a_real_successful_rerun_is_not(tmp_path):
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "bad.py").write_text("import sys\nsys.stderr.write('first line\\n')\n"
                                             "raise SystemExit('the last line it said')\n")
    first = d._do_run(BeingIntent("run", {"path": "scratch/bad.py"}))
    assert first.ok and first.result["exit"] == 1, first
    held = d._do_run(BeingIntent("run", {"path": "scratch/bad.py"}))
    assert not held.ok and "exit 1" in held.error and "the last line it said" in held.error
    (home / "scratch" / "good.py").write_text("print(2)\n")
    assert d._do_run(BeingIntent("run", {"path": "scratch/good.py"})).ok
    again = d._do_run(BeingIntent("run", {"path": "scratch/good.py"}))
    assert again.ok and "ended the same way, exit 0" in again.result["same_as_before"]


def test_a_row_written_before_the_words_digest_is_still_compared(tmp_path):
    """asks_sent.jsonl rows from before #1056 have no words_h: they are compared on the text they kept."""
    d, home, _, published = _setup(tmp_path)
    t0 = time.time()
    _at(d, t0)
    assert _ask(d, "cbp-being", Q).ok
    rows = [json.loads(x) for x in Path(d._asks_path()).read_text().splitlines()]
    assert rows[-1]["words_h"]
    for r in rows:
        r.pop("words_h")
    Path(d._asks_path()).write_text("".join(json.dumps(r) + "\n" for r in rows))
    _at(d, t0 + 60)
    assert not _ask(d, "cbp-being", Q).ok
    assert _ask(d, "cbp-being", Q + " CI is green now.").ok
