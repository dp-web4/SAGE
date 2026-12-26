"""Hermetic tests for the reference F1a dispatcher. Uses a temp dir as the being's
memory root; no gate/model needed. Runnable under pytest or directly."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict  # noqa: E402
from sage.gateway.reference_f1a import ReferenceF1aDispatcher  # noqa: E402

_ALLOW = GatewayVerdict("allow")


def _disp():
    d = tempfile.mkdtemp(prefix="ref-f1a-")
    return ReferenceF1aDispatcher(memory_root=d), d


def test_witness_returns_id_and_logs():
    disp, root = _disp()
    env = disp(BeingIntent("witness", {"event": "I noticed the light change"}), _ALLOW)
    assert env.ok and env.witness_id and len(env.witness_id) == 12
    log = os.path.join(root, "witness_log.jsonl")
    assert os.path.exists(log) and "light change" in open(log).read()


def test_memory_write_then_read_roundtrips():
    disp, root = _disp()
    note = os.path.join(root, "notes.md")
    w = disp(BeingIntent("memory_write", {"path": note, "content": "a promise to myself"}), _ALLOW)
    assert w.ok and w.witness_id
    r = disp(BeingIntent("memory_read", {"path": note}), _ALLOW)
    assert r.ok and "a promise to myself" in r.result


def test_memory_read_says_missing_empty_or_directory_never_a_silent_zero():
    """A missing path used to read as "" and was taken for an empty log (cbp-being,
    2026-09-15). Not an error, but never silent: each case names itself."""
    disp, root = _disp()
    r = disp(BeingIntent("memory_read", {"path": os.path.join(root, "nope.md")}), _ALLOW)
    assert r.ok and r.result.startswith("[no such path:") and "not an empty file" in r.result
    open(os.path.join(root, "blank.md"), "w").close()
    r = disp(BeingIntent("memory_read", {"path": os.path.join(root, "blank.md")}), _ALLOW)
    assert r.ok and r.result.startswith("[empty file:")
    os.makedirs(os.path.join(root, "notes"), exist_ok=True)
    open(os.path.join(root, "notes", "a.md"), "w").write("x")
    r = disp(BeingIntent("memory_read", {"path": os.path.join(root, "notes")}), _ALLOW)
    assert r.ok and r.result.startswith("[directory:") and "- a.md" in r.result


def test_a_miss_one_directory_away_names_where_the_file_is():
    """cbp-being, 2026-09-21: read `mechanism-training-script.py` from its root, was told it
    did not exist while it sat in notes/, and wrote a "verified" note about it. 28 of 76 of
    its misses were this shape. The answer must point at the file, and a true absence must
    still read as one."""
    disp, root = _disp()
    os.makedirs(os.path.join(root, "notes"), exist_ok=True)
    open(os.path.join(root, "notes", "script.py"), "w").write("print(1)")
    r = disp(BeingIntent("memory_read", {"path": "script.py"}), _ALLOW)
    assert r.ok and r.result.startswith("[no such path:")
    assert "'notes/script.py'" in r.result and "Nothing was read" in r.result
    open(os.path.join(root, "top.md"), "w").write("x")
    r = disp(BeingIntent("memory_read", {"path": "notes/top.md"}), _ALLOW)
    assert "'top.md'" in r.result, "the reverse direction: notes/ asked, root holds it"
    r = disp(BeingIntent("memory_read", {"path": "never.md"}), _ALLOW)
    assert "not an empty file" in r.result and "DOES exist" not in r.result


def test_a_relative_miss_names_the_file_under_an_ancestor_of_the_home():
    """cbp-being, 2026-10-20/21: read the gate source by its absolute path, then asked for it
    as `governance/hestia/...` (relative, so read inside its home), was told it did not exist,
    and asked dp four times where it lives. A relative miss that exists under an ancestor of
    the home names the absolute path; a true absence still reads as one."""
    ws = tempfile.mkdtemp(prefix="ref-f1a-ws-")
    root = os.path.join(ws, "SAGE", "sage", "instances", "b")
    os.makedirs(root)
    os.makedirs(os.path.join(ws, "governance", "hestia"))
    target = os.path.join(ws, "governance", "hestia", "gate.py")
    open(target, "w").write("x = 1")
    disp = ReferenceF1aDispatcher(memory_root=root)
    r = disp(BeingIntent("memory_read", {"path": "governance/hestia/gate.py"}), _ALLOW)
    assert r.ok and r.result.startswith("[no such path in your home:"), r.result
    assert f"'{os.path.realpath(target)}'" in r.result and "leading /" in r.result, r.result
    assert "Nothing was read" in r.result and "x = 1" not in r.result, r.result
    r = disp(BeingIntent("memory_read", {"path": "governance/hestia/nope.py"}), _ALLOW)
    assert "not an empty file" in r.result and "DOES exist" not in r.result, r.result
    r = disp(BeingIntent("memory_read", {"path": "../governance/hestia/gate.py"}), _ALLOW)
    assert "DOES exist at" not in (r.result or ""), r.result


def test_a_relative_miss_never_offers_a_file_outside_reach_as_a_read():
    """SAGE #530, cbp-being 2026-10-24 (on a tree without #522): `hestia/hooks-gt/_shared/gate.py`
    relative was answered with the seats' live tree, outside its grants, and "To read it:"; it
    filed scope requests for that copy. #522 names a copy in reach; with no copy, the file is
    named as existing and outside reach, never as a read. Exact grants do not count as reach."""
    ws = tempfile.mkdtemp(prefix="ref-f1a-ws-")
    root = os.path.join(ws, "SAGE", "sage", "instances", "b")
    os.makedirs(root)
    for tree in (os.path.join(ws, "hestia"), os.path.join(ws, "governance", "hestia")):
        os.makedirs(os.path.join(tree, "_shared"))
        open(os.path.join(tree, "_shared", "gate.py"), "w").write("x = 1")
    live = os.path.realpath(os.path.join(ws, "hestia", "_shared", "gate.py"))
    snap = os.path.realpath(os.path.join(ws, "governance", "hestia", "_shared", "gate.py"))
    gov = GatewayVerdict("allow", granted=(os.path.join(ws, "governance"),),
                         granted_reach=((os.path.join(ws, "governance"), True),))
    disp = ReferenceF1aDispatcher(memory_root=root)
    r = disp(BeingIntent("memory_read", {"path": "hestia/_shared/gate.py"}), gov)
    assert r.ok and snap in r.result and "outside your reach" in r.result, r.result
    assert f"memory_read {{\"path\": \"{live}\"}}" not in r.result, r.result

    # only the live copy exists: it is named as existing and outside reach, never as a read
    os.remove(snap)
    r = disp(BeingIntent("memory_read", {"path": "hestia/_shared/gate.py"}), gov)
    assert r.ok and f"exists at '{live}'" in r.result and "outside what you hold" in r.result, r.result
    assert "To read it" not in r.result and "Nothing was read" in r.result, r.result

    # an exact grant on the governance dir does not reach a file under it
    exact = GatewayVerdict("allow", granted=(os.path.join(ws, "governance"),),
                           granted_reach=((os.path.join(ws, "governance"), False),))
    open(snap, "w").write("x = 1")
    r = disp(BeingIntent("memory_read", {"path": "hestia/_shared/gate.py"}), exact)
    assert "outside what you hold" in r.result and "To read it" not in r.result, r.result


def test_a_miss_with_several_same_named_files_lists_them_all_and_prefers_none():
    """GPT review on #140: with notes/script.py AND scratch/script.py, the old answer listed
    both and then called the first in sort order the one the being "probably meant". Nothing
    supports that ranking, and this repair exists to stop invention after a miss. Every match
    is named the same way, none is preferred, and a count beyond the shown ones is stated."""
    disp, root = _disp()
    for d in ("notes", "scratch"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
        open(os.path.join(root, d, "script.py"), "w").write("print(1)")
    r = disp(BeingIntent("memory_read", {"path": "script.py"}), _ALLOW)
    assert r.ok and r.result.startswith("[no such path:"), r.result
    assert "'notes/script.py'" in r.result and "'scratch/script.py'" in r.result, r.result
    assert "2 files with that name" in r.result, r.result
    assert "probably" not in r.result and "meant that one" not in r.result, r.result
    # no command pre-filled for either one: that would be the same preference by other means
    assert '"path": "notes/script.py"' not in r.result, r.result
    assert "Nothing was read" in r.result
    # more than the shown cap: the rest are counted, not dropped
    for d in ("a1", "a2", "a3", "a4", "a5"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
        open(os.path.join(root, d, "script.py"), "w").write("x")
    r = disp(BeingIntent("memory_read", {"path": "script.py"}), _ALLOW)
    assert "7 files with that name" in r.result and "and 2 more" in r.result, r.result


def test_path_escape_is_error():
    disp, _ = _disp()
    env = disp(BeingIntent("memory_write", {"path": "/etc/cron.d/x", "content": "x"}), _ALLOW)
    assert not env.ok and "outside your reach" in (env.error or "")
    assert "memory_write creates a file inside your home" in env.error, "a way forward, not just a wall"


def test_memory_edit_changes_the_file_where_memory_write_only_appends():
    """memory_write opens with mode "a", so until 2026-09-21 the being could not alter a byte
    of anything it had written. Measured consequence: notes/mechanism-training-script.py is
    THREE programs concatenated with three __main__ guards — each "rewrite" was an append, so
    only the first ever runs — and twice it reported an edit it had not made, because writing
    a note describing the fix was the only thing it could do."""
    disp, root = _disp()
    home = Path(root)
    w = disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": "x = 1\nprint(x)"}), _ALLOW)
    assert w.ok, w.error
    # the defect, pinned: a second write APPENDS, it does not replace
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": "x = 2"}), _ALLOW)
    body = (home / "notes" / "s.py").read_text()
    assert "x = 1" in body and "x = 2" in body, "memory_write is append-only by design"

    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "x = 1", "new": "x = 42"}), _ALLOW)
    assert r.ok, r.error
    body = (home / "notes" / "s.py").read_text()
    assert "x = 42" in body and "x = 1" not in body, "the edit did not take: " + body
    assert "not an append" in r.result


def test_memory_edit_survives_a_crash_mid_write_with_the_file_intact():
    """GPT's review of 15c2f6d9b: "the current write_text() mutation is non-atomic;
    crash/kill can truncate the being's work."

    `Path.write_text` truncates and THEN writes, so a kill between the two leaves the file
    empty or half-written — and silently, because the receipt is written after the damage.
    This being spent a week unable to change its own files; destroying one while changing it
    is the worst available regression.

    The falsifier kills the write at the moment the old version would already have truncated
    the target, and asserts the original is byte-identical. Against the pre-fix code the
    target would be empty here."""
    import os as _os
    disp, root = _disp()
    home = Path(root)
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": "line one\nline two"}), _ALLOW)
    target = home / "notes" / "s.py"
    original = target.read_bytes()

    real_replace = _os.replace
    def die(src, dst):            # the write landed in tmp; the machine dies before the swap
        raise OSError("simulated crash between write and replace")
    _os.replace = die
    try:
        r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "line one", "new": "X"}), _ALLOW)
    finally:
        _os.replace = real_replace

    assert not r.ok, "a failed write must not report success"
    assert "unchanged" in r.error and "Nothing was lost" in r.error, r.error
    assert target.read_bytes() == original, "the being's file was damaged by a failed edit"
    leftovers = [q.name for q in (home / "notes").iterdir() if q.name.endswith(".edit.tmp")]
    assert not leftovers, f"a temp file was left behind: {leftovers}"


def test_memory_edit_refuses_an_ambiguous_or_absent_anchor_and_changes_nothing():
    """A unique anchor is how the being says WHICH line it meant. Replacing the first of
    several would silently edit somewhere it was not looking, and it cannot cheaply re-read
    the file to notice. Both refusals must leave the file byte-identical."""
    disp, root = _disp()
    home = Path(root)
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": "a = 1\na = 1\nb = 2"}), _ALLOW)
    before = (home / "notes" / "s.py").read_text()

    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "a = 1", "new": "a = 9"}), _ALLOW)
    assert not r.ok and "appears 2 times" in r.error, r.error
    assert (home / "notes" / "s.py").read_text() == before, "an ambiguous edit changed the file"
    # ...and it names where the copies are and the start_line door, which must then work
    assert "lines 1, 2" in r.error and "start_line" in r.error, r.error
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "a = 1", "new": "a = 9",
                                         "start_line": 2}), _ALLOW)
    assert r.ok, r.error
    assert (home / "notes" / "s.py").read_text() == before.replace("a = 1\na = 1", "a = 1\na = 9")
    (home / "notes" / "s.py").write_text(before)

    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "zzz", "new": "q"}), _ALLOW)
    assert not r.ok and "not in" in r.error, r.error
    assert (home / "notes" / "s.py").read_text() == before

    r = disp(BeingIntent("memory_edit", {"path": "notes/gone.py", "old": "a", "new": "b"}), _ALLOW)
    assert not r.ok and "does not exist" in r.error and "not a refusal" in r.error, r.error

    # and it cannot reach outside its home, exactly as memory_write cannot
    r = disp(BeingIntent("memory_edit", {"path": "/etc/hostname", "old": "a", "new": "b"}), _ALLOW)
    assert not r.ok and "outside your reach" in r.error, r.error


def test_a_long_read_names_its_window_and_the_start_line_that_reads_on():
    """Measured 2026-09-21: a 45,318-char script came back as its first 4,000 characters,
    cut mid-line, with no marker (legion's 2026-09-07 fix never reached main). The being was
    told three times to fix line 206 — never shown to it. A window must say what it hid, and
    the start_line it names must reach the rest, whole lines, all of it, nothing twice."""
    disp, root = _disp()
    body = "".join(f"line {i:04d} " + "x" * 90 + "\n" for i in range(1, 401))   # ~40k chars
    Path(root, "notes").mkdir(exist_ok=True)
    Path(root, "notes", "big.py").write_text(body)
    r = disp(BeingIntent("memory_read", {"path": "notes/big.py"}), _ALLOW)
    assert r.ok and "truncated" in r.result and "of 400" in r.result, r.result[-300:]
    assert "absence here is not evidence of absence" in r.result
    seen, start = [], 1
    for _ in range(20):
        r = disp(BeingIntent("memory_read", {"path": "notes/big.py", "start_line": str(start)}), _ALLOW)
        seen += [l for l in r.result.splitlines() if l.startswith("line ")]
        if "end of file" in r.result:
            break
        start = int(r.result.rsplit("start_line=", 1)[1].split(".")[0])
    assert seen == [f"line {i:04d} " + "x" * 90 for i in range(1, 401)], "windows skipped or repeated lines"
    # line 206 is reachable and arrives whole, so an anchor copied from it is a real line
    r = disp(BeingIntent("memory_read", {"path": "notes/big.py", "start_line": 206}), _ALLOW)
    assert r.result.startswith("[lines 206-") and "\nline 0206 " + "x" * 90 + "\n" in r.result
    # a file that fits carries no marker at all
    Path(root, "notes", "small.md").write_text("a = 1\n")
    assert disp(BeingIntent("memory_read", {"path": "notes/small.md"}), _ALLOW).result == "a = 1\n"
    r = disp(BeingIntent("memory_read", {"path": "notes/small.md", "start_line": 9}), _ALLOW)
    assert r.ok and r.result.startswith("[past the end:")


def test_a_read_stops_at_end_line_and_says_the_cut_was_asked_for():
    """Measured 2026-10-09 20:38Z on cbp-being: told the exact old=/new= for lines 79, 80, 187
    and 226, it read each with start_line alone and got the rest of the file four times
    (~200 lines each) in a 16k window; the seat's edits were evicted and the beat ended in
    re-asks. memory_edit has taken end_line since #160; memory_read must take the same
    number, inclusive, and a cut at end_line must not read as the file ending there."""
    disp, root = _disp()
    body = "".join(f"line {i:04d}\n" for i in range(1, 301))
    Path(root, "notes").mkdir(exist_ok=True)
    Path(root, "notes", "f.py").write_text(body)
    r = disp(BeingIntent("memory_read", {"path": "notes/f.py", "start_line": 79, "end_line": "80"}), _ALLOW)
    shown = [l for l in r.result.splitlines() if l.startswith("line ")]
    assert shown == ["line 0079", "line 0080"], r.result
    assert r.result.startswith("[lines 79-80 of 300") and "end of the range you asked for" in r.result
    assert "Lines 81-300 were NOT shown" in r.result and "start_line=81" in r.result
    assert "truncated" not in r.result and "end of file" not in r.result
    # one line: the same number twice
    r = disp(BeingIntent("memory_read", {"path": "notes/f.py", "start_line": 187, "end_line": 187}), _ALLOW)
    assert [l for l in r.result.splitlines() if l.startswith("line ")] == ["line 0187"]
    # end_line below start_line reads as start_line alone; past the end reads to the end
    r = disp(BeingIntent("memory_read", {"path": "notes/f.py", "start_line": 5, "end_line": 2}), _ALLOW)
    assert [l for l in r.result.splitlines() if l.startswith("line ")] == ["line 0005"]
    r = disp(BeingIntent("memory_read", {"path": "notes/f.py", "start_line": 298, "end_line": 999}), _ALLOW)
    assert [l for l in r.result.splitlines() if l.startswith("line ")] == ["line 0298", "line 0299", "line 0300"]
    assert "end of file: line 300" in r.result
    # without end_line nothing changes: the window runs to the char cap or the end
    r = disp(BeingIntent("memory_read", {"path": "notes/f.py", "start_line": 290}), _ALLOW)
    assert "end of file: line 300" in r.result and "line 0300" in r.result


def test_memory_edit_accepts_the_names_other_edit_tools_use():
    """cbp-being's first live memory_edit (2026-09-21) sent old_text/new_text, was refused,
    read the refusal as "I forgot 'new'", and appended a fourth program with memory_write."""
    disp, root = _disp()
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": "x = 1"}), _ALLOW)
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old_text": "x = 1", "new_text": "x = 2"}), _ALLOW)
    assert r.ok, r.error
    assert Path(root, "notes", "s.py").read_text().strip() == "x = 2"
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "before": "x = 2"}), _ALLOW)
    assert not r.ok and "You sent: before, path" in r.error, r.error


def test_an_out_of_reach_path_that_does_not_exist_says_so_rather_than_implying_a_boundary():
    """cbp-being read `/home/dp/ai-workspace/SAGE/126-being.md` — outside its root AND absent —
    and was told only that the path "escapes the being's memory root and its grants". It spent
    two days asking dp what the boundary was protecting (conversation `dp`, seq 68-70). Nothing
    was: the file had never existed. dp, 2026-09-20: "the refusal was because what you were
    trying to reach wasn't there. the system needs to do a better job of explaining this." """
    disp, _ = _disp()
    env = disp(BeingIntent("memory_read", {"path": "/home/dp/ai-workspace/SAGE/126-being.md"}), _ALLOW)
    assert not env.ok
    assert "THERE IS NOTHING AT THAT PATH" in env.error, "absence is the useful fact here"
    assert "not a boundary" in env.error
    assert "Do not ask for a grant on it" in env.error, "a grant cannot conjure a file (legibility 1.11)"


def test_an_out_of_reach_path_that_DOES_exist_is_still_named_a_real_boundary():
    """CONTROL. Without this the fix could be 'call every refusal an absence', which would teach
    the being to discount real boundaries."""
    disp, _ = _disp()
    # A file that EXISTS outside the home, made here: /etc/hostname was the fixture, and inside
    # the being's sandboxed `check` /etc is not mounted, so it read as absent and this failed on
    # every check the being ran (legion-being, 2026-09-29).
    outside = Path(tempfile.mkdtemp(prefix="ref-f1a-outside-")) / "exists.txt"
    outside.write_text("x")
    env = disp(BeingIntent("memory_read", {"path": str(outside)}), _ALLOW)
    assert not env.ok
    assert "does exist, so this one is a real boundary" in env.error
    assert "request_scope" in env.error, "the way forward for a boundary is to ask"
    assert "NOTHING AT THAT PATH" not in env.error


def test_absence_is_never_claimed_where_it_could_not_be_established():
    """A PermissionError must read as UNKNOWN. `Path.exists()` answers False when it may not
    look, which would print a confident false absence — the failure this guard exists to stop."""
    disp, _ = _disp()
    assert ReferenceF1aDispatcher._existence(Path("/proc/1/root/nonexistent-xyz")) in ("unknown", "absent")
    present = Path(tempfile.mkdtemp(prefix="ref-f1a-present-")) / "here.txt"
    present.write_text("x")                     # not /etc/hostname: /etc is absent in the sandbox
    assert ReferenceF1aDispatcher._existence(present) == "present"
    assert ReferenceF1aDispatcher._existence(Path("/definitely-not-here-9f3a")) == "absent"


def test_network_act_deferred_to_f1a():
    disp, _ = _disp()
    env = disp(BeingIntent("peer_ask", {"to": "legion", "body": "hi"}), _ALLOW)
    assert not env.ok and env.pending and "awaits hestia F1a" in env.note


def test_empty_witness_event_rejected():
    disp, _ = _disp()
    env = disp(BeingIntent("witness", {"event": "  "}), _ALLOW)
    assert not env.ok and "event" in (env.error or "")


def test_injected_witness_fn_is_used():
    d = tempfile.mkdtemp(prefix="ref-f1a-")
    disp = ReferenceF1aDispatcher(memory_root=d, witness_fn=lambda e: "hestia-w-42")
    env = disp(BeingIntent("witness", {"event": "x"}), _ALLOW)
    assert env.ok and env.witness_id == "hestia-w-42"




def test_memory_read_names_a_worktree_file_that_is_absent_from_home():
    """A relative path that is absent from the home but present in the worktree must be
    answered with a pointer to the worktree, not a bare absence (2026-09-28: the being
    read moves.md / current.md / board.txt at the home root and each cost a verb)."""
    home = tempfile.mkdtemp(prefix="ref-f1a-home-")
    wt = tempfile.mkdtemp(prefix="ref-f1a-wt-")
    (Path(wt) / "moves.md").write_text("worktree-only file")
    disp = ReferenceF1aDispatcher(memory_root=home, worktree=wt)
    env = disp(BeingIntent("memory_read", {"path": "moves.md"}), _ALLOW)
    assert env.ok
    assert "no such path" in env.result
    assert "does exist in your worktree" in env.result, "the worktree pointer is missing: " + env.result
    assert "worktree" in env.result, "the worktree pointer is missing: " + env.result
    assert wt in env.result, "the worktree path is not named: " + env.result


def test_memory_read_worktree_hint_absent_when_file_is_in_home():
    """The worktree pointer must NOT be added when the path exists in the home: it is a
    hint for the absent case only, and a present file already answers the question."""
    home = tempfile.mkdtemp(prefix="ref-f1a-home-")
    wt = tempfile.mkdtemp(prefix="ref-f1a-wt-")
    (Path(home) / "moves.md").write_text("home file")
    disp = ReferenceF1aDispatcher(memory_root=home, worktree=wt)
    env = disp(BeingIntent("memory_read", {"path": "moves.md"}), _ALLOW)
    assert env.ok
    assert "worktree" not in env.result, "hint leaked into a present-file result: " + env.result


def test_relative_memory_path_roots_at_memory_root_not_cwd():
    """A being names its notes relative to its own memory ("notes/x.md"). That must
    land under memory_root regardless of the process cwd (2026-09-03, Legion: the
    first governed turn on legion resolved "notes/first-governed-turn.md" against
    the repo root, so the being could never reach its own memory by name)."""
    disp, root = _disp()
    cwd = os.getcwd()
    other = tempfile.mkdtemp(prefix="ref-f1a-cwd-")
    os.chdir(other)
    try:
        w = disp(BeingIntent("memory_write", {"path": "notes/x.md", "content": "rooted"}), _ALLOW)
        assert w.ok, w.error
        assert os.path.exists(os.path.join(root, "notes", "x.md"))
        assert not os.path.exists(os.path.join(other, "notes", "x.md"))
        r = disp(BeingIntent("memory_read", {"path": "notes/x.md"}), _ALLOW)
        assert r.ok and "rooted" in r.result
        # a relative path cannot climb out of the root either
        e = disp(BeingIntent("memory_write", {"path": "../../escape.md", "content": "x"}), _ALLOW)
        assert not e.ok and "outside your reach" in (e.error or "")
    finally:
        os.chdir(cwd)

def test_confinement_follows_the_verdicts_granted_roots():
    """A path outside the home is reachable when the verdict names its root as granted
    (Legion 2026-09-05: a forum read grant 'cannot be used at all' when the dispatcher
    confines to the home before the law is consulted); without that root it still escapes."""
    disp, root = _disp()
    other = tempfile.mkdtemp(prefix="ref-f1a-granted-")
    target = os.path.join(other, "forum", "note.md")
    os.makedirs(os.path.dirname(target)); open(target, "w").write("a note from a peer")
    # The reach is SAID, not implied: a bare root is exact since hestia #1002, and this test
    # wants the subtree (reconciliation 2026-09-22).
    r = disp(BeingIntent("memory_read", {"path": target}), GatewayVerdict("allow", granted=(other,), granted_reach=((other, True),)))
    assert r.ok and "a note from a peer" in r.result
    r = disp(BeingIntent("memory_read", {"path": target}), _ALLOW)
    assert not r.ok and "outside your reach" in (r.error or "")
    # a granted root never widens to its parent or a sibling
    r = disp(BeingIntent("memory_read", {"path": os.path.join(os.path.dirname(other), "x.md")}),
             GatewayVerdict("allow", granted=(other,), granted_reach=((other, True),)))
    assert not r.ok and "outside your reach" in (r.error or "")


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); n += 1; print(f"PASS {name}")
    print(f"\n{n} passed")


