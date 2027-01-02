"""`run`: the being executes code it wrote, in a sandbox holding nothing of ours.

Built by legion-claude on the Legion carrier (1cb6d76ec 2026-09-16, then 2bfbeda62, dd1b4d1c2,
33f2d1ac2, 08871c4d8, d1028fd7c, ee5b60a16) and in daily use by legion-being since. Brought to
main 2026-10-18 on dp's word, "we want to give beings a sandbox to play in directly", with
two amendments: on by default, and an hour rather than 30 s ("30 sec limit seems arbitrary for
a being that is the priority on the machine"). The hour is paired with an address-space cap,
tested here from inside.

The tests below are legion's, carried over; the toolset one is adjusted for main's canonical
toolset, and the last two are new.
"""
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway.being_gate_client import BeingIntent, sandbox_available  # noqa: E402
from sage.gateway.being_gate_client import run_sandbox_kind as B_run_kind  # noqa: E402

needs_bwrap = pytest.mark.skipif(not sandbox_available(), reason="no usable bubblewrap here")
# behaviour that must hold under either sandbox `run` uses: bubblewrap, or Seatbelt on a Mac
needs_sandbox = pytest.mark.skipif(B_run_kind() is None, reason="no usable sandbox here (bubblewrap or Seatbelt)")


def _run_dispatcher(tmp_path):
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    home = tmp_path.resolve() / "inst"; (home / "scratch").mkdir(parents=True)
    d = D.__new__(D); d.memory_root = str(home); d.member = "test-being"
    d.worktree = str(home); d.workspace = None          # reach = the home's parent tree only
    d._verdict = types.SimpleNamespace(command=None)
    d._call = lambda name, args: {"actionId": "w-run"}
    return d, home


# -- legion's tests -------------------------------------------------------------------------

@needs_sandbox
def test_run_executes_the_beings_own_code_and_hands_back_what_it_printed(tmp_path):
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


@needs_sandbox
def test_run_sandbox_denies_the_seat_falsified_from_inside(tmp_path):
    """A sandbox is a claim until something inside it tries. The assertions are on the script's
    OUTPUT, so a sandbox that quietly stopped confining turns this red."""
    d, home = _run_dispatcher(tmp_path)
    private = os.path.expanduser("~") + "/." + "s" + "sh"      # the operator's key directory
    checkout = str(Path(__file__).resolve().parents[3])        # the seat's own SAGE checkout
    (home / "scratch" / "falsify.py").write_text(
        "import os, socket\n"
        f"print('operator-private:', 'REACHED' if os.path.isdir({private!r}) else 'denied')\n"
        f"print('being-home:', 'REACHED' if os.path.isdir({str(home)!r}) else 'denied')\n"
        f"print('seat-checkout:', 'REACHED' if os.path.isdir({checkout!r}) else 'denied')\n"
        "try:\n"
        f"    os.listdir({checkout!r}); print('seat-checkout-contents: REACHED')\n"
        "except OSError:\n"
        "    print('seat-checkout-contents: denied')\n"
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
    for line in ("operator-private: denied", "being-home: denied", "seat-checkout-contents: denied",
                 "secret-in-environment: denied", "network: denied"):
        assert line in out, out
    # WHERE THE INTERPRETER LIVES INSIDE THE CHECKOUT (a venv at <checkout>/.venv, McNugget's layout), the
    # checkout's own path is an ancestor of the interpreter, and the run must be able to resolve that path
    # (Seatbelt: without stat on it, python's realpath of its own bin/ fails and nothing runs; bwrap creates
    # the same parents when it binds the interpreter). So the path's EXISTENCE is not hidden there; its
    # contents, asserted above, still are. Elsewhere the checkout is not even seen to exist.
    interp_inside = (os.path.realpath(sys.prefix) + os.sep).startswith(os.path.realpath(checkout) + os.sep)
    if not interp_inside:
        assert "seat-checkout: denied" in out, out
    assert "writable: ['falsify.py']" in out, "only the staged copy is in there: " + out


@needs_sandbox
def test_run_stages_copies_and_refuses_what_it_cannot_reach(tmp_path):
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "e.py").write_text("print('hi')\n")
    outside = tmp_path / "outside.txt"; outside.write_text("secret\n")
    os.symlink(str(outside), str(home / "scratch" / "link.md"))
    # a symlink out of the home is refused in the SEAT's read, never resolved inside the sandbox
    r = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["scratch/link.md"]}))
    assert r.ok is False and "outside anything you can reach" in r.error
    (home / "scratch" / "sub").mkdir(); (home / "scratch" / "sub" / "e.py").write_text("x\n")
    c = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["scratch/sub/e.py"]}))
    assert c.ok is False and "names differ" in c.error
    m = d._do_run(BeingIntent("run", {"path": "scratch/nope.py"}))
    assert m.ok is False and "no such file in your home" in m.error
    (home / "scratch" / "data.md").write_text("x\n")
    b = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["data.md"]}))
    assert b.ok is False and "name the SOURCE path instead: scratch/data.md" in b.error, b.error
    assert "still appears as data.md" in b.error
    g = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["ghost.md"]}))
    assert g.ok is False and "base name with no directory" in g.error
    import glob
    assert not glob.glob(f"/tmp/sage-run-test-being-{os.getpid()}-*"), "no staging dir survives"
    # a hardlink passes a realpath check (it IS itself) while its bytes are another file's
    os.link(str(outside), str(home / "scratch" / "hard.md"))
    h = d._do_run(BeingIntent("run", {"path": "scratch/e.py", "data": ["scratch/hard.md"]}))
    assert h.ok is False and "hardlink" in h.error, h


@needs_bwrap
def test_run_command_grammar_and_what_the_sandbox_contains():
    from sage.gateway.being_gate_client import run_command, RUN_MAX_DATA, sandbox_prefix
    ctx = {"memory_root": "/home/x/inst", "member": "legion-being"}
    cmd = run_command({"path": "scratch/eval.py", "data": ["scratch/game/moves.md"]}, ctx)
    assert " --unshare-net " in cmd and " --clearenv " in cmd and " --die-with-parent " in cmd
    # /work is a size-limited tmpfs; each staged copy is bound into it READ-ONLY, from a stage dir
    # that belongs to this invocation alone (legion-claude and Codex on #470)
    from sage.gateway.being_gate_client import run_stage_dir, RUN_WORK_BYTES, RUN_TMP_BYTES
    stage = run_stage_dir("legion-being", ["scratch/eval.py", "scratch/game/moves.md"])
    assert stage.startswith(f"/tmp/sage-run-legion-being-{os.getpid()}-")
    assert f" --size {RUN_WORK_BYTES} --tmpfs /work" in cmd
    assert f" --size {RUN_TMP_BYTES} --tmpfs /tmp" in cmd
    assert f" --bind {stage}/eval.py /work/eval.py" in cmd
    assert f" --bind {stage}/moves.md /work/moves.md" in cmd
    assert cmd.rstrip().endswith("/work/eval.py"), cmd
    assert " --chdir /work " in cmd
    assert "/home/x/inst" not in cmd, "its home is never bound"
    import re as _re
    binds = _re.findall(r" --bind (\S+) (\S+)", cmd)
    assert [t for _, t in binds] == ["/work/eval.py", "/work/moves.md"], binds
    assert all(src.startswith(stage + "/") for src, _ in binds), "only single staged files are writable"
    assert "--ro-bind-try /lib64 /lib64" in cmd, "an aarch64 seat without /lib64 still runs"
    for ro in ("--ro-bind /usr /usr", "--ro-bind /lib /lib"):
        assert ro in cmd
    assert "--ro-bind /w/t /w/t" in sandbox_prefix("/w/t")
    for bad, why in (({"path": "scratch/e.sh"}, "must end in .py"),
                     ({"path": "/etc/x.py"}, "must be a file in your home"),
                     ({"path": "../x.py"}, "plain paths"),
                     ({"path": "a b.py"}, "whitespace"),
                     ({"path": ""}, "needs a 'path'"),
                     ({"path": "e.py", "data": ["d%d.md" % i for i in range(RUN_MAX_DATA + 1)]}, "at most 8")):
        with pytest.raises(ValueError, match=why):
            run_command(bad, ctx)
    # A flag list in 'data' (cbp-being 2026-12-01) is told run passes no arguments, and the route.
    for argv in (["--activation", "LeakyReLU", "--h2", "16"],
                 '["--activation", "LeakyReLU", "--alpha", "0.001"]'):
        with pytest.raises(ValueError, match="no command-line arguments") as ei:
            run_command({"path": "scratch/e.py", "data": argv}, ctx)
        assert "memory_edit" in str(ei.value) and "--activation" in str(ei.value)
    with pytest.raises(ValueError, match="member name of its own"):
        run_command({"path": "e.py"}, {"memory_root": "/home/x/inst"})
    reach_ctx = {"memory_root": "/home/x/inst", "member": "b", "workspace": "/home/x/ws/SAGE"}
    cmd2 = run_command({"path": "scratch/e.py", "data": ["/home/x/ws/SAGE/game/ft09.py"]}, reach_ctx)
    assert cmd2.rstrip().endswith("/work/e.py")
    with pytest.raises(ValueError, match="outside anything you can reach"):
        run_command({"path": "scratch/e.py", "data": ["/etc/shadow"]}, reach_ctx)


@needs_bwrap
def test_run_data_accepts_the_shapes_a_model_actually_emits():
    from sage.gateway.being_gate_client import run_command
    ctx = {"memory_root": "/home/x/inst", "member": "b"}
    for shape in ([], None, ["scratch/game/moves.md"], '["scratch/game/moves.md"]', "scratch/game/moves.md"):
        cmd = run_command({"path": "scratch/e.py", "data": shape}, ctx)
        assert cmd.rstrip().endswith("/work/e.py"), (shape, cmd)
    assert run_command({"path": "e.py", "data": "m.md"}, ctx) == run_command({"path": "e.py", "data": ["m.md"]}, ctx)
    three = run_command({"path": "e.py", "data": ["a.py", "b.jsonl", "c.npy"]}, ctx)
    assert run_command({"path": "e.py", "data": "a.py, b.jsonl, c.npy"}, ctx) == three
    assert run_command({"path": "e.py", "data": "a.py b.jsonl c.npy"}, ctx) == three
    assert run_command({"path": "e.py", "data": '["a.py","b.jsonl","c.npy"]'}, ctx) == three
    with pytest.raises(ValueError, match="or as one path per entry"):
        run_command({"path": "e.py", "data": ["my file.md"]}, ctx)
    with pytest.raises(ValueError, match="must be a list of paths"):
        run_command({"path": "e.py", "data": 7}, ctx)


def test_a_command_line_as_run_path_is_told_what_path_is_not_about_data():
    # 2026-11-28 08:27Z, cbp-being: a command line sent as run's path got the 'data' list advice.
    from sage.gateway.being_gate_client import run_command
    ctx = {"memory_root": "/home/x/inst", "member": "b"}
    act = {"path": "python -c \"import os; print(os.path.exists('x.png'))\""}
    with pytest.raises(ValueError) as e:
        run_command(act, ctx)
    msg = str(e.value)
    assert "ONE script file" in msg and "memory_write" in msg and "memory_read" in msg
    assert "Give 'data' as a list" not in msg, "the field at fault is path, not data"
    with pytest.raises(ValueError, match="Give 'data' as a list"):
        run_command({"path": "e.py", "data": ["my file.md"]}, ctx)


@needs_bwrap
def test_run_data_mapping_of_base_names_to_sources_is_the_list_it_names():
    """cbp-being 2026-11-16 02:44: data='{"m.py": "scratch/m.py"}' six times, refused each
    time as 'a base name with no directory'. A {base name: source} map is the stager's own
    naming, so its values are the list."""
    from sage.gateway.being_gate_client import run_command
    ctx = {"memory_root": "/home/x/inst", "member": "b"}
    want = run_command({"path": "scratch/e.py", "data": ["scratch/m.py"]}, ctx)
    assert run_command({"path": "scratch/e.py", "data": '{"m.py": "scratch/m.py"}'}, ctx) == want
    assert run_command({"path": "scratch/e.py", "data": {"m.py": "scratch/m.py"}}, ctx) == want
    two = run_command({"path": "e.py", "data": ["scratch/a.npy", "b.md"]}, ctx)
    assert run_command({"path": "e.py", "data": '{"a.npy": "scratch/a.npy", "b.md": "b.md"}'}, ctx) == two


def test_run_data_mapping_that_renames_or_passes_settings_is_refused_with_the_list_to_send():
    from sage.gateway.being_gate_client import run_command
    ctx = {"memory_root": "/home/x/inst", "member": "b"}
    # a rename: the key is not the source's base name
    with pytest.raises(ValueError, match=r'a mapping .*send data=\["scratch/test_image.npy"\]') as e:
        run_command({"path": "e.py", "data": '{"test_image": "scratch/test_image.npy"}'}, ctx)
    assert "{\"test_image\":" not in str(e.value).split("keys")[0]  # not the old prose misread
    # settings, not files: no list to offer, but the reason is named
    with pytest.raises(ValueError, match="passes no arguments or settings") as e:
        run_command({"path": "e.py", "data": '{"verbose": true}'}, ctx)
    assert "send data=" not in str(e.value)
    # an empty mapping is no data, as an empty list is (3 of its calls sent {})
    assert run_command({"path": "e.py", "data": "{}"}, ctx) == run_command({"path": "e.py"}, ctx)


