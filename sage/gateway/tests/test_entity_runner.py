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


def test_with_no_account_the_seat_finds_no_runner_and_runs_as_before(tmp_path):
    (tmp_path / "instance.json").write_text('{"lct_id": "lct-with-no-account-on-this-machine"}')
    assert srr.entity_runner_socket(tmp_path) == ""
    assert srr.entity_runner_socket(tmp_path / "absent") == ""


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