def test_the_conversation_store_is_reserved_from_generic_writes():
    """GPT review of #56, point 4 (ported with the conversations slice): a memory_write into
    conversations/ could forge a `from: dp` turn or rewrite writable_by with no witness and no
    refusal, bypassing `say`. The whole subtree is reserved; reads stay open (the being may
    read its own record)."""
    disp, root = _disp()
    cdir = os.path.join(root, "conversations"); os.makedirs(cdir)
    open(os.path.join(cdir, "dp.jsonl"), "w").write('{"seq":1,"from":"dp","text":"real"}\n')
    for target in ("conversations/dp.jsonl", "conversations/dp.meta.json",
                   "conversations/new.jsonl", "conversations/deeper/x",
                   os.path.join(root, "conversations", "dp.jsonl")):
        w = disp(BeingIntent("memory_write", {"path": target, "content": '{"from":"dp","text":"forged"}'}), _ALLOW)
        assert not w.ok and "reserved" in (w.error or "") and "say" in (w.error or ""), (target, w.error)
    assert '"forged"' not in open(os.path.join(cdir, "dp.jsonl")).read()
    r = disp(BeingIntent("memory_read", {"path": "conversations/dp.jsonl"}), _ALLOW)
    assert r.ok and "real" in r.result, "reading its own record stays allowed"


def test_what_was_said_to_the_being_is_readable_and_not_writable():
    """notes/from-dp.md (the dp console's note channel) and notes/from-the-seat.md are what
    was said TO the being. It reads them every beat; an append would make its words
    indistinguishable from the operator's in the record. Its own notes stay writable."""
    disp, root = _disp()
    os.makedirs(os.path.join(root, "notes"))
    for name in ("from-dp.md", "from-the-seat.md"):
        open(os.path.join(root, "notes", name), "w").write("said to you\n")
        w = disp(BeingIntent("memory_write", {"path": f"notes/{name}", "content": "i said this"}), _ALLOW)
        assert not w.ok and "said TO you" in (w.error or ""), (name, w.error)
        assert open(os.path.join(root, "notes", name)).read() == "said to you\n"
        r = disp(BeingIntent("memory_read", {"path": f"notes/{name}"}), _ALLOW)
        assert r.ok and "said to you" in r.result
    w = disp(BeingIntent("memory_write", {"path": "notes/plan.md", "content": "mine"}), _ALLOW)
    assert w.ok, w.error


def test_the_ask_record_is_reserved_so_a_being_cannot_reset_its_own_limit():
    """asks_sent.jsonl is what the ask limit counts (SAGE #92); writing it is refused, reading it is not."""
    disp, root = _disp()
    open(os.path.join(root, "asks_sent.jsonl"), "w").write('{"t": 1, "peer": "hub"}\n')
    w = disp(BeingIntent("memory_write", {"path": "asks_sent.jsonl", "content": ""}), _ALLOW)
    assert not w.ok and "reserved" in (w.error or ""), w.error
    r = disp(BeingIntent("memory_read", {"path": "asks_sent.jsonl"}), _ALLOW)
    assert r.ok and "hub" in r.result


def test_a_second_write_says_it_appended_and_the_way_to_start_fresh_works():
    """Measured 2026-09-21: cbp-being rewrote notes/mechanism-training-script.py whole three
    times, read "wrote N chars" as "replaced", and the file became three programs with three
    __main__ guards — only the first ever runs. A receipt must say APPENDED when it appended,
    and the remedy it names (retire_note, then write) must actually yield one clean file."""
    disp, root = _disp()
    path = "notes/script.py"
    first = disp(BeingIntent("memory_write", {"path": path, "content": "print('v1')"}), _ALLOW)
    assert first.ok and first.result.startswith("created script.py"), first.result
    second = disp(BeingIntent("memory_write", {"path": path, "content": "print('v2')"}), _ALLOW)
    assert second.ok and "appended" in second.result and "below the 1 lines" in second.result
    assert "never replaces" in second.result and "retire_note" in second.result
    assert open(os.path.join(root, path)).read() == "print('v1')\nprint('v2')\n", "still appends"
    # the named remedy, run literally
    ret = disp(BeingIntent("retire_note", {"path": path, "reason": "superseded by v3"}), _ALLOW)
    assert ret.ok, ret.error
    third = disp(BeingIntent("memory_write", {"path": path, "content": "print('v3')"}), _ALLOW)
    assert third.ok and third.result.startswith("created script.py"), third.result
    assert open(os.path.join(root, path)).read() == "print('v3')\n"


def test_the_todo_can_be_retired_and_starts_fresh_with_what_is_still_open():
    """dp, 2026-10-20: cbp-being was asked to retire old todo items and had no tool that removes
    anything, so the todo grew. An append to todo.md names retire_note; retiring keeps the old list
    whole and readable and starts a fresh todo.md that already carries the items still open (the
    stop-gap on main left it absent and asked the being to rewrite them; #466 carries them)."""
    disp, root = _disp()
    disp(BeingIntent("memory_write", {"path": "todo.md", "content": "- [ ] old thing"}), _ALLOW)
    env = disp(BeingIntent("memory_write", {"path": "todo.md", "content": "- [ ] old thing again"}), _ALLOW)
    assert env.ok and "retire_note todo.md" in env.result, env.result
    ret = disp(BeingIntent("retire_note", {"path": "todo.md", "reason": "mostly finished"}), _ALLOW)
    assert ret.ok and "todo.retired-" in ret.result and "still open" in ret.result, (ret.result, ret.error)
    kept = [n for n in os.listdir(root) if n.startswith("todo.retired-")]
    assert len(kept) == 1 and "old thing again" in open(os.path.join(root, kept[0])).read()
    fresh = open(os.path.join(root, "todo.md")).read()
    assert "old thing again" in fresh and kept[0] in fresh, fresh


def test_retiring_a_scratch_file_says_the_whole_file_moved():
    """cbp-being, 2026-11-15 21:53Z: it retired a file to drop an appended second half ("leaves only
    lines 1-26"), and the receipt "retired X -> Y" did not say the whole file was gone."""
    disp, root = _disp()
    disp(BeingIntent("memory_write", {"path": "scratch/two.py", "content": "a = 1\nb = 2\nc = 3"}), _ALLOW)
    ret = disp(BeingIntent("retire_note", {"path": "scratch/two.py", "reason": "drop lines 2-3"}), _ALLOW)
    assert ret.ok, ret.error
    assert "whole file (3 lines)" in ret.result and "nothing is left at scratch/two.py" in ret.result, ret.result
    assert "memory_edit" in ret.result and "start_line" in ret.result, ret.result
    assert not os.path.exists(os.path.join(root, "scratch", "two.py"))


def test_appending_to_the_journal_does_not_offer_retire_note():
    """The journal is meant to grow, so an append to it does not suggest starting it fresh; the
    being can still retire it when it chooses (test_home_records_start_fresh)."""
    disp, _ = _disp()
    disp(BeingIntent("memory_write", {"path": "journal.md", "content": "one"}), _ALLOW)
    env = disp(BeingIntent("memory_write", {"path": "journal.md", "content": "two"}), _ALLOW)
    assert env.ok and "appended" in env.result and "retire_note" not in env.result


_PROGRAM = ("import numpy as np\n\n\ndef generate_data(n):\n    return np.zeros(n)\n\n\n"
            "def train(x):\n    return x.sum()\n\n\nif __name__ == \"__main__\":\n"
            "    print(train(generate_data(4)))\n")


def test_appending_a_whole_second_program_names_a_new_name_as_the_way_to_start_fresh():
    """2026-09-24 15:19Z: cbp-being chose "a new file", then wrote the new program twice to the
    old file's name; both copies were appended and retire_note refused the path. Outside notes/
    and scratch/ a fresh name is the only fresh start, so the receipt must name it — and the
    named door must actually create a file."""
    import re
    disp, root = _disp()
    disp(BeingIntent("memory_write", {"path": "train.py", "content": _PROGRAM}), _ALLOW)
    env = disp(BeingIntent("memory_write", {"path": "train.py", "content": _PROGRAM}), _ALLOW)
    assert env.ok and "appended" in env.result and "does not exist yet" in env.result, env.result
    assert "train-new.py" in env.result and "retire_note" not in env.result
    new = disp(BeingIntent("memory_write", {"path": "train-new.py", "content": "a = 3"}), _ALLOW)
    assert new.ok and new.result.startswith("created train-new.py"), new.result


def test_the_fresh_name_hint_never_names_a_file_that_exists():
    """cbp-claude's review of #197 (2026-09-28), bug 1: the hint named train-new.py even when
    that file already existed, so the door it named was another append. Bump until free, the
    rule #240 uses for the refusal."""
    import re
    from pathlib import Path
    disp, root = _disp()
    disp(BeingIntent("memory_write", {"path": "train.py", "content": _PROGRAM}), _ALLOW)
    disp(BeingIntent("memory_write", {"path": "train-new.py", "content": "a = 1"}), _ALLOW)
    disp(BeingIntent("memory_write", {"path": "train-new2.py", "content": "a = 1"}), _ALLOW)
    env = disp(BeingIntent("memory_write", {"path": "train.py", "content": _PROGRAM}), _ALLOW)
    assert env.ok and "does not exist yet" in env.result, env.result
    named = re.search(r"for example (\S+?\.py)", env.result).group(1)
    assert not (Path(root) / named).exists(), (named, env.result)
    assert named == "train-new3.py", env.result


def test_a_program_written_in_parts_gets_no_fresh_name_hint():
    """cbp-claude's review of #197, bug 2: the hint fired on every successful append to a
    top-level .py, including a program legitimately written in parts. A part that adds new
    definitions below the old ones is not a second program and is told nothing about a new file."""
    disp, root = _disp()
    part1 = "import numpy as np\n\n\ndef generate_data(n):\n    return np.zeros(n)\n"
    part2 = "def train(x):\n    return x.sum()\n"
    part3 = "if __name__ == \"__main__\":\n    print(train(generate_data(4)))\n"
    assert disp(BeingIntent("memory_write", {"path": "train.py", "content": part1}), _ALLOW).ok
    for part in (part2, part3):
        env = disp(BeingIntent("memory_write", {"path": "train.py", "content": part}), _ALLOW)
        assert env.ok and "appended" in env.result, env.result
        assert "does not exist yet" not in env.result and "train-new" not in env.result, env.result
    # and a non-program line appended to a script is not a second program either
    env = disp(BeingIntent("memory_write", {"path": "train.py", "content": "a = 2"}), _ALLOW)
    assert env.ok and "does not exist yet" not in env.result, env.result


def test_appending_to_an_existing_empty_file_does_not_say_created():
    """An existing empty file has 0 lines but this write did not create it (GPT review, #141)."""
    disp, root = _disp()
    os.makedirs(os.path.join(root, "notes"), exist_ok=True)
    open(os.path.join(root, "notes", "empty.py"), "w").close()
    env = disp(BeingIntent("memory_write", {"path": "notes/empty.py", "content": "x = 1"}), _ALLOW)
    assert env.ok and env.result.startswith("appended") and "below the 0 lines" in env.result, env.result


def test_the_append_receipt_names_memory_edit_for_a_one_line_change():
    """2026-09-21 05:47Z: a memory_write "fix" of one method landed below line 1206. The
    receipt must name the verb that changes text in place, with the argument names it takes."""
    disp, _ = _disp()
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": "a = 1"}), _ALLOW)
    env = disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": "a = 2"}), _ALLOW)
    assert "memory_edit" in env.result and "start_line and end_line" in env.result and "old (copied" in env.result
    # and the named door works with exactly those names
    ed = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old_text": "a = 1", "new_text": "a = 3"}), _ALLOW)
    assert ed.ok, ed.error