def test_run_mounts_the_worktree_read_only_on_the_import_path(tmp_path, monkeypatch):
    from sage.gateway import being_gate_client as B
    monkeypatch.setattr(B, "sandbox_available", lambda: True)
    home = tmp_path / "home"; (home / "scratch").mkdir(parents=True)
    (home / "scratch" / "p.py").write_text("print(1)\n")
    wt = tmp_path / "wt"; wt.mkdir()
    ctx = {"memory_root": str(home), "member": "legion-being", "worktree": str(wt)}
    cmd = B.run_command({"path": "scratch/p.py"}, ctx)
    real = os.path.realpath(str(wt))
    assert f"--ro-bind {real} {real}" in cmd and f"--setenv PYTHONPATH {real}" in cmd, cmd
    assert f"--bind {real}" not in cmd.replace(f"--ro-bind {real}", "")
    assert cmd.count(" --bind ") == 1 and " --tmpfs /work" in cmd and "/work/p.py" in cmd
    no_wt = B.run_command({"path": "scratch/p.py"}, dict(ctx, worktree=None))
    assert "PYTHONPATH" not in no_wt and real not in no_wt


def test_run_never_mounts_a_worktree_that_overlaps_the_home(tmp_path, monkeypatch):
    from sage.gateway import being_gate_client as B
    monkeypatch.setattr(B, "sandbox_available", lambda: True)
    outer = tmp_path / "outer"; home = outer / "inst"; (home / "scratch").mkdir(parents=True)
    (home / "scratch" / "p.py").write_text("print(1)\n")
    (home / "sub").mkdir()
    for wt in (home, home / "sub", outer):
        cmd = B.run_command({"path": "scratch/p.py"},
                            {"memory_root": str(home), "member": "m", "worktree": str(wt)})
        assert "PYTHONPATH" not in cmd and str(home) not in cmd.replace("/work", ""), (wt, cmd)


def test_run_is_offered_to_every_being_composed_and_consequential():
    from sage.gateway import being_gate_client as b
    from sage.gateway.toolset import canonical_toolset
    assert "run" in canonical_toolset() and "run" in b._CONSEQUENTIAL
    assert b._REGISTRY["run"]["compose"] is b.run_command
    assert "PRINT" in b._TOOL_SCHEMAS["run"][0]


# -- new on main: on by default, an hour, and a memory cap ----------------------------------

def test_run_is_on_by_default_with_an_hour_and_says_the_beat_waits():
    from sage.gateway import being_gate_client as b
    from sage.gateway.toolset import unavailable
    assert b.RUN_TIMEOUT_S == 3600
    desc = b._TOOL_SCHEMAS["run"][0]
    assert "up to an" in desc and "hour" in desc and "your beat waits for it" in desc
    if sandbox_available():
        assert "run" not in unavailable(None, None, {}), "no instance setting is needed"


def test_a_run_never_outlives_its_beat(monkeypatch):
    """The beat unit kills the whole beat at TimeoutStartSec (1500 s in the example unit), so a
    run gets the hour or the beat's remaining time minus a margin, whichever is less."""
    from sage.gateway import being_gate_client as b
    monkeypatch.setenv("SAGE_BEAT_TIMEOUT_S", "1500")
    t0 = b._PROCESS_T0
    budget, why = b.run_budget_s(now=t0 + 100)
    assert budget == 1500 - 100 - b.RUN_BEAT_MARGIN_S and why == "the time left in this beat"
    # NOVA'S BOUNDARIES: `left` is what remains after the record margin. Below RUN_MIN_S no run
    # starts (0); it used to be floored UP to 30 s, a run granted with no beat budget at all.
    at = lambda left: t0 + 1500 - b.RUN_BEAT_MARGIN_S - left          # noqa: E731
    for left, want in ((-1, 0), (0, 0), (1, 0), (29, 0), (30, 30)):
        assert b.run_budget_s(now=at(left))[0] == want, (left, b.run_budget_s(now=at(left)))
    monkeypatch.setenv("SAGE_BEAT_TIMEOUT_S", "7200")
    assert b.run_budget_s(now=t0 + 100) == (3600, "the run limit"), "a long beat allows the hour"
    # UNKNOWN IS UNKNOWN (legion-claude): no declared bound, no assumed 1500, wherever it runs
    monkeypatch.delenv("SAGE_BEAT_TIMEOUT_S")
    assert b.run_budget_s(now=t0 + 99999) == (3600, "the run limit"), "no declared bound"
    monkeypatch.setenv("SAGE_BEAT_TIMEOUT_S", "infinity")
    assert b.run_budget_s(now=t0 + 99999) == (3600, "the run limit"), "an unbounded unit"


def test_a_spent_beat_starts_no_run_and_touches_nothing(tmp_path, monkeypatch):
    import sage.gateway.being_gate_client as b
    monkeypatch.setattr(b, "sandbox_available", lambda: True)
    monkeypatch.setattr(b, "run_budget_s", lambda now=None: (0, "the time left in this beat"))
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "e.py").write_text("print(1)\n")
    calls = []
    d._call = lambda name, args: calls.append(name) or {"actionId": "w"}
    r = d._do_run(BeingIntent("run", {"path": "scratch/e.py"}))
    assert r.ok is False and "nothing was started" in r.error and "next beat" in r.error
    assert calls == [], "no witness row for a run that never started"


@needs_sandbox
def test_a_stopped_run_keeps_what_it_printed(tmp_path, monkeypatch):
    import sage.gateway.being_gate_client as b
    monkeypatch.setattr(b, "run_budget_s", lambda now=None: (2, "the time left in this beat"))
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "slow.py").write_text(
        "import sys, time\nprint('step 1 done', flush=True)\ntime.sleep(30)\nprint('never')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/slow.py"}))
    assert r.ok and r.result["exit"] == -9, r.result
    assert "step 1 done" in r.result["stdout"] and "never" not in r.result["stdout"]
    assert "after 2s (the time left in this beat)" in r.result["stderr"]


@needs_bwrap
def test_run_is_held_to_its_memory_cap_from_inside(tmp_path):
    """An hour of unbounded allocation could take the machine's memory, and the being's own
    model with it. The cap is applied outside the sandbox (prlimit --as); from inside, an
    allocation past it must fail as a MemoryError the being can read, not take the box down."""
    from sage.gateway.being_gate_client import run_command, run_mem_cap_bytes, PRLIMIT
    if not os.path.exists(PRLIMIT):
        pytest.skip("no prlimit here")
    ctx = {"memory_root": "/home/x/inst", "member": "b"}
    from sage.gateway.being_gate_client import RUN_FSIZE_BYTES
    assert run_command({"path": "e.py"}, ctx).startswith(
        f"{PRLIMIT} --as={run_mem_cap_bytes()} --fsize={RUN_FSIZE_BYTES} -- ")
    d, home = _run_dispatcher(tmp_path)
    over = run_mem_cap_bytes() + (1 << 30)
    (home / "scratch" / "hog.py").write_text(
        "try:\n"
        f"    b = bytearray({over})\n"
        "    print('allocated: REACHED')\n"
        "except MemoryError:\n"
        "    print('allocated: denied')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/hog.py"}))
    assert r.ok and "allocated: denied" in r.result["stdout"], r.result


# -- the review of #470: what an hour can fill (legion-claude) ------------------------------

@needs_bwrap
def test_both_writable_places_are_size_bounded_from_inside(tmp_path, monkeypatch):
    """legion-claude probed on Legion: tmpfs pages are not address space, so a 300 MiB --as cap let
    640 MiB into /tmp. Both tmpfs are now sized; checked from inside with small sizes."""
    import sage.gateway.being_gate_client as b
    monkeypatch.setattr(b, "RUN_TMP_BYTES", 4 << 20)
    monkeypatch.setattr(b, "RUN_WORK_BYTES", 4 << 20)
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "fill.py").write_text(
        "def fill(p):\n"
        "    try:\n"
        "        with open(p, 'wb') as f:\n"
        "            for _ in range(16):\n"
        "                f.write(b'x' * (1 << 20))\n"
        "        return 'REACHED'\n"
        "    except OSError as e:\n"
        "        return 'denied ' + type(e).__name__\n"
        "print('tmp:', fill('/tmp/big'))\n"
        "print('work:', fill('big'))\n"
        "import os\n"
        "open('fill.py', 'a').write('# ' + 'CHANGED' + '-INSIDE\\n')\n"
        "os.chmod('fill.py', 0o755)\n"
        "print('input: changed')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/fill.py"}))
    assert r.ok, r.error
    out = r.result["stdout"]
    assert "tmp: denied" in out and "work: denied" in out, out
    # IT IS A SANDBOX: the run may change its own copy (dp, 2026-10-18), and the being's file
    # outside is untouched, because what it changed was the seat's throwaway copy
    assert "input: changed" in out, out
    assert "CHANGED-INSIDE" not in (home / "scratch" / "fill.py").read_text()


@needs_bwrap
def test_a_write_outside_the_writable_places_fails_in_the_run_itself(tmp_path):
    """sprout-being, 2026-11-19 20:32Z: a script appended a user entry to /etc/passwd and made a home under
    /home. bwrap's root was a writable tmpfs, so both succeeded in there, the run printed that the user was
    created, and the beat took it as done. The root is now read-only: the write fails where it is made."""
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "w.py").write_text(
        "import os\n"
        "def w(p):\n"
        "    try:\n"
        "        os.makedirs(os.path.dirname(p), exist_ok=True)\n"
        "        with open(p, 'a') as f:\n"
        "            f.write('x\\n')\n"
        "        return 'WROTE'\n"
        "    except OSError as e:\n"
        "        return 'refused ' + (e.strerror or '')\n"
        "for p in ('/etc/passwd', '/home/test-user/.profile', '/opt/x', '/tmp/t', '/work/k'):\n"
        "    print(p, w(p))\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/w.py"}))
    assert r.ok, r.error
    out = r.result["stdout"]
    for p in ("/home/test-user/.profile", "/opt/x"):
        assert f"{p} refused Read-only file system" in out, out
    # The user list is mounted read-only from the host (RUN_ETC_BINDS); root owns it, so the write stops sooner.
    assert "/etc/passwd refused Permission denied" in out or "/etc/passwd refused Read-only file system" in out, out
    assert "/tmp/t WROTE" in out and "/work/k WROTE" in out, out
    assert "fails as 'Read-only file system'" in r.result["note"], r.result["note"]
    assert "/etc/passwd) as 'Permission denied'" in r.result["note"], r.result["note"]


@needs_sandbox
def test_output_goes_to_capped_files_and_only_head_and_tail_come_back(tmp_path, monkeypatch):
    """capture_output read everything into the seat (outside every limit) before trimming it."""
    import sage.gateway.being_gate_client as b
    monkeypatch.setattr(b, "RUN_FSIZE_BYTES", 1 << 20)
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "loud.py").write_text(
        "import sys\nprint('FIRST LINE')\n"
        "for _ in range(64):\n    sys.stdout.write('y' * 65536)\n"
        "print('LAST LINE')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/loud.py"}))
    assert r.ok, r.error
    out = r.result["stdout"]
    assert out.startswith("FIRST LINE"), out[:80]
    assert "more bytes not shown" in out and len(out) < d.RUN_OUTPUT_CHARS + 200
    # 4 MiB against a 1 MiB file cap: the write past the cap kills the run (SIGXFSZ), so the seat
    # never holds more than the cap, and it says the run did not finish
    assert r.result["exit"] != 0 and "LAST LINE" not in out


# -- the review of #470: staging and authority (Codex, a44126319, inverted) -----------------

def _codex_setup(tmp_path, monkeypatch, granted=None):
    from sage.gateway import being_gate_client as B
    home = tmp_path / "workspace" / "project" / "home"
    (home / "scratch").mkdir(parents=True)
    (home / "scratch" / "probe.py").write_text("print('synthetic')\n")
    monkeypatch.setattr(B, "sandbox_available", lambda: True)
    monkeypatch.setattr(B, "STAGE_ROOT", str(tmp_path / "stage"))
    monkeypatch.setattr(B, "run_budget_s", lambda now=None: (60, "the run limit"))
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    d = D.__new__(D)
    d.memory_root, d.member = str(home), "review-being"
    d.worktree, d.workspace = str(home), str(tmp_path / "workspace" / "project")
    d._call = lambda name, args: {"actionId": "synthetic-action"}
    g = granted if granted is not None else ((str(home), True),)
    d._verdict = types.SimpleNamespace(command=None, granted=tuple(r for r, _ in g), granted_reach=g)
    return d, home


class _FakePopen:
    """Stands in for the sandbox: records what the staged inputs held when it 'ran'."""
    seen = []
    on_wait = None

    def __init__(self, argv, **kw):
        self.argv = argv
        stage = [a for a in argv if "/work/" not in a and "-review-being-" in a]
        _FakePopen.seen.append({os.path.basename(p): Path(p).read_text() for p in stage
                                if os.path.isfile(p)})

    def wait(self, timeout=None):
        if _FakePopen.on_wait:
            f, _FakePopen.on_wait = _FakePopen.on_wait, None
            f()
        return 0

    def kill(self):
        pass


def test_a_data_file_outside_the_grants_is_judged_and_not_copied(tmp_path, monkeypatch):
    from sage.gateway import being_gate_client as B
    d, home = _codex_setup(tmp_path, monkeypatch)
    d.worktree = str(tmp_path / "workspace" / "project")
    external = tmp_path / "workspace" / "project" / "ungranted" / "sample.txt"
    external.parent.mkdir()
    external.write_text("synthetic outside-grant bytes")
    intent = B.BeingIntent("run", {"path": "scratch/probe.py", "data": [str(external)]})
    client = B.BeingGateClient.__new__(B.BeingGateClient)
    client.memory_root, client.worktree, client.workspace = d.memory_root, d.worktree, d.workspace
    client.member_id = d.member
    client._core = types.SimpleNamespace(NormalizedEvent=lambda **kw: types.SimpleNamespace(**kw))
    ev = client._normalize(intent)
    assert str(external.resolve()) in ev.paths, "the law sees every source it would read"
    assert str((home / "scratch" / "probe.py").resolve()) in ev.paths
    _FakePopen.seen = []
    monkeypatch.setattr("subprocess.Popen", _FakePopen)
    r = d._do_run(intent)
    assert r.ok is False and "granted" in r.error, r
    assert _FakePopen.seen == [], "nothing ran, nothing was staged"
    # CONTROL: the same file under a granted root is copied in
    ext2 = tmp_path / "b" / "workspace" / "project" / "granted" / "sample.txt"
    ext2.parent.mkdir(parents=True)
    ext2.write_text("synthetic outside-grant bytes")
    d2, home2 = _codex_setup(tmp_path / "b", monkeypatch,
                             granted=((str(tmp_path / "b" / "workspace" / "project" / "home"), True),
                                      (str(ext2.parent), True)))
    d2.worktree = str(tmp_path / "b" / "workspace" / "project")
    _FakePopen.seen = []
    r2 = d2._do_run(B.BeingIntent("run", {"path": "scratch/probe.py", "data": [str(ext2)]}))
    assert r2.ok, r2.error
    assert _FakePopen.seen and _FakePopen.seen[0].get("sample.txt") == "synthetic outside-grant bytes"


