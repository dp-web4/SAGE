#!/usr/bin/env python3
"""The units a being runs as itself, and whether its account can reach what they need (SAGE #834, S4 groundwork).

Once a being has an account (entity_account.py), its beat, daemon and memory server become user units under its
own user manager, started from a read-only code deploy outside the operator's home. This file renders those
units from the account's own passwd entry, and checks, before anything is moved, that the account's uid can
reach each thing a beat needs. It changes nothing unless `install` is run as root with --apply.

    python3 sage/gateway/entity_units.py check   --instance <dir> --member <id> --model <m>
    python3 sage/gateway/entity_units.py render  --instance <dir> --member <id> --model <m>      # prints the units
    sudo python3 sage/gateway/entity_units.py install --instance <dir> --member <id> --model <m> --apply

No path is spelled twice: the home is the account's pw_dir, the code is CODE_ROOT's `current` link, the body's
directory and the endpoints are the machine's, given once on the command line and written into one environment
file the units share. `install` writes unit files and the slice cap and stops there. It does not move the being's
files, enable linger, or stop the operator's units: that cutover is a later slice, in a gap between beats.

The defaults are the first machine's (Sprout). What differs on another machine is said on the command line, not
edited here: `--no-body` (no cortex and no voice), `--python`, `--beat-arg=` and `--cap`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sage.gateway import entity_account as ea  # noqa: E402
from sage.gateway import entity_runner as er  # noqa: E402

CODE_ROOT = "/opt/sage"
# The URL SAGE's own hestia client sends (hestia_witness._ENDPOINT; a test holds the two equal). Named in the
# help and in readiness's fix, never written to a unit unasked.
HESTIA_ENDPOINT = "http://127.0.0.1:7711/mcp"
PYTHON = "/usr/bin/python3"
BEAT_TIMEOUT_S = 1500
#: What the beat is started with after its member, model and instance, unless --beat-arg names something else.
BEAT_ARGS = ("--max-steps", "8")
#: Per-unit caps, from sage/gateway/systemd/caps (measured on Sprout 2026-11-28). The slice cap is their sum: it
#: bounds everything the being's account runs, its own jobs included, and no unit alone can spend it all.
#: Another machine's measurements are given with --cap; a beat that peaks above MemoryMax is killed by it.
CAPS = {"sage-heartbeat": (900, 1200), "sage-daemon": (192, 320), "membot": (256, 400)}
TASKS_MAX = 64
#: What membot_server.py reads from MEMBOT_EMBED_BACKEND.
MEMBOT_EMBED = ("auto", "ollama", "st")
#: The units the being's own runs start inside (the beat's sandbox, the seat runner) get room for a run's threads.
#: A run shares its unit's task count, and a library that sizes a pool to the machine (OpenBLAS: one thread per
#: core) went over 64 at `import numpy` on a 32-core host: pthread_create failed and the run died with 139, a
#: segfault with nothing pointing at the cap (legion on #938, measured 2026-12-04; 512 is what fixed it live).
TASKS_MAX_RUNS = 512
RUNS_IN = ("sage-heartbeat",)


def tasks_max(unit: str) -> int:
    return TASKS_MAX_RUNS if unit in RUNS_IN else TASKS_MAX


#: What the being's processes create is writable by its own group. Until the record moves into hestia (S2a), a
#: seat still writes into the being's directory (its answers, its notes), and it does so as a member of the
#: being's group. The being is in no one else's group, so this opens nothing of anyone's to it.
UMASK = "0007"


def _caps(caps: dict, unit: str) -> str:
    high, mx = caps[unit]
    return (f"UMask={UMASK}\nMemoryAccounting=yes\nMemoryHigh={high}M\nMemoryMax={mx}M\n"
            f"MemorySwapMax={64 if mx < 1000 else 256}M\nTasksMax={tasks_max(unit)}\n")


def parse_caps(specs: Iterable[str]) -> Dict[str, Tuple[int, int]]:
    """{unit: (high, max)} in MiB from `UNIT=HIGH:MAX` strings. ValueError names the one that is wrong."""
    out = {}
    for spec in specs:
        unit, _, pair = spec.partition("=")
        if unit not in CAPS:
            raise ValueError(f"--cap {spec}: no unit named {unit!r} is capped (the units are {', '.join(CAPS)})")
        try:
            high, mx = (int(v) for v in pair.split(":"))
        except ValueError:
            raise ValueError(f"--cap {spec}: write it as UNIT=HIGH:MAX, two whole numbers of MiB") from None
        if not 0 < high <= mx:
            raise ValueError(f"--cap {spec}: MemoryHigh ({high}M) must be above 0 and not above MemoryMax ({mx}M)")
        out[unit] = (high, mx)
    return out


def layout(acct, member: str, model: str, body_dir: str, code: str = "", hestia_socket: str = "",
           model_url: str = "http://127.0.0.1:11434", membot_dir: str = "", machine: str = "",
           seat_uids: Iterable[int] = (), speak_socket: str = "", no_body: bool = False, python: str = "",
           beat_args: Iterable[str] = (), caps: Dict[str, Tuple[int, int]] = None, pending_events: str = "",
           beat_timeout: str = "", hestia_shared: str = "", hestia_endpoint: str = "", seat: str = "",
           membot_embed: str = "", git_manager_socket: str = "") -> dict:
    """Every path and name the units use, derived from the account. `acct` is a passwd entry.

    `no_body` is a statement about the machine: no cortex writes a body directory here and nothing speaks for
    it, so the units name neither. `python`, `beat_args` and `caps` replace PYTHON, BEAT_ARGS and entries of
    CAPS for a machine whose facts differ; left out, every rendered byte is what it was. `pending_events` names
    the pending set both the beat and the machine's waker write; with a body it defaults to one inside the body
    directory. With none and no path named it is one beside the wake door, in `pending_dir`, which `install`
    makes and opens to the being's group as it does the door; a path named is the operator's to make."""
    code = code or os.path.join(CODE_ROOT, "current")
    home = acct.pw_dir
    pending_dir = os.path.join(home, ".local", "state", "sage", "pending") if no_body and not pending_events else ""
    pending_events = pending_events or (os.path.join(pending_dir, "pending_events.json") if pending_dir else "")
    return {"name": acct.pw_name, "uid": acct.pw_uid, "home": home, "member": member, "model": model,
            "machine": machine or socket.gethostname(), "code": code, "python": python or PYTHON,
            "no_body": no_body, "pending_events": pending_events, "pending_dir": pending_dir,
            "beat_args": list(beat_args) or list(BEAT_ARGS), "caps": {**CAPS, **(caps or {})},
            "beat_timeout": beat_timeout or str(BEAT_TIMEOUT_S),
            "instance": os.path.join(home, "instance"), "body_dir": body_dir, "hestia_socket": hestia_socket,
            "hestia_shared": hestia_shared, "hestia_endpoint": hestia_endpoint,
            "seat": seat, "membot_embed": membot_embed or "auto", "git_manager_socket": git_manager_socket,
            "model_url": model_url, "membot_dir": membot_dir or os.path.join(os.path.dirname(code.rstrip("/")), "membot", "current"),
            "env_file": os.path.join(home, ".config", "sage", "entity.conf"),
            "runner_socket": er.socket_path(home), "seat_uids": sorted(set(seat_uids)),
            "speak_socket": speak_socket, "wake_door": os.path.join(home, ".local", "state", "sage", "wake"),
            "unit_dir": os.path.join(home, ".config", "systemd", "user"),
            "slice_dropin": f"/etc/systemd/system/user-{acct.pw_uid}.slice.d/50-sage-caps.conf"}


def render(lay: dict) -> Dict[str, str]:
    """{path: text} for the environment file, the user units, and root's slice drop-in."""
    L = lay
    env = [f"HOME={L['home']}", "PATH=/usr/local/bin:/usr/bin:/bin", "PYTHONUNBUFFERED=1",
           f"PYTHONPATH={L['code']}", f"SAGE_BODY_DIR={L['body_dir']}", f"SAGE_BEAT_TIMEOUT_S={L['beat_timeout']}",
           f"SAGE_MACHINE={L['machine']}", f"SAGE_MODEL={L['model']}", f"SAGE_BEING_INSTANCE={L['instance']}",
           f"OLLAMA_HOST={L['model_url']}", f"SAGE_PENDING_EVENTS={os.path.join(L['body_dir'], 'pending_events.json')}"]
    if L["no_body"]:
        # No cortex, so no body directory to name. Unset, the beat reads its body where it does on such a machine
        # today: under its own "~", where no provider writes and body.py creates nothing. Its pending set cannot
        # be left there (arousal.PENDING_PATH): a waker of another account would write its own "~". The layout
        # names one both write, added below; see ENTITY_ACCOUNTS.md.
        env = [e for e in env if not e.startswith(("SAGE_BODY_DIR=", "SAGE_PENDING_EVENTS="))]
    if L["beat_timeout"] == "infinity":
        # A beat with no bound declares none. Unset is what being_gate_client reads as "no bound declared";
        # activity.BEAT_TTL_S reads the variable as a whole number and would not start on a word.
        env = [e for e in env if not e.startswith("SAGE_BEAT_TIMEOUT_S=")]
    if L["pending_events"]:
        env = [e for e in env if not e.startswith("SAGE_PENDING_EVENTS=")] + [f"SAGE_PENDING_EVENTS={L['pending_events']}"]
    if L["hestia_socket"]:
        env.append(f"HESTIA_SOCKET={L['hestia_socket']}")
    if L["hestia_endpoint"]:
        # Hestia's shared gate takes the daemon's URL from HESTIA_ENDPOINT, or from a file under the caller's
        # hestia home. A being with an account of its own has no such home, so with neither its gate has no
        # daemon to ask and every act is `gate.degraded` (Thor, 2026-12-03). Over the socket the URL's host
        # and port are not used and its path is.
        env.append(f"HESTIA_ENDPOINT={L['hestia_endpoint']}")
    if L["hestia_shared"]:
        # being_gate_client reads this first when it looks for the law (_resolve_hestia_shared)
        env.append(f"HESTIA_SHARED_DIR={L['hestia_shared']}")
    if L["speak_socket"] and not L["no_body"]:
        env.append(f"SAGE_SPEAK_SOCKET={L['speak_socket']}")
    if L["seat"]:
        # The seat that composes the being's outward acts (being_gate_client.seat_name: pr_attribution and the
        # seed's "From the seat" header). Unset, both say they do not know (legion on #931).
        env.append(f"SAGE_SEAT={L['seat']}")
    if L.get("git_manager_socket"):
        # git-manager M2 (SAGE #973): pr_open / pr_amend / pr_sync ask the manager, in shadow, what it would do with
        # each push. Unset, they do not ask (git_manager_shadow.configured).
        env.append(f"SAGE_GIT_MANAGER_SOCKET={L['git_manager_socket']}")
    head =(f"# {L['member']} as its own account, {L['name']} (uid {L['uid']}). Rendered by sage/gateway/entity_units.py\n"
            f"# (SAGE #834): edit the command's arguments and render again, not this file.\n")
    u = L["unit_dir"]
    out = {L["env_file"]: head + "\n".join(env) + "\n"}
    out[os.path.join(u, "sage-heartbeat.service")] = head + f"""[Unit]
Description=SAGE being heartbeat ({L['member']}): one governed exploration beat
After=membot.service
Wants=membot.service

[Service]
Type=oneshot
WorkingDirectory={L['code']}
EnvironmentFile={L['env_file']}
ExecStart={L['python']} -m sage.gateway.heartbeat --member {L['member']} --model {L['model']} --instance {L['instance']} {' '.join(L['beat_args'])}
TimeoutStartSec={L['beat_timeout']}
StandardOutput=append:{L['instance']}/heartbeat.log
StandardError=inherit
{_caps(L['caps'], 'sage-heartbeat')}"""
    out[os.path.join(u, "sage-heartbeat.timer")] = head + """[Unit]
Description=SAGE being heartbeat after 30 minutes of inactivity

[Timer]
OnBootSec=10min
OnUnitInactiveSec=30min
RandomizedDelaySec=2min
Persistent=false
Unit=sage-heartbeat.service

[Install]
WantedBy=timers.target
"""
    out[os.path.join(u, "sage-heartbeat-wake.path")] = head + f"""[Unit]
Description=The wake door of {L['member']}: a waker of another account leaves a file here

[Path]
DirectoryNotEmpty={L['wake_door']}
Unit=sage-heartbeat-wake.service

[Install]
WantedBy=default.target
"""
    out[os.path.join(u, "sage-heartbeat-wake.service")] = head + f"""[Unit]
Description=Answer the wake door of {L['member']}: start a beat, or queue one behind the running beat
# The watcher starts this again whenever the door is not empty when it ends. A run takes every knock that is
# there, so a burst is a few starts; the limit is sized well above that. If it is ever hit the watcher fails
# with it and the door is shut: `systemctl --user status sage-heartbeat-wake.path` shows that.
StartLimitIntervalSec=60
StartLimitBurst=30

[Service]
Type=oneshot
WorkingDirectory={L['code']}
EnvironmentFile={L['env_file']}
ExecStart={L['python']} -m sage.gateway.wake_door {L['wake_door']}
UMask={UMASK}
"""
    out[os.path.join(u, "sage-daemon.service")] = head + f"""[Unit]
Description=SAGE daemon ({L['member']})

[Service]
Type=simple
WorkingDirectory={L['code']}
EnvironmentFile={L['env_file']}
Environment=SAGE_EXPERIENCE_PATH={L['instance']}/experience_buffer_rs.jsonl
Environment=SAGE_TRUST_PATH={L['instance']}/peer_trust_rs.json
Environment=SAGE_CHAT_HISTORY_PATH={L['instance']}/chat_history.jsonl
# The window the beat resolved, so the daemon asks the shared model for the same one (#924).
Environment=SAGE_NUM_CTX_FILE={L['instance']}/beat_num_ctx
ExecStart={L['code']}/bin/sage-daemon
Restart=on-failure
RestartSec=30
{_caps(L['caps'], 'sage-daemon')}
[Install]
WantedBy=default.target
"""
    out[os.path.join(u, "membot.service")] = head + f"""[Unit]
Description=Memory server for {L['member']} (its own cartridges, in its home)

[Service]
Type=simple
WorkingDirectory={L['membot_dir']}
EnvironmentFile={L['env_file']}
Environment=MEMBOT_EMBED_BACKEND={L['membot_embed']}
Environment=MEMBOT_DATA_DIR={L['home']}/membot
ExecStart={L['membot_dir']}/.venv/bin/python {L['membot_dir']}/membot_server.py --transport http --host 127.0.0.1 --port 8010 --writable --mount {L['member']}
Restart=on-failure
RestartSec=5
{_caps(L['caps'], 'membot')}
[Install]
WantedBy=default.target
"""
    out[os.path.join(u, "sage-seat-runner.service")] = head + f"""[Unit]
Description=Runs seat-approved files as {L['name']} ({L['member']})

[Service]
Type=simple
WorkingDirectory={L['code']}
EnvironmentFile={L['env_file']}
ExecStart={L['python']} -m sage.gateway.entity_runner serve --socket {L['runner_socket']} --root {L['instance']} --scope {' '.join(f'--allow-uid {n}' for n in L['seat_uids'])}
Restart=on-failure
RestartSec=5
{_caps(L['caps'], 'sage-heartbeat')}
[Install]
WantedBy=default.target
"""
    high, mx = (sum(v[i] for v in L["caps"].values()) + L["caps"]["sage-heartbeat"][i] for i in (0, 1))
    # The same sum for tasks: each capped unit once, and the beat's caps a second time for the seat runner.
    tasks = sum(tasks_max(u) for u in L["caps"]) + tasks_max("sage-heartbeat")
    out[L["slice_dropin"]] = (f"# Everything {L['name']} (uid {L['uid']}) runs, together: the sum of its units' caps (SAGE #834).\n"
                              f"[Slice]\nMemoryAccounting=yes\nMemoryHigh={high}M\nMemoryMax={mx}M\nTasksMax={tasks}\n")
    return out


