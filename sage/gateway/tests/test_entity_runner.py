"""SAGE #834 S4: a seat-approved run executes as the being's account, through its own runner.

The runner is exercised in this process's own uid. Whether the kernel really runs the file as another account is
the cutover's check on a real machine (`ps -u <name>`); what is pinned here is who is served and what may run.
"""
import hashlib
import importlib.util
import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest

from sage.gateway import entity_runner as er

SEAT, BEING = 2002, 3000


def _file(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return hashlib.sha256(text.encode()).hexdigest()


def _req(rel, sha, **kw):
    return dict({"path": rel, "sha256": sha, "args": [], "timeout": 20}, **kw)


def test_an_approved_file_runs_in_the_beings_directory_and_reports_who_ran_it(tmp_path):
    sha = _file(tmp_path, "scratch/hello.py", "import os, sys\nprint('cwd', os.getcwd())\nprint('args', sys.argv[1:])\n"
                                               "print('cuda', repr(os.environ.get('CUDA_VISIBLE_DEVICES')))\nsys.exit(3)\n")
    got = er.handle(_req("scratch/hello.py", sha, args=["--n", "5"]), str(tmp_path), SEAT, [SEAT], own_uid=BEING)
    assert got["rc"] == 3 and not got["timed_out"] and got["ran_as_uid"] == BEING
    assert f"cwd {tmp_path}" in got["stdout"] and "args ['--n', '5']" in got["stdout"] and "cuda ''" in got["stdout"]
    sh = _file(tmp_path, "go.sh", "echo from-bash\n")
    assert er.handle(_req("go.sh", sh), str(tmp_path), SEAT, [SEAT], own_uid=BEING)["stdout"] == "from-bash\n"


def test_the_being_cannot_approve_its_own_run_and_an_unnamed_uid_is_not_served(tmp_path):
    sha = _file(tmp_path, "a.py", "print('ran')\n")
    mine = er.handle(_req("a.py", sha), str(tmp_path), BEING, [SEAT, BEING], own_uid=BEING)      # even if listed
    assert "cannot ask here" in mine["refused"] and "stdout" not in mine
    other = er.handle(_req("a.py", sha), str(tmp_path), 4444, [SEAT], own_uid=BEING)
    assert "uid 4444 is not a seat" in other["refused"]


def test_what_runs_is_the_bytes_the_seat_read_and_only_a_file_inside_the_directory(tmp_path):
    root = tmp_path / "instance"
    sha = _file(root, "a.py", "print('approved')\n")
    (root / "a.py").write_text("print('swapped after the read')\n")
    assert "changed after the seat read it" in er.handle(_req("a.py", sha), str(root), SEAT, [SEAT], own_uid=BEING)["refused"]
    outside = _file(tmp_path, "outside.py", "print('x')\n")
    for rel in ("../outside.py", str(tmp_path / "outside.py")):
        assert "not a file inside" in er.handle(_req(rel, outside), str(root), SEAT, [SEAT], own_uid=BEING)["refused"]
    os.symlink(tmp_path / "outside.py", root / "link.py")                       # a link that leaves the directory
    assert "not a file inside" in er.handle(_req("link.py", outside), str(root), SEAT, [SEAT], own_uid=BEING)["refused"]
    assert "not a file inside" in er.handle(_req("absent.py", "0" * 64), str(root), SEAT, [SEAT], own_uid=BEING)["refused"]
    for bad in ({"path": "a.py"}, _req("a.py", sha, args="--n 5"), _req("a.py", sha, timeout=0),
                _req("a.py", sha, timeout=er.MAX_TIMEOUT_S + 1), _req("a.py", sha, timeout="soon")):
        assert "refused" in er.handle(bad, str(root), SEAT, [SEAT], own_uid=BEING)


def test_what_runs_is_the_sealed_copy_that_was_hashed_not_the_path(tmp_path):
    """The file is read once; the interpreter gets that copy. A swap after the read changes nothing that runs."""
    sha = _file(tmp_path, "scratch/a.py", "import sys, helper\nprint('approved', sys.argv[0], helper.X)\n")
    _file(tmp_path, "scratch/helper.py", "X = 'sibling-import-still-works'\n")
    real = er.sealed_copy

    def swap_after_read(p):
        got = real(p)
        p.write_text("print('swapped')\n")                           # the being rewrites it before the run starts
        return got
    er.sealed_copy, keep = swap_after_read, er.sealed_copy
    try:
        got = er.handle(_req("scratch/a.py", sha), str(tmp_path), SEAT, [SEAT], own_uid=BEING)
    finally:
        er.sealed_copy = keep
    assert got["rc"] == 0, got["stderr"]
    assert "approved /proc/self/fd/" in got["stdout"] and "sibling-import-still-works" in got["stdout"]
    assert "swapped" not in got["stdout"]
    fd, _ = er.sealed_copy(tmp_path / "scratch" / "helper.py")
    with pytest.raises(OSError):
        os.write(fd, b"x")                                             # sealed: it can no longer be written
    os.close(fd)


def test_a_python_without_os_memfd_create_still_seals_the_copy(tmp_path, monkeypatch):
    """Conda's 3.12 (Legion's seat runner) has no os.memfd_create; the copy comes from libc and is sealed the same."""
    monkeypatch.delattr(os, "memfd_create", raising=False)
    p = tmp_path / "s.py"
    p.write_bytes(b"print('sealed')\n")
    fd, sha = er.sealed_copy(p)
    try:
        assert sha == hashlib.sha256(b"print('sealed')\n").hexdigest()
        assert os.pread(fd, 64, 0) == b"print('sealed')\n"
        with pytest.raises(OSError):
            os.write(fd, b"x")                                         # sealed: it can no longer be written
        assert open(f"/proc/self/fd/{fd}", "rb").read() == b"print('sealed')\n"   # what the interpreter is given
        import fcntl
        assert fcntl.fcntl(fd, 1034) & 0x000F == 0x000F                 # F_GET_SEALS: write, shrink, grow, seal
    finally:
        os.close(fd)


def test_a_file_too_large_to_be_an_approved_script_is_refused_unread(tmp_path, monkeypatch):
    monkeypatch.setattr(er, "MAX_SCRIPT", 16)
    sha = _file(tmp_path, "big.py", "print('x')\n" * 10)
    assert "larger than 16 bytes" in er.handle(_req("big.py", sha), str(tmp_path), SEAT, [SEAT], own_uid=BEING)["refused"]


def test_only_the_end_of_a_flood_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(er, "MAX_STREAM", 1000)
    sha = _file(tmp_path, "flood.py", "import sys\nsys.stdout.write('a' * 200000)\nsys.stdout.write('THE-END')\n")
    got = er.handle(_req("flood.py", sha), str(tmp_path), SEAT, [SEAT], own_uid=BEING)
    assert got["rc"] == 0 and len(got["stdout"]) == 1000 and got["stdout"].endswith("THE-END")


def test_a_child_left_behind_by_a_run_that_ended_normally_is_killed(tmp_path):
    mark = tmp_path / "late.txt"
    child = f"import time; time.sleep(3); open({str(mark)!r}, 'w').write('x')"
    sha = _file(tmp_path, "leave.py", "import subprocess, sys\n"
                f"subprocess.Popen([sys.executable, '-c', {child!r}],\n"
                "                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\nprint('parent done')\n")
    got = er.handle(_req("leave.py", sha), str(tmp_path), SEAT, [SEAT], own_uid=BEING)
    assert got["rc"] == 0 and "parent done" in got["stdout"]
    time.sleep(4)
    assert not mark.exists()


def test_with_scope_the_run_is_its_own_unit_and_that_unit_is_stopped_at_the_end(tmp_path, monkeypatch):
    pre = er.scope_prefix("sage-seat-run-1-2.scope", 90)
    assert pre[:3] == ["systemd-run", "--user", "--scope"] and "--unit=sage-seat-run-1-2.scope" in pre
    assert "RuntimeMaxSec=120" in pre and pre[-1] == "--"
    monkeypatch.setattr(er, "scope_prefix", lambda unit, timeout: [])      # no systemd in a test; the stop is what is pinned
    sha = _file(tmp_path, "a.py", "print('ran')\n")
    stops = []
    got = er.handle(_req("a.py", sha), str(tmp_path), SEAT, [SEAT], own_uid=BEING, scope=True,
                    run=lambda argv, **k: stops.append(argv))
    assert got["stdout"] == "ran\n" and len(stops) == 1
    assert stops[0][:3] == ["systemctl", "--user", "stop"] and stops[0][3].startswith("sage-seat-run-")


def test_output_already_read_is_kept_when_something_still_holds_the_pipe(tmp_path):
    """nomad's re-review: a child that leaves the process group keeps stdout open, so the reader never sees the
    end. What arrived before is still returned."""
    sha = _file(tmp_path, "hold.py", "import os, sys, time\nprint('before-detach', flush=True)\n"
                                     "if os.fork() == 0:\n    os.setsid()\n    time.sleep(15)\n    os._exit(0)\n")
    real_join = er.threading.Thread.join
    er.threading.Thread.join = lambda self, timeout=None: real_join(self, 1)
    try:
        got = er.handle(_req("hold.py", sha), str(tmp_path), SEAT, [SEAT], own_uid=BEING)
    finally:
        er.threading.Thread.join = real_join
    assert got["rc"] == 0 and "before-detach" in got["stdout"]


def test_a_run_past_its_timeout_is_killed_with_its_children_and_keeps_what_it_printed(tmp_path):
    sha = _file(tmp_path, "slow.py", "import subprocess, sys, time\nprint('started', flush=True)\n"
                                     "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\ntime.sleep(60)\n")
    t0 = time.time()
    got = er.handle(_req("slow.py", sha, timeout=1.5), str(tmp_path), SEAT, [SEAT], own_uid=BEING)
    assert got["timed_out"] and got["rc"] is None and "started" in got["stdout"] and time.time() - t0 < 20


def test_over_the_real_socket_the_kernel_names_the_caller_and_the_same_uid_is_refused(tmp_path):
    sha = _file(tmp_path, "a.py", "print('ran')\n")
    sock = er.socket_path(str(tmp_path / "home"))
    t = threading.Thread(target=er.serve, args=(sock, str(tmp_path), [os.getuid()]), kwargs={"once": True}, daemon=True)
    t.start()
    for _ in range(100):
        if Path(sock).is_socket():
            break
        time.sleep(0.05)
    assert oct(os.stat(sock).st_mode & 0o777) == "0o660"                       # the being and its group only
    got = er.ask(sock, "a.py", sha, [], 10, False)
    assert "cannot ask here" in got["refused"]                                  # this test is the "being" here
    t.join(5)


def test_a_line_that_is_not_a_request_gets_a_refusal_not_a_crash(tmp_path):
    sock = str(tmp_path / "s.sock")
    t = threading.Thread(target=er.serve, args=(sock, str(tmp_path), [1]), kwargs={"once": True}, daemon=True)
    t.start()
    for _ in range(100):
        if Path(sock).is_socket():
            break
        time.sleep(0.05)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
        c.connect(sock)
        c.sendall(b"not json\n")
        assert "refused" in json.loads(c.recv(4096).decode())
    t.join(5)


def test_no_seat_named_means_the_service_does_not_start(capsys):
    assert er.main(["serve", "--socket", "/x", "--root", "/y"]) == 2
    assert "nobody could be served" in capsys.readouterr().err


# --- the seat's side ---------------------------------------------------------------------------------------

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "seat_run_requests.py"
_spec = importlib.util.spec_from_file_location("seat_run_requests", _SCRIPT)
srr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srr)