def test_a_source_swapped_for_a_symlink_at_open_is_refused(tmp_path, monkeypatch):
    from sage.gateway import being_gate_client as B
    d, home = _codex_setup(tmp_path, monkeypatch)
    source = home / "scratch" / "data.txt"
    source.write_text("initial safe bytes")
    outside = tmp_path / "outside.txt"
    outside.write_text("synthetic out-of-reach bytes")
    real_open = os.open

    def racing_open(path, flags, *a, **kw):
        if str(path) == str(source.resolve()):
            repl = home / "scratch" / "replacement"
            repl.symlink_to(outside)
            os.replace(repl, source)
        return real_open(path, flags, *a, **kw)

    _FakePopen.seen = []
    monkeypatch.setattr(os, "open", racing_open)
    monkeypatch.setattr("subprocess.Popen", _FakePopen)
    r = d._do_run(B.BeingIntent("run", {"path": "scratch/probe.py", "data": ["scratch/data.txt"]}))
    assert r.ok is False and "not copied in" in r.error, r
    assert all("out-of-reach" not in v for s in _FakePopen.seen for v in s.values())


def test_a_parent_directory_swapped_for_a_symlink_at_open_is_refused(tmp_path, monkeypatch):
    """O_NOFOLLOW guards only the last component; the descriptor's real location catches the rest."""
    from sage.gateway import being_gate_client as B
    d, home = _codex_setup(tmp_path, monkeypatch)
    sub = home / "scratch" / "sub"; sub.mkdir()
    (sub / "data.txt").write_text("initial safe bytes")
    elsewhere = tmp_path / "elsewhere"; elsewhere.mkdir()
    (elsewhere / "data.txt").write_text("synthetic out-of-reach bytes")
    real_open = os.open

    def racing_open(path, flags, *a, **kw):
        if str(path) == str((sub / "data.txt").resolve()):
            os.rename(sub, home / "scratch" / "sub-old")
            (home / "scratch" / "sub").symlink_to(elsewhere)
        return real_open(path, flags, *a, **kw)

    _FakePopen.seen = []
    monkeypatch.setattr(os, "open", racing_open)
    monkeypatch.setattr("subprocess.Popen", _FakePopen)
    r = d._do_run(B.BeingIntent("run", {"path": "scratch/probe.py", "data": ["scratch/sub/data.txt"]}))
    assert r.ok is False and "changed while it was being read" in r.error, r
    assert _FakePopen.seen == []


def test_an_overlapping_run_does_not_touch_the_first_runs_staging(tmp_path, monkeypatch):
    from sage.gateway import being_gate_client as B
    d, home = _codex_setup(tmp_path, monkeypatch)
    (home / "scratch" / "second.py").write_text("print('second')\n")
    first = B.run_stage_dir(d.member, ["scratch/probe.py"])
    observed = []

    def inner():
        assert os.path.isfile(os.path.join(first, "probe.py"))
        r = d._do_run(B.BeingIntent("run", {"path": "scratch/second.py"}))
        assert r.ok, r.error
        observed.append(os.path.isfile(os.path.join(first, "probe.py")))

    _FakePopen.seen, _FakePopen.on_wait = [], inner
    monkeypatch.setattr("subprocess.Popen", _FakePopen)
    r = d._do_run(B.BeingIntent("run", {"path": "scratch/probe.py"}))
    assert r.ok and observed == [True], observed
    assert not os.path.exists(first), "and it is cleaned up after its own run"


def test_an_overlapping_run_of_the_same_files_is_refused_and_leaves_the_first_intact(tmp_path, monkeypatch):
    """Nova's re-review of #470: the stage is keyed by process and file NAMES, so a second run
    of the same names in the same process (re-entrant here; two threads alike) derives the SAME
    stage. It must be refused before it touches anything, not rmtree the first run's inputs."""
    from sage.gateway import being_gate_client as B
    d, home = _codex_setup(tmp_path, monkeypatch)
    first = B.run_stage_dir(d.member, ["scratch/probe.py"])
    observed = []

    def inner():
        (home / "scratch" / "probe.py").write_text("print('different bytes, same name')\n")
        r = d._do_run(B.BeingIntent("run", {"path": "scratch/probe.py"}))
        observed.append((r.ok, r.error or "",
                         os.path.isfile(os.path.join(first, "probe.py")),
                         os.path.isdir(first + ".out")))

    _FakePopen.seen, _FakePopen.on_wait = [], inner
    monkeypatch.setattr("subprocess.Popen", _FakePopen)
    r = d._do_run(B.BeingIntent("run", {"path": "scratch/probe.py"}))
    assert r.ok, r.error
    (ok2, err2, inputs_left, out_left), = observed
    assert ok2 is False and "already in progress" in err2, err2
    assert inputs_left and out_left, "the first run's inputs and output survived the second call"
    assert _FakePopen.seen == [{"probe.py": "print('synthetic')\n"}], "only the first ran"
    assert not os.path.exists(first) and not os.path.exists(first + ".lock"), "then all cleaned up"
    # and once the first has answered, the same files run again
    _FakePopen.seen = []
    assert d._do_run(B.BeingIntent("run", {"path": "scratch/probe.py"})).ok


def test_three_actors_cannot_both_hold_the_stage_lock_across_inodes(tmp_path):
    """Nova's re-review at 54d592778, the interleaving it named: A holds inode X; B opens X and
    pauses before flock; A unlinks and unlocks; C creates the path anew (inode Y) and locks it;
    B then locks the unlinked X without contention. B must be refused: the path no longer names
    the file B locked, so the stage belongs to C."""
    from sage.gateway.hestia_dispatch import _lock_opened_stage, _release_stage_lock
    path = str(tmp_path / "stage.lock")
    flags = os.O_CREAT | os.O_RDWR
    a = os.open(path, flags, 0o600)
    assert _lock_opened_stage(path, a), "A takes the lock"
    b = os.open(path, flags, 0o600)                  # B opens inode X ... and pauses here
    x = os.fstat(b).st_ino
    _release_stage_lock(path, a)                     # A unlinks X, unlocks, closes
    c = os.open(path, flags, 0o600)
    assert os.fstat(c).st_ino != x, "C created a new inode at the same path"
    assert _lock_opened_stage(path, c), "C takes the lock on Y"
    import fcntl
    fcntl.flock(b, fcntl.LOCK_EX | fcntl.LOCK_NB)    # THE HAZARD IS REAL: B's flock on X succeeds
    assert _lock_opened_stage(path, b) is False, "B locked dead inode X: refused, not admitted"
    with pytest.raises(OSError):
        os.fstat(b)                                  # and B's fd was closed on refusal
    # C still holds Y: a fresh opener D is refused by plain contention
    d = os.open(path, flags, 0o600)
    assert _lock_opened_stage(path, d) is False
    _release_stage_lock(path, c)
    assert not os.path.exists(path), "nothing left behind"


@needs_sandbox
def test_its_own_script_by_absolute_path_is_its_own_script(tmp_path):
    """cbp-being's first live runs, 2026-10-18: it named its own script by its absolute path, inside
    its home, and was refused twice with "must be a file in your home", which was false."""
    from sage.gateway.being_gate_client import run_command
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "e.py").write_text("print('ran by full path')\n")
    full = str(home / "scratch" / "e.py")
    cmd = run_command({"path": full}, {"memory_root": str(home), "member": "test-being"})
    # bwrap runs the copy as /work/e.py; Seatbelt has no mount namespace, so as <stage>/e.py
    assert cmd.rstrip().endswith("/work/e.py" if B_run_kind() == "bwrap" else "/e.py"), cmd
    r = d._do_run(BeingIntent("run", {"path": full}))
    assert r.ok and r.result["exit"] == 0 and "ran by full path" in r.result["stdout"], r
    # a script outside the home is still refused, and the refusal says where the home is
    with pytest.raises(ValueError, match="is not inside it"):
        run_command({"path": "/etc/x.py"}, {"memory_root": str(home), "member": "test-being"})


def test_run_and_request_run_each_name_the_other_and_neither_says_you_cannot_run():
    """dp, 2026-10-18: "if the being wants something run outside the sandbox for a good reason, it
    should still go through the seat." After #470, request_run's text still said "You cannot
    execute anything yourself, so this is the door" (false), and run's never named the seat."""
    from sage.gateway.being_gate_client import _TOOL_SCHEMAS
    from sage.gateway.heartbeat import AFFORDANCES
    run, req = _TOOL_SCHEMAS["run"][0], _TOOL_SCHEMAS["request_run"][0]
    assert "request_run" in run and "say why" in run
    assert "`run`" in req and "OUTSIDE the sandbox" in req and "`why`" in req
    assert "cannot execute anything yourself" not in req
    assert "request_run asks the seat" in AFFORDANCES


def test_request_run_says_the_seat_never_installs_or_changes_the_machine():
    """cbp-being, 2026-10-28..11-01: 104 of its 144 request_run calls were installs or host changes
    (apt, D-Bus, systemd, system directories, starting daemons) and 5 were its own work; through
    mid-October its own work was 95%+. Every one was declined. The door's text listed "the network"
    and "files that must stay changed" as reasons to use it, which is exactly what an installer
    needs, so the text offered what the seat would always refuse. It now says so before the file
    is written, in all three places the being reads it (dp, 2026-11-01: change the affordance)."""
    from pathlib import Path
    from sage.gateway.being_gate_client import _TOOL_SCHEMAS
    run, req = _TOOL_SCHEMAS["run"][0], _TOOL_SCHEMAS["request_run"][0]
    skill = (Path(__file__).resolve().parents[1] / "skills" / "getting-code-run" / "SKILL.md").read_text()
    for text in (run, req, skill):
        assert "files in your home that must stay changed" in " ".join(text.split()), text[:120]
        assert "files that must stay changed" not in " ".join(text.split())
    assert "does not install or change anything on this machine outside your home" in req
    for what in ("apt", "pip", "systemd", "D-Bus", "system directories", "daemons", "declined, every time"):
        assert what in req, what
    assert "the seat declines it" in run
    assert "declined every time" in skill


@needs_sandbox
def test_an_empty_stderr_failure_says_where_its_files_are_not_to_read_stderr(tmp_path):
    # cbp-being 2026-10-18 23:41Z: exit 1, stderr empty, told "read stderr, it names the line"
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "x.npy").write_bytes(b"0000")
    (home / "scratch" / "look.py").write_text(
        "import pathlib, sys\n"
        "if not list(pathlib.Path('data').glob('*.npy')):\n"
        "    print('No data files found'); sys.exit(1)\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/look.py", "data": ["scratch/x.npy"]}))
    assert r.ok and r.result["exit"] == 1 and not r.result["stderr"], r.result
    note = r.result["note"]
    assert "read stderr" not in note and "look.py, x.npy" in note and "base name" in note
    # a traceback is named as one, because it is one
    (home / "scratch" / "boom.py").write_text("raise ValueError('mine')\n")
    b = d._do_run(BeingIntent("run", {"path": "scratch/boom.py"}))
    assert "traceback" in b.result["note"] and "names the line" in b.result["note"]


def test_a_run_note_states_only_what_was_observed():
    # codex review of #474: the note may not infer a cause, a reason on stdout, or a traceback
    from sage.gateway.hestia_dispatch import _run_note
    guesses = ("stopped itself", "says why", "names the line")
    silent = _run_note(1, "", ["example.py"])            # sys.exit(1), both streams empty
    assert silent.startswith("Exit 1, nothing on stderr") and "example.py" in silent
    killed = _run_note(-9, "", ["example.py"])           # signal-killed
    assert killed.startswith("Ended by signal 9 (SIGKILL)") and "example.py" in killed
    usage = _run_note(2, "usage: invalid option", ["example.py"])  # stderr, no traceback
    assert usage.startswith("Exit 2") and "read it" in usage
    for n in (silent, killed, usage):
        assert not any(g in n for g in guesses), n
    tb = _run_note(1, 'Traceback (most recent call last):\n  File "example.py", line 3\nValueError',
                   ["example.py"])
    assert "traceback" in tb and "names the line" in tb


def test_an_exit_0_run_that_printed_nothing_is_told_that_is_no_evidence():
    """sprout-being, 2026-11-21 19:34Z: a script that exits 0 and prints nothing was read as having done its job.
    The note says what the run showed, and no cause; a run that printed anything, or failed, gets no such line."""
    from sage.gateway.hestia_dispatch import _run_note
    silent = _run_note(0, "", ["make.py"], "")
    assert "printed nothing" in silent and "what it printed is no evidence" in silent, silent
    assert "this run is no evidence" not in silent, silent          # a write listed in changed_in_your_grants is
    assert "changed_in_your_grants" in silent, silent               # evidence; the note must not deny it (#809)
    assert not any(g in silent for g in ("because", "return", "None")), silent   # no cause guessed
    assert "printed nothing" in _run_note(0, "  \n", ["make.py"], "\n")           # whitespace is nothing
    for said in (_run_note(0, "", ["make.py"], "done"), _run_note(0, "warn", ["make.py"], ""),
                 _run_note(1, "", ["make.py"], "")):
        assert "printed nothing" not in said, said


