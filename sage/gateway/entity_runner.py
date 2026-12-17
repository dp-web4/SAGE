#!/usr/bin/env python3
"""A seat-approved run executes as the being's own account (SAGE #834, S4).

When a being asks a seat to run one of its files (request_run), the seat reads the file and decides. Until now
the seat then ran it itself, so the being's code executed as the operator. With this, the seat's decision is
unchanged and the execution moves: the being's account runs a small service on a unix socket in its home, and
the seat hands it the approved file's name. The code then runs as the being's uid, with the being's own
environment, and can open only what that account can open.

    python3 -m sage.gateway.entity_runner serve --socket <path> --root <instance dir> --allow-uid <operator uid>

WHO MAY ASK. The kernel names the caller's uid on the socket (SO_PEERCRED). Only the uids given with
--allow-uid are served. The being's own uid is refused even if listed: a run through this door is one a seat
approved, and the being cannot approve its own request by connecting to its own socket.

WHAT MAY RUN. One file, inside the instance directory, named relative to it. The service resolves the name
itself and refuses anything that leaves the directory or is not a regular file. The interpreter is chosen here
(python for .py, bash otherwise), never sent by the caller.

THE BYTES THAT RUN ARE THE BYTES THAT WERE HASHED (pub, hub and nomad on #878). The seat sends the sha256 of
what it read. The file is read here once, into a sealed in-memory file; the hash is taken of that, and the
interpreter is given that, never the path. The being's directory is writable by the being, so a check of the
path followed by a run of the path could run something else. This covers the approved file only: it can still
import other modules from the being's directory, which nobody hashed. That was so before this service too.

WHAT THE REPLY IS. The exit code and output come from a process of the being's account. The seat is told what
that account's runner said happened; it did not see the run itself.

One request per connection, one run at a time: a JSON line in, a JSON line out. A long run holds every other
request until it ends, and a caller that connects and sends nothing holds the line for the read timeout. That
is acceptable for one seat. Output is read as it comes and only the last MAX_STREAM bytes of each stream are
kept. The timeout is enforced here. When the run ends, on time or not, whatever is left in its process group
is killed; with --scope each run is also its own systemd scope, which is stopped at the end, so a child that
left the process group ends too.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path
from typing import Iterable, List, Optional

MAX_REQUEST = 64 * 1024
MAX_STREAM = 4 * 1024 * 1024        # per stream, returned to the seat; more than a receipt ever shows
MAX_SCRIPT = 8 * 1024 * 1024         # an approved file larger than this is refused, not read
MAX_TIMEOUT_S = 3600
SOCKET_NAME = "seat-run.sock"


def socket_path(home: str) -> str:
    """Where an account's runner listens: under its home, so the home's own mode decides who can reach it."""
    return os.path.join(home, ".local", "state", "sage", SOCKET_NAME)


def peer_uid(conn: socket.socket) -> int:
    cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", cred)[1]


def refuse(why: str) -> dict:
    return {"refused": why}


def resolve(root: str, rel: str) -> Optional[Path]:
    """The file `rel` names inside `root`, or None if it leaves the directory or is not a regular file."""
    base = Path(root).resolve()
    try:
        p = (base / rel).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if base != p and base not in p.parents:
        return None
    return p if p.is_file() else None


def child_environment(root: str, gpu: bool, script_dir: str = "") -> dict:
    """The run's environment: this service's own (the being's unit environment), devices hidden unless --gpu was
    the seat's choice, the being's directory first on the import path, then the script's own directory (which
    python would have added itself had it been given the path). Nothing comes from the caller."""
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    if not gpu:
        env["CUDA_VISIBLE_DEVICES"] = ""
    env["PYTHONPATH"] = os.pathsep.join(x for x in dict.fromkeys((root, script_dir, env.get("PYTHONPATH"))) if x)
    return env


# The kernel's numbers (linux/memfd.h, linux/fcntl.h). A Python built without them -- conda's 3.12 on Legion has no
# os.memfd_create and no fcntl.F_ADD_SEALS -- runs on a kernel that has the call all the same, so the runner asks
# libc for it rather than failing every approved run with AttributeError.
_MFD_CLOEXEC, _MFD_ALLOW_SEALING = 0x0001, 0x0002
_F_ADD_SEALS, _F_SEAL_SEAL, _F_SEAL_SHRINK, _F_SEAL_GROW, _F_SEAL_WRITE = 1033, 0x0001, 0x0002, 0x0004, 0x0008


def _memfd(name: str) -> int:
    """A sealable in-memory file, close-on-exec: from os where Python has it, else from libc."""
    if hasattr(os, "memfd_create"):
        return os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    import ctypes
    import ctypes.util
    libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
    fd = libc.memfd_create(name.encode(), _MFD_CLOEXEC | _MFD_ALLOW_SEALING)
    if fd < 0:
        e = ctypes.get_errno()
        raise OSError(e, f"memfd_create: {os.strerror(e)}")
    return fd


def sealed_copy(p: Path) -> Optional[tuple]:
    """(fd, sha256) of the file's bytes, read once into an in-memory file that can no longer be changed. None when
    the file is larger than MAX_SCRIPT."""
    with open(p, "rb") as f:
        data = f.read(MAX_SCRIPT + 1)
    if len(data) > MAX_SCRIPT:
        return None
    fd = _memfd("approved")
    try:
        os.write(fd, data)
        import fcntl
        fcntl.fcntl(fd, getattr(fcntl, "F_ADD_SEALS", _F_ADD_SEALS),
                    _F_SEAL_WRITE | _F_SEAL_SHRINK | _F_SEAL_GROW | _F_SEAL_SEAL)
    except BaseException:
        os.close(fd)
        raise
    return fd, hashlib.sha256(data).hexdigest()


def scope_prefix(unit: str, timeout: float) -> List[str]:
    """The run as its own systemd scope in the account's user manager, so everything it starts can be ended."""
    return ["systemd-run", "--user", "--scope", "--collect", "--quiet", f"--unit={unit}",
            "-p", f"RuntimeMaxSec={int(timeout) + 30}", "--"]