def test_a_directory_the_seat_owns_runs_as_before(tmp_path):
    (tmp_path / "instance.json").write_text('{"lct_id": "lct-with-no-account-on-this-machine"}')
    assert srr.seat_route(tmp_path) == (tmp_path.resolve(), "")


class _As:
    """A stat result with another owner."""
    def __init__(self, real, uid):
        self._real, self.st_uid = real, uid

    def __getattr__(self, name):
        return getattr(self._real, name)


def _dirs_owned_by(monkeypatch, uid, only=None):
    """Make directories (all, or only those under `only`) read as owned by `uid`: the being's account, as the
    seat sees it. The owner is read by fstat on the opened directory, so that is what is changed."""
    import stat as _stat
    real = os.fstat

    def fstat(fd):
        st = real(fd)
        if not _stat.S_ISDIR(st.st_mode):
            return st
        if only is not None and not os.readlink(f"/proc/self/fd/{fd}").startswith(str(only)):
            return st
        return _As(st, uid)
    monkeypatch.setattr(os, "fstat", fstat)


def test_a_directory_another_account_owns_goes_through_its_runner_or_nothing_runs(tmp_path, monkeypatch):
    """pub, hub and nomad on #878. What decides is the owner, which the being cannot change; each thing it can
    change (the socket, the LCT in its files) and each failure of the lookup refuses, and never runs as the seat."""
    import pwd
    ran = []
    monkeypatch.setattr(srr, "run_child", lambda *a, **k: ran.append(a))
    home = tmp_path / "home"
    inst = tmp_path / "instance"
    inst.mkdir()
    acct = pwd.struct_passwd(("widget-01", "x", 3000, 3000, "", str(home), ""))
    _dirs_owned_by(monkeypatch, 3000)
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: acct)

    with pytest.raises(SystemExit) as e:                               # the socket is absent: removed, or never bound
        srr.seat_route(inst)
    assert "no runner is listening" in str(e.value) and "Nothing was run" in str(e.value)

    (inst / "instance.json").write_text("{}")                          # the LCT edited away: it is not consulted
    with pytest.raises(SystemExit):
        srr.seat_route(inst)

    def gone(uid):
        raise KeyError(uid)
    monkeypatch.setattr(pwd, "getpwuid", gone)                         # the lookup itself fails
    with pytest.raises(SystemExit) as e:
        srr.seat_route(inst)
    assert "could not be found" in str(e.value) and "Nothing was run" in str(e.value)

    monkeypatch.setattr(pwd, "getpwuid", lambda uid: acct)             # the runner is up: its socket is the answer
    sock = Path(er.socket_path(str(home)))
    sock.parent.mkdir(parents=True)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
        srv.bind(str(sock))
        assert srr.seat_route(inst) == (inst.resolve(), str(sock))
    assert not ran