def test_a_run_that_reports_on_accounts_is_told_the_box_maps_only_its_own():
    """sprout-being, 2026-11-19..22: runs printed groups=...,65534 and nobody-owned files, and it took 65534 for an
    account on the machine. The note names the mapping and asserts no account present or absent."""
    from sage.gateway.hestia_dispatch import _run_note
    for said in ("uid=2002(dp) gid=2002(dp) groups=2002(dp),65534(nogroup)",
                 "-rw-r--r-- 1 nobody nogroup 2947 /etc/passwd", "useradd: cannot lock /etc/passwd"):
        note = _run_note(0, "", ["acct.py"], said)
        assert "nobody (65534)" in note and "not an account on this machine" in note, note
        assert not any(w in note for w in ("sprout", "exists", "does not exist")), note
    assert "nobody (65534)" not in _run_note(0, "", ["plot.py"], "saved True")
    assert "nobody (65534)" not in _run_note(0, "", ["acct.py"], "groups=20(staff)", seatbelt=True)  # no userns


def test_a_run_that_reports_on_accounts_is_told_its_own_account_is_planned():
    """SAGE #834 S1: a run reaching for the account list is told the route an account of its own comes by."""
    from sage.gateway.being_settled import ACCOUNT_PLANNED
    from sage.gateway.hestia_dispatch import _run_note
    assert ACCOUNT_PLANNED in _run_note(0, "", ["acct.py"], "useradd: cannot lock /etc/passwd")
    assert ACCOUNT_PLANNED not in _run_note(0, "", ["plot.py"], "saved True")


@needs_bwrap
def test_a_run_reads_this_machines_user_database(tmp_path):
    """With /etc unbound, whoami failed and getent found no one, root included, and the being read that as the
    machine's account list. The box now binds the user and group lists read-only; the answer is the host's."""
    import pwd
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "acct.py").write_text(
        "import os, pwd\nprint('me', pwd.getpwuid(os.getuid()).pw_name)\nprint('root', pwd.getpwnam('root').pw_uid)\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/acct.py"}))
    assert r.ok, r.error
    res = r.result
    assert res["exit"] == 0, res
    assert f"me {pwd.getpwuid(os.getuid()).pw_name}" in res["stdout"] and "root 0" in res["stdout"], res


def test_a_run_that_names_a_hardware_device_is_told_the_sandbox_has_none():
    """sprout-being, 2026-10-21: 24 runs of a v4l2 probe printed "Cannot open device /dev/video0" on
    stdout and exited 1, and it read the failure as a permission it lacked. The note now says the
    sandbox has no hardware devices, on stdout or stderr, whatever the exit code; the nodes the sandbox
    does have (/dev/null, /dev/urandom) never trigger it."""
    from sage.gateway.hestia_dispatch import _run_note
    dev0 = "/dev/" + "video0"
    said = "no hardware device"
    on_stdout = _run_note(1, "", ["t.py"], f"FAILED: v4l2-ctl returned exit code 1\nCannot open device {dev0}")
    assert on_stdout.startswith("Exit 1, nothing on stderr") and said in on_stdout
    assert "no scope grant adds one" in on_stdout and "camera" in on_stdout
    assert said in _run_note(1, f"cannot open {'/dev/' + 'ttyUSB0'}", ["t.py"])
    assert said in _run_note(0, "", ["t.py"], f"{dev0} not found")
    for benign in ("wrote to /dev/null", "read /dev/urandom", "/dev/shm full", "/dev/stdout"):
        assert said not in _run_note(0, "", ["t.py"], benign), benign
    assert said not in _run_note(1, "", ["t.py"], "no devices mentioned")


def test_a_run_that_reports_on_this_machine_is_told_the_sandbox_cannot_see_it():
    """cbp-being, 2026-10-28..31: its runs said the bus was unreachable, systemd was not booted, port 7711
    was closed and the daemon was not running, and it asked for installers again and again while the
    daemon decided each act. The note now says the sandbox sees no other process, service or port."""
    from sage.gateway.hestia_dispatch import _run_note
    said = "describes the sandbox"
    for out in ("Failed to connect to bus: No medium found",
                "System has not been booted with systemd as init system (PID 1). Can't operate.",
                "port 8080 is closed", "ConnectionRefusedError: [Errno 111] Connection refused",
                "the example service is not running", "hestia.service: inactive (dead)"):
        note = _run_note(1, "", ["t.py"], out)
        assert said in note and "not evidence that a service on this machine is down, or that it is up" in note, out
        # NOVA's review of #609: a false negative is never corrected with an unproven positive.
        low = note.lower()
        assert "is running" not in low and "decided this one" not in low, note
        # the run's OWN processes exist; only the host's are hidden
        assert "only the run's own processes are" in note
    assert said in _run_note(1, "Failed to connect to bus: No medium found", ["t.py"])
    assert said in _run_note(0, "", ["t.py"], "systemctl is-active hestia -> unknown")
    for benign in ("loss 0.81 after 40 epochs", "residual 0.806334", "running mean 3.2", "wrote out.csv"):
        assert said not in _run_note(0, "", ["t.py"], benign), benign


def test_a_missing_module_names_the_sandbox_and_both_routes():
    """cbp-being, 2026-11-12: two beats of "No module named 'torch'" went into install scripts and into `run`
    on the absolute host path, then into a saved lesson about working directories. The note now says the
    run was the sandbox, that installing inside a run cannot help, and names `data` and request_run. It
    never says whether this machine has the module."""
    from sage.gateway.hestia_dispatch import _run_note
    tb = ('Traceback (most recent call last):\n  File "/work/m.py", line 1, in <module>\n'
          "    import torch\nModuleNotFoundError: No module named 'torch'")
    note = _run_note(1, tb, ["m.py"])
    assert note.startswith("Exit 1. stderr holds a Python traceback")
    assert "No module named 'torch' is about the sandbox" in note
    assert "whatever path you name" in note and "'data'" in note and "request_run" in note
    low = note.lower()
    assert "is installed" not in low and "has torch" not in low, note
    # the last missing name is the one the run stopped on
    two = "ImportError: No module named 'a'\nduring handling\nModuleNotFoundError: No module named 'b.c'"
    assert "'b.c' is about the sandbox" in _run_note(1, two, ["m.py"])
    for benign in ("Traceback (most recent call last):\nValueError: shapes (10,) and (100,)",
                   "", "warning: module named 'x' is deprecated"):
        assert "is about the sandbox" not in _run_note(1, benign, ["m.py"]), benign
    # cbp-being 2026-11-14 09:33Z: a check that catches the ImportError and prints it on stdout (exit 1,
    # stderr empty) was read as "torch is NOT installed on the host"; stdout now carries the note too
    caught = _run_note(1, "", ["check-torch-availability.py"], "torch is NOT available: No module named 'torch'")
    assert "No module named 'torch' is about the sandbox" in caught
    assert "answers for the sandbox, not for this machine" in caught and "request_run" in caught
    assert "has torch" not in caught.lower() and "is installed" not in caught.lower()
    # stderr's name wins over stdout's: the interpreter's failure is the one the run stopped on
    both = _run_note(1, "ModuleNotFoundError: No module named 'cv2'", ["m.py"], "No module named 'torch'")
    assert "'cv2' is about the sandbox" in both and "'torch' is about" not in both
    assert "is about the sandbox" not in _run_note(0, "", ["m.py"], "module named torch loaded fine")


def test_a_missing_relative_file_names_the_sandbox_and_request_run():
    """cbp-being, 2026-11-15 00:15Z: told to request_run its label check, it used `run`, stopped on
    FileNotFoundError: 'data/train.npy' in /work, and spent the beat copying data into a sandbox that cannot
    see its home. The note now says a relative miss answers for the sandbox, that 'data' arrives flat, and
    names request_run. It never says whether the file exists on disk."""
    from sage.gateway.hestia_dispatch import _run_note
    tb = ('Traceback (most recent call last):\n  File "/work/verify-labels-match.py", line 4, in <module>\n'
          '    X = np.load("data/train.npy")\n'
          "FileNotFoundError: [Errno 2] No such file or directory: 'data/train.npy'")
    note = _run_note(1, tb, ["verify-labels-match.py"])
    assert note.startswith("Exit 1. stderr holds a Python traceback")
    assert "'data/train.npy' is a relative path" in note
    assert "says nothing about your disk" in note and "memory_read" in note
    assert "data/x.npy is x.npy" in note and "request_run" in note
    low = note.lower()
    assert "does not exist on" not in low and "is missing from your home" not in low, note
    # an absolute path may sit inside a mounted grant, where the miss is a disk fact: no note
    absolute = "FileNotFoundError: [Errno 2] No such file or directory: '/home/x/governance/a.py'"
    assert "is a relative path" not in _run_note(1, absolute, ["m.py"])
    # subprocess raises the same text for a program not on PATH: that is not a file of the being's
    sub = ('Traceback (most recent call last):\n  File "/usr/lib/python3.12/subprocess.py", line 1955\n'
           "FileNotFoundError: [Errno 2] No such file or directory: 'uv'")
    assert "is a relative path" not in _run_note(1, sub, ["m.py"])
    # the last miss is the one the run stopped on; a clean run gets nothing
    two = ("FileNotFoundError: [Errno 2] No such file or directory: 'a.npy'\nduring handling\n"
           "FileNotFoundError: [Errno 2] No such file or directory: 'b/c.npy'")
    assert "'b/c.npy' is a relative path" in _run_note(1, two, ["m.py"])
    assert "is a relative path" not in _run_note(0, "", ["m.py"], "data/train.npy loaded")


def test_a_missing_bare_name_names_data_including_numpys_wording():
    """cbp-being, 2026-11-29 08:37Z: np.loadtxt("eigenvalues_7.0.txt") stopped the run with numpy's own
    wording, which no note read, and the being spent the beat on a copy script and a request_run. A bare
    name is exactly what data= produces, so the note names data= with the base name, and what /work held."""
    from sage.gateway.hestia_dispatch import _run_note
    np_tb = ('Traceback (most recent call last):\n  File "/work/power-iter-drops.py", line 67, in main\n'
             '    eigenvalues_true = np.loadtxt("eigenvalues_7.0.txt")\n'
             '  File "/usr/lib/python3/dist-packages/numpy/lib/_datasource.py", line 533, in open\n'
             '    raise FileNotFoundError(f"{path} not found.")\n'
             "FileNotFoundError: eigenvalues_7.0.txt not found.")
    note = _run_note(1, np_tb, ["power-iter-drops.py"])
    assert "'eigenvalues_7.0.txt' is a bare file name" in note, note
    assert "held only what this run named: power-iter-drops.py" in note
    assert 'data=["scratch/eigenvalues_7.0.txt"] puts it at /work/eigenvalues_7.0.txt' in note
    assert "says nothing about your disk" in note and "memory_read" in note
    low = note.lower()
    assert "does not exist on" not in low and "is missing from your home" not in low, note
    # open()'s wording, bare name: the same note
    op = "FileNotFoundError: [Errno 2] No such file or directory: 'test_image.png'"
    assert 'data=["scratch/test_image.png"]' in _run_note(1, op, ["check_image.py"])
    # a path with a directory keeps the old note: data cannot make it resolve
    assert "is a bare file name" not in _run_note(1, "FileNotFoundError: [Errno 2] No such file or "
                                                     "directory: 'data/x.npy'", ["m.py"])
    # "... not found." from anything but numpy's opener is not read as a path
    other = "FileNotFoundError: libcuda.so not found."
    assert "is a bare file name" not in _run_note(1, other, ["m.py"])


def test_a_miss_under_work_names_what_work_held_and_data():
    """cbp-being, 2026-11-15 02:57Z: the same fit-weights.py run that loaded /work/train.npy at 02:48 with
    data=[...] was sent without data=, stopped on FileNotFoundError: '/work/train.npy', and the being told its
    seat the file does not exist. /work is the sandbox's own directory, not a grant: the note lists what the
    run held and says data= puts a file at /work/<base name>. It never says whether the file is on disk."""
    from sage.gateway.hestia_dispatch import _run_note
    tb = ('Traceback (most recent call last):\n  File "/work/fit-weights.py", line 6, in <module>\n'
          '    X = np.load("/work/train.npy")\n'
          "FileNotFoundError: [Errno 2] No such file or directory: '/work/train.npy'")
    note = _run_note(1, tb, ["fit-weights.py"])
    assert note.startswith("Exit 1. stderr holds a Python traceback")
    assert "held only what this run named: fit-weights.py" in note
    assert "'train.npy' was not among them" in note
    assert 'data=["data/train.npy"] puts it at /work/train.npy' in note
    assert "says nothing about your disk" in note and "memory_read" in note
    low = note.lower()
    assert "does not exist on" not in low and "is missing from your home" not in low, note
    # a directory under /work cannot come from data=: files arrive flat
    nested = "FileNotFoundError: [Errno 2] No such file or directory: '/work/data/train.npy'"
    n2 = _run_note(1, nested, ["m.py", "train.npy"])
    assert "flat: m.py, train.npy" in n2 and "no run has a '/work/data/train.npy'" in n2
    # any other absolute path may be a mounted grant: still no note
    assert "inside the sandbox's /work" not in _run_note(1, "FileNotFoundError: [Errno 2] No such file or "
                                                         "directory: '/home/x/governance/a.py'", ["m.py"])
    assert "inside the sandbox's /work" not in _run_note(1, "FileNotFoundError: [Errno 2] No such file or "
                                                         "directory: '/workspace/a.py'", ["m.py"])


def test_the_daemon_answered_note_is_evidence_only_and_names_the_action():
    """cbp-being 2026-11-01: _host_note alone, which says a probe is evidence neither way, lost to a line
    its own script printed saying the daemon was down. The run's action id is a real answer from the daemon, issued
    before the run executed; the note says that and claims nothing later or wider (NOVA on #609)."""
    from sage.gateway.hestia_dispatch import _daemon_answered_note
    note = _daemon_answered_note("652a0df6-9f71-4b57-948a-fecc6d456929")
    assert "action 652a0df6" in note and "answering when this one began" in note
    low = note.lower()
    assert "is running" not in low and "decides your acts" not in low