def _tcp(url: str) -> Tuple[bool, str]:
    u = urlparse(url)
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=3):
            return True, ""
    except OSError as e:
        return False, str(e)


GIT_MANAGER_ROW = "the git manager's socket (its pushes are asked about in shadow; it is known there by its uid)"


def readiness(lay: dict) -> List[dict]:
    """One row per thing a beat needs: what it is, where, and whether the account's uid can reach it now.

    File reach is computed from mode bits for the account's uid and its one group (entity_account.can_reach), so
    it answers for the being and not for whoever runs the check. A loopback endpoint answers any local uid, so
    it is only tried.
    """
    uid, gids = lay["uid"], {lay["uid"]}
    rows = []

    def path(what, p, want=os.R_OK, fix=""):
        ok, why = ea.can_reach(p, uid, gids, want)
        rows.append({"what": what, "where": p, "ok": ok, "why": why, "fix": "" if ok else fix})

    path("the code it runs", os.path.join(lay["code"], "sage", "gateway", "heartbeat.py"),
         fix="deploy the code read-only outside the operator's home (deploy_code.sh)")
    path("the interpreter", lay["python"], os.R_OK | os.X_OK)
    path("the daemon binary", os.path.join(lay["code"], "bin", "sage-daemon"), os.R_OK | os.X_OK,
         fix="deploy_code.sh copies it when the release build exists")
    path("its instance directory (its own, to write)", lay["instance"], os.R_OK | os.W_OK,
         fix="the cutover moves the being's files here and gives them to the account")
    if lay["no_body"]:
        # Declared absent, not forgotten: the row stays, so a reader sees the question was answered.
        rows.append({"what": "the body's directory (perception and gaze)", "where": NO_BODY, "ok": True, "why": "", "fix": ""})
    else:
        path("the body's perception (read)", os.path.join(lay["body_dir"], "perception.json"),
             fix="set SAGE_BODY_DIR, for the cortex and here, to a directory outside the operator's home")
        path("the body's directory (it writes its gaze there)", lay["body_dir"], os.R_OK | os.W_OK,
             fix="an ACL entry for the account on that directory (a grant, like any reach outside its home)")
    path("the memory server's code", os.path.join(lay["membot_dir"], "membot_server.py"),
         fix="deploy membot read-only beside the SAGE code (deploy_membot.sh)")
    path("the memory server's environment", os.path.join(lay["membot_dir"], ".venv", "bin", "python"),
         os.R_OK | os.X_OK, fix="deploy_membot.sh copies the checkout's virtual environment with the code")
    if lay["hestia_socket"]:
        path("hestia's socket (it is known there by its uid)", lay["hestia_socket"], os.R_OK | os.W_OK,
             fix="hestia serve --unix, and the uid in hestia's caller map (setup_entity_user.sh --hestia-home); "
                 "hestia as a system unit, not a sandboxed --user one, which sees other uids as 65534 (hestia #1784)")
    else:
        rows.append({"what": "hestia's socket (it is known there by its uid)", "where": "(none given)", "ok": False,
                     "why": "no --hestia-socket: over TCP hestia cannot tell which uid is calling",
                     "fix": "hestia serve --unix, then pass --hestia-socket"})
    # The law its gate client imports. hestia installs it inside the operator's hestia home, which is closed to
    # other accounts, so under its own uid the being needs a published copy, and that copy has to BE the installed
    # law: a being judged by a stale copy is judged by another law than its seats. Asked only where the being
    # reaches hestia by its own uid (a socket is named) or a copy is named; Thor's first beat under its own
    # account had a ready socket and failed closed on every intent for want of this row (2026-12-03).
    if lay["hestia_shared"]:
        from sage.gateway import publish_hestia_shared as law
        path(LAW_ROW, os.path.join(lay["hestia_shared"], law.CORE),
             fix="publish_hestia_shared.py --apply, as the operator")
        if rows[-1]["ok"]:
            installed = law.installed_dir()
            if os.path.isdir(installed):
                same, why = law.compare(installed, lay["hestia_shared"])
                if same:
                    # the same bytes behind a path somebody else could repoint or rewrite are not the same law
                    same, why = law.protection(lay["hestia_shared"])
                rows.append({"what": LAW_SAME_ROW, "where": lay["hestia_shared"], "ok": same,
                             "why": "" if same else why,
                             "fix": "" if same else "publish_hestia_shared.py --apply, and its path unit so it follows hestia's deploys"})
            else:
                rows.append({"what": LAW_SAME_ROW, "where": lay["hestia_shared"], "ok": False,
                             "why": f"the installed law at {installed} cannot be read from this account, so the "
                                    "copy cannot be compared with it",
                             "fix": "run the check as the operator whose hestia home it is (or set HESTIA_HOME)"})
        # That law's gate finds the daemon by HESTIA_ENDPOINT or by a file in a hestia home; this account has no
        # such home. Asked where the law is: that is where hestia's own gate runs under this uid.
        # THREE QUESTIONS, NOT ONE (codex on #914): that a URL is named does not show anything answers at it,
        # and that something answers this check does not show the daemon will know the BEING there. The first
        # is a fact about the units; the second is tried, as whoever runs the check; the third cannot be shown
        # before the being acts under its own uid, and says UNKNOWN instead of ok.
        rows.append({"what": ENDPOINT_ROW, "where": lay["hestia_endpoint"] or "(none given)",
                     "ok": bool(lay["hestia_endpoint"]),
                     "why": "" if lay["hestia_endpoint"] else
                            "no --hestia-endpoint: hestia's gate would have no daemon to ask under this account, "
                            "and every act would be gate.degraded",
                     "fix": "" if lay["hestia_endpoint"] else f"pass --hestia-endpoint (hestia's default is {HESTIA_ENDPOINT})"})
        if lay["hestia_endpoint"]:
            ok, why = hestia_answers(lay["hestia_endpoint"], lay["hestia_socket"])
            via = f" through {lay['hestia_socket']}" if lay["hestia_socket"] else ""
            rows.append({"what": ENDPOINT_ANSWERS_ROW, "where": lay["hestia_endpoint"] + via, "ok": ok, "why": why,
                         "fix": "" if ok else "the URL's path must be the one hestia serves MCP on, and hestia must "
                                              "be listening there (hestia serve --unix for a socket)"})
            rows.extend(gate_as_being_rows(lay))
    elif lay["hestia_socket"]:
        rows.append({"what": LAW_ROW, "where": "(none given)", "ok": False,
                     "why": "no --hestia-shared: the installed law is inside the operator's hestia home, which this "
                            "account cannot read, and every intent would fail closed (gate.unreachable)",
                     "fix": "publish_hestia_shared.py --apply, then pass --hestia-shared <root>/current"})
    # The wake door: made by install with its parents (an existing ~/.local at 0700 would shut it), and written
    # by each seat's account through the being's group. Answered here for that account AS a member of the group;
    # whether it really is one is `id <account>`, and a running user manager has it only after it restarts.
    for seat in lay["seat_uids"] or [None]:
        if seat is None:
            rows.append({"what": WAKE_DOOR_ROW, "where": lay["wake_door"], "ok": False,
                         "why": "no --seat-uid: nobody outside the account is named to wake it",
                         "fix": "pass --seat-uid for the account the presence feeder and the seat run as"})
            continue
        ok, why = ea.can_reach(lay["wake_door"], seat, {uid}, os.R_OK | os.W_OK)
        rows.append({"what": WAKE_DOOR_ROW, "where": f"{lay['wake_door']} (for uid {seat}, in the being's group)",
                     "ok": ok, "why": why,
                     "fix": "" if ok else "install makes it; if a parent already exists closed, open it to the group"})
    rows.extend(seat_run_rows(lay))
    rows.append(hub_identity_row(lay))
    if lay["no_body"]:
        # Without a body directory nothing else names a set both sides share: the beat's default is under the
        # being's own home, the waker's under its account's, and events written to one are lost without an
        # error. So the directory is asked about twice: for the being, and for each waker as the door is.
        where = os.path.dirname(lay["pending_events"])
        fix = ("install makes it beside the wake door; if a parent already exists closed, open it to the group"
               if lay["pending_dir"] else
               "the beat and the machine's waker both write it: put it where both accounts can (a group or an ACL)")
        path(PENDING_ROW, where, os.R_OK | os.W_OK | os.X_OK, fix=fix)
        for seat in lay["seat_uids"]:
            ok, why = ea.can_reach(where, seat, {uid}, os.R_OK | os.W_OK | os.X_OK)
            rows.append({"what": PENDING_ROW, "where": f"{where} (for uid {seat}, in the being's group)",
                         "ok": ok, "why": why, "fix": "" if ok else fix})
    if lay["no_body"]:
        rows.append({"what": "the body's voice (it speaks through the machine's speak service)", "where": NO_BODY,
                     "ok": True, "why": "", "fix": ""})
    elif lay["speak_socket"]:
        path("the body's voice (it speaks through the machine's speak service)", lay["speak_socket"], os.R_OK | os.W_OK,
             fix="run sage.embodiment.speak_service as the machine's account, with --allow-uid for this account")
    else:
        rows.append({"what": "the body's voice (it speaks through the machine's speak service)", "where": "(none given)",
                     "ok": False, "why": "no --speak-socket: this account cannot reach the machine's audio session itself",
                     "fix": "run sage.embodiment.speak_service as the machine's account, then pass --speak-socket"})
    if lay.get("git_manager_socket"):
        # Asked only when named: the shadow ask is optional, and absent it never fails a verb. Named and out of
        # reach, every ask would answer "not asked" for a week nobody meant to spend that way.
        path(GIT_MANAGER_ROW, lay["git_manager_socket"], os.R_OK | os.W_OK,
             fix="the git manager's system unit (hestia tools/git_manager.service.example) makes its socket for "
                 "every local account; it knows the being by uid from its members file")
    ok, why = _tcp(lay["model_url"])
    rows.append({"what": "the model server", "where": lay["model_url"], "ok": ok, "why": why,
                 "fix": "" if ok else "start the model server"})
    return rows