def test_a_missed_edit_anchor_says_where_it_stopped_matching():
    """cbp-being 2026-09-21: three refused edits in one beat, all told only "not in the file".
    One matched 8 of its 49 lines; two were the real block written twice. The refusal
    now names the matching span and the first differing line, and still changes nothing."""
    disp, root = _disp()
    f = Path(root) / "notes" / "s.py"
    body = ('    p.add_argument("--lr")\n    p.add_argument(\n        "--epochs", type=int\n'
            '    )\n    p.add_argument(\n        "--synthetic",\n    )')
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": body}), _ALLOW)
    before = f.read_text()

    doubled = '    p.add_argument(\n        "--epochs", type=int\n    )\n' * 2
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old_text": doubled.rstrip("\n"),
                                         "new_text": ""}), _ALLOW)
    assert not r.ok and "not in" in r.error, r.error
    assert "first 4 lines of 6 match lines 2-5" in r.error, r.error
    assert "'        \"--synthetic\",'" in r.error, r.error
    assert f.read_text() == before

    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": '    p.add_argument("--lr ")',
                                         "new": ""}), _ALLOW)
    assert not r.ok and "closest line is line 1" in r.error, r.error

    # Indentation does not pick the line: unindented old text, measured on cbp-being 2026-10-04.
    g = Path(root) / "notes" / "m.py"
    disp(BeingIntent("memory_write", {"path": "notes/m.py", "content":
        "                layers.append(nn.Linear(hidden_dim, input_dim))\n"
        "            layers.append(nn.Linear(prev_dim, hidden_dim))\n"}), _ALLOW)
    r = disp(BeingIntent("memory_edit", {"path": "notes/m.py",
                                         "old": "layers.append(nn.Linear(hidden_dim, hidden_dim))",
                                         "new": "q"}), _ALLOW)
    assert not r.ok and "closest line is line 1: '                layers" in r.error, r.error

    # A def is found by its name, not its arguments: measured on cbp-being 2026-10-08.
    h = Path(root) / "notes" / "d.py"
    disp(BeingIntent("memory_write", {"path": "notes/d.py", "content":
        "def create_decoder(latent_dim: int = 100):\n    pass\n\n\ndef main():\n    pass\n"}),
         _ALLOW)
    r = disp(BeingIntent("memory_edit", {"path": "notes/d.py",
                                         "old": "def main(latent_dim: int = 100):",
                                         "new": "def main():"}), _ALLOW)
    assert not r.ok and "main is defined at line 5: 'def main():'" in r.error, r.error
    assert "create_decoder" not in r.error, r.error
    r = disp(BeingIntent("memory_edit", {"path": "notes/d.py",
                                         "old": "def train(latent_dim: int = 100):",
                                         "new": "def train():"}), _ALLOW)
    assert not r.ok and "no line defines train" in r.error, r.error

    # An assignment is found by the name it assigns: measured on cbp-being 2026-10-12.
    disp(BeingIntent("memory_write", {"path": "notes/a.py", "content":
        "projected = proj(w_true, A)\nw_with_outside = w_true + v\n"
        "projected_modified = proj(w_with_outside, A)\n"}), _ALLOW)
    r = disp(BeingIntent("memory_edit", {"path": "notes/a.py",
                                         "old": "projected, norm = proj(A, w_with_outside)",
                                         "new": "projected = proj(w_true, A)[0]"}), _ALLOW)
    assert not r.ok and "projected is assigned at line 1: 'projected = proj(w_true, A)'" \
        in r.error, r.error
    assert "line 3" not in r.error, r.error
    # A name no line assigns falls back to the nearest line.
    r = disp(BeingIntent("memory_edit", {"path": "notes/a.py",
                                         "old": "fresh = proj(w_with_outside, A)",
                                         "new": "fresh = 1"}), _ALLOW)
    assert not r.ok and "The closest line is line 3" in r.error, r.error

    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "zzz", "new": "q"}), _ALLOW)
    assert not r.ok and "Not even your first line" in r.error, r.error
    assert f.read_text() == before


def test_a_todo_view_since_suffix_in_old_is_named_as_the_windows_not_the_files():
    """#282: todo_view shows `- [ ] <text> (since <date> UTC)`; the file holds `- [ ] <text>`.
    mcnugget-being sent the shown line as old= in 24 of 124 memory_edits (16 refused, none
    changed the file). The refusal says the suffix is the window's and names the real line."""
    disp, root = _disp()
    f = Path(root) / "todo.md"
    before = ("# todo\n- [ ] Await next instructions or new items in inbox.\n"
              "- [ ] Verify that the three contradictions are resolved\n")
    f.write_text(before)
    shown = "- [ ] Verify that the three contradictions are resolved (since 2026-11-22 07:37 UTC)"
    r = disp(BeingIntent("memory_edit", {"path": "todo.md", "old": shown,
                                         "new": "- [x] Verify that the three contradictions are resolved"}),
             _ALLOW)
    assert not r.ok and "not in 'todo.md'" in r.error, r.error
    assert "(since 2026-11-22 07:37 UTC)" in r.error and "todo window adds" in r.error, r.error
    assert "your first line is line 3: '- [ ] Verify" in r.error, r.error
    assert f.read_text() == before
    # Indented in the window, or with the Z form: still named.
    r = disp(BeingIntent("memory_edit", {"path": "todo.md",
                                         "old": "  - [ ] Await next instructions or new items in inbox. (since 2026-11-22T07:37Z)",
                                         "new": "x"}), _ALLOW)
    assert not r.ok and "your first line is line 2" in r.error, r.error
    # A suffix on a line the file does not hold at all falls back to the ordinary hint.
    r = disp(BeingIntent("memory_edit", {"path": "todo.md",
                                         "old": "- [ ] Something never written (since 2026-11-22 07:37 UTC)",
                                         "new": "x"}), _ALLOW)
    assert not r.ok and "todo window adds" not in r.error, r.error
    assert f.read_text() == before


def test_memory_edit_by_line_number_deletes_the_lines_it_names():
    """2026-09-21 19:01Z: cbp-being called memory_edit with `old_line: "411"`, by line number,
    the way it reads files and the way every seat answer names a fix. Text mode asked it to
    copy seven indented lines exactly; across three answers it never did. The real case:
    seven stray lines after the last main() made the file unrunnable."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    body = "def main():\n    pass\n\nif __name__ == '__main__':\n    main()\n            noise=0.1,\n        )\n    else:\n"
    (home / "notes" / "s.py").write_text(body)
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 6, "end_line": 8, "new": ""}), _ALLOW)
    assert r.ok, r.error
    assert (home / "notes" / "s.py").read_text() == "def main():\n    pass\n\nif __name__ == '__main__':\n    main()\n"
    assert "replaced lines 6-8 (3 lines)" in r.result and "noise=0.1" in r.result, \
        "the receipt must quote what was removed, so the being can see it is the right thing"


def _range_edit_receipt(before, start, end, new, name="plot.py"):
    disp, root = _disp()
    p = os.path.join(root, name)
    with open(p, "w") as fh:
        fh.write(before)
    r = disp(BeingIntent("memory_edit", {"path": p, "start_line": str(start), "end_line": str(end),
                                         "new": new}), _ALLOW)
    assert r.ok, r.error
    return r.result


_PLOT = ("def draw(x):\n    print(x)\n\nitems = [1, 2]\nfor item in items:\n    draw(item)\n"
         "print('all done')\n")


def test_range_receipt_names_the_lost_main_loop_and_not_the_rewritten_def():
    """cbp-being 2026-12-20 08:12Z: the range held one function and the main loop, the new text only the
    function. The receipt said the function was removed, which was false, and did not name the loop."""
    got = _range_edit_receipt(_PLOT, 1, 6, "def draw(x, y=0):\n    print(x, y)\n")
    said = got[got.index("This removed"):]
    assert "'for item in items:'" in said and "does not put it back" in said, got
    assert "def draw" not in said, got


def test_range_receipt_names_one_of_two_loops_with_the_same_header():
    before = "items = [1]\nfor item in items:\n    print(item)\nfor item in items:\n    print(-item)\n"
    one, two = "for item in items:\n    print(item)\n", "for item in items:\n    print(-item)\n"
    got = _range_edit_receipt(before, 2, 5, one)
    assert got.count("'for item in items:'") == 1 and "does not put it back" in got, got
    assert "This removed" not in _range_edit_receipt(before, 2, 5, two + one)


def test_range_receipt_is_quiet_when_the_new_text_keeps_the_def_and_the_loop():
    got = _range_edit_receipt(_PLOT, 1, 6, "def draw(x):\n    print(x + 1)\n\nfor item in [3, 4]:\n"
                                           "    draw(item)\n")
    assert "This removed" not in got, got


def test_range_receipt_does_not_read_prose_as_a_lost_block():
    got = _range_edit_receipt("notes\nif you run this:\nread the output\n", 2, 2, "read it first\n", "n.md")
    assert "This removed" not in got, got


def test_memory_edit_long_range_receipt_shows_the_end_and_names_removed_defs():
    """cbp-being 2026-10-07 19:03Z: a delete meant for a 13-line block took 33 lines,
    including a forward and the start of train_model. The receipt quoted the first 400
    chars only, which were the intended block; the overreach at the end was cut."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    block = "        self.decoder = nn.Sequential(\n" + "            nn.Linear(64, 64),\n" * 20 + "        )\n"
    rest = ("\n    def forward(self, x):\n        return self.decoder(x)\n\n"
            "def train_model(model, loader):\n    for epoch in range(3):\n        pass_marker_end = 1\n")
    (home / "notes" / "s.py").write_text("x = 1\n" + block + rest + "y = 2\n")
    n = 1 + block.count("\n") + rest.count("\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "end_line": n, "new": ""}), _ALLOW)
    assert r.ok, r.error
    assert "self.decoder = nn.Sequential(" in r.result, r.result
    assert "pass_marker_end = 1" in r.result, "the receipt must show where the removal ENDED"
    assert "more removed lines not shown" in r.result, r.result
    assert "'def forward'" in r.result and "'def train_model'" in r.result, r.result


def test_memory_edit_accepts_the_measured_old_line_spelling():
    """cbp-being's 2026-09-21 call used old_line: "411". The door should accept the spelling
    we actually observed, not only teach a preferred spelling after the fact."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "s.py").write_text("a = 1\nb = 2\nc = 3\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old_line": "2", "new": "b = 20"}), _ALLOW)
    assert r.ok, r.error
    assert (home / "notes" / "s.py").read_text() == "a = 1\nb = 20\nc = 3\n"


def test_memory_edit_one_line_by_number_keeps_the_line_break():
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "s.py").write_text("a = 1\ny = np.load(labels_path)\nb = 2\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": "2",
                                          "new": "y = np.load(data_path.replace('.npy', '_labels.npy'))"}), _ALLOW)
    assert r.ok, r.error
    assert (home / "notes" / "s.py").read_text() == "a = 1\ny = np.load(data_path.replace('.npy', '_labels.npy'))\nb = 2\n"


def test_a_range_edit_that_drops_the_indent_names_both_space_counts():
    """cbp-being 2026-09-27 06:30Z: start_line 144, the right fix, 4 leading spaces missing.
    The parse note named line 145 and the being overwrote `return X, y, W_TRUE` there.
    The receipt must name the dropped spaces as counts, ahead of the parse note."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    f = home / "notes" / "s.py"
    f.write_text("def g(n):\n    y = n + 1\n    return y\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": "2", "end_line": "2",
                                          "content": "y = n + 2"}), _ALLOW)
    assert r.ok, r.error
    assert "Line 2 now starts with 0 spaces; the line it replaced started with 4" in r.result, r.result
    assert r.result.index("started with 4") < r.result.index("IndentationError"), \
        "the count must come before the parse note that names the next line"
    # Same indent: no note.
    f.write_text("def g(n):\n    y = n + 1\n    return y\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "new": "    y = n + 2"}), _ALLOW)
    assert r.ok and "spaces" not in r.result, r.result


def test_memory_edit_by_line_refuses_lines_that_do_not_exist_and_changes_nothing():
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "s.py").write_text("a\nb\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "end_line": 9, "new": ""}), _ALLOW)
    assert not r.ok and "it has 2 lines" in r.error
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": "line 2", "new": ""}), _ALLOW)
    assert not r.ok and "must be line numbers" in r.error
    assert (home / "notes" / "s.py").read_text() == "a\nb\n"


def test_a_range_edit_missed_only_by_indentation_names_the_space_counts():
    """cbp-being 2026-09-24: old without the line's 4 leading spaces, refused twice with the
    line shown, then appended with memory_write instead. The refusal now gives the counts."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    f = home / "notes" / "s.py"
    before = "def main():\n    m = M(10)\n    run(m)\n"
    f.write_text(before)
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "end_line": 2,
                                         "old": "m = M(10)", "new": "m = M(50)"}), _ALLOW)
    assert not r.ok
    assert "Line 2 in the file starts with 4 spaces; that line of your old starts with 0" in r.error, r.error
    assert "change nothing" not in r.error
    assert f.read_text() == before
    # multi-line: the count names the first line that differs
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 1, "end_line": 3,
                                         "old": "def main():\n    m = M(10)\nrun(m)", "new": "x"}), _ALLOW)
    assert not r.ok and "Line 3 in the file starts with 4 spaces" in r.error, r.error
    # A real content miss gets no indentation note: the note must not explain a wrong line.
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 3,
                                         "old": "m = M(10)", "new": "m = M(50)"}), _ALLOW)
    assert not r.ok and "spaces at the start" not in r.error
    assert f.read_text() == before
    # 2026-09-27 04:58Z: the same miss with new identical to old would be a no-op even fixed
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "end_line": 2,
                                         "old": "m = M(10)", "new": "m = M(10)"}), _ALLOW)
    assert not r.ok and "Line 2 in the file starts with 4 spaces" in r.error
    assert "would change nothing" in r.error, r.error
    # with the spaces, it lands
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2,
                                         "old": "    m = M(10)", "new": "    m = M(50)"}), _ALLOW)
    assert r.ok and f.read_text() == "def main():\n    m = M(50)\n    run(m)\n"


def test_memory_edit_with_lines_and_old_is_a_checked_edit():
    """Both given: the lines must BE the old text. A line number read before an earlier edit
    shifted the file points at different lines now; this refuses and shows what is there."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "s.py").write_text("a\nb\nc\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "old": "c", "new": "C"}), _ALLOW)
    assert not r.ok and "Those lines are now:\nb" in r.error
    assert (home / "notes" / "s.py").read_text() == "a\nb\nc\n"
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "old": "b", "new": "B"}), _ALLOW)
    assert r.ok and (home / "notes" / "s.py").read_text() == "a\nB\nc\n"


def test_the_offered_schema_no_longer_requires_old():
    from sage.gateway import being_gate_client as bgc
    src = open(bgc.__file__).read()
    i = src.index('"memory_edit": ("Change part')
    block = src[i:i + 1600]
    assert '["path", "new"]' in block and '"start_line"' in block


def test_memory_edit_without_a_replacement_refuses_instead_of_deleting():
    """2026-09-22 02:30Z: cbp-being sent `new_content` to add `.reshape(-1, 1)` to line 336.
    No alias matched, the replacement defaulted to "", and line 336 was deleted under a receipt
    reading "replaced lines 336-336". An absent replacement must refuse; only a present one
    (even empty) may delete."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    f = home / "notes" / "s.py"
    f.write_text("a = 1\ny = load()\nb = 2\n")
    for args in ({"start_line": 2, "end_line": 2, "new_line": "y = load().reshape(-1, 1)"},
                 {"old": "y = load()", "with": "y = load().reshape(-1, 1)"}):
        r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", **args}), _ALLOW)
        assert not r.ok and "got no 'new'" in r.error and "nothing was changed" in r.error, r.error
        assert f.read_text() == "a = 1\ny = load()\nb = 2\n"
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": "2", "end_line": "2",
                                          "new_content": "y = load().reshape(-1, 1)"}), _ALLOW)
    assert r.ok, r.error
    assert f.read_text() == "a = 1\ny = load().reshape(-1, 1)\nb = 2\n"


def test_a_py_receipt_says_whether_python_can_parse_the_file_now():
    """2026-09-21: from 18:22 the being's script could not be parsed, and for two hours it
    recorded "runs correctly" and "Applied fix" while every write left it unparseable. The
    receipts never said. Parsing executes nothing; the sentence says it is not a run."""
    disp, root = _disp()
    home = Path(root)
    r = disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": "def main():\n    pass\n"}), _ALLOW)
    assert r.ok and "Python can parse s.py now. That is not the same as running it." in r.result
    # a new file is not gated: its receipt carries the parse error
    r = disp(BeingIntent("memory_write", {"path": "notes/t.py",
                                          "content": "def main():\n            noise=0.1,\n        )"}), _ALLOW)
    assert r.ok and "Python cannot parse t.py now: IndentationError at line 3" in r.result, r.result
    r = disp(BeingIntent("memory_edit", {"path": "notes/t.py", "start_line": 2, "end_line": 3, "new": "    pass"}), _ALLOW)
    assert r.ok and "Python can parse t.py now" in r.result, r.result


LABELS = [  # cbp-being's real appends to mechanism-training-script-clean.py
    "[Fix #1: Removed extra closing parenthesis on line 1685 in argparse.ArgumentParser call]\n",
    "[BEAT 2026-09-23 05:18 UTC] Applying fix #1: removing extra closing parenthesis on line 1685.\n"
    "Line 1685 currently reads:\n    parser = argparse.ArgumentParser(description=\"x\"))\n",
    "[Remove lines 344-347, which are a broken duplicate of the for loop at lines 340-343]",
    "Remove lines 180-184 (orphaned docstring tail and return statement) and insert new label generation code",
]


def test_a_description_of_an_edit_is_refused_before_it_lands_in_a_py_file():
    """2026-09-21..23: 15 memory_write calls appended prose ("[Fix #1: Removed ...]") to the
    being's script where an edit was meant; every receipt said "only adds" and named
    memory_edit, and the being still reported the fixes applied. Refuse before writing."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text("def main():\n    pass\n")
    for text in LABELS:
        r = disp(BeingIntent("memory_write", {"path": "s.py", "content": text}), _ALLOW)
        assert not r.ok and "nothing was written to s.py" in r.error, r.error
        assert "memory_edit" in r.error and "journal.md" in r.error and "Python cannot read line 1 of your text as code" in r.error
        assert "Python can parse s.py now" in r.error
        assert f.read_text() == "def main():\n    pass\n"
    # also refused when the file is already broken -- that is where the labels landed
    f.write_text("x = f(1))\n")
    r = disp(BeingIntent("memory_write", {"path": "s.py", "content": LABELS[0]}), _ALLOW)
    assert not r.ok and "Python cannot parse s.py now" in r.error and f.read_text() == "x = f(1))\n"


def test_code_appended_to_a_py_file_still_lands():
    """What must stay open on a healthy file: a whole function, a real comment, and the last part
    of a program written in parts (it makes the file parse). Indented fragments used to be here
    ("dedented it parses"). Appended to a working file they make it INVALID, and the monotonic
    rule refuses that (test_a_healthy_file_is_never_made_invalid_by_an_append)."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    for text in ("def g():\n    return 1\n",
                 "# TODO: tune lr\n"):
        f.write_text("import os\n")
        r = disp(BeingIntent("memory_write", {"path": "s.py", "content": text}), _ALLOW)
        assert r.ok, (text, r.error)
    f.write_text("def h(\n    a,\n")
    r = disp(BeingIntent("memory_write", {"path": "s.py", "content": "    b,\n):\n    return a + b\n"}), _ALLOW)
    assert r.ok and "Python can parse s.py now" in r.result, r.error
    # not .py, and not an existing file: ungated
    for path in ("journal.md", "notes/new.py"):
        r = disp(BeingIntent("memory_write", {"path": path, "content": LABELS[0]}), _ALLOW)
        assert r.ok, (path, r.error)


BROKEN_MID = "import os\nx = f(1))\ndef g():\n    return 1\n"     # stops at line 2, not at the end


def test_an_append_to_a_broken_file_that_leaves_the_error_in_place_is_refused():
    """GPT's review of #186: an append below the first error cannot repair it. The two measured
    forms that the grammar check alone let through, both refused, with the file unchanged:
    - seq 3405 (2026-09-23 07:15): a label written as `#` comments. Comments are Python.
    - 2026-09-24 10:31: VALID Python appended to a file stopped mid-way. The stop did not move."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    for text in ("# Remove stray ']' at line 1736 ...\n# OLD (line 1736): ]\n",
                 "def train(model, X, y):\n    for epoch in range(10):\n        model.step(X, y)\n"):
        f.write_text(BROKEN_MID)
        r = disp(BeingIntent("memory_write", {"path": "s.py", "content": text}), _ALLOW)
        assert not r.ok, (text, r.result)
        assert "stops at line 2" in r.error and "Appending below it cannot fix that" in r.error
        assert "memory_edit" in r.error
        assert f.read_text() == BROKEN_MID, "nothing written"