@needs_sandbox
def test_a_run_that_reports_on_the_host_carries_the_daemons_answer(tmp_path):
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "probe.py").write_text("print('Port 8080 is closed. The example service is not running.')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/probe.py"}))
    assert r.ok, r.error
    assert "not evidence that a service on this machine is down" in r.result["note"]
    assert "action w-run" in r.result["outside_the_sandbox"] and "action w-run" not in r.result["note"]
    (home / "scratch" / "plain.py").write_text("print('loss 0.81 after 40 epochs')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/plain.py"}))
    assert r.ok and "outside_the_sandbox" not in r.result and "action w-run" not in r.result["note"], r.result


def test_the_port_note_names_only_the_daemons_own_port():
    from sage.gateway.hestia_dispatch import _daemon_port_note
    ep = "http://127.0.0.1:7711/mcp"
    note = _daemon_port_note(ep, "connect to ('127.0.0.1', 7711): Connection refused")
    assert note.startswith("Port 7711, which this run names") and "answered on it just before this run" in note
    assert "Port 9100" in _daemon_port_note("http://127.0.0.1:9100/mcp", "port 9100 closed")   # read, not typed in
    for said in ("HESTIA_PORT = 7711", "http://localhost:7711/mcp", "s.connect((host, 7711))", "Port 7711."):
        assert _daemon_port_note(ep, said), said
    for said in ("port 8080 closed", "id 177110", "", None, "validation accuracy 0.7711", "port 0.7711",
                 "7711 samples", "report: 7711 rows", "port 7711.5", "7711 samples\nport 8080 closed"):
        assert _daemon_port_note(ep, said) == ""
    for bad in ("http://127.0.0.1/mcp", "http://127.0.0.1:x/mcp", "", None):
        assert _daemon_port_note(bad, "port 7711 closed") == ""


@needs_sandbox
def test_a_probe_of_the_daemons_port_is_answered_in_the_headline(tmp_path):
    """cbp-being 2026-12-20: one beat ran the same refused probe of 7711 four times, the daemon up throughout."""
    d, home = _run_dispatcher(tmp_path)
    d.endpoint = "http://127.0.0.1:7711/mcp"
    (home / "scratch" / "raw.py").write_text(
        "import socket\nsocket.create_connection(('127.0.0.1', 7711), timeout=2)\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/raw.py"}))
    head = r.result["headline"]
    assert r.result["exit"] == 1 and "Connection refused" in head and "Port 7711, which this run names" in head, head
    assert list(r.result)[0] == "headline"
    # the probe that catches the error names no port in its output: the script does
    (home / "scratch" / "caught.py").write_text(
        "import socket, sys\ntry:\n    socket.create_connection(('127.0.0.1', 7711), timeout=2)\n"
        "except OSError:\n    print('HESTIA IS DOWN')\n    sys.exit(1)\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/caught.py"}))
    assert r.result["stdout"] == "HESTIA IS DOWN" and r.result["headline"].startswith("Port 7711"), r.result
    for text in ("Port 8080 is closed", "validation accuracy 0.7711"):
        (home / "scratch" / "other.py").write_text(f"print({text!r})\n")
        r = d._do_run(BeingIntent("run", {"path": "scratch/other.py"}))
        assert "headline" not in r.result, r.result


def test_the_run_verb_says_the_sandbox_cannot_see_this_machine():
    from sage.gateway.being_gate_client import _TOOL_SCHEMAS
    assert "no view of this machine" in _TOOL_SCHEMAS["run"][0]



@needs_sandbox
def test_a_second_run_does_not_see_what_the_first_wrote_and_both_notes_say_so(tmp_path):
    """cbp-being, 2026-10-18/19: a generator wrote data/*.npy, then a separate run of the reader
    found none, eleven times over five beats."""
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "gen.py").write_text(
        "import os\nos.makedirs('data', exist_ok=True)\nopen('data/a.npy', 'w').write('x')\n"
        "print('Created: data/a.npy')\n")
    (home / "scratch" / "read.py").write_text(
        "import os, sys\nfound = os.listdir('data') if os.path.isdir('data') else []\n"
        "print('found', len(found))\nsys.exit(0 if found else 1)\n")
    g = d._do_run(BeingIntent("run", {"path": "scratch/gen.py"}))
    assert g.ok and g.result["exit"] == 0, g.result
    assert "every file the run wrote are gone now" in g.result["note"]
    assert "the next run starts with only the files it names" in g.result["note"]
    r = d._do_run(BeingIntent("run", {"path": "scratch/read.py"}))
    assert r.ok and r.result["exit"] == 1 and "found 0" in r.result["stdout"], r.result
    assert r.result["stderr"] == ""
    assert "nothing an earlier run wrote is kept" in r.result["note"]
    assert "read.py" in r.result["note"]


def test_run_fails_closed_when_no_sandbox_is_usable(tmp_path, monkeypatch):
    """Nova on #508: with bwrap unusable (no AppArmor userns profile, or the profile removed) and no
    Seatbelt, `run` refuses; it never runs the being's code unsandboxed. SANDBOX_REQUIRED (the check
    verb's switch) does not loosen it either. The dispatcher starts no process at all."""
    import subprocess
    from sage.gateway import being_gate_client as B
    from sage.gateway import hestia_dispatch as H
    monkeypatch.setattr(B, "sandbox_available", lambda: False)
    monkeypatch.setattr(B, "seatbelt_available", lambda: False)
    monkeypatch.setattr(B, "SANDBOX_REQUIRED", False)
    started = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: started.append(a) or (_ for _ in ()).throw(AssertionError("ran")))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a) or (_ for _ in ()).throw(AssertionError("ran")))
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "x.py").write_text("print('should never run')\n")
    ctx = {"memory_root": str(home), "member": "test-being"}
    with pytest.raises(ValueError, match="cannot get one"):
        B.run_command({"path": "scratch/x.py"}, ctx)
    env = d._do_run(BeingIntent("run", {"path": "scratch/x.py"}))
    assert not env.ok and "cannot get one" in (env.error or ""), env
    assert started == [], "no process was started"


def test_no_sage_code_runs_the_userns_setup():
    """Nova on #508: the AppArmor change is an operator step by hand. No SAGE source, unit or script
    other than the setup script itself names it or calls apparmor_parser."""
    root = Path(__file__).resolve().parents[3]
    hits = []
    for p in list((root / "sage").rglob("*")) + list((root / "scripts").rglob("*")):
        if not p.is_file() or p.suffix not in (".py", ".sh", ".service", ".timer", ".json", ".yaml") \
                or p.name == "enable_bwrap_userns.sh" or p.resolve() == Path(__file__).resolve():
            continue
        try:
            t = p.read_text(errors="replace")
        except OSError:
            continue
        t = "\n".join(l for l in t.splitlines() if not l.lstrip().startswith("#"))  # a pointer comment is not a call
        if "enable_bwrap_userns" in t or "apparmor_parser" in t:
            hits.append(str(p.relative_to(root)))
    assert hits == [], hits


# ---- the operator's setup script (Nova on #508): its rollback fails closed and it touches only its own profile ----

MARK = "# written by SAGE scripts/enable_bwrap_userns.sh"
OURS = MARK + "\nprofile bwrap /usr/bin/bwrap flags=(unconfined) { userns, }\n"
THEIRS = "profile bwrap /usr/bin/bwrap flags=(unconfined) { userns, }\n"


def _setup_script(d, parser_rc=0, parser_unloads=True, profile=None):
    """The real script with only its three path constants pointed into d, and fake `id` (root) and
    `apparmor_parser` first on PATH. The fake parser logs each call; -R exits parser_rc and, if
    parser_unloads, drops bwrap from the fake kernel profile list."""
    import os
    import stat
    d.mkdir()
    src = Path(__file__).resolve().parents[3] / "scripts" / "enable_bwrap_userns.sh"
    prof, lst, bw, log = (d / n for n in ("bwrap.profile", "profiles", "bwrap-bin", "parser.log"))
    text = src.read_text()
    for const, val in (("PROFILE", prof), ("LOADED", lst), ("BWRAP", bw)):
        line = next(l for l in text.splitlines() if l.startswith(f"{const}="))
        text = text.replace(line, f"{const}={val}", 1)
    script = d / "setup.sh"
    script.write_text(text)
    lst.write_text("bwrap (unconfined)\nother (enforce)\n")
    bw.write_text("#!/bin/sh\nexit 0\n")
    if profile is not None:
        prof.write_text(profile)
    fake = d / "fakebin"
    fake.mkdir()
    (fake / "id").write_text("#!/bin/sh\necho 0\n")
    # grep + mv, not `sed -i`: BSD sed (macOS) takes the next argument as -i's backup suffix, so the stub
    # failed there ("invalid command code") and this test failed on every Mac seat
    drop = (f"grep -v '^bwrap ' {lst} > {lst}.new; mv {lst}.new {lst}" if parser_unloads else ":")
    (fake / "apparmor_parser").write_text(
        f"#!/bin/sh\necho \"$@\" >> {log}\n"
        f"if [ \"$1\" = -R ]; then {drop}; exit {parser_rc}; fi\nexit 0\n")
    for p in (bw, fake / "id", fake / "apparmor_parser"):
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    child = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", SUDO_USER="nobody")
    return script, prof, log, child


def _sh(script, child, *args):
    import subprocess
    return subprocess.run(["bash", str(script), *args], env=child, capture_output=True, text=True)


def test_bwrap_setup_remove_keeps_the_profile_when_unload_fails(tmp_path):
    # unload exits non-zero: the file stays for a retry, exit 3, and no claim of success
    script, prof, log, child = _setup_script(tmp_path / "a", parser_rc=1, parser_unloads=False, profile=OURS)
    r = _sh(script, child, "--remove")
    assert r.returncode == 3 and prof.exists(), (r.returncode, r.stdout)
    assert "still active" in r.stdout and "restricted again" not in r.stdout
    # unload exits 0 but the kernel still lists the profile: the file stays, exit 3
    script, prof, log, child = _setup_script(tmp_path / "b", parser_rc=0, parser_unloads=False, profile=OURS)
    r = _sh(script, child, "--remove")
    assert r.returncode == 3 and prof.exists() and "still holds" in r.stdout, r.stdout
    # a real unload: checked gone, then the file is deleted
    script, prof, log, child = _setup_script(tmp_path / "c", profile=OURS)
    r = _sh(script, child, "--remove")
    assert r.returncode == 0 and not prof.exists() and "restricted again" in r.stdout, r.stdout


def test_bwrap_setup_never_loads_or_removes_a_profile_it_did_not_write(tmp_path):
    for args in ((), ("--remove",)):
        script, prof, log, child = _setup_script(tmp_path / ("remove" if args else "setup"), profile=THEIRS)
        r = _sh(script, child, *args)
        assert r.returncode == 1 and prof.read_text() == THEIRS, (args, r.stdout)
        assert not log.exists(), f"apparmor_parser was called for an unmanaged profile: {log.read_text()}"
        assert "not written by this script" in r.stdout


def _seat_home(home, last_ts="2026-11-08T21:32:38Z"):
    from sage.gateway import conversations as conv
    conv.create(home, "test-seat", title="seat", participants=["test-seat", "test-being"],
                writable_by=["test-seat", "test-being"])
    conv.append(home, "test-seat", speaker="test-being", text="are you there?", enforce_write=False,
                ts="2026-11-08T21:31:15Z")
    conv.append(home, "test-seat", speaker="test-seat", text="yes, this reply is me", enforce_write=False,
                ts=last_ts)
    conv.append(home, "test-seat", speaker="test-being", text="[request_run] restart.py", enforce_write=False,
                ts="2026-11-08T21:46:00Z")


def test_a_run_that_reports_on_the_seat_is_told_when_the_seat_last_wrote(tmp_path):
    """sprout-being 11-08: a probe of its own printed five times that its seat was not running, each receipt carried
    only _host_note, and it held the seat dead for a day while the seat answered it every few
    hours. The receipt now carries when the seat last wrote."""
    from datetime import datetime, timezone
    from sage.gateway.hestia_dispatch import _seat_wrote_note
    _seat_home(tmp_path)
    at = datetime(2026, 11, 8, 22, 30, 57, tzinfo=timezone.utc).timestamp()
    probe = "check-gizmo.py\ntest-seat: no such process"
    note = _seat_wrote_note(tmp_path, "test-seat", probe, at)
    assert note.startswith("One fact from your own records: test-seat last wrote to you at 2026-11-08T21:32Z")
    assert "(seq 2)" in note and "58 min before this run began" in note, note
    low = note.lower()
    assert "is running" not in low and "alive" not in low and "will answer" not in low, "the fact, nothing wider"
    # a turn written while the run was going is after it began, and the note says so
    during = datetime(2026, 11, 8, 21, 22, 38, tzinfo=timezone.utc).timestamp()
    assert "10 min after this run began" in _seat_wrote_note(tmp_path, "test-seat", probe, during)
    # the word seat is enough (lamp-seat), and a run that does not name the seat gets nothing
    assert _seat_wrote_note(tmp_path, "test-seat", "pgrep -f lamp-seat: nothing", at)
    assert _seat_wrote_note(tmp_path, "test-seat", "Failed to connect to bus: hestia.service", at) == ""
    assert _seat_wrote_note(tmp_path, "test-seat", "the seated reader", at) == ""
    # no seat, or a seat that never wrote: nothing
    assert _seat_wrote_note(tmp_path, "", probe, at) == ""
    assert _seat_wrote_note(tmp_path, "other-seat", "other-seat: no such process", at) == ""


def test_the_seat_note_counts_days_hours_and_seconds():
    from sage.gateway.hestia_dispatch import _ago
    assert [_ago(s) for s in (5, 119, 600, 7199, 7300, 3 * 86400)] == \
        ["5 s", "119 s", "10 min", "119 min", "2 h 1 min", "3 days"]


