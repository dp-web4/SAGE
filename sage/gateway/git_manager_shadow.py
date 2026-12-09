"""Ask the git manager what it WOULD do with a being's push, before the push happens (git-manager M2).

The git manager (hestia `tools/git_manager.py`) is the account that will one day hold GitHub access for
every member: a caller sends its commits as a git bundle over a unix socket, the manager runs its
checks (attribution, author address, secret-shaped paths, token-shaped lines, workflow changes, the
member's own branch prefix, and hestia's law) and answers. In M2 it publishes nothing, so this asks it
in SHADOW: the being's pr_open / pr_amend / pr_sync still push the way they always have, and the
manager's answer rides along in the verb's result and in a local journal. A week of those answers is
M2's deliverable: which real requests would have been refused, and why, before any of them depend on it.

THE ASK COMES BEFORE THE PUSH. The manager refreshes its copy of the repository before it judges, and
"new" means unreachable from every branch that copy holds. Asked after the push, every commit is
already on the remote branch and the answer is always `nothing_to_publish`.

NEVER IN THE WAY. Off unless SAGE_GIT_MANAGER_SOCKET names the socket. Any failure (no socket, a slow
manager, a bundle git will not make) is an answer of its own, `asked: false`, and never fails or delays
the verb past the timeout. The caller is identified by the kernel (the socket's peer uid), not by
anything sent here: this module cannot claim to be anyone.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

SOCKET_ENV = "SAGE_GIT_MANAGER_SOCKET"
REPO_ENV = "SAGE_GIT_MANAGER_REPO"      # the manager's name for this repository; default SAGE
TIMEOUT_ENV = "SAGE_GIT_MANAGER_TIMEOUT"
DEFAULT_TIMEOUT = 90.0                  # the manager refreshes its copy first; a fetch can take a while
JOURNAL = "git_manager_shadow.jsonl"


def configured() -> Optional[str]:
    return (os.environ.get(SOCKET_ENV) or "").strip() or None


def _timeout() -> float:
    try:
        return max(5.0, float(os.environ.get(TIMEOUT_ENV) or DEFAULT_TIMEOUT))
    except ValueError:
        return DEFAULT_TIMEOUT


def _request(sock_path: str, header: dict, bundle: Path, timeout: float) -> dict:
    """One request: a JSON header line, the bundle bytes, then the manager's one JSON answer line."""
    header = dict(header, bundle_bytes=bundle.stat().st_size)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(sock_path)
        try:
            s.sendall((json.dumps(header) + "\n").encode())
            with open(bundle, "rb") as f:
                while chunk := f.read(1 << 20):
                    s.sendall(chunk)
            s.shutdown(socket.SHUT_WR)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the manager answered early (a refusal before reading the bundle): read it
        data = b""
        try:
            while chunk := s.recv(65536):
                data += chunk
        except ConnectionResetError:
            pass
    text = data.decode("utf-8", "replace").strip()
    if not text:
        raise RuntimeError("the manager closed without answering")
    return json.loads(text.splitlines()[-1])


def summarize(answer: dict) -> str:
    """One line a being can read inside its result window: what the manager would have done."""
    if not answer.get("asked"):
        return f"not asked: {answer.get('why', '?')}"
    a = answer.get("answer") or {}
    if a.get("ok"):
        return "would publish (advisory: the manager published nothing)"
    line = f"would refuse: {a.get('code', '?')}"
    if a.get("predicate"):
        line += f" [{a['predicate']}]"
    if a.get("reason"):
        line += f" — {str(a['reason'])[:160]}"
    if a.get("to_satisfy"):
        line += f" (to satisfy: {str(a['to_satisfy'])[:120]})"
    return line


def ask(worktree: str, branch: str, base_ref: str, verb: str, *, memory_root: Optional[str] = None,
        env: Optional[dict] = None, force: bool = False) -> Optional[dict]:
    """Ask the manager about pushing `base_ref..HEAD` of `worktree` to `branch`. None when not configured.

    Returns {"asked": bool, "answer"|"why", "summary", "ms", ...}. Never raises."""
    sock = configured()
    if not sock:
        return None
    started = time.monotonic()
    out: dict = {"verb": verb, "branch": branch, "base": base_ref, "socket": sock}
    try:
        with tempfile.TemporaryDirectory(prefix="sage-gm-") as td:
            bundle = Path(td) / "push.bundle"
            r = subprocess.run(["git", "bundle", "create", str(bundle), f"{base_ref}..HEAD"], cwd=worktree,
                               env=env, text=True, capture_output=True, timeout=120)
            if r.returncode != 0:
                out.update(asked=False, why=f"bundle: {(r.stderr or r.stdout).strip()[-200:]}")
            else:
                header = {"verb": "push", "repo": os.environ.get(REPO_ENV) or "SAGE", "branch": branch,
                          "force": bool(force)}
                out.update(asked=True, answer=_request(sock, header, bundle, _timeout()))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        out.update(asked=False, why=f"{type(e).__name__}: {e}"[:240])
    out["ms"] = int((time.monotonic() - started) * 1000)
    out["summary"] = summarize(out)
    if memory_root:
        try:
            rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **out}
            with open(Path(memory_root) / JOURNAL, "a") as f:
                f.write(json.dumps(rec, sort_keys=True) + "\n")
        except OSError:
            pass  # the answer still reaches the verb's result
    return out