def test_an_instance_path_that_cannot_be_read_refuses(tmp_path):
    with pytest.raises(SystemExit) as e:
        srr.seat_route(tmp_path / "absent")
    assert "could not read who owns" in str(e.value) and "Nothing was run" in str(e.value)


def test_a_link_at_the_instance_path_that_leads_to_a_seat_owned_directory_is_refused(tmp_path):
    """nomad's re-review, on the real filesystem: only a cutover leaves a link there, and a moved being's directory
    is its account's. A link into something this seat owns is the being pointing it at the operator's."""
    theirs = tmp_path / "operators-own"
    theirs.mkdir()
    (theirs / "a.py").write_text("print('the operator wrote this')\n")
    link = tmp_path / "instance"
    os.symlink(theirs, link)
    with pytest.raises(SystemExit) as e:
        srr.seat_route(link)
    assert "is a link" in str(e.value) and "Nothing was run" in str(e.value)


def test_the_directory_is_resolved_once_and_a_flip_after_that_cannot_reach_a_run_as_the_seat(tmp_path, monkeypatch):
    """hub's re-review. The being points the link at its own directory, then at one of the operator's. Whichever
    the single resolve lands on, the outcome is the runner or a refusal: the route is decided from the directory
    that resolve opened, and the file is resolved against the same root."""
    import inspect
    import pwd
    ran = []
    monkeypatch.setattr(srr, "run_child", lambda *a, **k: ran.append(a))
    beings, operators = tmp_path / "instance-real", tmp_path / "operators-own"
    for d in (beings, operators):
        d.mkdir()
        (d / "foo.py").write_text("print('x')\n")
    link = tmp_path / "instance"
    home = tmp_path / "home"
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: pwd.struct_passwd(("widget-01", "x", 3000, 3000, "", str(home), "")))
    _dirs_owned_by(monkeypatch, 3000, only=beings)

    os.symlink(beings, link)                                           # resolve lands in the being's directory
    with pytest.raises(SystemExit) as e:
        srr.seat_route(link)
    assert "go through that account's runner" in str(e.value)
    os.unlink(link)
    os.symlink(operators, link)                                        # resolve lands in the operator's
    with pytest.raises(SystemExit) as e:
        srr.seat_route(link)
    assert "is a link" in str(e.value)
    assert not ran

    src = inspect.getsource(srr._run)                                  # one resolve, and its root is what is used
    assert src.count("seat_route(") == 1 and "inst.resolve()" not in src
    assert "_target(root, args.path)" in src and "str(root), args.timeout" in src