@needs_sandbox
def test_a_run_reporting_on_the_seat_carries_its_last_turn_and_a_plain_run_does_not(tmp_path):
    d, home = _run_dispatcher(tmp_path)
    _seat_home(home)
    d._seat_conversation = lambda: "test-seat"
    (home / "scratch" / "probe.py").write_text("print('test-seat: no such process')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/probe.py"}))
    assert r.ok, r.error
    assert "test-seat last wrote to you at 2026-11-08T21:32Z (seq 2)" in r.result["outside_the_sandbox"], r.result
    assert "last wrote to you" not in r.result["note"]                     # said once, first, not twice
    keys = list(r.result)
    assert keys.index("outside_the_sandbox") < keys.index("stdout"), keys  # read before the probe's own line
    assert "Hestia daemon on this machine was asked" in r.result["outside_the_sandbox"]
    (home / "scratch" / "plain.py").write_text("print('Port 8080 is closed.')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/plain.py"}))
    assert r.ok and "last wrote to you" not in r.result["note"], r.result    # a port, not the seat
    assert "last wrote to you" not in r.result["outside_the_sandbox"]       # only the daemon's answer


@needs_sandbox
def test_a_script_that_would_start_the_seat_is_told_even_when_it_fails_first(tmp_path):
    """A script that starts the seat with systemctl but stops at an earlier line prints nothing about the
    host. Its receipt still carries when the seat last wrote; the daemon's answer stays with what was printed."""
    d, home = _run_dispatcher(tmp_path)
    _seat_home(home)
    d._seat_conversation = lambda: "test-seat"
    (home / "scratch" / "start.py").write_text(
        "import subprocess\nopen('/no-such-file-here')\n"
        "subprocess.run(['systemctl', '--user', 'start', 'test-seat'])\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/start.py"}))
    assert r.ok and r.result["exit"] != 0, r.result
    assert "test-seat last wrote to you at 2026-11-08T21:32Z" in r.result["outside_the_sandbox"], r.result
    assert "Hestia daemon on this machine was asked" not in r.result["outside_the_sandbox"]
    # systemctl in a script that does not name the seat: nothing
    (home / "scratch" / "lamp.py").write_text("import subprocess\nopen('/no-such-file-here')\n"
                                             "subprocess.run(['systemctl', '--user', 'start', 'lamp'])\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/lamp.py"}))
    assert r.ok and "outside_the_sandbox" not in r.result, r.result


def test_a_long_gap_says_the_seat_may_be_away_not_that_the_probe_is_right(tmp_path):
    """legion's review of #663: "46 h before this run began" beside a probe's own line telling the being to
    restart the seat reads as agreement. Past SEAT_QUIET_S the note says a quiet seat may be away, with nothing
    to restart."""
    from datetime import datetime, timezone
    from sage.gateway.hestia_dispatch import SEAT_QUIET_S, _seat_wrote_note
    _seat_home(tmp_path)
    t = datetime(2026, 11, 8, 21, 32, 38, tzinfo=timezone.utc).timestamp()
    probe = "test-seat: no such process"
    short = _seat_wrote_note(tmp_path, "test-seat", probe, t + SEAT_QUIET_S - 60)
    long_ = _seat_wrote_note(tmp_path, "test-seat", probe, t + 46 * 3600)
    assert "away, not stuck" not in short and short.endswith('"test-seat".')
    assert "46 h 0 min before this run began" in long_, long_
    assert "may be away, not stuck: there is nothing for you to restart" in long_, long_
    # whose words: the receipt's, not a reply from the seat (11-12 19:34Z)
    assert "(From this receipt, not from the seat.) A seat that has not written" in long_, long_


def test_a_signal_the_sandbox_reports_as_128_plus_n_is_named():
    # bwrap (or a shell) returns 128+N when signal N ends the run (measured: a script that pkills its own
    # command line exits 143 under bwrap, -15 under a bare Popen); the note named neither
    from sage.gateway.hestia_dispatch import _run_note
    selfterm = _run_note(143, "", ["example.py"])
    assert selfterm.startswith("Exit 143: a run, or a shell inside it, reports signal 15 (SIGTERM)")
    assert "unless your code chose 143 itself" in selfterm
    assert "stderr has no [stopped: ...] line" in selfterm and "example.py" in selfterm
    # no stop line is an observation, never "the sandbox did not send it": the kernel enforces
    # the file cap as SIGXFSZ (measured rc 153) and writes no line, so the cap is stated as design
    fsize = _run_note(153, "File size limit exceeded", ["example.py"])
    assert "signal 25 (SIGXFSZ)" in fsize and "at 512 MiB" in fsize, fsize
    assert "did not send" not in fsize and "did not send" not in selfterm
    assert "512 MiB" not in selfterm
    # the seat's own stop wrote its [stopped: ...] line, so the note does not say it is missing
    ours = _run_note(137, "[stopped: your code was still running after 60s (budget)]", ["example.py"])
    assert ours.startswith("Exit 137: a run, or a shell inside it, reports signal 9 (SIGKILL)")
    assert "no [stopped:" not in ours
    # an ordinary exit code above zero and up to 128 is only a number
    assert _run_note(2, "", ["example.py"]).startswith("Exit 2, nothing on stderr")
    assert _run_note(128, "", ["example.py"]).startswith("Exit 128, nothing on stderr")
    assert _run_note(200, "", ["example.py"]).startswith("Exit 200, nothing on stderr")


def test_sigxfsz_names_the_file_cap_on_both_paths():
    # legion on #694: seatbelt's child gets SIGXFSZ directly (rc -25), bwrap's shell reports 153
    from sage.gateway.hestia_dispatch import _run_note
    assert "512 MiB" in _run_note(-25, "", ["example.py"])
    assert "512 MiB" in _run_note(153, "", ["example.py"])
    assert "MiB" not in _run_note(-15, "", ["example.py"])


def test_a_rerun_of_the_same_bytes_says_when_they_ran_before(tmp_path):
    # sprout-being 11-11: the same unchanged file ran at 15:10Z hours after it settled why it ends as it
    # does, and the receipt read as a first run
    from sage.gateway.hestia_dispatch import _run_key, _run_seen_note
    k = _run_key({"path": "scratch/a.py"}, [("a.py", b"print(1)\n")])
    assert _run_seen_note(tmp_path, k, 143, "", now=1000.0) == ""          # first run: nothing to say
    again = _run_seen_note(tmp_path, k, 143, "", now=1000.0 + 3 * 3600 + 120)
    assert again.startswith("The same run as at 1970-01-01 00:16Z (3 h 2 min ago)")
    assert "ended the same way, exit 143" in again and "printed the same" in again
    assert "grants are not part of this comparison" in again
    third = _run_seen_note(tmp_path, k, 0, "ok", now=1000.0 + 4 * 3600)
    assert "(3 runs of these bytes in this log)" in third
    assert "ended with exit 143, and this one with exit 0" in third and "printed something different" in third
    # one changed byte, a changed argument or a renamed file is a different run
    assert _run_key({"path": "scratch/a.py"}, [("a.py", b"print(2)\n")]) != k
    assert _run_key({"path": "scratch/a.py", "args": ["1"]}, [("a.py", b"print(1)\n")]) != k
    assert _run_key({"path": "scratch/b.py"}, [("b.py", b"print(1)\n")]) != k


def test_the_same_bytes_named_another_way_are_the_same_run():
    # sprout-being 11-17: a script run as scratch/<name> on 11-16 was named by its absolute path a day
    # later, unchanged, and the receipt read as a first run
    from sage.gateway.hestia_dispatch import _run_key
    st = [("a.py", b"print(1)\n"), ("in.txt", b"x\n")]
    k = _run_key({"path": "scratch/a.py", "data": ["scratch/in.txt"]}, st)
    assert _run_key({"path": "/home/m/scratch/a.py", "data": ["/home/m/scratch/in.txt"]}, st) == k
    assert _run_key({"path": "./scratch/a.py", "data": "scratch/in.txt"}, st) == k
    # what the run sees still counts: another data file, another order, another argument
    assert _run_key({"path": "scratch/a.py"}, st[:1]) != k
    assert _run_key({"path": "scratch/a.py"}, st[::-1]) != k
    assert _run_key({"path": "scratch/a.py", "data": ["scratch/in.txt"], "args": ["1"]}, st) != k


def test_a_run_logged_under_the_old_key_is_still_found(tmp_path):
    import json
    from sage.gateway.hestia_dispatch import RUN_LOG, _run_keys, _run_seen_note
    st = [("a.py", b"print(1)\n")]
    new, old = _run_keys({"path": "scratch/a.py"}, st)
    assert new != old
    (tmp_path / RUN_LOG).write_text(json.dumps({"t": 1000.0, "key": old, "exit": 1, "said": "x"}) + "\n")
    again = _run_seen_note(tmp_path, (new, old), 1, "", now=1000.0 + 600)
    assert again.startswith("The same run as at 1970-01-01 00:16Z (10 min ago)")
    # the new key is the one logged, so the next spelling finds that run
    assert json.loads((tmp_path / RUN_LOG).read_text().splitlines()[-1])["key"] == new
    abs_keys = _run_keys({"path": "/home/m/scratch/a.py"}, st)
    assert _run_seen_note(tmp_path, abs_keys, 1, "", now=1000.0 + 900).startswith(
        "The same run as at 1970-01-01 00:26Z (5 min ago)")


@needs_sandbox
def test_run_receipt_carries_same_as_before_on_an_unchanged_rerun(tmp_path):
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "two.py").write_text("print(2)\n")
    first = d._do_run(BeingIntent("run", {"path": "scratch/two.py"}))
    assert first.ok and "same_as_before" not in first.result, first.result
    second = d._do_run(BeingIntent("run", {"path": "scratch/two.py"}))
    assert second.ok and "ended the same way, exit 0" in second.result["same_as_before"]
    (home / "scratch" / "two.py").write_text("print(3)\n")
    changed = d._do_run(BeingIntent("run", {"path": "scratch/two.py"}))
    assert changed.ok and "same_as_before" not in changed.result


def test_a_pid_a_probe_prints_is_said_to_be_part_of_the_run():
    from sage.gateway.hestia_dispatch import _pid_note, _run_note
    note = _pid_note("needle-seat is RUNNING (PID: 3)")
    assert "if PID 3 here came from such a listing, it is part of this run" in note
    assert "not a process on this machine" in note and "is down" not in note and "is up" not in note
    uid = os.getuid()
    assert f"{uid} at the start of a ps line here is the user id" in _pid_note(
        f"{uid}           1  0.0  0.0   3360  1200 ?  Ss  07:37  0:00 /usr/bin/bwrap --clearenv")
    assert _pid_note("rapid 3 steps; the seat answered") == ""            # no process number, no note
    assert _pid_note("Port 8080 is closed.") == ""
    assert "part of this run" in _run_note(0, "", ["a.py"], "found PID 3")


@needs_sandbox
def test_pgrep_through_a_shell_finds_its_own_shell_and_the_receipt_says_so(tmp_path):
    # the being's own probe shape (check-sprout-status.py), measured in the real sandbox
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "probe.py").write_text(
        "import os, subprocess\n"
        "r = subprocess.run(\"pgrep -f 'needle-seat.*python3' | head -1\", shell=True, capture_output=True, text=True)\n"
        "print(f'script {os.getpid()}; needle-seat is RUNNING (PID: {r.stdout.strip()})')\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/probe.py"}))
    assert r.ok, r.error
    assert r.result["stdout"].startswith("script 2; needle-seat is RUNNING (PID: 3)"), r.result["stdout"]
    assert "if PID 3 here came from such a listing, it is part of this run" in r.result["note"]


def test_a_seatbelt_run_gets_no_bwrap_numbering_and_no_uid_clause():
    # legion's review of #700: sandbox-exec has no PID namespace, so a listing shows host numbers
    from sage.gateway.hestia_dispatch import _host_note, _pid_note, _run_note
    mac = _pid_note("needle-seat is RUNNING (PID: 48213)", seatbelt=True)
    assert "PID 1 is the sandbox" not in mac and "numbers its own processes from 1" not in mac
    assert "a listing here shows no other process" in mac and "if PID 48213 here came from such a listing" in mac
    uid = os.getuid()
    assert _pid_note(f"{uid}    1  0.0 /usr/bin/x", seatbelt=True) == ""
    assert "own process space" not in _host_note(True) and "only its own processes" in _host_note(True)
    assert "own process space" in _host_note()
    linux = _run_note(0, "", ["a.py"], "found PID 3")
    assert "PID 1 is the sandbox" in linux and "own process space" in linux
    assert "PID 1 is the sandbox" not in _run_note(0, "", ["a.py"], "found PID 3", seatbelt=True)


def test_a_plural_pid_a_probe_prints_is_said_to_be_part_of_the_run():
    # legion's review of #703: "PIDs 1 and 2" (bwrap's own) was read as a daemon being alive
    from sage.gateway.hestia_dispatch import _run_note
    note = _run_note(0, "", ["a.py"], "daemon: PIDs 1 and 2 confirmed")
    assert "if PID 1 here came from such a listing" in note and "own process space" in note, note


