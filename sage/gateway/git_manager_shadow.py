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
manager, a bundle git will not make) is an answer of its own, `asked: false`, and never fails the verb.
SAGE_GIT_MANAGER_TIMEOUT is ONE deadline for the whole ask, packaging included: the bundle and every
socket operation get only what is left of it, so the shadow never delays the verb past it. The caller is identified by the kernel (the socket's peer uid), not by
anything sent here: this module cannot claim to be anyone.
"""
from __future__ import annotations

import json
import os
import signal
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


class _BudgetSpent(Exception):
    """The one deadline for the whole ask passed; the shadow stops and the verb goes on."""


def _remaining(deadline: float, stage: str) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise _BudgetSpent(stage)
    return left


def _bundle(worktree: str, base_ref: str, bundle: Path, env: Optional[dict], deadline: float) -> Optional[str]:
    """`git bundle create` within what is left of the deadline. Returns an error line, or None on success.
    git runs in its own process group, and the whole group is killed when the budget runs out: a child of git
    still holding the output pipes would otherwise keep the wait going past the deadline."""
    p = subprocess.Popen(["git", "bundle", "create", str(bundle), f"{base_ref}..HEAD"], cwd=worktree, env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True)
    try:
        out, err = p.communicate(timeout=_remaining(deadline, "packaging the bundle"))
    except (subprocess.TimeoutExpired, _BudgetSpent):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.wait()
        raise _BudgetSpent("packaging the bundle") from None
    if p.returncode != 0:
        return f"bundle: {(err or out).strip()[-200:]}"
    return None


def _request(sock_path: str, header: dict, bundle: Path, deadline: float) -> dict:
    """One request: a JSON header line, the bundle bytes, then the manager's one JSON answer line. Every socket
    operation gets only what is left of `deadline`, never a fresh timeout of its own."""
    header = dict(header, bundle_bytes=bundle.stat().st_size)

    def budget(stage: str) -> None:
        s.settimeout(_remaining(deadline, stage))

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        budget("connecting to the manager")
        s.connect(sock_path)
        try:
            budget("sending the request")
            s.sendall((json.dumps(header) + "\n").encode())
            with open(bundle, "rb") as f:
                while chunk := f.read(1 << 20):
                    budget("sending the bundle")
                    s.sendall(chunk)
            s.shutdown(socket.SHUT_WR)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the manager answered early (a refusal before reading the bundle): read it
        data = b""
        try:
            while True:
                budget("waiting for the manager's answer")
                chunk = s.recv(65536)
                if not chunk:
                    break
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
    if a.get("code") == "law.unavailable":
        # not a refusal: the law gave no answer either way (NOVA, SAGE #973)
        line = "no decision: law.unavailable (the manager could not consult the law)"
        if a.get("reason"):
            line += f" — {str(a['reason'])[:160]}"
        return line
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
    budget = _timeout()
    deadline = started + budget   # ONE deadline for packaging and every socket operation (NOVA, SAGE #973)
    out: dict = {"verb": verb, "branch": branch, "base": base_ref, "socket": sock}
    try:
        with tempfile.TemporaryDirectory(prefix="sage-gm-") as td:
            bundle = Path(td) / "push.bundle"
            failed = _bundle(worktree, base_ref, bundle, env, deadline)
            if failed:
                out.update(asked=False, why=failed)
            else:
                header = {"verb": "push", "repo": os.environ.get(REPO_ENV) or "SAGE", "branch": branch,
                          "force": bool(force)}
                out.update(asked=True, answer=_request(sock, header, bundle, deadline))
    except (_BudgetSpent, socket.timeout) as e:
        stage = str(e) if isinstance(e, _BudgetSpent) else "waiting on the manager"
        out.update(asked=False, why=f"timeout: the {budget:g} s budget ran out {stage}")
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
