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
itself and refuses anything that leaves the directory or is not a regular file. The seat sends the sha256 of
the bytes it read; if the file no longer hashes to that, nothing runs, so what executes is what was approved.
The interpreter is chosen here (python for .py, bash otherwise), never sent by the caller.

One request per connection: a JSON line in, a JSON line out. The timeout is enforced here and kills the run's
whole process group.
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
from pathlib import Path
from typing import Iterable, Optional

MAX_REQUEST = 64 * 1024
MAX_STREAM = 4 * 1024 * 1024        # per stream, returned to the seat; more than a receipt ever shows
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


def child_environment(root: str, gpu: bool) -> dict:
    """The run's environment: this service's own (the being's unit environment), devices hidden unless --gpu was
    the seat's choice, the being's directory first on the import path. Nothing comes from the caller."""
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    if not gpu:
        env["CUDA_VISIBLE_DEVICES"] = ""
    env["PYTHONPATH"] = os.pathsep.join(x for x in (root, env.get("PYTHONPATH")) if x)
    return env


def handle(req: dict, root: str, caller: int, allow: Iterable[int], own_uid: Optional[int] = None) -> dict:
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
    if hashlib.sha256(p.read_bytes()).hexdigest() != sha:
        return refuse("the file changed after the seat read it; nothing ran")
    interp = [sys.executable] if p.suffix == ".py" else ["bash"]
    proc = subprocess.Popen(interp + [str(p)] + args, cwd=root, env=child_environment(root, bool(req.get("gpu"))),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    timed = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = proc.communicate()

    def text(b):
        return b[-MAX_STREAM:].decode("utf-8", "replace")
    return {"rc": None if timed else proc.returncode, "stdout": text(out), "stderr": text(err), "timed_out": timed,
            "ran_as_uid": own_uid}


def serve(sock_path: str, root: str, allow: Iterable[int], once: bool = False) -> None:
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
                    reply = handle(req, root, caller, allow) if isinstance(req, dict) else refuse("not a request")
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
    a = ap.parse_args(argv)
    if not a.allow_uid:
        print("--allow-uid is required: with no seat named, nobody could be served", file=sys.stderr)
        return 2
    serve(a.socket, a.root, a.allow_uid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