def test_a_run_that_asks_for_its_arguments_is_told_run_passes_none():
    """sprout-being, 2026-11-13 02:10Z: its port check printed its usage line and exited 1, and it
    passed the port as `data` twice. The receipt now says the script gets no arguments, for a
    usage line on either stream, argparse's complaint, or an IndexError through sys.argv."""
    from sage.gateway.hestia_dispatch import _run_note
    said = "sys.argv holds only the script's name"
    assert said in _run_note(1, "", ["p.py"], "Usage: p.py <port>")
    assert said in _run_note(2, "usage: p.py [-h] port\np.py: error: the following arguments are "
                                "required: port", ["p.py"])
    assert said in _run_note(1, 'Traceback (most recent call last):\n  File "/work/p.py", line 4, in '
                                '<module>\n    port = int(sys.argv[1])\nIndexError: list index out of '
                                'range', ["p.py"])
    assert said not in _run_note(0, "", ["p.py"], "usage: p.py <port>")      # it ran fine: no note
    assert said not in _run_note(1, "", ["p.py"], "connect: refused")       # failed, not for argv
    assert said not in _run_note(1, "", ["p.py"], "see the usage: section")  # not a usage line
    # argv[0] is the script's own name, always present: a failure through it is not a missing argument
    assert said not in _run_note(1, 'Traceback (most recent call last):\n  File "/work/p.py", line 3, in '
                                    '<module>\n    open(os.path.join(os.path.dirname(sys.argv[0]), '
                                    '"cfg.json"))\nFileNotFoundError: cfg.json', ["p.py"])


@needs_sandbox
def test_a_value_passed_as_data_is_told_data_only_stages_files(tmp_path):
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "p.py").write_text("print('hi')\n")
    v = d._do_run(BeingIntent("run", {"path": "scratch/p.py", "data": ["30001"]}))
    assert v.ok is False and "no such file in your home: 30001" in v.error
    assert "does not hand values to your script" in v.error and "base name with no directory" not in v.error
    g = d._do_run(BeingIntent("run", {"path": "scratch/p.py", "data": ["ghost.md"]}))
    assert "base name with no directory" in g.error and "hand values" not in g.error
    s = d._do_run(BeingIntent("run", {"path": "nope"}))                  # the script itself: no value hint
    assert s.ok is False and "hand values" not in s.error


def _box_sees_debian_matplotlib():
    """True only where this test exercises RUN_ETC_BINDS: the box's interpreter imports matplotlib
    from a tree the box mounts, and that matplotlib is Debian's (default rc read from
    /etc/matplotlibrc, which exists). The probe runs the box's interpreter with the box's cleared
    environment (HOME=/tmp, no PYTHONPATH), so a matplotlib only in the host user site or on an
    inherited PYTHONPATH skips instead of failing on a ModuleNotFoundError the bind cannot fix
    (codex, SAGE #795 review), and an upstream wheel with mpl-data skips instead of passing
    without the bind (it never reads /etc)."""
    import subprocess
    interp = os.path.dirname(os.path.dirname(sys.executable))
    probe = ("import inspect, os, matplotlib as m\n"
             "src = inspect.getsource(m.matplotlib_fname)\n"
             "print(os.path.realpath(m.__file__)); print('/etc/matplotlibrc' in src)\n")
    try:
        p = subprocess.run([f"{interp}/bin/python3", "-c", probe], capture_output=True, text=True,
                           env={"HOME": "/tmp", "PATH": f"{interp}/bin:/usr/bin:/bin"}, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    lines = p.stdout.split()
    if p.returncode != 0 or len(lines) != 2:
        return False
    roots = [os.path.realpath(r) + os.sep for r in (interp, "/usr", "/lib")]
    return (any(lines[0].startswith(r) for r in roots) and lines[1] == "True"
            and os.path.isfile("/etc/matplotlibrc"))


def _user_site_matplotlib():
    """True where the host user site that the box binds (SAGE #741) holds a matplotlib."""
    from sage.gateway.being_gate_client import box_python_minor, host_user_site
    minor = box_python_minor(os.path.dirname(os.path.dirname(sys.executable)))
    site_dir = host_user_site(minor) if minor is not None else ""
    return bool(site_dir) and os.path.isfile(os.path.join(site_dir, "matplotlib", "__init__.py"))


_PLOT = ("import os, matplotlib\n"
         "print('mpl', matplotlib.__version__, os.path.realpath(matplotlib.__file__))\n"
         "matplotlib.use('Agg')\n"
         "import matplotlib.pyplot as plt\n"
         "fig, ax = plt.subplots(); ax.plot([0, 1], [1, 0]); fig.savefig('out.png')\n"
         "print('saved', os.path.getsize('out.png') > 0)\n")


def _plot_in_box(tmp_path):
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "plot.py").write_text(_PLOT)
    r = d._do_run(BeingIntent("run", {"path": "scratch/plot.py"}))
    assert r.ok, r.error
    return r.result


def _mpl_origin(result):
    """The realpath of the matplotlib the box imported, from the script's own print."""
    line = next((ln for ln in result["stdout"].splitlines() if ln.startswith("mpl ")), "")
    return line.split(" ", 2)[2] if line.count(" ") >= 2 else ""


@needs_bwrap
@pytest.mark.skipif(not _box_sees_debian_matplotlib(),
                    reason="no Debian matplotlib on a path the run box mounts")
def test_a_library_the_seat_python_imports_also_plots_inside_run(tmp_path, monkeypatch):
    """cbp-being, 2026-11-06..11-20: every `import matplotlib.pyplot` in `run` raised "Could not
    find matplotlibrc file; your Matplotlib install is broken", because Debian's matplotlib reads
    its default rc from /etc and the box binds /usr only. The being hunted the file for 13 days.
    The assertion is on what the script printed and wrote, so a box that drops RUN_ETC_BINDS (or
    a seat whose matplotlib needs another config file) turns this red.

    The user site is switched off here (SAGE_RUN_USER_SITE=0). With #741's bind, a seat whose user
    site also holds a pip matplotlib (cbp: 3.10.8) imports that copy first, and it carries its own
    rc file, so this test would pass without RUN_ETC_BINDS. The import path is asserted so that
    cannot happen silently."""
    monkeypatch.setenv("SAGE_RUN_USER_SITE", "0")
    res = _plot_in_box(tmp_path)
    assert "Could not find matplotlibrc" not in res["stderr"], res["stderr"]
    assert res["exit"] == 0 and "saved True" in res["stdout"], res
    assert _mpl_origin(res).startswith("/usr/"), res["stdout"]


@needs_bwrap
@pytest.mark.skipif(not _box_sees_debian_matplotlib(),
                    reason="no Debian matplotlib on a path the run box mounts")
def test_debian_matplotlib_without_the_etc_bind_fails_as_the_being_saw_it(tmp_path, monkeypatch):
    """The control for the test above: same box, same Debian copy, RUN_ETC_BINDS removed. It must
    fail with the being's error, or the test above proves nothing about the bind."""
    import sage.gateway.being_gate_client as bgc
    monkeypatch.setenv("SAGE_RUN_USER_SITE", "0")
    monkeypatch.setattr(bgc, "RUN_ETC_BINDS", "")
    res = _plot_in_box(tmp_path)
    assert res["exit"] != 0 and "Could not find matplotlibrc" in res["stderr"], res


@needs_bwrap
@pytest.mark.skipif(not _user_site_matplotlib(), reason="no matplotlib in the host user site")
def test_a_user_site_matplotlib_plots_in_the_box_without_the_etc_bind(tmp_path, monkeypatch):
    """SAGE #741 x #795: the user-site copy is a pip wheel with mpl-data inside it, so it plots
    with RUN_ETC_BINDS removed. A Debian copy may still sit in /usr (the box cannot hide it); the
    assertion is that the import came from the bound user site, not that /usr has none."""
    import sage.gateway.being_gate_client as bgc
    monkeypatch.delenv("SAGE_RUN_USER_SITE", raising=False)
    monkeypatch.setattr(bgc, "RUN_ETC_BINDS", "")
    res = _plot_in_box(tmp_path)
    assert res["exit"] == 0 and "saved True" in res["stdout"], res
    assert _mpl_origin(res).startswith("/tmp/.local/"), res["stdout"]


@needs_bwrap
@pytest.mark.skipif(not os.path.isfile("/etc/fonts/fonts.conf"), reason="no system font config on this seat")
@pytest.mark.skipif(not (_user_site_matplotlib() or _box_sees_debian_matplotlib()),
                    reason="no matplotlib the run box can import")
def test_a_plot_in_the_box_prints_no_fontconfig_error(tmp_path, monkeypatch):
    """#929: the line headed the stderr of every matplotlib run, and cbp-being kept reading it as the
    reason a run failed. The second run drops only this bind, so the first one's silence is the bind's."""
    import sage.gateway.being_gate_client as bgc
    res = _plot_in_box(tmp_path / "with")
    assert res["exit"] == 0 and "Fontconfig" not in res["stderr"], res
    bind = " --ro-bind-try /etc/fonts /etc/fonts"
    assert bind in bgc.RUN_ETC_BINDS
    monkeypatch.setattr(bgc, "RUN_ETC_BINDS", bgc.RUN_ETC_BINDS.replace(bind, ""))
    res = _plot_in_box(tmp_path / "without")
    assert res["exit"] == 0 and "Fontconfig error" in res["stderr"], res


@needs_bwrap
@pytest.mark.skipif(not (_user_site_matplotlib() and _box_sees_debian_matplotlib()),
                    reason="needs matplotlib in both the user site and Debian's tree")
def test_with_both_copies_the_box_imports_the_user_site_one_as_the_host_does(tmp_path, monkeypatch):
    """Both binds on (the default). The box must pick the copy the seat's own python3 picks (user
    site before dist-packages), so `run` and `request_run` import one matplotlib."""
    monkeypatch.delenv("SAGE_RUN_USER_SITE", raising=False)
    res = _plot_in_box(tmp_path)
    assert res["exit"] == 0 and "saved True" in res["stdout"], res
    origin = _mpl_origin(res)
    assert origin.startswith("/tmp/.local/"), res["stdout"]
    rel = origin.split("site-packages", 1)[1]
    import subprocess
    host = subprocess.run([sys.executable, "-c", "import os, matplotlib as m; "
                           "print(os.path.realpath(m.__file__))"],
                          capture_output=True, text=True, timeout=60).stdout.strip()
    assert host.endswith(rel) and "site-packages" in host and "/dist-packages/" not in host, (host, origin)


def test_a_command_line_sent_as_run_gets_back_the_call_it_meant():
    """cbp-being 2026-11-03..11-29: 9 pathless runs (8 {"command": "python3 x.py ..."}, one with
    its arguments double-encoded under ""), 0 recovered in the same beat on the bare refusal."""
    import json
    from sage.gateway.being_gate_client import run_names
    ctx = {"memory_root": "/home/x/inst", "member": "b"}

    def refusal(args):
        with pytest.raises(ValueError, match="needs a 'path'") as e:
            run_names(args, ctx)
        return str(e.value)

    r = refusal({"command": "python scratch/power-iter-drops.py --data scratch/eigenvalues_7.0.txt"})
    assert json.dumps({"path": "scratch/power-iter-drops.py", "data": ["scratch/eigenvalues_7.0.txt"]}) in r, r
    r = refusal({"command": "python3 scratch/verify-torch-in-sandbox.py"})
    assert json.dumps({"path": "scratch/verify-torch-in-sandbox.py"}) in r and "data" not in r.split("that is:")[1], r
    r = refusal({"command": "python3 e.py --lr 0.1"})
    assert "passes no command-line arguments" in r and "'--lr 0.1'" in r, r
    r = refusal({"": json.dumps({"path": "scratch/power-iter-drops.py"})})
    assert json.dumps({"path": "scratch/power-iter-drops.py"}) in r and "one text under the name ''" in r, r
    r = refusal({"command": "ls scratch"})
    assert "not a command line" in r, r
    # 2026-11-29T14 + 11-30T05:57Z: the same command line under `code` (3 of 14 pathless runs)
    r = refusal({"code": "python3 scratch/a0_pair_test.py"})
    assert json.dumps({"path": "scratch/a0_pair_test.py"}) in r and "You sent 'code'" in r, r
    # the plain refusal is unchanged when nothing was sent
    assert refusal({"path": ""}) == "run needs a 'path': a .py file in your home to execute"
    # the hint never makes a pathless call run
    with pytest.raises(ValueError):
        run_names({"command": "python3 e.py"}, ctx)
    # an absolute path inside its home comes back home-relative (11-11 04:36Z sent the full path)
    r = refusal({"command": "python /home/x/inst/m.py --data /home/x/inst/scratch/d.txt"})
    assert json.dumps({"path": "m.py", "data": ["scratch/d.txt"]}) in r, r