def _tail(stream, keep: list) -> None:
    """Read a pipe to its end, keeping only its last MAX_STREAM bytes. `keep[0]` holds what has arrived so far,
    so a pipe that something still holds open after the run (a child that left the process group) does not
    cost the output already read (nomad on #878)."""
    keep.append(b"")
    while True:
        chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
        if not chunk:
            break
        keep[0] = (keep[0] + chunk)[-MAX_STREAM:]


def handle(req: dict, root: str, caller: int, allow: Iterable[int], own_uid: Optional[int] = None,
           scope: bool = False, run=subprocess.run) -> dict:
    """Decide and run one request. Returns the reply."""
    own_uid = os.geteuid() if own_uid is None else own_uid
    if caller == own_uid:
        return refuse("the being's own account cannot ask here: a run through this door is one a seat approved")
    if caller not in set(allow):
        return refuse(f"uid {caller} is not a seat this runner serves")
    rel, sha = req.get("path"), req.get("sha256")
    args = req.get("args") or []
    if not isinstance(rel, str) or not isinstance(sha, str) or not isinstance(args, list) \
            or not all(isinstance(a, str) for a in args):
        return refuse("a request names a path, the sha256 of the approved bytes, and a list of string arguments")
    try:
        timeout = float(req.get("timeout", 0))
    except (TypeError, ValueError):
        timeout = 0
    if not 0 < timeout <= MAX_TIMEOUT_S:
        return refuse(f"a timeout between 0 and {MAX_TIMEOUT_S} s is required")
    p = resolve(root, rel)
    if p is None:
        return refuse(f"{rel!r} is not a file inside the being's directory")
    try:
        copy = sealed_copy(p)
    except OSError as e:
        return refuse(f"{rel!r} could not be read ({e.strerror or e}); nothing ran")
    if copy is None:
        return refuse(f"{rel!r} is larger than {MAX_SCRIPT} bytes; nothing ran")
    fd, have = copy
    try:
        if have != sha:
            return refuse("the file changed after the seat read it; nothing ran")
        interp = [sys.executable] if p.suffix == ".py" else ["bash"]
        unit = f"sage-seat-run-{os.getpid()}-{fd}.scope"
        argv = (scope_prefix(unit, timeout) if scope else []) + interp + [f"/proc/self/fd/{fd}"] + args
        proc = subprocess.Popen(argv, cwd=root, env=child_environment(root, bool(req.get("gpu")), str(p.parent)),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, pass_fds=(fd,))
    finally:
        os.close(fd)
    out, err = [], []
    readers = [threading.Thread(target=_tail, args=(proc.stdout, out), daemon=True),
               threading.Thread(target=_tail, args=(proc.stderr, err), daemon=True)]
    for t in readers:
        t.start()
    timed = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed = True
    try:                                   # on time or not: nothing of this run's process group outlives it
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    proc.wait()
    if scope:                              # and nothing that left the group outlives its scope
        try:
            run(["systemctl", "--user", "stop", unit], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass
    for t in readers:
        t.join(10)

    def text(got):
        return (got[0] if got else b"").decode("utf-8", "replace")
    return {"rc": None if timed else proc.returncode, "stdout": text(out), "stderr": text(err), "timed_out": timed,
            "ran_as_uid": own_uid}


def serve(sock_path: str, root: str, allow: Iterable[int], once: bool = False, scope: bool = False) -> None:
    allow = set(allow)
    Path(sock_path).parent.mkdir(parents=True, exist_ok=True)
    try:
        if Path(sock_path).is_socket():
            os.unlink(sock_path)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o117)                 # 0660: the being and its group (the seat's account), nobody else
    try:
        srv.bind(sock_path)
    finally:
        os.umask(old)
    srv.listen(4)
    while True:
        conn, _ = srv.accept()
        with conn:
            try:
                caller = peer_uid(conn)
                conn.settimeout(10)
                data = b""
                while b"\n" not in data and len(data) < MAX_REQUEST:
                    chunk = conn.recv(8192)
                    if not chunk:
                        break
                    data += chunk
                conn.settimeout(None)
                try:
                    req = json.loads(data.split(b"\n")[0].decode("utf-8"))
                    reply = handle(req, root, caller, allow, scope=scope) if isinstance(req, dict) else refuse("not a request")
                except ValueError:
                    reply = refuse("not a request")
                conn.sendall(json.dumps(reply).encode("utf-8") + b"\n")
            except OSError:
                pass
        if once:
            break
    srv.close()


def ask(sock_path: str, rel: str, sha256: str, args: list, timeout: float, gpu: bool) -> dict:
    """The seat's side: hand one approved file to the being's runner and wait for the result."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
        c.settimeout(timeout + 30)
        c.connect(sock_path)
        c.sendall(json.dumps({"path": rel, "sha256": sha256, "args": args, "timeout": timeout, "gpu": gpu}).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = c.recv(65536)
            if not chunk:
                break
            data += chunk
    return json.loads(data.decode("utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run seat-approved files as this account (SAGE #834 S4).")
    ap.add_argument("verb", choices=("serve",))
    ap.add_argument("--socket", required=True)
    ap.add_argument("--root", required=True, help="the being's instance directory")
    ap.add_argument("--allow-uid", action="append", type=int, default=[], help="a seat's uid (repeatable)")
    ap.add_argument("--scope", action="store_true", help="each run in its own systemd scope of this user manager")
    a = ap.parse_args(argv)
    if not a.allow_uid:
        print("--allow-uid is required: with no seat named, nobody could be served", file=sys.stderr)
        return 2
    serve(a.socket, a.root, a.allow_uid, scope=a.scope)
    return 0


if __name__ == "__main__":
    sys.exit(main())