def describe(rows: List[dict]) -> str:
    out = []
    for r in rows:
        if r.get("unknown"):
            # Not a pass and not a block: a question this check cannot answer, said where a reader looks.
            out.append(f"UNKNOWN  {r['what']}: {r['where']}")
            out.append(f"         {r['why']}")
            continue
        out.append(f"{'ok     ' if r['ok'] else 'BLOCKED'}  {r['what']}: {r['where']}")
        if not r["ok"]:
            out.append(f"         refused at {r['why']}")
            if r["fix"]:
                out.append(f"         needs: {r['fix']}")
    n = sum(not r["ok"] for r in rows)
    unknown = sum(bool(r.get("unknown")) for r in rows)
    if n:
        out.append(f"\n{n} of {len(rows)} blocked." + (f" {unknown} unknown." if unknown else ""))
    elif unknown:
        out.append(f"\n{len(rows) - unknown} of {len(rows)} reachable by the account; {unknown} UNKNOWN, not shown "
                   f"by this check.")
    else:
        out.append(f"\nAll {len(rows)} reachable by the account.")
    return "\n".join(out)


def hestia_answers(endpoint: str, socket_path: str = "", timeout: float = 3.0) -> Tuple[bool, str]:
    """(True, "") when an MCP `initialize` sent to `endpoint` is answered as MCP; else (False, why).

    Through `socket_path` when one is named, with no fallback to TCP, as the being's calls go. `initialize` opens
    a session and claims no member: nothing is asked in the being's name and nothing is recorded as its act. The
    peer the daemon sees is whoever runs this check, so a pass says the listener and the path are right and says
    nothing about how the daemon will know the being."""
    import json
    import urllib.error
    import urllib.request
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                       "clientInfo": {"name": "sage-entity-units-check", "version": "1"}}}
    req = urllib.request.Request(endpoint, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream"})
    from sage.gateway import hestia_witness as hw
    try:
        if socket_path:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), hw._UnixHandler(socket_path))
            text = opener.open(req, timeout=timeout).read().decode("utf-8", errors="replace")
        else:
            text = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code} from hestia at this path (the listener is there; the path is not MCP's)"
    except Exception as e:  # no listener, refused, timed out: all are "not shown to answer"
        return False, f"no answer: {type(e).__name__}: {e}"
    reply = hw._parse(text)
    if isinstance(reply.get("result"), dict) and reply["result"].get("protocolVersion"):
        return True, ""
    return False, f"answered, but not as MCP initialize: {text[:120]!r}"


# ASKED AS THE BEING, WHEN THIS CHECK CAN BE THE BEING (thor 2026-12-04). thor-being's instance moved to its own
# home on 12-02 and nobody granted it that path: for two days every memory_read/memory_write in its OWN home was
# refused mrh.path, and with --gate-only the refusals were not even witnessed, so it read as an outage. Every row
# here was ok. The being itself suggested the row: after any hestia or unit change, ask the gate, as the being,
# whether its own instance is admitted. Only root can ask as another uid (the socket knows the caller by its uid),
# so run as anyone else both rows stay UNKNOWN, as the second one always was.
# NARROWED TO WHAT IT SHOWS (NOVA on #940): the grant table, read with the gate's own semantics, gives r and w on a
# file inside the instance. It is not a live act, so it does not show that a memory_read or memory_write will pass
# every other rule; the beat's own receipts show that.
HOME_GRANT_ROW = ("its grants give it read and write on files in its own instance "
                  "(asked as the being; the grant table, not a live act)")
#: The file the row asks about: a child of the instance, so an exact grant on the directory alone does not pass.
HOME_PROBE_FILE = "journal.md"
# Run under the being's uid with the published law importable. The roots come from the gate's own
# `scope_roots_with_modes` (the helper it publishes for consumers that confine acts the way it does): full grants
# as rwed, narrowed ones with their modes, each with whether it is recursive. The read-only floor is added as r.
_SNAPSHOT_PROBE = """
import json, os, sys, types
sys.path.insert(0, os.environ["HESTIA_SHARED_DIR"])
import hestia_gate_mechanism as m
import hestia_gate_core as core
s = m._fetch_policy_snapshot_uncached(sys.argv[1], "sage-raising", None, declares_review_door=False, deadline=None)
if s is None:
    print("null"); sys.exit(0)
ws = sys.argv[2]
# THE GATE'S OWN PARSERS, the way it builds its policy from this snapshot (hestia_gate_core: scope from
# _parse_scope_entries, mode_scope from _parse_mode_scope). in_scope_modes arrives as [{"entry", "modes"}, ...];
# tuple() of such a dict is its KEYS, which read every narrowed grant as entry "entry", modes "modes" (thor 12-05:
# the first narrowed grant, a read-only one on the law copy, would have been invisible to this row).
def parse(raw):
    try:
        return tuple(core._parse_scope_entries(raw)) if isinstance(raw, list) else ()
    except Exception:
        return ()
pol = types.SimpleNamespace(scope=parse(s.get("in_scope")), mode_scope=core._parse_mode_scope(s.get("in_scope_modes")))
roots = [[r, bool(rec), modes] for r, rec, modes in core.scope_roots_with_modes(pol, ws)]
roots += [[r, bool(rec), "r"] for r, rec in core._scope_roots_with_reach(list(parse(s.get("in_scope_read"))), ws)]
print(json.dumps({"member_id": s.get("member_id"), "source": s.get("source"), "in_scope": s.get("in_scope"),
                  "in_scope_modes": s.get("in_scope_modes"), "roots": roots}))
"""


def ask_gate_as_being(lay: dict, timeout: float = 30.0) -> Tuple[object, str]:
    """(snapshot subset with the gate's grant roots, "") fetched the way the being's gate client fetches it, under
    the being's uid; (None, why) when it cannot be asked or nothing came back. Root only: anyone else would be asking
    as themselves."""
    import json
    import subprocess
    if os.geteuid() != 0:
        return None, "not shown by this check: only root can ask hestia as the being's uid; run the check as root"
    env = [f"HESTIA_SHARED_DIR={lay['hestia_shared']}", f"HESTIA_ENDPOINT={lay['hestia_endpoint']}",
           "PATH=/usr/bin:/bin", f"HOME={lay['home']}"]
    if lay["hestia_socket"]:
        env.append(f"HESTIA_SOCKET={lay['hestia_socket']}")
    try:
        r = subprocess.run(["runuser", "-u", lay["name"], "--", "env", "-i", *env, lay["python"], "-c",
                            _SNAPSHOT_PROBE, lay["member"], lay["instance"]], capture_output=True, text=True,
                           timeout=timeout, cwd="/")
    except Exception as e:
        return None, f"could not run the probe as {lay['name']}: {type(e).__name__}: {e}"
    try:
        snap = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return None, f"the probe as {lay['name']} printed no snapshot (exit {r.returncode}): {r.stderr.strip()[-300:]}"
    if snap is None:
        return None, "hestia returned no policy snapshot to the being's uid (unreachable, or the uid is unknown there)"
    return snap, ""


def held_modes(path: str, roots) -> str:
    """The grant modes `roots` ([root, recursive, modes] as the gate lists them) give on `path`: a root covers itself,
    and what lies under it only when recursive. Path components, not string prefixes."""
    # REAL PATHS, as the gate compares them: it resolves a grant's root (the law copy's `current` is a link into
    # shared/builds/<hash>, and the root arrives resolved) and the act's path alike.
    path = os.path.realpath(path)
    held = set()
    for root, recursive, modes in roots or []:
        root = os.path.realpath(root)
        if path == root or (recursive and path.startswith(root.rstrip("/") + "/")):
            held |= set(modes)
    return "".join(m for m in "rwed" if m in held)


def gate_as_being_rows(lay: dict, ask=None) -> List[dict]:
    """GATE_AS_BEING_ROW and HOME_GRANT_ROW, answered by asking as the being when this check can; UNKNOWN when not.
    The second depends on the first: a policy that is not this member's live one shows nothing about its grants."""
    uid = lay["uid"]
    snap, why = (ask or ask_gate_as_being)(lay)
    if snap is None:
        unknown = why.startswith("not shown")
        row = {"ok": unknown, "unknown": unknown, "why": why,
               "fix": "" if unknown else "hestia's caller map must name this uid as the member (setup_entity_user.sh)"}
        return [{"what": GATE_AS_BEING_ROW, "where": f"uid {uid}", **row},
                {"what": HOME_GRANT_ROW, "where": lay["instance"], **row,
                 "fix": "" if unknown else "answer the row above first"}]
    member_ok = snap.get("member_id") == lay["member"] and snap.get("source") == "daemon-live"
    rows = [{"what": GATE_AS_BEING_ROW, "where": f"uid {uid}", "ok": member_ok,
             "why": "" if member_ok else f"answered as member {snap.get('member_id')!r}, source {snap.get('source')!r}",
             "fix": "" if member_ok else "hestia's caller map must name this uid as the member"}]
    target = os.path.join(lay["instance"], HOME_PROBE_FILE)
    if not member_ok:
        rows.append({"what": HOME_GRANT_ROW, "where": target, "ok": False,
                     "why": "not asked: the policy that came back is not this member's live policy (row above)",
                     "fix": "answer the row above first"})
        return rows
    held = held_modes(target, snap.get("roots"))
    ok = "r" in held and "w" in held
    rows.append({"what": HOME_GRANT_ROW, "where": target, "ok": ok,
                 "why": "" if ok else (f"its grants give {held or 'nothing'} there (needs r and w); in_scope "
                                       f"{snap.get('in_scope')}, narrowed {snap.get('in_scope_modes')}"),
                 "fix": "" if ok else "the being asks with request_scope and the operator grants it standing, recursive, "
                                      "rw or more (operator_scope decide --grant --standing --recursive --modes rw); "
                                      "a reroot only moves grants that already exist"})
    return rows


# CAN ITS OWN FILES BE RUN OUTSIDE THE SANDBOX AT ALL (thor-being 2026-12-05, its own proposal). Its first
# request_run was allowed by law and came back "no seat conversation is configured on this instance, so there is
# nobody to hand this to", with every readiness row ok: the being could check its grants but never its services
# with code. Two halves, each asked the way the act itself goes: the dispatcher hands the file to
# conversations.seat_conversation (the same function), and the seat runs it through the account's runner socket,
# refusing outright when none listens (seat_run_requests.seat_route). Nothing here runs anything.
SEAT_CONV_ROW = "request_run has a seat to hand its files to (a conversation with it that names whom to wake)"
SEAT_RUNNER_ROW = "its runner accepts a connection (it runs a file the seat approves as its own account; nothing sent)"


def runner_listens(sock: str, timeout: float = 2.0) -> Tuple[bool, str]:
    """(True, "") when something ACCEPTS a connection at `sock`; else (False, why). NOVA on #941: a socket file with
    the right mode is not a runner; a bound-but-not-listening or stale socket looks the same to stat. Liveness is
    a connect() that is closed at once with nothing sent: the runner reads end-of-file, answers "not a request",
    and runs nothing (entity_runner.serve). A connect succeeds while the runner is busy with a run too (its listen
    backlog), so a busy runner is not reported dead."""
    try:
        if not stat.S_ISSOCK(os.stat(sock).st_mode):
            return False, "it is there but is not a socket"
    except OSError as e:
        return False, f"{type(e).__name__}: {e}"
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(timeout)
    try:
        c.connect(sock)
    except OSError as e:
        return False, (f"nothing accepts a connection there ({type(e).__name__}: {e}): a stale socket, or one bound "
                       f"and not listening")
    finally:
        c.close()
    return True, ""


# ITS HUB IDENTITY, WHERE ITS OWN DRAIN LOOKS (SAGE #971). Once the being runs as its account, its egress drain runs
# as that account and signs each row with the author's own identity file in the ACCOUNT's home
# (egress_drain._member_env_path). The join scripts put the seed and that file in the operator's home, and nothing
# moved them: on Thor the being's first day on its account sent 44 rows signed by nothing it could use, all failed,
# until the file was made by hand. The cutover now places it (entity_cutover.hub_identity_step); this row checks it.
HUB_ID_ROW = "its hub identity, in its own home (its drain signs every send with it)"


def hub_identity_path(lay: dict) -> str:
    return os.path.join(lay["home"], ".config", f"hub-mesh-{lay['member']}" + ".env")


def hub_identity_blockers(lay: dict) -> List[str]:
    """Directories on the way to the identity file and the seed that exist but are not plain directories (a link,
    a file). The account can make those; the cutover refuses to write through them, as anyone (review of #972)."""
    home = lay["home"]
    out = []
    for d in (os.path.join(home, ".config"), os.path.join(home, ".web4"), os.path.join(home, ".web4", lay["member"])):
        try:
            st = os.lstat(d)
        except FileNotFoundError:
            continue
        except OSError as e:
            out.append(f"{d} cannot be examined ({e})")
            continue
        if not stat.S_ISDIR(st.st_mode):
            out.append(f"{d} is {'a link' if stat.S_ISLNK(st.st_mode) else 'not a directory'}")
    return out


def _lct_as_owner(p: str, lay: dict) -> Tuple[Optional[str], str]:
    """(MY_LCT, "") by SOURCING the file the way hub-notify does, but never as root (review of #972: the file is the
    account's to write, so sourcing it as root runs the account's code as root). Root sources it as the account;
    the account's own uid sources it directly; anyone else is not shown (None, why)."""
    from sage.gateway import egress_drain
    if os.geteuid() == lay["uid"]:
        return egress_drain._env_lct(p), ""
    if os.geteuid() != 0:
        return None, "which identity it signs as is not shown to this account"
    try:
        # The file is the account's code. setsid: a new session with no controlling terminal, and stdin closed, so
        # it cannot push keystrokes into the operator's sudo terminal (TIOCSTI; the runuser/su class, CVE-2016-2779;
        # second review of #972).
        r = subprocess.run(["setsid", "-w", "runuser", "-u", lay["name"], "--", "bash", "-c",
                            'source "$1" >/dev/null 2>&1 || exit 3; printf %s "${MY_LCT-}"', "_", p],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
                           env=egress_drain._clean_env())
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"could not source it as {lay['name']} ({type(e).__name__})"
    lct = r.stdout.strip()
    return (lct if r.returncode == 0 and lct else None), ""


def hub_identity_row(lay: dict) -> dict:
    p = hub_identity_path(lay)
    doc = os.path.join(lay["code"], "sage", "gateway", "hub", f"{lay['member']}.lct_publish.json")
    fix = (f"the cutover places it when the operator holds the being's seed (~/.web4/{lay['member']}/channel_key.bin); "
           f"otherwise mint and join it (being_hub_join.sh), then, as root: being_hub_env.sh {lay['member']} "
           f"--home {lay['home']} --owner {lay['name']}")
    row = {"what": HUB_ID_ROW, "where": p, "ok": False, "why": "", "fix": fix}
    blocked = hub_identity_blockers(lay)
    if blocked:
        row.update(why="; ".join(blocked) + ": nothing is written through it",
                   fix="make each a plain directory owned by the account (or remove it), then run this again")
        return row
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        row["why"] = ("absent: its drain has no identity to sign with, so every send fails ('no hub identity file "
                      "to sign with on this host')")
        return row
    except PermissionError as e:
        row.update(ok=True, unknown=True, fix="",
                   why=f"not shown by this check: its home cannot be read from this account ({e})")
        return row
    if not stat.S_ISREG(st.st_mode):
        row["why"] = "it is not a regular file (a link or something else): the drain would source whatever it names"
        return row
    if st.st_uid != lay["uid"]:
        row["why"] = f"it belongs to uid {st.st_uid}, not to the account: the account cannot keep it closed"
        return row
    if st.st_mode & 0o077:
        row.update(why=f"mode {stat.S_IMODE(st.st_mode):o}: other accounts can read the path to its key",
                   fix=f"chmod 600 {p}")
        return row
    lct, hidden = _lct_as_owner(p, lay)
    if hidden:
        row.update(ok=True, unknown=True, fix="", why=f"present, the account's, mode 600; {hidden}")
        return row
    try:
        want = json.load(open(doc))["document"]["id"]
    except (OSError, ValueError, KeyError, TypeError):
        row.update(ok=True, why=f"present and signs as {lct}; no published document at {doc} to compare it with",
                   fix="")
        return row
    if lct != want:
        row["why"] = f"it signs as {lct}, but the being's published identity is {want}"
        return row
    row.update(ok=True, why="", fix="")
    return row


def seat_run_rows(lay: dict) -> List[dict]:
    from sage.gateway import conversations as conv
    from sage.gateway import entity_runner as er
    rows = []
    where = os.path.join(lay["instance"], "conversations")
    try:
        cid = conv.seat_conversation(Path(lay["instance"]), lay["member"])
    except OSError as e:
        rows.append({"what": SEAT_CONV_ROW, "where": where, "ok": True, "unknown": True,
                     "why": f"not shown by this check: its conversations cannot be read from this account ({e})",
                     "fix": ""})
    else:
        rows.append({"what": SEAT_CONV_ROW, "where": f"{where}/{cid}" if cid else where, "ok": bool(cid),
                     "why": "" if cid else "no conversation with it has a notify map, so request_run comes back "
                                           "\"no seat conversation is configured\" and nothing is run",
                     "fix": "" if cid else "the seat adds notify {<seat>: <its mesh id>} to the meta of a conversation "
                                           "it shares with the being (the being cannot edit meta)"})
    sock = er.socket_path(lay["home"])
    for seat in lay["seat_uids"] or [None]:
        if seat is None:
            rows.append({"what": SEAT_RUNNER_ROW, "where": sock, "ok": False,
                         "why": "no --seat-uid: no seat account is named to run its files",
                         "fix": "pass --seat-uid for the account the seat runs as"})
            continue
        ok, why = ea.can_reach(sock, seat, {lay["uid"]}, os.R_OK | os.W_OK)
        if ok:
            ok, why = runner_listens(sock)
        rows.append({"what": SEAT_RUNNER_ROW, "where": f"{sock} (for uid {seat}, in the being's group)", "ok": ok,
                     "why": why, "fix": "" if ok else "sage-seat-runner.service in the being's own user manager "
                                                      "(install starts it); the seat's account in the being's group"})
    return rows


LAW_ROW = "hestia's law (the shared engine its gate client imports)"
LAW_SAME_ROW = "hestia's law is the installed one (not a stale copy)"
ENDPOINT_ROW = "hestia's endpoint is named for that law's gate (configured; the next row tries it)"
ENDPOINT_ANSWERS_ROW = "hestia answers MCP at that endpoint (asked by this check, not as the being)"
GATE_AS_BEING_ROW = "hestia answers the being's gate with its own member's policy"
WAKE_DOOR_ROW = "its wake door (a waker of another account leaves a file there)"
#: What systemd's ExecStart reads specially besides space: specifiers, variables, quotes and escapes.
UNIT_SPECIAL = "%$\"'\\"
PENDING_ROW = "the pending set (written by the beat and by the machine's waker)"
NO_BODY = "(none on this machine: --no-body says it has no cortex and no voice)"


def make_door(lay: dict, chown=os.lchown) -> str:
    """Make the wake door and open the way to it: each directory from the home down gets group traverse, and the
    door itself is setgid and group-writable. Made here, not by the path unit, because the unit cannot open a
    parent that already exists closed (nomad on #879)."""
    return _open_to_group(lay, lay["wake_door"], chown)


def make_pending(lay: dict, chown=os.lchown) -> str:
    """Make the pending set's directory on a machine with no body, as the door is made, and its lock file.

    The lock is opened for append by every writer (arousal._locked) and never replaced, so whoever made it
    first would own it: made by a waker under the usual umask, the beat could not open it. It is made here, the
    being's and group-writable. The set itself is replaced whole on every write, so it is its last writer's
    file, in the being's group because the directory is setgid: the other side reads it through the group
    unless the writer's umask hides its files from its group (077)."""
    d = _open_to_group(lay, lay["pending_dir"], chown)
    lock = lay["pending_events"] + ".lock"
    _refuse_links(lay["home"], lock)
    fd = _open_regular(lock, os.O_WRONLY | os.O_CREAT, 0o660)
    try:
        os.fchmod(fd, 0o660)
    finally:
        os.close(fd)
    chown(lock, lay["uid"], lay["uid"])
    return d


# install runs as root and writes in the being's home, where the being (and, below the door, every seat in its
# group) can plant a symlink. Nothing here follows one: a link anywhere between the home and the file is refused,
# a file is opened O_NOFOLLOW and must be regular, modes are set on the open descriptor, and the default chown is
# lchown, so a link swapped in after the check is the only thing that changes hands (sprout on #904).
def _refuse_links(home: str, path: str) -> None:
    h, p = Path(home), Path(path)
    for d in [d for d in reversed(p.parents) if _below_home(h, d)] + [p]:
        if os.path.islink(d):
            raise SystemExit(f"{d} is a symlink; install does not follow one in the being's home. Remove it and run again")


def _below_home(home: Path, d: Path) -> bool:
    return d != home and home in d.parents


def _open_regular(path: str, flags: int, mode: int) -> int:
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, mode)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise SystemExit(f"{path} is not a regular file; install does not write through it")
    return fd