def test_on_the_seats_own_path_a_file_another_account_owns_is_never_read_to_run(tmp_path, monkeypatch):
    f = tmp_path / "a.py"
    f.write_text("print('mine')\n")
    assert srr.read_as_the_seats_own(f) == b"print('mine')\n"
    real = os.fstat
    monkeypatch.setattr(os, "fstat", lambda fd: _As(real(fd), 3000))
    with pytest.raises(SystemExit) as e:
        srr.read_as_the_seats_own(f)
    assert "belongs to uid 3000" in str(e.value) and "Nothing was run" in str(e.value)
    monkeypatch.setattr(os, "fstat", real)
    os.symlink(f, tmp_path / "link.py")
    with pytest.raises(OSError):
        srr.read_as_the_seats_own(tmp_path / "link.py")               # a link is not followed


def test_a_runner_refusal_is_not_a_run_and_nothing_falls_back_to_the_seat(monkeypatch):
    ran = []
    monkeypatch.setattr(srr, "run_child", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(er, "ask", lambda *a, **k: {"refused": "the file changed after the seat read it; nothing ran"})
    with pytest.raises(SystemExit) as e:
        srr.run_as_entity("/s.sock", "a.py", "0" * 64, [], 10, False)
    assert "runner refused" in str(e.value) and "Nothing was run" in str(e.value) and not ran

    def down(*a, **k):
        raise ConnectionRefusedError("no listener")
    monkeypatch.setattr(er, "ask", down)
    with pytest.raises(SystemExit) as e:
        srr.run_as_entity("/s.sock", "a.py", "0" * 64, [], 10, False)
    assert "did not answer" in str(e.value) and "sage-seat-runner.service" in str(e.value) and not ran


def test_a_run_through_the_runner_comes_back_in_the_shape_the_receipt_expects(monkeypatch):
    monkeypatch.setattr(er, "ask", lambda *a, **k: {"rc": 0, "stdout": "ok\n", "stderr": "", "timed_out": False,
                                                    "ran_as_uid": os.getuid()})
    import pwd
    assert srr.run_as_entity("/s.sock", "a.py", "0" * 64, [], 10, False) == (0, "ok\n", "", False, pwd.getpwuid(os.getuid()).pw_name)
    monkeypatch.setattr(er, "ask", lambda *a, **k: {"rc": None, "stdout": "", "stderr": "", "timed_out": True, "ran_as_uid": 987654})
    assert srr.run_as_entity("/s.sock", "a.py", "0" * 64, [], 10, False)[3:] == (True, "uid 987654")