def test_code_or_a_value_sent_as_data_is_told_what_was_counted_and_the_route():
    """cbp-being 2026-11-29 08:19Z: data="eigenvalues_true = [10.0, 7.0, 3.0, 1.0, 0.1] * 20"
    was refused as "at most 8 'data' files (you gave 9)" and appealed as a miscount. All 20
    count refusals in its history were content, none a real list of 9+ files."""
    from sage.gateway.being_gate_client import run_command
    ctx = {"memory_root": "/home/x/inst", "member": "b"}
    with pytest.raises(ValueError) as e:
        run_command({"path": "scratch/p.py", "data": "eigenvalues_true = [10.0, 7.0, 3.0, 1.0, 0.1] * 20"}, ctx)
    msg = str(e.value)
    assert "at most" not in msg, "the count is not the diagnosis"
    assert "eigenvalues_true | = | [10.0 | 7.0" in msg and "split into 9" in msg
    assert "memory_edit" in msg and "memory_write" in msg and "no code, values or settings" in msg
    # a pasted script as a string (10-19 shape)
    with pytest.raises(ValueError, match="reads as code or a value"):
        run_command({"path": "e.py", "data": "import x\nprint(x.f(1))"}, ctx)
    # loose list forms are still lists of paths
    two = run_command({"path": "e.py", "data": ["a.py", "b.py"]}, ctx)
    assert run_command({"path": "e.py", "data": "[a.py, b.py]"}, ctx) == two
    assert run_command({"path": "e.py", "data": '"a.py"'}, ctx) == run_command({"path": "e.py", "data": ["a.py"]}, ctx)
    # a Python-literal list: single quotes are quoting, not part of the path (nomad-being, 12-22)
    assert run_command({"path": "e.py", "data": "['a.py', 'b.py']"}, ctx) == two
    assert run_command({"path": "e.py", "data": "['a.py']"}, ctx) == run_command({"path": "e.py", "data": ["a.py"]}, ctx)
    assert run_command({"path": "e.py", "data": "'a.py'"}, ctx) == run_command({"path": "e.py", "data": ["a.py"]}, ctx)
    # an empty quoted entry is no data, not a file named '' (legion review of #1029, note 1)
    none = run_command({"path": "e.py", "data": []}, ctx)
    assert run_command({"path": "e.py", "data": "['']"}, ctx) == none
    assert run_command({"path": "e.py", "data": "''"}, ctx) == none
    # a quoted path with a space is read whole, so the refusal names the space (note 2)
    with pytest.raises(ValueError) as e:
        run_command({"path": "e.py", "data": "['my file.py']"}, ctx)
    assert "'my file.py'" in str(e.value) and "whitespace" in str(e.value)
    # code inside a list entry is named as code on every list route (legion review of #1030, note 1)
    for shape in ("['x = 1', 'a.py']", '["x = 1", "a.py"]', ["x = 1", "a.py"], ["print(x)\nprint(y)"]):
        with pytest.raises(ValueError, match="reads as code or a value") as e:
            run_command({"path": "e.py", "data": shape}, ctx)
        assert "memory_edit" in str(e.value), shape
    # a code mark without whitespace is a legal path character, not code
    assert run_command({"path": "e.py", "data": ["f(1).py"]}, ctx) != none
    # padding is stripped before the check, as names strips it (legion review of #1031)
    one = run_command({"path": "e.py", "data": ["a.py"]}, ctx)
    for shape in (["a.py\n"], "['a.py\\n']", '["a.py\\n"]'):
        assert run_command({"path": "e.py", "data": shape}, ctx) == one, shape
    padded = run_command({"path": "e.py", "data": ["f(1).py"]}, ctx)
    assert run_command({"path": "e.py", "data": [" f(1).py"]}, ctx) == padded
    assert run_command({"path": "e.py", "data": ["f(1).py "]}, ctx) == padded
    with pytest.raises(ValueError) as e:
        run_command({"path": "e.py", "data": ["a.py", "\n"]}, ctx)
    assert "reads as code" not in str(e.value)


def test_a_mapping_of_names_to_pasted_scripts_is_told_to_write_the_files_first():
    # 9 of the 20: {"setup.py": "import subprocess\n..."}, raw newlines inside the JSON string
    from sage.gateway.being_gate_client import run_command
    ctx = {"memory_root": "/home/x/inst", "member": "b"}
    with pytest.raises(ValueError) as e:
        run_command({"path": "e.py", "data": '{"setup.py": "import sys\nprint(sys.argv)"}'}, ctx)
    msg = str(e.value)
    assert "a mapping" in msg and "file contents, not paths" in msg and "memory_write" in msg
    assert "send data=[\"import" not in msg, "its own script is not offered back as a path"


def test_the_count_refusal_lists_what_it_counted():
    from sage.gateway.being_gate_client import RUN_MAX_DATA, run_command
    ctx = {"memory_root": "/home/x/inst", "member": "b"}
    with pytest.raises(ValueError) as e:
        run_command({"path": "e.py", "data": ["d%d.md" % i for i in range(RUN_MAX_DATA + 3)]}, ctx)
    msg = str(e.value)
    assert "you gave 11: d0.md | d1.md" in msg and "d9.md | …" in msg and "d10.md" not in msg


@needs_sandbox
def test_a_pytest_failure_line_reaches_the_being_whole_not_cut_at_80_columns(tmp_path):
    """The box has no terminal, so pytest fitted each 'FAILED ... - <message>' line to 80 columns and
    ended it in '...'. cbp-being read a line cut as 'torc...' as a typo in its own file and 'fixed'
    torc -> torch on lines that were already right (2026-12-12/13; one edit spliced `import torchh`).
    A run whose script invokes pytest gets CI=1, under which pytest prints the summary line whole."""
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "test_long.py").write_text(
        "def test_long_message():\n"
        "    assert False, 'BCELoss=0.8888520002365112, BCEWithLogitsLoss=0.737869381904602 via torch.nn'\n")
    (home / "scratch" / "go.py").write_text(
        "import subprocess, sys\n"
        "r = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', 'test_long.py'],\n"
        "                   capture_output=True, text=True)\n"
        "print(r.stdout)\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/go.py", "data": ["scratch/test_long.py"]}))
    assert r.ok, r.error
    out = r.result["stdout"]
    if "No module named pytest" in out + r.result.get("stderr", ""):
        pytest.skip("pytest is not importable inside this box")
    failed = [l for l in out.splitlines() if l.startswith("FAILED")]
    assert failed, out
    assert "via torch.nn" in failed[0] and not failed[0].endswith("..."), failed[0]


_PRINTS_CI = "import os\nprint('CI is', os.environ.get('CI'))\n"


@needs_sandbox
@pytest.mark.parametrize("body", [
    _PRINTS_CI,
    "import os\n# pytest.main() would go here\nprint('run python -m pytest', 'CI is', os.environ.get('CI'))\n",
    "try:\n    import pytest\nexcept ImportError:\n    pass\n" + _PRINTS_CI,
])
def test_a_script_that_runs_no_pytest_keeps_the_environment_it_had(tmp_path, body):
    """CI is read by other libraries and by ordinary scripts (Nova on #982): only a pytest run gets it."""
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "plain.py").write_text(body)
    r = d._do_run(BeingIntent("run", {"path": "scratch/plain.py"}))
    assert r.ok and "CI is None" in r.result["stdout"], r.result


@pytest.mark.parametrize("kind", ["bwrap", "seatbelt"])
def test_both_run_boxes_set_ci_only_for_a_script_that_invokes_pytest(tmp_path, monkeypatch, kind):
    from sage.gateway import being_gate_client as B
    monkeypatch.setattr(B, "run_sandbox_kind", lambda: kind)
    home = tmp_path.resolve() / "inst"; (home / "scratch").mkdir(parents=True)
    ctx = {"memory_root": str(home), "member": "test-being"}
    (home / "scratch" / "t.py").write_text("import pytest\npytest.main([__file__])\n")
    (home / "scratch" / "p.py").write_text("print('pytest')\n")
    said = " --setenv CI 1 " if kind == "bwrap" else "CI=1"
    tested, plain = (B.run_command({"path": f"scratch/{n}.py"}, ctx) for n in "tp")
    assert said in tested and said not in plain


def test_a_script_outside_the_home_is_not_opened_to_decide_ci(tmp_path):
    """The line is composed before the law rules on the path, so nothing outside the home is read for it."""
    from sage.gateway.being_gate_client import _pytest_ci
    home = tmp_path / "inst"; home.mkdir()
    body = "import pytest\npytest.main()\n"
    (tmp_path / "out.py").write_text(body)
    (home / "in.py").write_text(body)
    (home / "link.py").symlink_to(tmp_path / "out.py")
    assert _pytest_ci("in.py", str(home)) and _pytest_ci(str(home / "in.py"), str(home))
    for name in (str(tmp_path / "out.py"), "../out.py", "link.py", "absent.py"):
        assert not _pytest_ci(name, str(home)), name


def test_check_says_ci_and_the_census_box_does_not(monkeypatch):
    """check's only program is pytest, so its box sets CI. The census measures the box an ordinary run gets."""
    from sage.gateway import being_gate_client as B, run_census
    monkeypatch.setattr(B, "run_sandbox_kind", lambda: "bwrap")
    pre = B.sandbox_prefix("/w/t")
    if pre:
        assert " --setenv CI 1 " in pre
    assert "CI" not in run_census.box_command("/tmp/stage")


def _traceback_of(tmp_path, body):
    """The stderr a real Python prints for `body`, run as t.py in an empty folder, which the box calls /work."""
    (tmp_path / "t.py").write_text(body)
    r = subprocess.run([sys.executable, "t.py"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1, r.stderr
    return r.stderr.replace(f"{tmp_path}/", "/work/")


@pytest.mark.parametrize("body", [
    'with open("scratch/out.md", "w") as f: pass\n',
    'open("scratch/out.md", mode="a")\n',
    'p = "scratch/out.md"\nopen(p, "w+b")\n',
    'from pathlib import Path\nPath("scratch/out.md").write_text("x")\n',
    'from pathlib import Path\nPath("scratch/out.md").open("w")\n',
    'import numpy as np\nnp.save("scratch/out.npy", np.zeros(2))\n',
    # the call split over lines: the traceback prints its first line only (review of #1028)
    'with open(\n    "scratch/out.md", "w"\n) as f:\n    pass\n',
    'if True:\n    f = open(\n        "scratch/out.md",\n        mode="a",\n    )\n',
    'open(\n    "scratch/out.md", "w"\n).write("x")\n',
    'from pathlib import Path\nPath("scratch/out.md").open(\n    "w")\n',
    # a read and a write on one line, and the write raised
    'open("t.py").read(); open("scratch/out.md", "w")\n',
    's = "é"; open("scratch/out.md", "w").write(s)\n',
])
def test_a_save_into_a_missing_folder_names_the_folder(tmp_path, body):
    """cbp-being, 2026-12-20: eight runs in three beats stopped on saving to scratch/, and it kept making the file."""
    from sage.gateway.hestia_dispatch import _run_note
    if "numpy" in body:
        pytest.importorskip("numpy")
    err = _traceback_of(tmp_path, body)
    note = _run_note(1, err, ["t.py"], sources={"t.py": body.encode()})
    assert "the folder 'scratch/', not the file" in note and "save to 'out." in note
    assert "request_run" not in note


@needs_bwrap
def test_the_headline_of_a_failed_save_names_the_folder_and_survives_compaction(tmp_path):
    """Through the verb: the being's window cuts the note, so the fact is in the headline, at its longest too."""
    import json
    from sage.gateway.being_tool_loop import HEADLINE_KEEP_MAX
    from sage.gateway.hestia_dispatch import _no_folder_said, _run_headline
    long = "s/" + "n" * 400 + ".md"
    err = ('Traceback (most recent call last):\n  File "/work/t.py", line 9, in <module>\n    main()\n'
           f'  File "/work/t.py", line 5, in main\n    with open("{long}", "w") as f:\n'
           f"FileNotFoundError: [Errno 2] No such file or directory: '{long}'\n")
    assert len(json.dumps(_run_headline(1, err, ["t.py"]) + " " + _no_folder_said(long))) < HEADLINE_KEEP_MAX
    d, home = _run_dispatcher(tmp_path)
    (home / "scratch" / "save.py").write_text("print('acc 0.5')\nopen('scratch/out.md', 'w').write('x')\n")
    (home / "scratch" / "out.md").write_text("made in the home first\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/save.py"})).result
    assert r["exit"] == 1 and "the folder 'scratch/', not the file" in r["headline"], r
    assert "request_run" not in r["note"]
    # the way out it names works, and a read still gets no such sentence
    (home / "scratch" / "save.py").write_text("print('acc 0.5')\nopen('out.md', 'w').write('x')\n")
    assert d._do_run(BeingIntent("run", {"path": "scratch/save.py"})).result["exit"] == 0
    (home / "scratch" / "save.py").write_text("open('scratch/out.md').read()\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/save.py"})).result
    assert r["exit"] == 1 and "not the file" not in r["headline"] + r["note"], r
    # both shapes of the review of #1028, with the source the verb passes
    (home / "scratch" / "save.py").write_text("open('out.txt', 'w').write(open('data/x.npy').read())\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/save.py"})).result
    assert r["exit"] == 1 and "not the file" not in r["headline"] + r["note"] and "request_run" in r["note"], r
    (home / "scratch" / "save.py").write_text("with open(\n    'scratch/out.md', 'w'\n) as f:\n    pass\n")
    r = d._do_run(BeingIntent("run", {"path": "scratch/save.py"})).result
    assert "not the file" in r["headline"] and "not the file" in r["note"] and "request_run" not in r["note"], r


@pytest.mark.parametrize("body", [
    'open("data/x.npy")\n',
    'open("data/x.npy", "r+")\n',
    'open("x.npy")\n',
    'from pathlib import Path\nPath("data/w").read_text()\n',
    # the line that raised is load's, though its caller's line opens a file to write
    'def load(p):\n    return open(p).read()\nopen("out.txt", "w").write(load("data/x.npy"))\n',
    # one line, one frame: the read inside the write raised (review of #1028)
    'open("out.txt", "w").write(open("data/x.npy").read())\n',
    'open("out.txt", "w").write(open(\n    "data/x.npy").read())\n',
    'with open(\n    "data/x.npy"\n) as f:\n    open("out.txt", "w")\n',
])
def test_a_missing_file_that_was_being_read_keeps_its_own_note(tmp_path, body):
    from sage.gateway.hestia_dispatch import _run_note
    note = _run_note(1, _traceback_of(tmp_path, body), ["t.py"], sources={"t.py": body.encode()})
    assert "not the file" not in note and "says nothing about your disk" in note


def test_a_data_file_out_of_reach_is_refused_as_data_not_as_path(tmp_path):
    """legion-being, 2026-12-28T21:09Z and 12-29T17:07Z: run(path='scratch/x.py', data=[<a file
    outside its reach>]) was told "run 'path' is outside anything you can reach" about the data
    entry. The refusal must name the argument that held the path."""
    from sage.gateway.being_gate_client import run_names
    home = tmp_path / "inst"; (home / "scratch").mkdir(parents=True)
    wt = tmp_path / "wt"; wt.mkdir()
    (home / "scratch" / "x.py").write_text("print(1)\n")
    away = tmp_path / "elsewhere" / "su.py"; away.parent.mkdir(); away.write_text("x = 1\n")
    ctx = {"memory_root": str(home), "member": "b", "worktree": str(wt)}
    with pytest.raises(ValueError) as e:
        run_names({"path": "scratch/x.py", "data": [str(away)]}, ctx)
    msg = str(e.value)
    assert "outside anything you can reach" in msg, msg
    assert msg.startswith("run 'data' is outside") and str(away) in msg, msg
    assert "run 'path' is outside" not in msg, msg