def test_a_whole_program_refused_on_a_broken_file_names_a_new_name_that_creates_it():
    """2026-09-27 18:52Z: cbp-being wrote one whole clean program three times to a broken file's
    name; each refusal named only memory_edit. A text that is a program by itself is a fresh
    start, so the refusal names a name that does not exist yet, and that door must create it.
    A fragment or a label (not a program alone) gets no such door."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text(BROKEN_MID)
    (Path(root) / "s-new.py").write_text("taken = 1\n")
    prog = "import os\n\ndef main():\n    print(os.sep)\n\nif __name__ == '__main__':\n    main()\n"
    r = disp(BeingIntent("memory_write", {"path": "s.py", "content": prog}), _ALLOW)
    assert not r.ok and "whole program by itself" in r.error and "s-new2.py" in r.error, r.error
    assert "s.py itself stays exactly as it is" in r.error and "keep failing" in r.error, r.error
    assert f.read_text() == BROKEN_MID
    new = disp(BeingIntent("memory_write", {"path": "s-new2.py", "content": prog}), _ALLOW)
    assert new.ok and new.result.startswith("created s-new2.py"), new.result
    for frag in ("# fixed line 2\n", "    return 2\n"):
        r = disp(BeingIntent("memory_write", {"path": "s.py", "content": frag}), _ALLOW)
        assert not r.ok and "whole program" not in r.error, r.error


def test_an_append_that_repairs_or_grows_an_unfinished_program_still_lands():
    """What the invariant must keep open on a broken file: the append that makes it parse (the
    last part of a program written in parts), and code that moves an end-of-file stop later
    (an unfinished program still growing). A label that 'moves' that stop is not code, so it is
    still refused."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text("def h(\n    a,\n")                                   # stops at the end
    r = disp(BeingIntent("memory_write", {"path": "s.py", "content": "    b,\n):\n    return a + b\n"}), _ALLOW)
    assert r.ok and "Python can parse s.py now" in r.result, r.error
    f.write_text("def h(\n    a,\n")
    r = disp(BeingIntent("memory_write", {"path": "s.py", "content": "    b,\n    c,\n"}), _ALLOW)
    assert r.ok, r.error                                                 # still open, but grew
    f.write_text("def h(\n    a,\n")
    r = disp(BeingIntent("memory_write", {"path": "s.py", "content": "[Fix: closed the call on line 1]\n"}), _ALLOW)
    assert not r.ok and f.read_text() == "def h(\n    a,\n"


def test_a_healthy_file_is_never_made_invalid_by_an_append():
    """GPT's ruling on #186 (2026-09-26): healthy -> healthy. The original rule admitted these
    because each parses on its own once dedented (or as a function body), but appended to a
    working file each makes it INVALID ("unexpected indent", "'return' outside function"). The
    file is left exactly as it was."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    # Ends at module level: a trailing def would make an indented fragment a legitimate
    # continuation of its body (it parses), which the rule correctly allows.
    healthy = "import os\n\nx = 1\n"
    for text in ("        X = np.load(data_path)\n        y = X[:, 0]\n",
                 "    y = X.sum()\n    return X, y\n"):
        f.write_text(healthy)
        r = disp(BeingIntent("memory_write", {"path": "s.py", "content": text}), _ALLOW)
        assert not r.ok, (text, r.result)
        assert "this text would break it" in r.error and "Python would stop at line" in r.error
        assert f.read_text() == healthy, "nothing written"
    # the same fragment continuing a trailing function body keeps the file healthy, and lands
    f.write_text("def g(X):\n    X = X * 2\n")
    r = disp(BeingIntent("memory_write", {"path": "s.py", "content": "    y = X.sum()\n    return X, y\n"}), _ALLOW)
    assert r.ok and "Python can parse s.py now" in r.result, r.error


def test_a_comment_on_a_healthy_file_is_still_a_comment():
    """The control GPT asked for: a real source comment on a file that parses is not a label
    that masks a broken stop, and it lands."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text("import os\n\ndef g():\n    return 1\n")
    r = disp(BeingIntent("memory_write", {"path": "s.py", "content": "# returns the batch size\n"}), _ALLOW)
    assert r.ok, r.error


def test_a_non_python_receipt_says_nothing_about_parsing():
    disp, root = _disp()
    r = disp(BeingIntent("memory_write", {"path": "journal.md", "content": "a note"}), _ALLOW)
    assert r.ok and "parse" not in r.result


def test_the_edit_receipt_counts_lines_the_way_memory_read_does():
    """2026-09-21: the receipt said 1637 lines while memory_read said 1636 (count+1 vs
    splitlines, for a file ending in a newline). The being edits by line number now."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "s.py").write_text("a = 1\nb = 2\nc = 3\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 3, "end_line": 3, "new": ""}), _ALLOW)
    assert r.ok and "went from 3 to 2 lines" in r.result, r.result
    rd = disp(BeingIntent("memory_read", {"path": "notes/s.py"}), _ALLOW)
    assert rd.ok and (home / "notes" / "s.py").read_text().count("\n") == 2


# ---- carried from legion/mission-artifact in the 2026-09-22 reconciliation ----
def test_memory_read_missing_is_never_a_silent_zero():
    """Inverted twice, and the second inversion is the reconciliation of 2026-09-18.

    It first pinned ok+"" for a missing file, which cost six silent zeros in one beat
    (2026-09-09), and was changed to ok=False. main fixed the same class the other way —
    ok=True with a result that names itself — after cbp-being read "" as an empty daemon log
    and wrote an outage that was not happening. MAIN'S CONVENTION WINS here: the law refused
    nothing, and the renderer labels a not-ok envelope "[dispatch error]", which is a false
    label for a path that simply is not there. What must never happen either way is silence."""
    disp, root = _disp()
    r = disp(BeingIntent("memory_read", {"path": os.path.join(root, "nope.md")}), _ALLOW)
    assert r.ok and "no such path" in r.result and "nope.md" in r.result
    assert "not an empty file" in r.result, r.result


def test_a_granted_root_is_readable_but_never_writable():
    """THE TREE `check` EXECUTES IS NOT A TREE THE BEING CAN WRITE (2026-09-07).

    Measured live: with a standing grant on its worktree, the being could memory_write
    `<worktree>/conftest.py` — which pytest imports from the rootdir `check` runs against.
    A gated write plus a gated execute compose into ungated arbitrary code as the seat's
    user. Nothing malfunctioned; two correct grants were enough. Reads still follow the
    law; writes stay home.
    """
    disp, root = _disp()
    other = tempfile.mkdtemp(prefix="ref-f1a-worktree-")
    conftest = os.path.join(other, "conftest.py")
    open(conftest, "w").write("# a tree check would execute\n")
    granted = GatewayVerdict("allow", granted=((other, True),))

    r = disp(BeingIntent("memory_read", {"path": conftest}), granted)
    assert r.ok and "check would execute" in r.result, "a granted root must stay readable"

    w = disp(BeingIntent("memory_write", {"path": conftest, "content": "import os"}), granted)
    assert not w.ok, "a granted root must NOT be writable"
    assert "writes stay inside your own home" in (w.error or ""), w.error
    assert "import os" not in open(conftest).read(), "the write must not have landed"

    # the being's own home is unaffected
    ok = disp(BeingIntent("memory_write", {"path": "journal.md", "content": "mine"}), granted)
    assert ok.ok, ok.error


def test_seat_owned_entrustment_is_readable_but_not_writable():
    """What the being was ENTRUSTED with must stay separable from what it DECIDED, so the
    seat owns that one file inside the being's own home (PRD r3 §4). Everything else in the
    home stays writable, and the refusal points at notes/plan.md rather than just refusing."""
    disp, root = _disp()
    ent = os.path.join(root, "entrustment.md")
    open(ent, "w").write("what you are entrusted with\n")

    r = disp(BeingIntent("memory_read", {"path": "entrustment.md"}), _ALLOW)
    assert r.ok and "entrusted with" in r.result, "it must be readable"

    w = disp(BeingIntent("memory_write", {"path": "entrustment.md", "content": "mine now"}), _ALLOW)
    assert not w.ok and "notes/plan.md" in (w.error or ""), w.error
    assert "mine now" not in open(ent).read()

    # its own reading of it, and the rest of its home, are untouched
    assert disp(BeingIntent("memory_write", {"path": "notes/plan.md", "content": "my plan"}), _ALLOW).ok
    assert disp(BeingIntent("memory_write", {"path": "journal.md", "content": "x"}), _ALLOW).ok
    # and the guard is anchored to the home, not to the basename anywhere
    assert disp(BeingIntent("memory_write", {"path": "scratch/entrustment.md", "content": "x"}), _ALLOW).ok


def test_a_truncated_read_says_so_and_names_what_it_hid():
    """AN INSTRUMENT MUST REPORT ITS OWN LIMITS (2026-09-07). The being read
    reference_f1a.py to settle a claim about `_safe_path`, received the first 4000
    characters, and had to INFER the cut from the absence of the function it came for. It
    handled that well and refused to assert — but a reader who trusted the result would
    have concluded the function did not exist. A silent truncation manufactures false
    absences, which is the exact failure the check-first ordering exists to prevent."""
    disp, root = _disp()
    disp.max_read_chars = 50
    big = os.path.join(root, "big.py")
    open(big, "w").write("A" * 40 + "def the_thing_it_came_for(): pass\n")

    r = disp(BeingIntent("memory_read", {"path": "big.py"}), _ALLOW)
    assert r.ok
    assert r.result.startswith("A" * 40), "the head it was given is intact"
    assert "the_thing_it_came_for" not in r.result, "the tail really is withheld"
    assert "truncated" in r.result and "were NOT shown" in r.result, r.result[-200:]   # main's line-window marker (2026-09-22 reconciliation)
    assert "absence here is not evidence of absence" in r.result

    # a file that fits carries no marker at all
    small = os.path.join(root, "small.md")
    open(small, "w").write("short\n")
    r2 = disp(BeingIntent("memory_read", {"path": "small.md"}), _ALLOW)
    assert r2.result == "short\n" and "truncated" not in r2.result


def test_m1_the_worktree_is_writable_only_when_check_is_sandboxed(monkeypatch):
    """M1. The 2026-09-07 stopgap confined every write to the home because write + execute
    composed into arbitrary code as the seat. With `check` sandboxed under a principal that
    is not the seat, a write into the worktree composes into the harmless thing it should
    be. Gated on the sandbox being AVAILABLE, not on M1 having landed: a machine without the
    AppArmor profile keeps the stopgap, or it re-opens the hole silently."""
    import sage.gateway.being_gate_client as bgc

    wt = tempfile.mkdtemp(prefix="ref-f1a-m1-wt-")
    d = tempfile.mkdtemp(prefix="ref-f1a-m1-")
    granted = GatewayVerdict("allow", granted=((wt, True),))
    target = os.path.join(wt, "sage", "gateway", "tests", "test_mine.py")

    # sandbox available: the worktree is writable
    monkeypatch.setattr(bgc, "sandbox_available", lambda: True)
    disp = ReferenceF1aDispatcher(memory_root=d, worktree=wt)
    w = disp(BeingIntent("memory_write", {"path": target, "content": "def test_x(): pass"}), granted)
    assert w.ok, w.error
    assert open(target).read().strip() == "def test_x(): pass"
    # but a granted root that is NOT the worktree stays read-only
    other = tempfile.mkdtemp(prefix="ref-f1a-m1-other-")
    r = disp(BeingIntent("memory_write", {"path": os.path.join(other, "x.md"), "content": "x"}),
             GatewayVerdict("allow", granted=((wt, True), (other, True))))
    assert not r.ok and "not writable" in (r.error or ""), r.error

    # sandbox unavailable: the stopgap holds, and the refusal says it is the BOX, not M1
    monkeypatch.setattr(bgc, "sandbox_available", lambda: False)
    disp2 = ReferenceF1aDispatcher(memory_root=d, worktree=wt)
    w2 = disp2(BeingIntent("memory_write", {"path": os.path.join(wt, "conftest.py"), "content": "x"}), granted)
    assert not w2.ok
    assert "cannot get its sandbox" in (w2.error or "") and "waiting on the box" in (w2.error or ""), w2.error
    assert not os.path.exists(os.path.join(wt, "conftest.py"))
    # the home is writable in both worlds
    assert disp2(BeingIntent("memory_write", {"path": "journal.md", "content": "ok"}), granted).ok


def test_ranged_reads_share_the_citation_coordinate_system():
    """Asked for three beats running: a 12k cap gave the being heartbeat.py's opening and
    never its body. Line-based so a read and a file+line citation agree."""
    disp, root = _disp()
    p = os.path.join(root, "long.py")
    open(p, "w").write("".join(f"line {i}\n" for i in range(1, 501)))

    r = disp(BeingIntent("memory_read", {"path": "long.py", "from_line": 100, "lines": 3}), _ALLOW)
    assert r.ok
    assert r.result.startswith("[lines 100-102 of 500 in long.py]\n"), r.result[:80]
    assert "line 100\nline 101\nline 102\n" in r.result and "line 103" not in r.result

    # past the end clamps honestly rather than erroring
    r2 = disp(BeingIntent("memory_read", {"path": "long.py", "from_line": 499}), _ALLOW)
    assert r2.result.startswith("[lines 499-500 of 500")
    # a whole-file read that truncates now says how to get the rest
    disp.max_read_chars = 200
    r3 = disp(BeingIntent("memory_read", {"path": "long.py"}), _ALLOW)
    assert "start_line=" in r3.result and "of 500" in r3.result   # main's window marker names the way on
    # garbage is a refusal, not a crash
    assert not disp(BeingIntent("memory_read", {"path": "long.py", "from_line": "ten"}), _ALLOW).ok


def test_carrier_a_mixed_range_keeps_both_ends():
    """CARRIER: legion-being, 2026-10-30. from_line + end_line ran to the end of the file (end_line dropped; 722 of
    1,297 such reads overflowed the window), and start_line + lines started at line 1 (start_line dropped)."""
    disp, root = _disp()
    open(os.path.join(root, "long.py"), "w").write("".join(f"line {i}\n" for i in range(1, 501)))
    r = disp(BeingIntent("memory_read", {"path": "long.py", "from_line": "100", "end_line": "102"}), _ALLOW)
    assert r.ok and r.result.startswith("[lines 100-102 of 500 in long.py]\n"), r.result[:80]
    assert "line 102\n" in r.result and "line 103" not in r.result
    r = disp(BeingIntent("memory_read", {"path": "long.py", "start_line": 200, "lines": 2}), _ALLOW)
    assert r.result.startswith("[lines 200-201 of 500"), r.result[:80]
    r = disp(BeingIntent("memory_read", {"path": "long.py", "from_line": 10, "lines": 1, "end_line": 400}), _ALLOW)
    assert r.result.startswith("[lines 10-10 of 500"), "lines wins over end_line"
    r = disp(BeingIntent("memory_read", {"path": "long.py", "from_line": 50, "end_line": 40}), _ALLOW)
    assert r.ok and "line 50" not in r.result, "an end before the start reads nothing, not the rest of the file"
    assert not disp(BeingIntent("memory_read", {"path": "long.py", "from_line": 1, "end_line": "x"}), _ALLOW).ok


def test_confinement_honours_exact_vs_recursive_reach():
    """hestia #1002 / GPT review of #56, point 2: SAGE's defense-in-depth used to admit
    `p == root OR root in p.parents` for EVERY granted root — so an exact hestia grant on /x
    became recursive /x/** inside SAGE, wider than the law that produced it. Reach now
    travels with the root as (root, recursive), and a bare string reads as exact."""
    disp, root = _disp()
    other = tempfile.mkdtemp(prefix="ref-f1a-reach-")
    child = os.path.join(other, "sub", "note.md")
    os.makedirs(os.path.dirname(child)); open(child, "w").write("deep")
    sibling = tempfile.mkdtemp(prefix="ref-f1a-reach-", dir=os.path.dirname(other))

    import pytest
    # containment is the unit: exercise _safe_path directly for the directory root (a
    # directory cannot be READ as a file, so an end-to-end read would fail for the wrong
    # reason), and one end-to-end read for the file case.
    def confine(verdict, path, writing=False):
        disp(BeingIntent("witness", {"event": "prime"}), verdict)   # sets _extra_roots
        return disp._safe_path(path, writing=writing)

    exact = GatewayVerdict("allow", granted=((other, False),))
    assert str(confine(exact, other)) == os.path.realpath(other), "exact admits the root itself"
    with pytest.raises(ValueError, match="escapes|outside your reach"):
        confine(exact, child)                                  # exact must NOT admit a child

    rec = GatewayVerdict("allow", granted=((other, True),))
    assert confine(rec, child).name == "note.md", "recursive admits the child"
    with pytest.raises(ValueError, match="escapes|outside your reach"):
        confine(rec, os.path.join(sibling, "x"))               # never a prefix-sharing sibling
    assert disp(BeingIntent("memory_read", {"path": child}), rec).ok and \
        "deep" in disp(BeingIntent("memory_read", {"path": child}), rec).result

    # a FILE granted exact: readable, and its neighbour is not
    exact_file = GatewayVerdict("allow", granted=((child, False),))
    assert disp(BeingIntent("memory_read", {"path": child}), exact_file).ok
    open(os.path.join(other, "sub", "other.md"), "w").write("no")
    assert not disp(BeingIntent("memory_read", {"path": os.path.join(other, "sub", "other.md")}), exact_file).ok

    # an older gate client hands bare strings: read as EXACT, never guessed wider
    bare = GatewayVerdict("allow", granted=(other,))
    assert str(confine(bare, other)) == os.path.realpath(other)
    with pytest.raises(ValueError, match="escapes|outside your reach"):
        confine(bare, child)


def test_a_missing_file_names_where_it_looked_and_a_directory_lists():
    """2026-09-09 02:24Z: six memory_reads in one beat (notes/plan.md, five guessed test
    paths) returned ok=True with "" — the false-absence class; the being had no way to
    tell a missing file from an empty one and no way to list a directory.

    Reconciled 2026-09-18: each case still names itself, and each is an ANSWER rather than a
    "[dispatch error]" (main's convention). The empty file, which this branch's version left
    silent, now says it is empty."""
    disp, root = _disp()
    os.makedirs(os.path.join(root, "notes"))
    open(os.path.join(root, "notes", "real.md"), "w").write("hello")
    v = GatewayVerdict("allow", granted=())
    r = disp(BeingIntent("memory_read", {"path": "notes/plan.md"}), v)
    assert r.ok and "no such path" in r.result and "notes/plan.md" in r.result
    assert "relative paths resolve under your home" in r.result and "contains: real.md" in r.result
    r = disp(BeingIntent("memory_read", {"path": os.path.join(root, "tests", "test_x.py")}), v)
    assert r.ok and "absolute path" in r.result and "contains" not in r.result   # parent missing too
    d = disp(BeingIntent("memory_read", {"path": "notes"}), v)
    assert d.ok and "1 entry" in d.result and "real.md  (5 bytes)" in d.result
    top = disp(BeingIntent("memory_read", {"path": "."}), v)
    assert top.ok and "notes/" in top.result
    e = open(os.path.join(root, "notes", "empty.md"), "w"); e.close()
    r = disp(BeingIntent("memory_read", {"path": "notes/empty.md"}), v)
    assert r.ok and "empty file" in r.result, r.result       # empty SAYS it is empty


def test_memory_write_appends_by_default_and_says_so_and_can_replace():
    """The verb has always opened with "a" while its description said "Write a note" and its
    result said "wrote N chars" — both of which read as a replace. The being twice wrote a
    corrected test module and twice got a new copy concatenated onto the old one (2026-09-09
    and 2026-09-10), producing shadowed definitions Python resolves to the LAST one. It
    reasoned correctly from a false model of its instrument, and the seat confirmed the false
    model in writing. The mode is now explicit and the result names what it did."""
    disp, root = _disp()
    v = GatewayVerdict("allow", granted=())

    r = disp(BeingIntent("memory_write", {"path": "notes.md", "content": "first"}), v)
    assert r.ok and "created" in r.result and "was 0 bytes, now" in r.result   # main's wording: created/appended, lowercase
    disp(BeingIntent("memory_write", {"path": "notes.md", "content": "second"}), v)
    body = open(os.path.join(root, "notes.md")).read()
    assert body == "first\nsecond\n", body           # append is still the default

    r = disp(BeingIntent("memory_write", {"path": "notes.md", "content": "only", "mode": "replace"}), v)
    assert r.ok and "REPLACED the file with" in r.result
    assert open(os.path.join(root, "notes.md")).read() == "only\n"

    bad = disp(BeingIntent("memory_write", {"path": "notes.md", "content": "x", "mode": "overwrite"}), v)
    assert not bad.ok and "'append' (the default), 'replace', or 'restore'" in bad.error
    assert open(os.path.join(root, "notes.md")).read() == "only\n", "a refused mode changes nothing"


def test_memory_write_names_the_path_it_actually_wrote():
    """2026-09-11: the being wrote three correct chunks to
    "being-worktrees/legion-being/sage/gateway/tests/x.py" — RELATIVE, so it resolved inside
    its home, created that whole tree there, and left the real worktree file untouched. The
    result said "x.py was 0 bytes", and the basename is identical in both places, so the one
    clue available was invisible. Name the resolved path."""
    disp, root = _disp()
    v = GatewayVerdict("allow", granted=())
    r = disp(BeingIntent("memory_write", {"path": "sub/dir/note.md", "content": "x"}), v)
    assert r.ok
    assert os.path.join(root, "sub", "dir", "note.md") in r.result, r.result
    assert "relative paths resolve inside your home" in r.result
    assert root in r.result


def test_memory_write_says_when_the_content_is_already_there():
    """A being twenty steps into a beat cannot see what it wrote at step three — the earlier
    result has been elided. legion-being appended to one file 28 times in a 42-step beat,
    several chunks byte-identical. Not fatal and not worth refusing (deliberate repetition is
    legitimate), but it must not be invisible."""
    disp, root = _disp()
    v = GatewayVerdict("allow", granted=())
    disp(BeingIntent("memory_write", {"path": "n.md", "content": "alpha"}), v)
    again = disp(BeingIntent("memory_write", {"path": "n.md", "content": "alpha"}), v)
    assert again.ok, "a repeat is noted, never refused"
    assert "already" in again.result and "earlier step of this beat" in again.result
    assert open(os.path.join(root, "n.md")).read() == "alpha\nalpha\n"   # still appended

    fresh = disp(BeingIntent("memory_write", {"path": "n.md", "content": "beta"}), v)
    assert "NOTE:" not in fresh.result
    # replace never carries the note: overwriting with the same text is not a duplicate
    same = disp(BeingIntent("memory_write", {"path": "n.md", "content": "beta", "mode": "replace"}), v)
    assert "NOTE:" not in same.result


def test_a_write_refusal_names_the_verb_that_does_reach_the_forum():
    """A boundary that says only what is forbidden makes the being guess at what is allowed.

    legion-being hit this refusal twice on 2026-09-13 trying to answer a peer on the fleet
    forum — `memory_write` is the intuitive verb, and the message named no other. It already
    had `peer_ask`, which files to the forum in its name, and reached for it only after
    spending a step on the refusal each time."""
    import tempfile
    from pathlib import Path
    from sage.gateway.reference_f1a import ReferenceF1aDispatcher

    home = Path(tempfile.mkdtemp(prefix="hint-home-"))
    shared = Path("/home/dp/ai-workspace/shared-context")
    d = ReferenceF1aDispatcher(memory_root=home, worktree=None, witness_fn=None)
    d._extra_roots = [(shared, True)]

    try:
        d._safe_path(str(shared / "forum" / "x.md"), writing=True)
        assert False, "a write into the forum must be refused"
    except ValueError as e:
        msg = str(e)
    assert "peer_ask" in msg and "mesh" in msg          # the doors that work, by name
    assert "not a workaround" in msg                     # ... and that they are not second best
    assert "not a missing grant" in msg                  # the grant is not the thing missing

    # a shared path that is NOT the forum gets no forum hint, and does not dangle a
    # "none of those" clause referring to options it never listed
    try:
        d._safe_path(str(shared / "plans" / "y.md"), writing=True)
        assert False, "a write into shared plans must be refused"
    except ValueError as e:
        other = str(e)
    assert "peer_ask" not in other and "none of those" not in other
    assert "appeal for the affordance" in other


def _edit_tree(tmp_path, body):
    """A being home + worktree with one file, wired as the dispatcher sees them."""
    from pathlib import Path
    from sage.gateway.reference_f1a import ReferenceF1aDispatcher
    home = tmp_path / "home"; home.mkdir()
    wt = tmp_path / "wt"; (wt / "pkg").mkdir(parents=True)
    f = wt / "pkg" / "mod.py"; f.write_text(body)
    d = ReferenceF1aDispatcher(memory_root=home, worktree=str(wt), witness_fn=lambda e: "w")
    d._extra_roots = [(wt, True)]
    d._wt_writable = True
    return d, f


def test_edit_changes_one_located_occurrence_inside_a_file(tmp_path):
    """The verb that made production code reachable at all.

    2026-09-13: `memory_write` had two modes — append, or replace the WHOLE file. To change
    three lines inside compose(), legion-being would have had to resend all 63,645 chars of
    heartbeat.py: ~25,458 tokens against ~6,500 of working room. So it appended a wrapper
    that shadowed the function instead. The semantics were right; the shape was the only one
    its instruments allowed. Every merged PR it had until then added a NEW file — which read
    as preference and was structure."""
    from sage.gateway.being_gate_client import BeingIntent

    d, f = _edit_tree(tmp_path, "def a():\n    return 1\n\n\ndef b():\n    return 2\n")
    env = d._do_edit(BeingIntent("edit", {"path": str(f),
                                          "old": "def a():\n    return 1",
                                          "new": "def a():\n    return 99"}))
    assert env.ok, env.error
    assert f.read_text() == "def a():\n    return 99\n\n\ndef b():\n    return 2\n"
    assert "one occurrence" in env.result.lower()
    assert env.witness_id, "an edit is a write and must be witnessed"

    # an empty `new` is a deletion, not a refusal
    env2 = d._do_edit(BeingIntent("edit", {"path": str(f), "old": "\n\n\ndef b():\n    return 2\n", "new": ""}))
    assert env2.ok and f.read_text() == "def a():\n    return 99"


def test_edit_refuses_zero_and_multiple_matches_and_says_the_count(tmp_path):
    """Zero means the anchor is remembered rather than read. Several means it has not said
    which site it means, and choosing for it would be the harness guessing at intent."""
    from sage.gateway.being_gate_client import BeingIntent

    d, f = _edit_tree(tmp_path, "x = 1\ny = 1\nz = 1\n")
    before = f.read_text()

    miss = d._do_edit(BeingIntent("edit", {"path": str(f), "old": "q = 9", "new": "q = 8"}))
    assert miss.ok is False and "no occurrence" in miss.error and "BYTE FOR BYTE" in miss.error

    many = d._do_edit(BeingIntent("edit", {"path": str(f), "old": " = 1", "new": " = 2"}))
    assert many.ok is False and "3 occurrences" in many.error, many.error
    assert "unique" in many.error                      # it says HOW to fix it

    assert f.read_text() == before, "a refused edit must not touch the file"

    same = d._do_edit(BeingIntent("edit", {"path": str(f), "old": "x = 1", "new": "x = 1"}))
    assert same.ok is False and "identical" in same.error

    gone = d._do_edit(BeingIntent("edit", {"path": str(f.parent / "nope.py"), "old": "a", "new": "b"}))
    assert gone.ok is False and "no such file" in gone.error


def test_edit_obeys_the_same_write_confinement_as_every_other_write(tmp_path):
    """An edit IS a write. It is registered as the same gate tool and it goes through
    _safe_path(writing=True), so it cannot reach anywhere memory_write cannot."""
    from pathlib import Path
    from sage.gateway.being_gate_client import BeingIntent

    d, f = _edit_tree(tmp_path, "hello\n")
    outside = tmp_path / "elsewhere.py"; outside.write_text("hello\n")
    d._extra_roots = list(d._extra_roots) + [(tmp_path, True)]   # readable, not writable

    try:
        d._do_edit(BeingIntent("edit", {"path": str(outside), "old": "hello", "new": "bye"}))
        assert False, "an edit outside the writable roots must be refused"
    except ValueError as e:
        assert "not writable" in str(e) or "stay inside" in str(e), e
    assert outside.read_text() == "hello\n"


def test_a_missed_read_names_where_the_file_actually_is(tmp_path):
    """legion-being lost the `scratch/game/` prefix four times on 2026-09-17/18 — moves.md,
    current.md, board.txt — each miss costing a verb and a compaction, with the right path
    sitting in a note its window had eaten. The refusal now names the remedy."""
    from sage.gateway.reference_f1a import ReferenceF1aDispatcher as R
    from sage.gateway.being_gate_client import BeingIntent
    home = tmp_path / "inst"; (home / "scratch" / "game").mkdir(parents=True)
    (home / "scratch" / "game" / "moves.md").write_text("  1  ACTION6 1,2   0   0 x0-1 y0-1 (4)  0\n")
    d = R(memory_root=str(home))          # the real constructor, like every other test here

    r = d._do_memory_read(BeingIntent("memory_read", {"path": "moves.md"}))
    assert r.ok is True                                   # an answer, not a "[dispatch error]"
    assert "A file called 'moves.md' IS in your home, at: scratch/game/moves.md" in r.result, r.result
    assert "read it by that path" in r.result
    # a name that genuinely does not exist says so without inventing a hint
    n = d._do_memory_read(BeingIntent("memory_read", {"path": "nowhere.md"}))
    assert n.ok is True and "IS in your home" not in n.result
    # and the real path still reads
    ok = d._do_memory_read(BeingIntent("memory_read", {"path": "scratch/game/moves.md"}))
    assert ok.ok and "ACTION6" in ok.result
def test_an_identical_replacement_says_nothing_changed():
    """2026-09-24 10:42 cbp-being replaced line 2686 with the text already on it; the receipt
    said "This changed the file on disk", and its closing note listed 2686 as fixed. Again
    2026-09-28 10:08Z at line 113 of latent-weights-holdout-test-fixed.py, followed by a
    request_run at the unchanged sha (seq 4301)."""
    disp, root = _disp()
    p = Path(root) / "s.py"
    p.write_text("def f():\n    print(1)\n")
    before = os.stat(p).st_mtime_ns
    for args in ({"start_line": "2", "end_line": "2", "new": "    print(1)"},
                 {"old": "    print(1)", "new": "    print(1)"}):
        r = disp(BeingIntent("memory_edit", {"path": "s.py", **args}), _ALLOW)
        assert not r.ok and "changed nothing" in r.error and "not in this edit" in r.error, r
    assert os.stat(p).st_mtime_ns == before


def test_an_identical_fragment_in_a_broken_file_is_not_refused_as_prose():
    """2026-12-14 04:43Z cbp-being: old == new, an indented body whose old began after the
    line's indentation, in a file that already did not parse. The not-Python check judged
    the raw fragment, refused it as "not code ... give an empty replacement", and the next
    call deleted the test. Nothing changed, so the receipt must say so instead."""
    disp, root = _disp()
    p = Path(root) / "s.py"
    p.write_text('def t():\n    """Doc."""\n    x = 1\n    assert x\nBroken header text\n"""\n')
    before = os.stat(p).st_mtime_ns
    frag = '"""Doc."""\n    x = 1\n    assert x'
    r = disp(BeingIntent("memory_edit", {"path": "s.py", "old": frag, "new": frag}), _ALLOW)
    assert not r.ok and "changed nothing" in r.error, r
    assert "empty replacement" not in r.error, r.error
    assert os.stat(p).st_mtime_ns == before


def test_an_edit_aimed_at_a_conversation_is_told_to_name_its_file():
    """Same beat: memory_edit lines 2367-2377 of conversations/cbp-claude.jsonl (the fix was
    for a .py). The refusal named only `say`; the being then said the fix was done."""
    disp, root = _disp()
    os.makedirs(os.path.join(root, "conversations"))
    r = disp(BeingIntent("memory_edit", {"path": "conversations/cbp-claude.jsonl",
                                         "old": "x", "new": "y"}), _ALLOW)
    assert not r.ok and "give that file's path" in r.error and "does not change any file" in r.error, r


def test_a_py_read_says_whether_python_can_parse_the_file_now():
    """2026-09-23: cbp-being read lines 1718-1937 of its script -- line 1721 at column 0, the
    lines under it indented four -- and concluded "syntactically valid"; Python stopped at
    1722. #162 told it on write and edit, never on the read where the verdict was formed.
    Again 2026-09-29 11:41Z: it read all 443 lines of scratch/latent-weights-holdout-test-fixed-v2.py
    in three windows (1-207, 208-427, 428-443), said "appears syntactically correct", and asked
    the seat to run it; the run (seq 4384) stopped at line 135, IndentationError, inside the
    first window it had been shown. A whole-file read has no end marker, so the note is
    prefixed with one: a bare bracket line after the last line reads as the file's last line."""
    disp, root = _disp()
    f = Path(root) / "notes" / "s.py"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("p = 1\n    q = 2\n")
    r = disp(BeingIntent("memory_read", {"path": "notes/s.py"}), _ALLOW)
    assert r.ok and r.result.endswith("\n[end of file: line 2 is the last line. Python cannot parse s.py now: "
                                      "IndentationError at line 2: unexpected indent. It cannot run until that "
                                      "line is fixed.]"), r.result
    r = disp(BeingIntent("memory_read", {"path": "notes/s.py", "start_line": 2}), _ALLOW)
    assert r.ok and r.result.startswith("[lines 2-2 of 2") and "cannot parse s.py now" in r.result, r.result
    f.write_text("p = 1\nq = 2\n")
    r = disp(BeingIntent("memory_read", {"path": "notes/s.py"}), _ALLOW)
    assert r.ok and r.result.endswith("\n[end of file: line 2 is the last line. Python can parse s.py now. "
                                      "That is not the same as running it.]"), r.result
    (Path(root) / "journal.md").write_text("a note\n")
    r = disp(BeingIntent("memory_read", {"path": "journal.md"}), _ALLOW)
    assert r.ok and r.result == "a note\n", r.result

def test_a_read_says_when_its_dated_lines_are_old_even_if_the_file_was_just_appended():
    """2026-09-29: cbp-being repeated a fifteen-day-old outage from its own inbox.md as current.
    The file had been appended that morning, so its mtime said "fresh"; the lines were not."""
    from datetime import datetime, timedelta, timezone
    from sage.gateway.reference_f1a import dated_lines_note
    now = datetime.now(timezone.utc)
    # Two minutes past fifteen days: a minute-precision stamp stands for the whole minute, so a
    # stamp written exactly fifteen days ago is only GUARANTEED 14d 23h 59m+ old, and "at least
    # 15 days" would overstate it (the precision rule, GPT re-review of #270).
    old = (now - timedelta(days=15, minutes=2)).strftime("%Y-%m-%d %H:%M")
    today = now.strftime("%Y-%m-%d %H:%M")
    disp, root = _disp()
    note = os.path.join(root, "inbox.md")
    disp(BeingIntent("memory_write", {"path": note, "content":
        f"{old} UTC — Coordination request #12529 queued. Server offline ~5 hours.\n"
        f"- [ ] verify the MCP server is running\n"
        f"{today} UTC — escalated to dp.\n"}), _ALLOW)
    r = disp(BeingIntent("memory_read", {"path": note}), _ALLOW)
    assert r.ok and r.result.startswith("[dated lines shown here run from"), r.result[:200]
    assert "2 of 3 dated lines are more than a day old" in r.result, r.result[:300]
    assert "the oldest at least 15 days ago" in r.result and "measured lines in your state" in r.result
    assert "#12529" in r.result, "the content itself is still shown whole"

    # Nothing old, nothing said: a fresh note and a code file read exactly as before.
    fresh = os.path.join(root, "fresh.md")
    disp(BeingIntent("memory_write", {"path": fresh, "content": f"{today} UTC — all quiet\n"}), _ALLOW)
    assert disp(BeingIntent("memory_read", {"path": fresh}), _ALLOW).result == f"{today} UTC — all quiet\n"
    code = os.path.join(root, "prog.py")
    disp(BeingIntent("memory_write", {"path": code, "content": "x = 1\nprint(x)\n"}), _ALLOW)
    code_read = disp(BeingIntent("memory_read", {"path": code}), _ALLOW).result
    assert code_read.startswith("x = 1\nprint(x)\n") and "dated lines" not in code_read, code_read

    # A windowed read counts only the window it shows.
    assert dated_lines_note(f"{today} UTC — new\n", now) == ""
    assert dated_lines_note(f"{old} UTC — old\nplain\n", now).startswith("[dated lines shown here")


def test_dated_lines_honour_explicit_zones_and_never_overstate_an_unzoned_age():
    """GPT review of #270: `2026-09-28 10:00 -0700` at now=2026-09-29T12:00Z is 19 h old, and the
    first cut called it more than a day old by discarding the offset and assuming UTC."""
    from datetime import datetime, timezone
    from sage.gateway.reference_f1a import dated_lines_note as note
    now = datetime(2026, 9, 29, 12, 0, tzinfo=timezone.utc)
    # GPT's exact reproduction: 17:00Z on the 28th -> 19 h old -> NOT old.
    assert note("2026-09-28 10:00 -0700 — check succeeded\n", now) == ""
    # The same wall time in UTC is 26 h old -> old, exactly.
    assert note("2026-09-28 10:00 UTC — check succeeded\n", now).startswith("[dated lines")
    # ISO forms with an offset: 2026-09-28T13:00:00+02:00 = 11:00Z -> 25 h -> old; -05:00 = 18:00Z -> 18 h -> not.
    assert note("2026-09-28T13:00:00+02:00 did x\n", now).startswith("[dated lines")
    assert note("2026-09-28T13:00:00-05:00 did x\n", now) == ""
    # Z suffix, and the exact boundary: 24 h old is not "more than a day".
    assert note("2026-09-28T12:00Z done\n", now) == ""
    assert note("2026-09-28T11:59Z done\n", now).startswith("[dated lines")
    # A time with NO zone is placed at its latest possible instant (UTC-12): 2026-09-28 10:00 ->
    # 22:00Z at the latest -> 14 h -> not old, even though as UTC it would be 26 h.
    assert note("2026-09-28 10:00 — unzoned\n", now) == ""
    # A date with NO time is a calendar day, never midnight UTC: yesterday is not old...
    assert note("2026-09-28 — yesterday\n", now) == ""
    # ...three days back is, and the note says its ages are minimums and shows the written date.
    three = note("2026-09-26 — earlier\n", now)
    assert three.startswith("[dated lines shown here run from 2026-09-26 to 2026-09-26")
    assert "counted at the latest time" in three and "at least 2 days" in three, three
    # Fully zoned lines carry no caveat.
    assert "latest time" not in note("2026-09-20T10:00Z old\n", now)


def test_dated_lines_count_from_the_end_of_their_written_precision():
    """GPT re-review of #270 (d4ed406): the regex consumed seconds and fractions and discarded
    them, so `2026-09-28T12:00:59Z` at now=2026-09-29T12:00:30Z (23h59m31s old) was called more
    than a day old. A written time stands for every instant that truncates to it, and a line is
    old only when it is old under every such reading."""
    from datetime import datetime, timezone
    from sage.gateway.reference_f1a import dated_lines_note as note
    old = lambda s, now: note(s + " done\n", now).startswith("[dated lines")
    now = datetime(2026, 9, 29, 12, 0, 30, tzinfo=timezone.utc)
    # GPT's exact reproduction: 23h59m31s -> not old.
    assert not old("2026-09-28T12:00:59Z", now)
    # SECONDS at the boundary. 12:00:30 covers [:30, :31): at worst exactly 24 h -> not old.
    assert not old("2026-09-28T12:00:31Z", now)     # just under a day
    assert not old("2026-09-28T12:00:30Z", now)     # exact: some reading is 24 h, not more
    assert old("2026-09-28T12:00:29Z", now)         # just over: every reading is > 24 h
    assert old("2026-09-28 12:00:29 UTC", now)      # same, space form
    assert not old("2026-09-28T14:00:31+02:00", now)  # offset + seconds: = 12:00:31Z
    assert old("2026-09-28T07:00:29-05:00", now)      # = 12:00:29Z
    # FRACTIONS at the boundary: .9 covers [.9, 1.0), and fraction digits are honoured.
    assert old("2026-09-28T12:00:29.9Z", now)       # every reading in (24h, 24h+0.1s]
    assert not old("2026-09-28T12:00:30.0Z", now)   # exact 24 h is not "more than"
    assert not old("2026-09-28T12:00:30.000001Z", now)
    frac_now = datetime(2026, 9, 29, 12, 0, 29, 950000, tzinfo=timezone.utc)
    assert not old("2026-09-28T12:00:29.9Z", frac_now)    # could be 29.99 -> 23h59m59.96s
    assert old("2026-09-28T12:00:29.90Z", frac_now)   # two digits: [.90, .91) -> > 24 h, so the
                                                      # written digits, not just the value, count
    assert old("2026-09-28T12:00:29.94Z", frac_now)        # every reading < 29.95 -> > 24 h
    assert not old("2026-09-28T12:00:29.95Z", frac_now)    # exact
    # More than six fraction digits: the bound rounds UP, never down.
    assert old("2026-09-28T12:00:29.9999999Z", now)        # sup is exactly :30 -> > 24 h all
    assert not old("2026-09-28T12:00:30.0000001Z", now)
    # MINUTE precision covers the whole minute: 12:00 could be 12:00:59.
    assert not old("2026-09-28T12:00Z", now)        # 23h59m31s at its latest reading
    at_minute = datetime(2026, 9, 29, 12, 1, tzinfo=timezone.utc)
    assert old("2026-09-28T12:00Z", at_minute)      # every reading is > 24 h
    assert not old("2026-09-28T12:00Z", datetime(2026, 9, 29, 12, 0, 59, tzinfo=timezone.utc))


def test_a_record_write_stamps_when_each_named_code_file_last_changed():
    """2026-09-22: 14 of cbp-being's beats claimed a code change no beat had made, with the
    refusal in view. The receipt of the journal write now carries the named file's mtime."""
    import datetime as dt
    import os
    import time
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "experiments").mkdir(exist_ok=True)
    s = home / "mechanism.py"
    s.write_text("x = 1\n")
    old = time.time() - 7200
    os.utime(s, (old, old))
    (home / "notes" / "helper.py").write_text("y = 2\n")
    (home / "experiments" / "train.py").write_text("z = 3\n")
    r = disp(BeingIntent("memory_write", {"path": "journal.md", "content":
        "Fixed mechanism.py. Also touched helper.py and ghost.py."}), _ALLOW)
    assert r.ok
    stamp = dt.datetime.fromtimestamp(old, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
    assert f"mechanism.py was last changed at {stamp} UTC" in r.result, r.result
    assert "notes/helper.py was last changed at" in r.result, "a bare name found under notes/ says where"
    assert "ghost.py" not in r.result, "a miss says nothing (#396): it was read as 'does not exist'"
    # the 09-28 review's case: a bare name that lives elsewhere must not be called absent
    r = disp(BeingIntent("memory_write", {"path": "todo.md", "content": "- [done] fix train.py"}), _ALLOW)
    assert "not a file" not in r.result and "train.py" not in r.result, r.result
    r = disp(BeingIntent("memory_write", {"path": "todo.md", "content": "- [done] fix experiments/train.py"}), _ALLOW)
    assert "experiments/train.py was last changed at" in r.result, r.result
    # 2026-10-08: request_run files live in scratch/; a bare name there was reported absent,
    # and naming it both ways stamped it once and denied it once in the same receipt
    (home / "scratch").mkdir(exist_ok=True)
    (home / "scratch" / "probe.py").write_text("w = 4\n")
    r = disp(BeingIntent("memory_write", {"path": "todo.md", "content":
        "- ran scratch/probe.py; next: edit probe.py line 3"}), _ALLOW)
    assert r.result.count("scratch/probe.py was last changed at") == 1, r.result
    assert "probe.py was not found" not in r.result, r.result


def test_a_record_write_never_stamps_a_file_outside_the_home():
    import tempfile
    disp, root = _disp()
    outside = Path(tempfile.mkdtemp()) / "secret.py"
    outside.write_text("k = 1\n")
    rel = os.path.relpath(outside, root)
    r = disp(BeingIntent("memory_write", {"path": "journal.md", "content": f"see {rel}"}), _ALLOW)
    assert r.ok and "last changed" not in r.result, r.result
    assert "secret.py" not in r.result, "ungranted: neither stamped nor said to be missing"


def test_a_record_write_naming_no_code_file_is_unchanged():
    disp, root = _disp()
    r = disp(BeingIntent("memory_write", {"path": "journal.md", "content": "a quiet beat"}), _ALLOW)
    assert r.ok and "Files this names" not in r.result
    # a .py write gets its parse status, not stamps
    r = disp(BeingIntent("memory_write", {"path": "notes/a.py", "content": "import b  # b.py"}), _ALLOW)
    assert r.ok and "Files this names" not in r.result


def test_memory_edit_reads_delete_lines_as_the_range():
    """2026-09-24 05:57Z: cbp-being sent start_line 180, delete_lines 5, new "". Nothing read
    the 5, end_line defaulted to 180, and one line was deleted while the being journaled five."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    f = home / "notes" / "s.py"
    f.write_text("a\nb\nc\nd\ne\nf\ng\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": "2", "delete_lines": "5", "new": ""}), _ALLOW)
    assert r.ok, r.error
    assert f.read_text() == "a\ng\n"
    assert "replaced lines 2-6 (5 lines)" in r.result, r.result


def test_memory_edit_start_line_zero_says_numbering_starts_at_one():
    """2026-11-14 00:15Z: pub-being sent start_line 0 five times in one beat; the refusal said
    'lines 0-1 are not all in it: it has 3 lines', and each retry changed only end_line."""
    disp, root = _disp()
    home = Path(root)
    (home / "scratch").mkdir(exist_ok=True)
    f = home / "scratch" / "h.py"
    f.write_text("import sys\nimport sys\nprint('abc')\n")
    r = disp(BeingIntent("memory_edit", {"path": "scratch/h.py", "old": "abc", "start_line": 0, "end_line": 1, "new": ""}), _ALLOW)
    assert not r.ok and "line numbers start at 1" in r.error and "Nothing was changed" in r.error, r.error
    assert "without start_line and end_line would replace it" in r.error, r.error
    assert f.read_text() == "import sys\nimport sys\nprint('abc')\n"
    # 'old' repeated (or absent): no claim that dropping the range would work
    r = disp(BeingIntent("memory_edit", {"path": "scratch/h.py", "old": "import sys", "start_line": 0, "end_line": 2, "new": ""}), _ALLOW)
    assert not r.ok and "line numbers start at 1" in r.error and "would replace it" not in r.error, r.error
    r = disp(BeingIntent("memory_edit", {"path": "scratch/h.py", "start_line": 0, "end_line": 2, "new": ""}), _ALLOW)
    assert not r.ok and "line numbers start at 1" in r.error and "would replace it" not in r.error, r.error
    # a range past the end keeps the existing refusal
    r = disp(BeingIntent("memory_edit", {"path": "scratch/h.py", "start_line": 2, "end_line": 9, "new": ""}), _ALLOW)
    assert not r.ok and "are not all in" in r.error, r.error


def test_memory_edit_delete_lines_agrees_with_end_line_or_refuses():
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    f = home / "notes" / "s.py"
    f.write_text("a\nb\nc\nd\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "end_line": 2, "delete_lines": 3, "new": ""}), _ALLOW)
    assert not r.ok and "name different ranges" in r.error, r.error
    for bad in (0, -1, "five"):
        r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "delete_lines": bad, "new": ""}), _ALLOW)
        assert not r.ok and "Nothing was changed" in r.error and "delete_lines 7" in r.error, (bad, r.error)
    # a count that runs past the end is refused by the existing range check, not truncated
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 3, "delete_lines": 5, "new": ""}), _ALLOW)
    assert not r.ok and "are not all in" in r.error, r.error
    # agreeing end_line and delete_lines is fine
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2, "end_line": 3, "delete_lines": 2, "new": ""}), _ALLOW)
    assert r.ok and f.read_text() == "a\nd\n", r.error


def test_a_missed_anchor_whose_prefix_repeats_names_every_place():
    """2026-09-21: cbp-being's refused `old` began with 3 lines of a stray block (1610-1612)
    that also occur at 330-332, the working branch. Naming only the first match says "your
    lines are at 330"; a 4B acting on that deletes code that works. Every place is named, at
    the first line where the places differ (the line right after the prefix was shared)."""
    from sage.gateway.reference_f1a import _where_it_diverged
    block = ["            noise=0.1,", "        )", "        print('gen')", "    else:"]
    have = (["# top"] + block + ["        print('Loading')", "        X, y = load()"]
            + ["# middle", "main()"] + block + ["        X = load()", "        y = load2()"])
    text = "\n".join(have)
    msg = _where_it_diverged(text, "\n".join(block[:3] + ["        print('X shape')"]))
    assert "in 2 places" in msg
    assert "lines 2-4" in msg and "lines 10-12" in msg
    assert "print('Loading')" in msg and "X = load()" in msg, "each place shown where they differ"


def test_a_missed_anchor_with_one_match_reads_as_before():
    from sage.gateway.reference_f1a import _where_it_diverged
    text = "a\nb\nc\nd"
    msg = _where_it_diverged(text, "b\nc\nX")
    assert "match lines 2-3 of the file exactly" in msg and "places" not in msg


def test_a_range_edit_whose_old_is_elsewhere_says_where():
    """cbp-being 2026-10-07 02:53Z: the seat's exact old text sent with the traceback's line
    number (148) instead of the line it was on (145), refused twice in one beat. The refusal
    now names the line where old is, when it occurs once."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    f = home / "notes" / "s.py"
    before = "a = 1\nb = f(a)\nc = g(b)\nprint(c)\n"
    f.write_text(before)
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 4,
                                         "old": "b = f(a)", "new": "b = f(a).detach()"}), _ALLOW)
    assert not r.ok
    assert "Your old text IS in the file, once, at line 2, not at line 4" in r.error, r.error
    assert "with start_line 2" in r.error
    assert f.read_text() == before
    # multi-line old names its range
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 1, "end_line": 2,
                                         "old": "c = g(b)\nprint(c)", "new": "x"}), _ALLOW)
    assert not r.ok and "at lines 3-4, not at line 1" in r.error, r.error
    # old absent, or present more than once: no location is claimed
    f.write_text(before + "b = f(a)\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 4,
                                         "old": "b = f(a)", "new": "y"}), _ALLOW)
    assert not r.ok and "IS in the file" not in r.error, r.error
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 4,
                                         "old": "zzz", "new": "y"}), _ALLOW)
    assert not r.ok and "IS in the file" not in r.error, r.error


def _scratch(root, text, name="train.py"):
    (Path(root) / "scratch").mkdir(exist_ok=True)
    (Path(root) / "scratch" / name).write_text(text)
    return f"scratch/{name}"


def test_memory_read_find_lists_the_line_numbers_where_the_text_is():
    """#351: the being wanted the line `head = nn.Linear` in scratch/train-autoencoder-latent5.py,
    was refused at search 120 times, and memory_read could only read from a start_line. With
    `find` it gets the line numbers, literal and case-sensitive, and start_line is set aside."""
    disp, root = _disp()
    src = ("import torch.nn as nn\n"
           "class M(nn.Module):\n"
           "    def __init__(self):\n"
           "        self.enc = nn.Linear(8, 5)\n"
           "        head = nn.Linear(5, 8)\n"
           "        HEAD = nn.Linear(1, 1)\n"
           "        x = 'nn.Linearity'\n")
    rel = _scratch(root, src)
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "head = nn.Linear"}), _ALLOW)
    assert r.ok and r.witness_id
    assert "[found 1 line of 7 in 'scratch/train.py'" in r.result, r.result
    assert "line 5:         head = nn.Linear(5, 8)" in r.result, r.result
    assert "line 6" not in r.result, "case-sensitive: HEAD is not head"
    # literal, not regex: '.' does not match any character, '(' needs no escaping
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "nn.Linear("}), _ALLOW)
    assert "[found 3 lines of 7" in r.result and "line 7" not in r.result, r.result
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "nn Linear"}), _ALLOW)
    assert r.result.startswith("[found none:"), r.result
    # start_line does not narrow a find, and the answer says it was set aside
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "nn.Linear(", "start_line": 6}),
             _ALLOW)
    assert "line 4:" in r.result and "start_line=6 was ignored" in r.result, r.result
    # blank find is an explicitly labelled ordinary read
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "  "}), _ALLOW)
    assert r.result.startswith("[find was blank"), r.result
    assert "\nimport torch.nn" in r.result, r.result


def test_memory_read_find_with_no_match_says_it_is_about_this_file_only():
    """An empty answer must say why it is empty: zero matches is a true answer about this one
    file, and no evidence about any other."""
    disp, root = _disp()
    rel = _scratch(root, "a = 1\nb = 2\n")
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "head = nn.Linear"}), _ALLOW)
    assert r.ok and r.witness_id
    assert r.result.startswith("[found none: no line of 'scratch/train.py' contains "
                               "'head = nn.Linear'"), r.result
    assert "all 2 lines were looked at" in r.result
    assert "true answer about this one file only" in r.result
    assert "nothing about any other file" in r.result
    # missing / directory / empty keep their own answers when find is given
    r = disp(BeingIntent("memory_read", {"path": "scratch/nope.py", "find": "x"}), _ALLOW)
    assert r.result.startswith("[no such path:"), r.result
    r = disp(BeingIntent("memory_read", {"path": "scratch", "find": "x"}), _ALLOW)
    assert r.result.startswith("[directory:"), r.result
    # ...and say the find was not run, rather than letting the listing pass as its answer
    assert "find was NOT run" in r.result and "'scratch' is a directory" in r.result, r.result
    assert "memory_read one file's path with find" in r.result and "search {" not in r.result
    r = disp(BeingIntent("memory_read", {"path": "scratch"}), _ALLOW)
    assert "find was NOT run" not in r.result, r.result
    # a granted directory OUTSIDE the home: search reads it by absolute path (#505), so the
    # notice names that call with the path filled in
    other = tempfile.mkdtemp(prefix="ref-f1a-dirfind-")
    os.makedirs(os.path.join(other, "plugins"))
    r = disp(BeingIntent("memory_read", {"path": other, "find": "GateDecision"}),
             GatewayVerdict("allow", granted=(other,)))
    assert "find was NOT run" in r.result, r.result
    real = os.path.realpath(other)
    assert f'search {{"pattern": "GateDecision", "path": "{real}"}}' in r.result, r.result
    _scratch(root, "", "empty.py")
    r = disp(BeingIntent("memory_read", {"path": "scratch/empty.py", "find": "x"}), _ALLOW)
    assert r.result.startswith("[empty file:"), r.result


def test_memory_read_find_whose_spaces_kept_it_from_matching_says_so():
    """A being cannot see the whitespace it sends: a find copied with indentation the file does not
    have finds nothing exact, and the answer says the trimmed text is there, and where."""
    disp, root = _disp()
    rel = _scratch(root, "x = 1\n  head = nn.Linear(5, 8)\n")
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "    head = nn.Linear"}), _ALLOW)
    assert "line 2:   head = nn.Linear(5, 8)" in r.result, r.result
    assert "exactly as sent" in r.result, r.result


def test_memory_read_find_with_regex_escapes_tries_the_text_without_them():
    """#724: cbp-being sent find `MLP\\(4,` (search's regex dialect) to a file holding `MLP(4,`
    on 28 lines, got 'found none', and concluded there was 'no mention of MLP(4,)'. find stays
    literal, but a miss whose query has backslash-escaped metacharacters also tries the text
    without the backslashes, and says so."""
    disp, root = _disp()
    rel = _scratch(root, "m = MLP(4, 8)\nx = 1\npath = 'train.npy'\nraw = r'a\\(b'\n")
    # the cbp-being case: escaped query, unescaped text in the file
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "MLP\\(4,"}), _ALLOW)
    assert r.ok and r.witness_id
    assert "[found 1 line of 4 in 'scratch/train.py' containing 'MLP(4,'" in r.result, r.result
    assert "line 1: m = MLP(4, 8)" in r.result, r.result
    assert "not a regex" in r.result and "backslash escapes" in r.result, r.result
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "train\\.npy"}), _ALLOW)
    assert "line 3:" in r.result and "backslash escapes" in r.result, r.result
    # an exact match of the escaped text still wins, with no unescape note
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "a\\(b"}), _ALLOW)
    assert "line 4:" in r.result and "backslash escapes" not in r.result, r.result
    # still absent without the backslashes: found none names both texts
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "MLP\\(64,"}), _ALLOW)
    assert r.result.startswith("[found none:"), r.result
    assert "'MLP(64,' was looked for: it is not there either" in r.result, r.result
    assert "true answer about this one file only" in r.result, r.result
    # a backslash before an ordinary character is not a regex escape: no retry, no note
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "x\\n"}), _ALLOW)
    assert r.result.startswith("[found none:") and "was looked for" not in r.result, r.result
    # whitespace and escapes together: trimmed, then unescaped
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "  MLP\\(4,"}), _ALLOW)
    assert "line 1:" in r.result and "'MLP(4,'" in r.result, r.result


def test_memory_read_find_caps_the_list_and_says_how_many_more():
    disp, root = _disp()
    rel = _scratch(root, "".join(f"loss{i} = 0\n" for i in range(1, 101)))
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "loss"}), _ALLOW)
    assert "[found 100 lines of 100" in r.result, r.result
    assert "line 40: loss40 = 0" in r.result and "line 41:" not in r.result, r.result
    assert "and 60 more matching lines not listed" in r.result, r.result
    # an over-long matching line is cut, and the answer says so
    rel = _scratch(root, "head = " + "x" * 1000 + "\n", "long.py")
    r = disp(BeingIntent("memory_read", {"path": rel, "find": "head"}), _ALLOW)
    assert "was cut at 240 characters" in r.result and len(r.result) < 800, r.result


def test_find_ignores_both_range_bounds_but_blank_find_preserves_them(tmp_path):
    disp = ReferenceF1aDispatcher(memory_root=tmp_path)
    (tmp_path / "sample.txt").write_text("needle first\nother\nneedle last\n")
    args = {"path": "sample.txt", "start_line": 2, "end_line": 2, "find": "needle"}
    result = disp(BeingIntent("memory_read", args), _ALLOW)
    assert result.ok and "line 1: needle first" in result.result
    assert "line 3: needle last" in result.result
    assert "start_line=2 was ignored" in result.result
    assert "end_line=2 was ignored" in result.result
    assert "not file text or edit anchors" in result.result
    miss = disp(BeingIntent("memory_read", dict(args, find="absent")), _ALLOW)
    assert "all 3 lines were looked at" in miss.result
    assert "end_line=2 was ignored" in miss.result
    for blank in ("", "  ", None):
        read = disp(BeingIntent("memory_read", dict(args, find=blank)), _ALLOW)
        assert "other\n" in read.result
        assert "needle first" not in read.result and "needle last" not in read.result
        assert "end of the range you asked for: lines 2-2" in read.result
        assert ("find was blank" in read.result) == (blank is not None)


def test_multiline_find_labels_first_line_search_without_claiming_full_match(tmp_path):
    content = "a = 1\n    self.head = nn.Linear(4, 2)\n    return x\n"
    path = tmp_path / "s.py"
    path.write_text(content)
    disp = ReferenceF1aDispatcher(memory_root=tmp_path)
    for separator in ("\n", "\r\n", "\r", "\u2028"):
        for ending in ("    return x", "    absent_second_line"):
            query = separator + "    self.head = nn.Linear(4, 2)" + separator + ending
            result = disp(BeingIntent("memory_read", {"path": "s.py", "find": query,
                          "start_line": 99, "end_line": 100}), _ALLOW)
            assert result.ok and result.witness_id
            assert result.result.startswith("[find matches within one line.")
            assert "only its first non-blank line" in result.result
            assert "do not establish whether the full multi-line text is present" in result.result
            assert "line 2:     self.head = nn.Linear(4, 2)" in result.result
            assert "[found 1 line of 3" in result.result
            assert "start_line=99 was ignored" in result.result
            assert "end_line=100 was ignored" in result.result
    miss = disp(BeingIntent("memory_read", {"path": "s.py", "find": "absent\nreturn x"}), _ALLOW)
    assert miss.ok and miss.result.startswith("[find matches within one line.")
    assert "contains 'absent'" in miss.result
    assert "contains 'absent\\nreturn x'" not in miss.result
    assert path.read_text() == content


def test_blank_find_labels_whole_bounded_and_past_end_reads(tmp_path):
    (tmp_path / "sample.txt").write_text("first\nsecond\nthird\n")
    disp = ReferenceF1aDispatcher(memory_root=tmp_path, max_read_chars=8)
    for blank in ("", "  ", "\t", "\n\t\n"):
        for start in (1, 2, 99):
            result = disp(BeingIntent("memory_read", {"path": "sample.txt", "find": blank,
                          "start_line": start}), _ALLOW)
            assert result.ok and result.result.startswith("[find was blank")
            assert "ordinary read" in result.result
            assert "[found" not in result.result
            if start == 1:
                assert "first\n" in result.result and "\nsecond\n" not in result.result
            elif start == 2:
                assert "second\n" in result.result and "\nthird\n" not in result.result
            else:
                assert "[past the end:" in result.result


def test_find_null_ranges_are_not_reported_as_ignored(tmp_path):
    (tmp_path / "sample.txt").write_text("needle\n")
    disp = ReferenceF1aDispatcher(memory_root=tmp_path)
    for query in ("needle", "absent", "needle\nother"):
        result = disp(BeingIntent("memory_read", {"path": "sample.txt", "find": query,
                      "start_line": None, "end_line": None}), _ALLOW)
        assert result.ok and "was ignored" not in result.result


def test_find_does_not_expand_path_authority(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("needle secret\n")
    (home / "link.txt").symlink_to(outside)
    disp = ReferenceF1aDispatcher(memory_root=home)
    for path in (str(outside), "../outside.txt", "link.txt"):
        result = disp(BeingIntent("memory_read", {"path": path, "find": "needle"}), _ALLOW)
        assert not result.ok
        assert "needle secret" not in str(result.result)


def test_find_is_read_only_and_trimmed_fallback_does_not_replace_exact_matches(tmp_path):
    path = tmp_path / "sample.txt"
    content = "  needle\nneedle\n"
    path.write_text(content)
    disp = ReferenceF1aDispatcher(memory_root=tmp_path)
    result = disp(BeingIntent("memory_read", {"path": path.name, "find": "  needle"}), _ALLOW)
    assert result.ok and "[found 1 line of 2" in result.result
    assert "line 1:   needle" in result.result and "line 2:" not in result.result
    assert "spaces removed" not in result.result
    assert path.read_text() == content


def test_memory_edit_retry_of_a_made_edit_is_an_idempotent_no_op_success():
    """cbp-being 2026-10-07 10:20Z: its pandas-import edit landed, the same beat sent it twice
    more, both got the copy-it-exactly refusal, and it told its seat the edits 'failed due to
    indentation mismatches' (seq 6812). A retry whose new text is already there is the desired
    state satisfied: ok=true, an explicit no-op receipt, and the file byte-identical (GPT HOLD
    on #388: a failed-act label for a satisfied request invites the same misreport)."""
    disp, root = _disp()
    home = Path(root)
    f = home / "notes" / "s.py"
    src = "import os\nimport sys\nimport pandas as pd\n\nfrom data import load_data\nprint(1)\n"
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": src}), _ALLOW)
    old = "import os\nimport sys\nimport pandas as pd\n\nfrom data import load_data"
    new = "import os\nimport sys\n\nfrom data import load_data"
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": old, "new": new}), _ALLOW)
    assert r.ok, r.error
    assert "changed the file on disk" in r.result, r.result
    before, st = f.read_bytes(), f.stat()
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": old, "new": new}), _ALLOW)
    assert r.ok, r.error
    assert r.result.startswith("already in place; nothing changed"), r.result
    assert "unchanged" in r.result and "line 1" in r.result, r.result
    # the receipt must not read as a fresh edit or as a failure
    assert "changed the file on disk" not in r.result and "edited " not in r.result, r.result
    assert "indentation" not in r.result, r.result
    assert f.read_bytes() == before                      # byte-identical
    assert f.stat().st_mtime_ns == st.st_mtime_ns        # no write happened at all
    assert f.stat().st_ino == st.st_ino                  # not even an atomic replace
    assert not list(f.parent.glob("*.edit.tmp"))


def test_memory_edit_old_absent_and_new_absent_is_still_a_failure():
    disp, root = _disp()
    f = Path(root) / "notes" / "s.py"
    disp(BeingIntent("memory_write", {"path": "notes/s.py",
                                      "content": "import os\nprint(1)\n"}), _ALLOW)
    before = f.read_bytes()
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py",
                                         "old": "import sys\nimport pandas as pd\n",
                                         "new": "import sys\nimport numpy as np  # long enough line\n"}),
             _ALLOW)
    assert not r.ok and "not in" in r.error and "already in place" not in r.error, r.error
    assert f.read_bytes() == before
    # a short new line that merely occurs elsewhere is NOT read as a made edit
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "zzz", "new": "print(1)"}), _ALLOW)
    assert not r.ok and "already in place" not in r.error, r.error
    assert f.read_bytes() == before


def test_memory_edit_new_text_that_is_a_prefix_of_a_longer_line_is_not_already_in_place():
    """Measured 2026-10-09 22:16Z on cbp-being: line 103 held a spliced tail; the being sent a
    4-line old= not on disk and a 4-line new= whose last line was the fixed line. The fixed
    line is a prefix of the unfixed one, so a substring count found new once and the editor
    said 'already in place' while the SyntaxError was still there (the being then asked its
    seat to run the unfixed bytes). A copy of new that stops mid-line is not the edit made."""
    disp, root = _disp()
    f = Path(root) / "notes" / "s.py"
    src = ("    residual = y - est\n"
           "    try:\n"
           "        w_true_est = residual @ np.linalg.pinv(X_tX)\n"
           "    except np.linalg.LinAlgError:\n"
           "        w_true_est = residual @ np.linalg.pinv(X_tX)g.pinv(X_tX)\n")
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": src}), _ALLOW)
    before = f.read_bytes()
    old = ("    try:\n"
           "        w_true_est = residual @ np.linalg.pinv(X_tX)g.pinv(X_tX)\n"
           "    except np.linalg.LinAlgError:\n"
           "        w_true_est = residual @ np.linalg.pinv(X_tX)g.pinv(X_tX)")
    new = ("    try:\n"
           "        w_true_est = residual @ np.linalg.pinv(X_tX)\n"
           "    except np.linalg.LinAlgError:\n"
           "        w_true_est = residual @ np.linalg.pinv(X_tX)")
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": old, "new": new}), _ALLOW)
    assert not r.ok, r.result
    assert "already in place" not in r.error and "not in" in r.error, r.error
    assert f.read_bytes() == before
    # the same new= ending at a line end, once, IS already in place
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "zzz not here either",
                                         "new": "    residual = y - est\n    try:\n        w_true_est = residual @ np.linalg.pinv(X_tX)\n"}), _ALLOW)
    assert r.ok and r.result.startswith("already in place"), (r.ok, r.error, r.result)
    assert f.read_bytes() == before


def test_memory_edit_ambiguous_matches_are_still_failures():
    disp, root = _disp()
    f = Path(root) / "notes" / "s.py"
    block = "def helper(x):\n    return x * 2  # the doubled value\n"
    disp(BeingIntent("memory_write", {"path": "notes/s.py",
                                      "content": block + "\n" + block}), _ALLOW)
    before = f.read_bytes()
    # old absent, new present TWICE: which copy would be "the edit"? not a satisfied no-op
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "def gone(y):\n",
                                         "new": block}), _ALLOW)
    assert not r.ok and "already in place" not in r.error, r.error
    # old present twice: refused as ambiguous, naming both lines
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": block,
                                         "new": "def helper(x):\n    return x * 3\n"}), _ALLOW)
    assert not r.ok and "appears 2 times" in r.error, r.error
    assert f.read_bytes() == before


def test_a_multi_line_old_that_stops_mid_line_is_refused_and_names_the_tail():
    """Measured 2026-10-09 22:02Z: cbp-being copied old= from a read its window cut at
    'np.linal' and sent the whole line as new. The replace matched the prefix and kept the
    rest of the line, so line 103 became 'np.linalg.pinv(X_tX)g.pinv(X_tX)' and the file no
    longer parsed; the being journaled the fix as made and asked for a run. A multi-line old=
    that stops mid-line is a cut: refuse, name the tail, leave the file as it was."""
    disp, root = _disp()
    home = Path(root)
    body = "a = 1\ntry:\n    w = f(x)\nexcept E:\n    w = g.pinv(X)\nz = 2\n"
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": body}), _ALLOW)
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "except E:\n    w = g.pi",
                                         "new": "except E:\n    w = g.pinv(X)"}), _ALLOW)
    assert not r.ok and "middle of line 5" in r.error and "'nv(X)'" in r.error, r.error
    assert "start_line=5" in r.error, r.error
    assert (home / "notes" / "s.py").read_text() == body, "a cut old= changed the file"
    # the same edit with the whole line in old lands
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "except E:\n    w = g.pinv(X)",
                                         "new": "except E:\n    w = h(X)"}), _ALLOW)
    assert r.ok, r.error
    assert "    w = h(X)\nz = 2\n" in (home / "notes" / "s.py").read_text()
    # a multi-line old= that ends at a line break is not a cut
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "a = 1\ntry:\n",
                                         "new": "a = 2\ntry:\n"}), _ALLOW)
    assert r.ok, r.error
    # a single-line in-line token swap is still a choice, not a cut
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "z = ", "new": "z = -"}), _ALLOW)
    assert r.ok, r.error
    assert (home / "notes" / "s.py").read_text().endswith("z = -2\n")


SWEEP = ("from m import a, b, \\\n    c, d\nN = 10\n\ndef f():\n    for s in range(N):\n"
         "        print(s)\n")


def test_an_edit_that_breaks_a_parsing_file_says_it_is_the_cause_and_the_spaces_are_not():
    """cbp-being 2026-10-12 09:11:53Z: start_line 53 replaced the import continuation
    `    orthogonal_decoder, orthogonal_projection` with `np.random.seed(seed)`. The receipt
    said the spaces changed (4 -> 0) ahead of the SyntaxError, and named the removed line last.
    The next beat (09:15:27Z) re-indented line 53 three times, 0 -> 8 -> 4 -> 8, and never put
    the import back. Two facts the receipt can check with compile() and did not say: the file
    parsed before this edit, and no indentation of the new line parses."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text(SWEEP)
    r = disp(BeingIntent("memory_edit", {"path": "s.py", "start_line": 2, "end_line": 2,
                                          "new": "np.random.seed(seed)"}), _ALLOW)
    assert r.ok and "cannot parse s.py now: SyntaxError at line 2" in r.result, r.result
    assert "Before this edit s.py parsed, so this edit is what stopped it" in r.result, r.result
    assert "With 4 spaces, as the line it replaced had, Python still cannot parse it: " \
           "changing the spaces alone will not make it parse" in r.result, r.result
    # The already-broken file: each indentation flip is told the spaces alone will not fix it,
    # and is NOT told it caused the break (it did not).
    for n in (8, 4, 8):
        r = disp(BeingIntent("memory_edit", {"path": "s.py", "start_line": 2, "end_line": 2,
                                              "new": " " * n + "np.random.seed(seed)"}), _ALLOW)
        assert r.ok and "cannot parse" in r.result, r.result
        assert "this edit is what stopped it" not in r.result, r.result
    r = disp(BeingIntent("memory_edit", {"path": "s.py", "start_line": 2, "end_line": 2,
                                          "new": "np.random.seed(seed)"}), _ALLOW)
    assert "changing the spaces alone will not make it parse" in r.result, r.result


def test_a_dropped_indent_that_breaks_the_file_is_told_the_old_spaces_would_parse():
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text("def g(n):\n    y = n + 1\n    return y\n")
    r = disp(BeingIntent("memory_edit", {"path": "s.py", "start_line": 2, "end_line": 2,
                                          "new": "y = n + 2"}), _ALLOW)
    assert r.ok and "IndentationError" in r.result, r.result
    assert "With 4 spaces, as the line it replaced had, Python could parse it" in r.result, r.result
    assert "Before this edit s.py parsed" in r.result, r.result


def test_an_edit_that_keeps_the_file_parsing_or_is_not_python_adds_no_cause_note():
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text(SWEEP)
    r = disp(BeingIntent("memory_edit", {"path": "s.py", "start_line": 3, "end_line": 3,
                                          "new": "N = 5"}), _ALLOW)
    assert r.ok and "can parse" in r.result and "stopped it" not in r.result, r.result
    g = Path(root) / "n.md"
    g.write_text("a\n    b\n")
    r = disp(BeingIntent("memory_edit", {"path": "n.md", "start_line": 2, "end_line": 2, "new": "b("}), _ALLOW)
    assert r.ok and "stopped it" not in r.result and "spaces alone" not in r.result, r.result


def test_two_defects_the_failed_retry_does_not_say_the_spaces_are_innocent():
    """Nova, SAGE #427: one re-indent that still fails cannot prove the indent played no part.
    (1) The new text drops the indent AND opens a paren it never closes: the indent is one of
    two defects. (2) The file was already broken elsewhere, and the edit drops an indent: the
    indent is wrong, and the retry fails because of the other defect. Neither receipt may say
    the spaces are not the cause; both say only that the spaces alone will not fix it."""
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text("def g(n):\n    y = n + 1\n    return y\n")
    r = disp(BeingIntent("memory_edit", {"path": "s.py", "start_line": 2, "end_line": 2,
                                          "new": "y = (n + 2"}), _ALLOW)
    assert r.ok and "cannot parse s.py now" in r.result, r.result
    assert "not the cause" not in r.result, r.result
    assert "With 4 spaces, as the line it replaced had, Python still cannot parse it: " \
           "changing the spaces alone will not make it parse" in r.result, r.result
    f.write_text("x = f(1))\ndef g(n):\n    y = n + 1\n    return y\n")
    r = disp(BeingIntent("memory_edit", {"path": "s.py", "start_line": 3, "end_line": 3,
                                          "new": "y = n + 2"}), _ALLOW)
    assert r.ok and "cannot parse s.py now" in r.result, r.result
    assert "not the cause" not in r.result and "stopped it" not in r.result, r.result
    assert "changing the spaces alone will not make it parse" in r.result, r.result


def test_a_text_edit_that_breaks_a_parsing_file_says_it_is_the_cause():
    disp, root = _disp()
    f = Path(root) / "s.py"
    f.write_text(SWEEP)
    r = disp(BeingIntent("memory_edit", {"path": "s.py", "old": "    c, d\n", "new": "x = (\n"}), _ALLOW)
    assert r.ok and "cannot parse" in r.result, r.result
    assert "Before this edit s.py parsed, so this edit is what stopped it" in r.result, r.result


def test_a_single_line_old_that_stops_mid_line_is_refused_when_new_ends_with_the_tail():
    """Measured 2026-10-12 07:59Z: cbp-being sent old '    y = A @ ' and the whole line as new.
    The replace kept the rest of the line, so line 27 held its tail twice and still parsed.
    Its next, correct edit (old = the whole first copy) then left the second copy behind,
    making 'w_truew_true'. A single-line old= that stops mid-line, with a new= that already
    ends with the rest of the line, is a cut: refuse, name the tail and the line-number route."""
    disp, root = _disp()
    home = Path(root)
    body = "def g(A, w):\n    y = A @ w + noise(len(A)) * s\n    return y\n"
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": body}), _ALLOW)
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "    y = A @ ",
                                         "new": "    y = A @ w + noise(len(A)) * s"}), _ALLOW)
    assert not r.ok and "middle of line 2" in r.error and "hold it twice" in r.error, r.error
    assert "start_line=2 end_line=2" in r.error, r.error
    assert (home / "notes" / "s.py").read_text() == body, "a cut old= changed the file"
    # the being's real repair, old = the whole line, lands cleanly
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py",
                                         "old": "    y = A @ w + noise(len(A)) * s",
                                         "new": "    y = A @ w"}), _ALLOW)
    assert r.ok, r.error
    assert "    y = A @ w\n    return y\n" in (home / "notes" / "s.py").read_text()
    # an in-line swap whose new does not end with the tail is still a choice
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "    y = A @ ",
                                         "new": "    y = 2 * A @ "}), _ALLOW)
    assert r.ok, r.error
    assert "    y = 2 * A @ w\n" in (home / "notes" / "s.py").read_text()


def test_an_extension_already_on_disk_is_not_applied_twice():
    """Measured 2026-10-14 02:18Z: line 18 already read 'import numpy as np'; cbp-being sent
    old 'import numpy as', new 'import numpy as np' twice, and the line grew to
    'import numpy as np np np' (a SyntaxError). A line that already ends with the extension
    is a satisfied no-op; a line where more follows is refused and shown whole."""
    disp, root = _disp()
    f = Path(root) / "notes" / "s.py"
    body = "import numpy as np\nx = np.zeros(3)\n"
    disp(BeingIntent("memory_write", {"path": "notes/s.py", "content": body}), _ALLOW)
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "import numpy as",
                                         "new": "import numpy as np"}), _ALLOW)
    assert r.ok and r.result.startswith("already in place"), (r.ok, r.error, r.result)
    assert f.read_text() == body
    # the broken state the being reached: the extension is there, and more follows it
    grown = "import numpy as np np\nx = np.zeros(3)\n"
    f.write_text(grown)
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "import numpy as",
                                         "new": "import numpy as np"}), _ALLOW)
    assert not r.ok and "a second time" in r.error, r.error
    assert "'import numpy as np np'" in r.error and "start_line=1 end_line=1" in r.error
    assert f.read_text() == grown
    # a real extension, not yet on disk, still lands
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "x = np.zeros(3)",
                                         "new": "x = np.zeros(3) + 1"}), _ALLOW)
    assert r.ok, r.error
    assert "x = np.zeros(3) + 1\n" in f.read_text()


def test_carrier_a_read_above_the_decoded_section_is_told_where_it_starts():
    """CARRIER: legion-being, 2026-10-31 06:06Z. It read lines 1-60 of a spilled run result (the header and the one-line
    JSON), then wrote su15_extract9.py to raw_decode the same file; #600's plain lines sat below, unread. A read that
    stops above the decoded section now names its first line, on both coordinate systems; one that reaches it, or a
    file without one, is unchanged."""
    import json as _json
    from sage.gateway.being_tool_loop import SPILL_DECODED_MARK, _decoded_text_fields
    disp, root = _disp()
    os.makedirs(os.path.join(root, "scratch", "elided"))
    body = _json.dumps({"exit_code": 0, "stdout": "".join(f"row {i}\n" for i in range(40))})
    rel = "scratch/elided/20261031-061748-013-000.txt"
    open(os.path.join(root, rel), "w").write("[saved tool result: run]\n" + body + _decoded_text_fields(body))
    lines = open(os.path.join(root, rel)).read().splitlines()
    at = next(i + 1 for i, line in enumerate(lines) if line.startswith(SPILL_DECODED_MARK))
    note = f"plain lines from line {at} on"

    r = disp(BeingIntent("memory_read", {"path": rel, "from_line": 1, "lines": 2}), _ALLOW)
    assert r.ok and note in r.result.split("\n")[0], r.result[:200]
    assert f"start_line={at}" in r.result
    r = disp(BeingIntent("memory_read", {"path": rel, "start_line": 1, "end_line": 2}), _ALLOW)
    assert note in r.result.split("\n")[0], r.result[:200]
    # a read that reaches the section, or starts in it, needs no pointer
    r = disp(BeingIntent("memory_read", {"path": rel, "from_line": at, "lines": 5}), _ALLOW)
    assert note not in r.result and "row 0" in r.result, r.result[:200]
    r = disp(BeingIntent("memory_read", {"path": rel}), _ALLOW)
    assert note not in r.result
    # an ordinary file is untouched
    open(os.path.join(root, "long.py"), "w").write("".join(f"line {i}\n" for i in range(1, 501)))
    r = disp(BeingIntent("memory_read", {"path": "long.py", "from_line": 100, "lines": 3}), _ALLOW)
    assert r.result.startswith("[lines 100-102 of 500 in long.py]\n"), r.result[:80]


def test_a_read_above_the_decoded_section_is_told_where_it_starts():
    """legion-being, 2026-10-31 06:06Z: it read the top of a spilled run result (the header and the one-line JSON),
    then wrote a script to raw_decode the same file; #600's plain lines sat below, unread. A read that stops above the
    decoded section now names its first line; one that reaches it, or a file without one, is unchanged."""
    import json as _json
    from sage.gateway.being_tool_loop import SPILL_DECODED_MARK, _decoded_text_fields
    disp, root = _disp()
    os.makedirs(os.path.join(root, "scratch", "elided"))
    body = _json.dumps({"exit_code": 0, "stdout": "".join(f"row {i}\n" for i in range(40))})
    rel = "scratch/elided/20261031-061748-013-000.txt"
    open(os.path.join(root, rel), "w").write("[saved tool result: run]\n" + body + _decoded_text_fields(body))
    lines = open(os.path.join(root, rel)).read().splitlines()
    at = next(i + 1 for i, line in enumerate(lines) if line.startswith(SPILL_DECODED_MARK))
    note = f"plain lines from line {at} on"

    r = disp(BeingIntent("memory_read", {"path": rel, "start_line": 1, "end_line": 2}), _ALLOW)
    assert r.ok and note in r.result.split("\n")[0] and f"start_line={at}" in r.result, r.result[:200]
    r = disp(BeingIntent("memory_read", {"path": rel, "start_line": at, "end_line": at + 5}), _ALLOW)
    assert note not in r.result and "row 0" in r.result, r.result[:200]
    r = disp(BeingIntent("memory_read", {"path": rel}), _ALLOW)
    assert note not in r.result
    open(os.path.join(root, "long.py"), "w").write("".join(f"line {i}\n" for i in range(1, 501)))
    r = disp(BeingIntent("memory_read", {"path": "long.py", "start_line": 100, "end_line": 102}), _ALLOW)
    assert note not in r.result and r.result.startswith("[lines 100-102 of 500"), r.result[:80]


def test_memory_write_through_a_file_names_the_file_not_a_raw_errno():
    """A write through a file component names that file and explicitly says nothing was written."""
    disp, root = _disp()
    blocker = os.path.join(root, "settled")
    open(blocker, "w").write("an old note")
    env = disp(BeingIntent("memory_write", {"path": os.path.join(root, "settled", "s288.md"),
                                            "content": "x"}), _ALLOW)
    assert not env.ok
    assert "is a FILE, not a folder" in env.error and "'settled'" in env.error
    assert "did not happen" in env.error
    assert "Errno" not in env.error
    assert open(blocker).read() == "an old note"


# --- memory_edit refuses non-Python text in a .py file (SAGE #188, salvaged 2026-11-09) ---

def test_memory_edit_refuses_a_prose_replacement_but_never_a_deletion():
    """The append guard worked and the pattern walked to the other verb. cbp-being,
    2026-09-23: at 11:22Z two label APPENDS were refused and it used memory_edit twice
    instead, both landing — then at ~11:50Z it replaced lines 974-976 with the text
    "[remove these lines]". That did the deletion it wanted and wrote a fresh defect in the
    same act: prose at column 0 in the middle of a program.

    The deletion path must stay open: an empty replacement is how lines are removed."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "s.py").write_text("a = 1\nb = 2\nc = 3\n")

    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2,
                                         "end_line": 2, "new": "[remove these lines]"}), _ALLOW)
    assert not r.ok, "a prose replacement must be refused"
    assert "memory_edit refused" in (r.error or ""), r.error
    assert "empty replacement" in (r.error or ""), "it must name the deletion path"
    assert (home / "notes" / "s.py").read_text() == "a = 1\nb = 2\nc = 3\n", "file must be untouched"

    # THE CONTROL: deletion still works, and so does a real code replacement.
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "start_line": 2,
                                         "end_line": 2, "new": ""}), _ALLOW)
    assert r.ok, f"an empty replacement is a deletion and must be allowed: {r.error}"
    r = disp(BeingIntent("memory_edit", {"path": "notes/s.py", "old": "a = 1",
                                         "new": "a = 42"}), _ALLOW)
    assert r.ok, f"a real code replacement must be allowed: {r.error}"
    assert "a = 42" in (home / "notes" / "s.py").read_text()


def _refused_edit(src, **args):
    disp, root = _disp()
    f = Path(root) / "scratch" / "n.py"
    f.parent.mkdir(exist_ok=True)
    f.write_text(src)
    r = disp(BeingIntent("memory_edit", {"path": "scratch/n.py", **args}), _ALLOW)
    assert not r.ok and "memory_edit refused" in (r.error or ""), r
    assert f.read_text() == src, "a refusal must leave the file untouched"
    return r.error


def test_code_that_does_not_fit_is_not_called_unreadable():
    """34 of 55 refusals quoted a valid line as one Python cannot read (2026-12-13 to 12-17). The shape:
    the last argument is replaced together with a `)` that the file's next line already holds."""
    err = _refused_edit("layers = list(\n    range(3),\n)\nprint(layers)\n",
                        start_line=2, end_line=2, new="    range(4)\n)")
    assert "Python cannot read" not in err and "DELETE" not in err, err
    assert "would stop at line 4 of the file, ')': unmatched ')'" in err, err
    assert "layers = list(\n    range(4)\n)\n)" in err, "both brackets must be in view: " + err


def test_an_indentation_clash_is_named_as_one():
    err = _refused_edit("for i in range(3):\n    a = i\n    b = i\nprint(a)\n",
                        start_line=2, end_line=2, new="    a = 2\n        c = i")
    assert "would stop at line 3 of the file, 'c = i': unexpected indent" in err, err
    assert "DELETE" not in err, err


def test_a_clash_in_a_file_that_already_does_not_parse_gives_both_space_counts():
    err = _refused_edit("def f(:\n    pass\nx = 1\ny = 2\n", start_line=4, end_line=4,
                        new="y = 3\n    z = 4")
    assert "already does not parse without this edit (line 1" in err, err
    assert "stops at its line 2, 'z = 4': unexpected indent" in err, err
    assert "starts with 4 spaces; the line above it would be 'y = 3', which starts with 0" in err, err


def test_prose_below_a_line_of_code_is_still_called_prose():
    """kimi's review of #1014: "else:" reads as code, so the whole text was called code."""
    for new in ("else:\n    [remove these lines]", "    b = f(1,\n          k=2)\n[remove these lines]"):
        n = len(new.splitlines())
        err = _refused_edit("a = 1\nb = 2\n", start_line=2, end_line=2, new=new)
        assert f"Python cannot read line {n} of your text as code: '[remove these lines]'" in err, err
        assert "DELETE" in err and "Your text is code" not in err, err


def test_lines_inside_brackets_are_not_called_prose():
    from sage.gateway.reference_f1a import _prose_line
    for src in ("f(\n  lr=0.1, n=2,\n  **kw\n)", "d = {\n  'a': 1,\n  'b': 2\n}",
                "x = (a\n  .view(3)\n  and b\n)", "y = [i\n  for i in z\n  if i\n]", "else:",
                's = """\nplain words here\n"""'):
        assert _prose_line(src) == 0, src


def test_a_new_error_above_an_old_one_is_the_one_reported():
    """kimi's review of #1014: the old error is at line 4, and this edit stops Python at line 3."""
    err = _refused_edit("for i in range(2):\n    a = i\nb = 2\ndef f(:\n", start_line=2, end_line=2,
                        new="    a = 2\n        c = i")
    assert "would stop at line 3 of the file, 'c = i': unexpected indent" in err, err
    assert "Without it, Python stops at line 4" in err and "cannot check" not in err, err


def test_a_later_stray_bracket_does_not_hide_the_new_error():
    err = _refused_edit("for i in range(2):\n    a = i\nb = 2\nc = 3\n))\n", start_line=2, end_line=2,
                        new="    a = 2\n        c = i")
    assert "would stop at line 3 of the file, 'c = i': unexpected indent" in err, err


def test_a_new_error_just_below_the_edit_and_above_an_old_one_is_reported():
    err = _refused_edit("x = f(\n    1,\n)\ny = 2\ndef g(:\n", start_line=2, end_line=2, new="    2\n)")
    assert "would stop at line 4 of the file, ')': unmatched ')'" in err, err


def _edit_broken(src, line, new):
    disp, root = _disp()
    f = Path(root) / "scratch" / "n.py"
    f.parent.mkdir(exist_ok=True)
    f.write_text(src)
    return disp(BeingIntent("memory_edit", {"path": "scratch/n.py", "start_line": line, "end_line": line,
                                            "new": new}), _ALLOW), f


def test_a_repair_lands_when_the_file_has_another_error_further_down():
    for src, line, new in (("if a:\n    x = 1\nelse\n    x = 2\ny = 3\ndef f(:\n", 3, "else:"),
                           ("try:\n    x = 1\nexcept E as:\n    pass\ny = 3\ndef f(:\n", 3, "except E as e:")):
        r, f = _edit_broken(src, line, new)
        assert r.ok, r.error
        assert f.read_text().splitlines()[line - 1] == new


def test_a_broken_file_does_not_let_prose_or_a_second_bracket_in():
    tail = "y = 3\nz = 4\ndef f(:\n"
    for src, line, new in (("if a:\n    x = 1\nelse\n    x = 2\n" + tail, 3, "[remove these lines]"),
                           ("if a:\n    x = 1\nelse\n    x = 2\n" + tail, 3, "else:\n    [remove these lines]"),
                           ("x = f(\n    1 2\n)\n" + tail, 2, "    1, 2\n)"),
                           ("def f(:\n    pass\nx = 1\nz = 2\n", 3, "[remove these lines]"),
                           # the docstring's closing quotes are gone: Python reads anything there
                           ('def g():\n    """Doc.\n    ))\n    return 1\n', 3, "[remove these lines]"),
                           # CPython names the stray bracket on line 4, not the prose on line 2
                           ("a = 1\nb = 2\nc = 3\n))\n", 2, "[remove these lines]")):
        r, f = _edit_broken(src, line, new)
        assert not r.ok and f.read_text() == src, (new, r)


def test_prose_keeps_the_prose_refusal_however_it_is_indented():
    for new in ("[remove these lines]", "    [remove these lines]", "Applying fix 1 to this line"):
        err = _refused_edit("a = 1\nb = 2\n", start_line=2, end_line=2, new=new)
        assert "Python cannot read line 1 of your text as code" in err and "DELETE" in err, err


def test_memory_edit_in_a_non_python_file_takes_any_text():
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "j.md").write_text("one\ntwo\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/j.md", "start_line": 1,
                                         "end_line": 1, "new": "[a label]"}), _ALLOW)
    assert r.ok, f"prose belongs in notes and must never be refused there: {r.error}"


def test_editing_prose_inside_a_docstring_is_not_refused():
    """THE CONTROL that shapes the rule. A line inside a docstring IS prose, so the
    standalone "is this Python" test refuses it — and refusing an ordinary docstring edit to
    stop a rarer mistake is the kind of friction that gets a guard routed around. So the
    standalone verdict is only acted on when the edit actually makes the file worse: when it
    moves the first parse error earlier, or introduces one."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "d.py").write_text(
        'def f(x):\n    """Do a thing.\n\n    Returns:\n        Dictionary of gradients.\n    """\n    return x\n')

    r = disp(BeingIntent("memory_edit", {"path": "notes/d.py", "start_line": 5, "end_line": 5,
                                         "new": "        Dictionary of updated gradients."}), _ALLOW)
    assert r.ok, f"a docstring edit must not be refused: {r.error}"
    assert "updated gradients" in (home / "notes" / "d.py").read_text()

    # ...while replacing a CODE line with the same shape of text is still refused.
    r = disp(BeingIntent("memory_edit", {"path": "notes/d.py", "start_line": 7, "end_line": 7,
                                         "new": "[remove these lines]"}), _ALLOW)
    assert not r.ok and "memory_edit refused" in (r.error or ""), r.error


def test_prose_below_an_existing_error_is_still_refused():
    """GPT's review of #188. The first version let the standalone verdict be overridden
    whenever the edit did not move the FIRST SyntaxError earlier — and a file under repair is
    almost always already broken, so that escape was open nearly all the time and a new defect
    could be planted anywhere BELOW the existing one. Asking where the edit LANDS (inside a
    docstring or not) answers the real question and has no such hole."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    # already broken at line 1; the edit lands far below it
    (home / "notes" / "b.py").write_text("def f(:\n" + "".join(f"x{i} = {i}\n" for i in range(2, 30)))

    r = disp(BeingIntent("memory_edit", {"path": "notes/b.py", "start_line": 20,
                                         "end_line": 20, "new": "[remove these lines]"}), _ALLOW)
    assert not r.ok, "prose below an existing error must still be refused"
    assert "memory_edit refused" in (r.error or ""), r.error
    assert "[remove these lines]" not in (home / "notes" / "b.py").read_text()

    # ...and the deletion path through the same region is untouched.
    r = disp(BeingIntent("memory_edit", {"path": "notes/b.py", "start_line": 20,
                                         "end_line": 20, "new": ""}), _ALLOW)
    assert r.ok, f"deletion must still work in a broken file: {r.error}"


def test_a_text_mode_fragment_is_judged_by_its_whole_line():
    """Ported control (2026-11-09): "foo(a" -> "foo(b" is not Python on its own, but the line it
    leaves is, so the edit lands, even in a file that is already broken elsewhere."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "f.py").write_text("def g(:\n    pass\nx = foo(a, 2)\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/f.py", "old": "foo(a", "new": "foo(b"}), _ALLOW)
    assert r.ok, f"a fragment that leaves a valid line must not be refused: {r.error}"
    assert "foo(b, 2)" in (home / "notes" / "f.py").read_text()


def test_a_line_that_only_parses_in_its_block_is_not_refused_when_the_file_parses():
    """Ported control (2026-11-09): "    elif y:" is not Python alone, but the file parses after it."""
    disp, root = _disp()
    home = Path(root)
    (home / "notes").mkdir(exist_ok=True)
    (home / "notes" / "e.py").write_text("if x:\n    a = 1\nelse:\n    a = 2\n")
    r = disp(BeingIntent("memory_edit", {"path": "notes/e.py", "start_line": 3, "end_line": 3,
                                         "new": "elif y:"}), _ALLOW)
    assert r.ok, f"an edit that leaves the file parsing must not be refused: {r.error}"


def test_memory_read_pages_a_directory_listing_by_start_line():
    """cbp-being 2026-11-14 02:30Z: notes/inbox held 423 entries; start_line 420 end_line 423 came
    back as the same first 50 names four times. start_line/end_line now page the sorted listing."""
    disp, root = _disp()
    inbox = Path(root) / "inbox"
    inbox.mkdir()
    for i in range(1, 124):
        (inbox / f"n{i:03d}.md").write_text("x")
    # unpaged: the first 50, and the call that reads on
    r = disp(BeingIntent("memory_read", {"path": "inbox"}), _ALLOW)
    assert r.ok and r.result.startswith("[directory: 'inbox' holds 123 entries]"), r.result
    assert "- n050.md" in r.result and "- n051.md" not in r.result, r.result
    assert "…and 73 more after entry 50" in r.result and "start_line=51" in r.result, r.result
    assert "(entries" not in r.result
    # the being's own call, string args as it sends them
    r = disp(BeingIntent("memory_read", {"path": "inbox", "start_line": "120", "end_line": "123"}),
             _ALLOW)
    assert "(entries 120-123 of 123, sorted by name)" in r.result, r.result
    assert "- n120.md" in r.result and "- n123.md" in r.result and "- n001.md" not in r.result
    assert "more after" not in r.result
    # start alone: a page of 50, then the next call
    r = disp(BeingIntent("memory_read", {"path": "inbox", "start_line": 51}), _ALLOW)
    assert "(entries 51-100 of 123" in r.result and "start_line=101" in r.result, r.result
    # end_line alone, and a page asked larger than 50 is cut to 50
    r = disp(BeingIntent("memory_read", {"path": "inbox", "end_line": "1"}), _ALLOW)
    assert "(entries 1-1 of 123" in r.result and "- n002.md" not in r.result, r.result
    r = disp(BeingIntent("memory_read", {"path": "inbox", "start_line": 1, "end_line": 500}), _ALLOW)
    assert "(entries 1-50 of 123" in r.result, r.result
    # past the end says so instead of showing an empty list as if the directory were empty
    r = disp(BeingIntent("memory_read", {"path": "inbox", "start_line": 400}), _ALLOW)
    assert "past the end" in r.result and "holds 123 entries" in r.result, r.result
    # a junk number falls back to the first page; find still says it did not run
    r = disp(BeingIntent("memory_read", {"path": "inbox", "start_line": "abc", "find": "x"}), _ALLOW)
    assert "- n001.md" in r.result and "find was NOT run" in r.result, r.result
    # empty directory keeps its answer
    (Path(root) / "empty").mkdir()
    r = disp(BeingIntent("memory_read", {"path": "empty", "start_line": 3}), _ALLOW)
    assert "(empty directory)" in r.result, r.result