def _chmod_dir(d: Path, mode_of) -> None:
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fchmod(fd, mode_of(os.fstat(fd).st_mode & 0o7777))
    finally:
        os.close(fd)


def _open_to_group(lay: dict, target: str, chown) -> str:
    home, door = Path(lay["home"]), Path(target)
    _refuse_links(lay["home"], target)
    chain = [d for d in reversed(door.parents) if _below_home(home, d)] + [door]
    for d in chain:
        fresh = not d.exists()
        d.mkdir(exist_ok=True)
        if fresh:
            chown(d, lay["uid"], lay["uid"])
        _chmod_dir(d, (lambda m: 0o2770) if d == door else (lambda m: m | 0o050))
    return str(door)


def install(files: Dict[str, str], lay: dict, chown=os.lchown) -> List[str]:
    """Write the rendered files: the being's under its home and owned by it, the slice drop-in root's."""
    did = []
    for path, text in files.items():
        mine = path.startswith(lay["home"] + os.sep)
        p = Path(path)
        if mine:
            _refuse_links(lay["home"], path)
        made = [d for d in reversed(p.parents) if not d.exists()]
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = _open_regular(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        with os.fdopen(fd, "w") as f:
            os.fchmod(fd, 0o644)
            f.write(text)
        if mine:
            for d in made + [p]:
                chown(d, lay["uid"], lay["uid"])
        did.append(path)
    did.append(make_door(lay, chown))
    if lay["pending_dir"]:
        did.append(make_pending(lay, chown))
    return did


NO_BODY_DIR = ("--body-dir is required (or SAGE_BODY_DIR): the directory the machine's cortex writes. "
               "On a machine with no cortex and no voice, say so with --no-body")


def add_machine_arguments(ap: argparse.ArgumentParser) -> None:
    """What differs on a machine that is not the first one. The cutover takes the same ones (entity_cutover.py)."""
    ap.add_argument("--hestia-shared", default="", metavar="DIR",
                    help="the published copy of hestia's installed shared law the being imports "
                         "(publish_hestia_shared.py; its <root>/current), written to the units as HESTIA_SHARED_DIR")
    ap.add_argument("--hestia-endpoint", default="", metavar="URL",
                    help=f"the URL of hestia's endpoint, written to the units as HESTIA_ENDPOINT for hestia's own "
                         f"gate (with --hestia-socket use http://; only its path is used); "
                         f"hestia's default is {HESTIA_ENDPOINT}")
    ap.add_argument("--machine", default="", metavar="NAME",
                    help="the machine's fleet name, written to the units as SAGE_MACHINE; the daemon names the being "
                         "<machine>-being from it (default: machine_config.detect_machine(), never the raw hostname)")
    ap.add_argument("--seat", default="", metavar="NAME",
                    help="the seat that composes the being's outward acts, <machine>-<model> (e.g. sprout-claude), "
                         "written to entity.conf as SAGE_SEAT (default: not set)")
    ap.add_argument("--membot-embed", default="", choices=("", *MEMBOT_EMBED), metavar="BACKEND",
                    help=f"the memory server's embedding backend, one of {', '.join(MEMBOT_EMBED)} (default auto; a "
                         "machine that keeps the being's model pinned in VRAM names ollama, so auto cannot embed beside it)")
    ap.add_argument("--git-manager-socket", default="", metavar="PATH",
                    help="the git manager's unix socket (e.g. /run/git-manager/git.sock), written to entity.conf as "
                         "SAGE_GIT_MANAGER_SOCKET: the being's PR verbs ask it, in shadow, what it would do with each "
                         "push (git-manager M2; default: not set, nothing is asked)")
    ap.add_argument("--no-body", action="store_true",
                    help="this machine has no cortex and no voice: no body directory or speak socket is named or checked")
    ap.add_argument("--pending-events", default="", metavar="PATH",
                    help="the pending set the beat and the machine's waker share (default: in the body directory; "
                         "with --no-body, <home>/.local/state/sage/pending/pending_events.json, made by install)")
    ap.add_argument("--python", default="", help=f"the interpreter the being's units run (default {PYTHON})")
    ap.add_argument("--beat-arg", action="append", default=[], metavar="ARG",
                    help=f"one argument of the beat, in place of `{' '.join(BEAT_ARGS)}` (repeatable, in order; "
                         "written with `=` because it starts with dashes: --beat-arg=--max-steps --beat-arg=0)")
    ap.add_argument("--beat-timeout", default="", metavar="SECONDS",
                    help=f"how long one beat may run before systemd kills it: whole seconds, or `infinity` for a "
                         f"machine whose beats are not bounded (default {BEAT_TIMEOUT_S})")
    ap.add_argument("--cap", action="append", default=[], metavar="UNIT=HIGH:MAX",
                    help=f"this machine's measured MemoryHigh and MemoryMax for one unit, in MiB (repeatable; "
                         f"units: {', '.join(CAPS)})")


def machine_facts(a: argparse.Namespace) -> Tuple[dict, str]:
    """(those arguments as layout()'s keywords, "") or ({}, why one of them is refused)."""
    if a.no_body and (a.body_dir or a.speak_socket):
        return {}, ("--no-body says this machine has no cortex and no voice; it cannot be given with --body-dir "
                    "(or SAGE_BODY_DIR) or --speak-socket")
    try:
        caps = parse_caps(a.cap)
    except ValueError as e:
        return {}, f"refused: {e}"
    # systemd's ExecStart splits on space, expands % and $, and reads quotes and backslashes: any of those would
    # render to something other than the argument given.
    # A ";" standing alone is systemd's command separator: in a oneshot unit it ends the beat's command line and
    # starts a second command. One inside an argument ("a;b") is an ordinary character and stays allowed.
    if any(not s or s == ";" or s.split() != [s] or any(c in s for c in UNIT_SPECIAL) for s in a.beat_arg):
        return {}, (f"refused: a --beat-arg is one argument with no space and none of {UNIT_SPECIAL} in it, and not "
                    "a \";\" on its own (systemd would start a second command there); give each its own "
                    "--beat-arg=")
    for flag, val in (("--python", a.python), ("--pending-events", a.pending_events)):
        if val and (not os.path.isabs(val) or val.split() != [val] or any(c in val for c in UNIT_SPECIAL)):
            return {}, f"refused: {flag} {val!r} must be an absolute path with no space and none of {UNIT_SPECIAL}"
    if a.beat_timeout and a.beat_timeout != "infinity" and not (a.beat_timeout.isascii() and a.beat_timeout.isdigit()
                                                                 and int(a.beat_timeout) > 0):
        return {}, f"refused: --beat-timeout {a.beat_timeout!r} must be a whole number of seconds above 0, or `infinity`"
    if a.hestia_shared and (not os.path.isabs(a.hestia_shared) or a.hestia_shared.split() != [a.hestia_shared]
                            or any(c in a.hestia_shared for c in UNIT_SPECIAL)):
        return {}, (f"refused: --hestia-shared {a.hestia_shared!r} must be an absolute path with no space and none "
                    f"of {UNIT_SPECIAL}")
    if a.hestia_endpoint:
        try:
            endpoint = urlparse(a.hestia_endpoint)
            port = endpoint.port             # parsing the authority alone does not validate a port's spelling
            valid = bool(endpoint.hostname) and (port is None or 0 <= port <= 65535)
        except ValueError:
            valid = False
        if (not valid or not a.hestia_endpoint.startswith(("http://", "https://"))
                or a.hestia_endpoint.split() != [a.hestia_endpoint]
                or any(c in a.hestia_endpoint for c in UNIT_SPECIAL)):
            return {}, (f"refused: --hestia-endpoint {a.hestia_endpoint!r} must be an http(s) URL with a host and "
                        f"a valid port when given, no space and none of {UNIT_SPECIAL}")
        if a.hestia_socket and endpoint.scheme != "http":
            return {}, "refused: --hestia-endpoint must use http:// with --hestia-socket (the Unix transport does not use TLS)"
    machine, why = machine_name(getattr(a, "machine", ""), getattr(a, "member", ""))
    if why:
        return {}, why
    seat = getattr(a, "seat", "")
    if seat and not SEAT_RE.match(seat):
        return {}, (f"refused: --seat {seat!r} must be <machine>-<model>: lowercase letters and digits in parts "
                    f"joined by single dashes or dots (legion-qwen3.8-27b)")
    if seat and not seat.startswith(machine + "-"):
        # A seat copied from another machine's command line would sign every PR attribution with the wrong seat,
        # and nothing downstream would notice (legion on #945).
        return {}, (f"refused: --seat {seat!r} and machine {machine!r} disagree: the seat on this machine is "
                    f"{machine}-<model>")
    gm = getattr(a, "git_manager_socket", "")
    if gm and (not os.path.isabs(gm) or gm.split() != [gm] or any(c in gm for c in UNIT_SPECIAL)):
        return {}, f"refused: --git-manager-socket {gm!r} must be an absolute path with no space and none of {UNIT_SPECIAL}"
    return {"git_manager_socket": gm, "no_body": a.no_body, "python": a.python, "beat_args": a.beat_arg, "caps": caps,
            "pending_events": a.pending_events, "beat_timeout": a.beat_timeout,
            "hestia_shared": a.hestia_shared, "hestia_endpoint": a.hestia_endpoint, "machine": machine,
            "seat": seat, "membot_embed": getattr(a, "membot_embed", "")}, ""


MACHINE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
#: <machine>-<model>, by fleet rule. Separator hygiene only: parts of letters and digits joined by single dashes or
#: dots, none leading or trailing. That it starts "<machine>-" is the prefix check in machine_facts, so a model with
#: a dot and then a dash (legion-qwen3.8-27b) is a seat (legion on #946).
SEAT_RE = re.compile(r"^[a-z0-9]+([.-][a-z0-9]+)+$")


def machine_name(given: str, member: str) -> Tuple[str, str]:
    """(the fleet name the units write as SAGE_MACHINE, "") or ("", why it is refused).

    The Rust daemon names the being f"{SAGE_MACHINE}-being", and that name is what the mesh roster, the
    conversations' participants and the dashboard all carry. It used to default to socket.gethostname(): Thor's
    static hostname is `localhost.localdomain`, so its being came up as `localhost.localdomain-being`, a name
    nothing else in the fleet knows (dp, 2026-12-03: "the being name should match what it is in the hub mesh").
    The member id is the being's mesh name, so a member of the form `<machine>-being` names the machine and is the
    default; a --machine given must agree with it. Any other member falls back to SAGE's own detection (device
    tree, then hostname patterns), and only then to the hostname, as before."""
    from_member = member[:-len("-being")] if member.endswith("-being") else ""
    if given:
        if from_member and given != from_member:
            return "", (f"refused: --machine {given!r} and member {member!r} disagree: the daemon would call the "
                        f"being {given}-being, not {member}")
        machine = given
    elif from_member:
        machine = from_member
    else:
        from sage.gateway import machine_config   # stdlib-only; imported here so render/check stay importable alone
        machine = machine_config.detect_machine()
        if machine in ("unknown", "custom"):
            machine = socket.gethostname()
    if not MACHINE_RE.match(machine):
        return "", (f"refused: machine name {machine!r} is not a fleet name (lowercase letters, digits and dashes); "
                    f"give it with --machine")
    return machine, ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Units for a being that runs as its own account (SAGE #834 S4).")
    ap.add_argument("verb", choices=("check", "render", "install"))
    ap.add_argument("--instance", required=True, help="the being's instance directory today; its record names the LCT")
    ap.add_argument("--member", required=True, help="the being's hestia member id")
    ap.add_argument("--model", required=True)
    ap.add_argument("--body-dir", default=os.environ.get("SAGE_BODY_DIR", ""), help="the machine body's directory")
    ap.add_argument("--code", default="", help=f"the read-only code deploy (default {CODE_ROOT}/current)")
    ap.add_argument("--hestia-socket", default="")
    ap.add_argument("--model-url", default="http://127.0.0.1:11434")
    ap.add_argument("--membot-dir", default="")
    ap.add_argument("--speak-socket", default="", help="the machine's speak service socket")
    ap.add_argument("--seat-uid", action="append", type=int, default=[],
                    help="a seat's uid, allowed to hand approved files to the being's runner (repeatable)")
    ap.add_argument("--alias", default="", help="with `check`, before the account is made: answer for the account "
                                                 "the setup script would create for this alias")
    ap.add_argument("--registry", default=str(ea.REGISTRY))
    add_machine_arguments(ap)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    facts, refused = machine_facts(a)
    if refused:
        print(refused, file=sys.stderr)
        return 2
    lct = ea.instance_lct(a.instance)
    acct = ea.find_account(lct)
    if acct is None and a.verb == "check" and a.alias and lct:
        import collections
        import grp
        import pwd
        try:
            p = ea.plan(lct, a.alias, ea.load_registry(Path(a.registry)), pwd.getpwall(),
                        [g.gr_name for g in grp.getgrall()], socket.gethostname())
        except ValueError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 1
        acct = collections.namedtuple("Planned", "pw_name pw_uid pw_gecos pw_dir")(p["name"], p["uid"], p["gecos"], p["home"])
        print(f"No account yet. Answering for the one the setup script would make: {p['name']}, uid {p['uid']}, "
              f"home {p['home']}.\n")
    if acct is None:
        print(f"no account is made for {lct or a.instance} yet: run setup_entity_user.sh first", file=sys.stderr)
        return 2
    if not a.body_dir and not a.no_body:
        print(NO_BODY_DIR, file=sys.stderr)
        return 2
    lay = layout(acct, a.member, a.model, a.body_dir, a.code, a.hestia_socket, a.model_url, a.membot_dir,
                 seat_uids=a.seat_uid, speak_socket=a.speak_socket, **facts)
    if a.verb == "check":
        rows = readiness(lay)
        print(describe(rows))
        return 0 if all(r["ok"] for r in rows) else 1
    files = render(lay)
    if a.verb == "render" or not a.apply:
        for path, text in files.items():
            print(f"### {path}\n{text}")
        if a.verb == "install":
            print("dry run: nothing written. Add --apply (as root).")
        return 0
    if os.geteuid() != 0:
        print("run with sudo: the slice cap is root's file", file=sys.stderr)
        return 1
    for path in install(files, lay):
        print("wrote " + path)
    print("Nothing was started, moved or enabled.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
