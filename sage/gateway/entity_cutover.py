#!/usr/bin/env python3
"""The being starts running as its own account (SAGE #834, S4): the cutover, and its undo.

Everything before this is preparation. This is the one step that changes who the being is to the operating
system: its files move into its account's home and become the account's, the operator's units for it stop, and
its own units start under its own user manager. Last, the operator's copies of those units are guarded so they
cannot start a second being, and the operator's wakers are pointed at the being's wake door (operator_files).

    sudo python3 sage/gateway/entity_cutover.py --instance <dir> --member <id> --model <m> --body-dir <dir> \\
         --hestia-socket <path> --operator <account> --stop sage-heartbeat.timer --stop sage-daemon.service ...
    ... --apply             # do it
    ... --undo --apply      # put everything back

Without --apply it prints the steps and the checks, and changes nothing.

A machine that is not the first one says what differs with the arguments entity_units.py takes, and they reach
the units unchanged: --no-body in place of --body-dir, --python, --beat-arg=, --cap, --pending-events.

IT REFUSES BEFORE CHANGING ANYTHING unless every one of these holds:
  - the account exists, and every readiness line passes except the instance directory, which this creates;
  - no beat is running (the operator's beat unit is inactive);
  - the instance directory is a real directory, and nothing is at its new place;
  - the operator has said hestia's grant for the being's home names the new place (--grant-moved). On 2026-09-22
    a move that ran ahead of that grant left the being unable to write its own home;
  - the operator has said they know the record still lives in the being's directory (--record-still-in-home),
    for as long as the record groups have not moved into hestia. After this step the being's uid can rewrite
    those files; before it, only the gateway's own checks kept them apart.

IF A STEP FAILS, that step and the steps already done are undone in reverse order, and it says which step
failed. The old path stays as a link to the new one, so every tool that names the old path keeps working.

WHAT UNDO DOES NOT RESTORE. Undo gives every file back to the operator's uid and primary group. A file that
had some other owner before the cutover comes back as the operator's, and the group-write bit the cutover
added stays. The unit files written into the being's home stay too; they are inert once its units are disabled.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sage.gateway import entity_account as ea  # noqa: E402
from sage.gateway import entity_units as eu  # noqa: E402

OWN_UNITS = ["membot.service", "sage-daemon.service", "sage-seat-runner.service", "sage-heartbeat-wake.path",
             "sage-heartbeat.timer"]
CREATED_BY_CUTOVER = ("its instance directory (its own, to write)", eu.WAKE_DOOR_ROW)   # made as it runs


def _user(account: str, *args: str) -> List[str]:
    """A systemctl line against one account's user manager."""
    return ["systemctl", "--user", "-M", f"{account}@", *args]


def no_beat(operator: str, beat_unit: str) -> List[str]:
    """A command that succeeds only when the operator's beat unit is at rest. `is-active` prints the state; any
    answer but inactive or failed, or no answer at all, fails the step."""
    return ["sh", "-c", " ".join(_user(operator, "is-active", beat_unit)) + " | grep -qxE 'inactive|failed'"]


# The old path is written bare into the guard, inside systemd's single quotes and then read by /bin/sh. Only these
# characters are plain pathname text to both; anything else (';', '&', '|', '`', '(', a glob, a quote, '%', '$', a
# space) could make the guard run more than the test, or test a different path, so refusals() refuses it. An allowlist,
# not a list of what is known to break (Nova, #918: 'instance;true' passed the old list and made the guard always pass).
GUARD_SAFE_PATH = re.compile(r"/[A-Za-z0-9._/@+,:=-]*")


def operator_files(lay: dict, old: str, operator_home: str, guard_units: List[str]) -> dict:
    """{path: text} the cutover writes into the operator's home, so nothing of the operator's runs a second being.

    THE GUARD. The cutover stops the operator's units for the being and disables its timers, but their files stay:
    a reboot starts the enabled daemon and memory server again as the operator, and any waker of the operator's
    that was not told about the door starts the operator's beat unit, which runs a beat AS THE OPERATOR beside the
    being's own (sprout, 2026-12-03, found before the first cutover). Each of those service units gets a drop-in
    whose ExecCondition skips it while the old path is the cutover's link. Undo makes the path a directory again,
    so the guard holds only while the cutover does.

    THE DOOR. The operator's wakers (the presence feeder, a seat) find the being's door in SAGE_WAKE_DOOR. The step
    sets it in the operator's manager for what starts next, and in environment.d for after a reboot."""
    name = lay["name"]
    pending = lay["pending_events"] or os.path.join(lay["body_dir"], "pending_events.json")
    unit_dir = os.path.join(operator_home, ".config", "systemd", "user")
    out = {}
    for u in guard_units:
        out[os.path.join(unit_dir, f"{u}.d", f"90-moved-to-{name}.conf")] = (
            f"# Written by entity_cutover.py (SAGE #834): the being runs as {name}. While {old}\n"
            f"# is the cutover's link this copy does not start; --undo removes this file.\n"
            f"[Service]\nExecCondition=/bin/sh -c 'test ! -L {old}'\n")
    out[os.path.join(operator_home, ".config", "environment.d", f"60-sage-wake-door-{name}.conf")] = (
        f"SAGE_WAKE_DOOR={lay['wake_door']}\nSAGE_PENDING_EVENTS={pending}\n")
    return out


def wire_operator(lay: dict, old: str, operator: str, operator_ids: str, operator_home: str,
                  guard_units: List[str]) -> dict:
    """The last step: guard the operator's old units and point its wakers at the door (operator_files)."""
    files = operator_files(lay, old, operator_home, guard_units)
    pending = lay["pending_events"] or os.path.join(lay["body_dir"], "pending_events.json")
    door_env = [f"SAGE_WAKE_DOOR={lay['wake_door']}", f"SAGE_PENDING_EVENTS={pending}"]
    owner, group = operator_ids.split(":", 1)
    do = []
    for path, text in files.items():
        do += [["install", "-d", "-o", owner, "-g", group, os.path.dirname(path)],
               ["sh", "-c", f"printf %s {shlex.quote(text)} > {shlex.quote(path)}"],
               ["chown", operator_ids, path]]
    do += [_user(operator, "set-environment", *door_env), _user(operator, "daemon-reload")]
    return {"what": f"keep {operator}'s copies of the being's units from starting, and point {operator}'s wakers "
                    f"at {lay['name']}'s door",
            "do": do,
            "undo": [["rm", "-f", *files], _user(operator, "unset-environment", "SAGE_WAKE_DOOR", "SAGE_PENDING_EVENTS"),
                     _user(operator, "daemon-reload")]}


def steps(lay: dict, old: str, operator: str, stop_units: List[str], beat_unit: str = "sage-heartbeat.service",
          operator_ids: str = "", operator_home: str = "") -> List[dict]:
    """The cutover as an ordered list. Each step has what it does, the command, and the command that undoes it."""
    name, uid, dest = lay["name"], str(lay["uid"]), lay["instance"]
    back_to = operator_ids or f"{operator}:"       # "name:" is chown's spelling of that account's own primary group
    timers = [u for u in stop_units if u.endswith(".timer")]
    out = []
    if stop_units:
        out.append({"what": f"stop {operator}'s units for the being", "do": [_user(operator, "stop", *stop_units)],
                    "undo": [_user(operator, "start", *stop_units)]})
    if timers:
        out.append({"what": f"keep {operator}'s timers from starting it again", "do": [_user(operator, "disable", *timers)],
                    "undo": [_user(operator, "enable", *timers)]})
    # A timer can fire between the first check and the stop above. Asked again here, after nothing of the
    # operator's can start a beat any more; a beat found running fails this step and the stops are put back.
    out.append({"what": "confirm no beat started in the meantime", "do": [no_beat(operator, beat_unit)], "undo": []})
    out += [
        {"what": f"move the being's files to {dest}", "do": [["mv", "-T", old, dest]], "undo": [["mv", "-T", dest, old]]},
        {"what": f"give them to {name}, writable by its group", "do": [["chown", "-R", f"{uid}:{uid}", dest],
                                                                      ["chmod", "-R", "g+rwX", dest]],
         "undo": [["chown", "-R", back_to, dest]]},
        {"what": "leave the old path as a link to the new one", "do": [["ln", "-s", dest, old]], "undo": [["rm", old]]},
        {"what": f"let {name}'s user manager run without a login", "do": [["loginctl", "enable-linger", name]],
         "undo": [["loginctl", "disable-linger", name]]},
        {"what": f"start the being's own units as {name}",
         "do": [["systemctl", "daemon-reload"], _user(name, "daemon-reload"), _user(name, "enable", "--now", *OWN_UNITS)],
         "undo": [_user(name, "disable", "--now", *OWN_UNITS)]},
    ]
    guard = list(dict.fromkeys([beat_unit, *(u for u in stop_units if u.endswith(".service"))]))
    out.append(wire_operator(lay, old, operator, operator_ids or f"{operator}:{operator}",
                             operator_home or os.path.join("/home", operator), guard))
    return out


def refusals(lay: dict, old: str, rows: List[dict], beat_state: str, grant_moved: bool, record_ack: bool,
             undo: bool = False) -> List[str]:
    """Every reason not to start. Empty means go."""
    why = []
    dest = lay["instance"]
    if beat_state not in ("inactive", "failed"):      # not knowing is not "no beat" (nomad on #878)
        why.append(f"a beat is running or its state could not be read (the unit is {beat_state}): wait for the "
                   f"gap between beats")
    if undo:
        if not os.path.islink(old):
            why.append(f"{old} is not a link: the cutover was not done here, so there is nothing to undo")
        if not os.path.isdir(dest):
            why.append(f"{dest} is missing: the being's files are not where the cutover puts them")
        return why
    if os.path.islink(old) or not os.path.isdir(old):
        why.append(f"{old} is not a real directory (already moved, or the wrong path)")
    if not GUARD_SAFE_PATH.fullmatch(old):
        why.append(f"{old} has a character outside A-Z a-z 0-9 . _ / @ + , : = -: it is written into the guard on the "
                   f"operator's units, where systemd and /bin/sh would read it as more than a pathname")
    if os.path.lexists(dest):
        why.append(f"{dest} already exists: it will not be written over")
    # With no body and no pending set named, install makes the one beside the wake door too. A set named by
    # --pending-events is the operator's to make, so its row is held like any other.
    made = CREATED_BY_CUTOVER + ((eu.PENDING_ROW,) if lay["pending_dir"] else ())
    for r in rows:
        if not r["ok"] and (r["what"] not in made or "no --seat-uid" in r["why"]):
            why.append(f"not reachable by the account: {r['what']} at {r['where']}" + (f" (needs: {r['fix']})" if r["fix"] else ""))
    if not grant_moved:
        why.append(f"hestia's grant for the being's home must name {dest} first; say so with --grant-moved")
    if not record_ack:
        why.append("the being's record (receipts, rulings, what it was told) is still in its directory, and after this "
                   "its own uid can rewrite it; say you know with --record-still-in-home, or wait for S2a")
    return why


def run_steps(todo: List[dict], run: Callable[[List[str]], None], key: str = "do", say=print) -> Optional[str]:
    """Run each step. On a failure, undo the failed step (some of its commands may have run) and then what
    was done before it, newest first, and return the failed step's name."""
    done = []
    for st in todo:
        try:
            for argv in st[key]:
                run(argv)
        except (subprocess.CalledProcessError, OSError) as e:
            say(f"FAILED at: {st['what']} ({e})")
            back = "undo" if key == "do" else "do"
            for prev in [st] + list(reversed(done)):
                say(f"putting back: {prev['what']}")
                for argv in prev[back]:
                    try:
                        run(argv)
                    except (subprocess.CalledProcessError, OSError) as e2:
                        say(f"  could not: {' '.join(argv)} ({e2})")
            return st["what"]
        done.append(st)
        say(f"done: {st['what']}")
    return None


def _run(argv: List[str]) -> None:
    subprocess.run(argv, check=True)


def _beat_state(operator: str, unit: str) -> str:
    r = subprocess.run(_user(operator, "is-active", unit), capture_output=True, text=True)
    return (r.stdout or "").strip() or "unknown"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Move a being onto its own account (SAGE #834 S4), or put it back.")
    ap.add_argument("--instance", required=True, help="the being's instance directory today (the old path)")
    ap.add_argument("--member", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--body-dir", default="", help="the machine body's directory (or --no-body)")
    ap.add_argument("--hestia-socket", default="")
    ap.add_argument("--speak-socket", default="")
    ap.add_argument("--code", default="")
    ap.add_argument("--membot-dir", default="")
    ap.add_argument("--model-url", default="",
                    help="the model server the being's units call, when it is not the default port (as "
                         "entity_units takes it); the readiness row asks this one")
    ap.add_argument("--seat-uid", action="append", type=int, default=[],
                    help="a seat's uid besides the operator's, allowed at the wake door and the seat runner "
                         "(repeatable): on a machine whose seats run under their own accounts")
    ap.add_argument("--operator", default=os.environ.get("SUDO_USER", ""), help="the account that runs the being today")
    ap.add_argument("--stop", action="append", default=[],
                    help="one of the operator's units for the being (repeatable). Name the beat's timer, not the beat "
                         "service: undo starts every unit named here, and starting the service would fire a beat")
    ap.add_argument("--beat-unit", default="sage-heartbeat.service")
    ap.add_argument("--grant-moved", action="store_true")
    ap.add_argument("--record-still-in-home", action="store_true")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--apply", action="store_true")
    eu.add_machine_arguments(ap)
    a = ap.parse_args(argv)
    facts, refused = eu.machine_facts(a)
    if not refused and not a.body_dir and not a.no_body:
        refused = eu.NO_BODY_DIR.replace(" (or SAGE_BODY_DIR)", "")     # the cutover reads no environment for it
    if refused:
        print(refused, file=sys.stderr)
        return 2
    old = os.path.abspath(a.instance)
    lct = ea.instance_lct(old)
    acct = ea.find_account(lct)
    if acct is None:
        print(f"no account is made for {lct or old}: run setup_entity_user.sh first", file=sys.stderr)
        return 2
    if not a.operator:
        print("--operator is required: the account that runs the being today", file=sys.stderr)
        return 2
    import pwd
    try:
        seat_uid = pwd.getpwnam(a.operator).pw_uid
    except KeyError:
        print(f"no account named {a.operator}", file=sys.stderr)
        return 2
    if any(n <= 0 for n in a.seat_uid):
        print("refused: a --seat-uid is a seat's own uid, above 0 (root is not a seat)", file=sys.stderr)
        return 2
    if a.model_url and (a.model_url.split() != [a.model_url] or any(c in a.model_url for c in eu.UNIT_SPECIAL)
                        or not a.model_url.startswith(("http://", "https://"))):
        print(f"refused: --model-url {a.model_url!r} must be an http(s) URL with no space and none of "
              f"{eu.UNIT_SPECIAL}", file=sys.stderr)
        return 2
    url = {"model_url": a.model_url} if a.model_url else {}       # none given: the layout's default, as before
    lay = eu.layout(acct, a.member, a.model, a.body_dir, a.code, a.hestia_socket, membot_dir=a.membot_dir,
                    seat_uids=[seat_uid, *a.seat_uid], speak_socket=a.speak_socket, **url, **facts)
    op = pwd.getpwnam(a.operator)
    todo = steps(lay, old, a.operator, a.stop, a.beat_unit, f"{op.pw_uid}:{op.pw_gid}", op.pw_dir)
    why = refusals(lay, old, [] if a.undo else eu.readiness(lay), _beat_state(a.operator, a.beat_unit),
                   a.grant_moved, a.record_still_in_home, undo=a.undo)
    order = list(reversed(todo)) if a.undo else todo
    key = "undo" if a.undo else "do"
    print(("Putting the being back:" if a.undo else f"Moving {a.member} onto its account {lay['name']}:"))
    for i, st in enumerate(order, 1):
        print(f" {i}. {st['what']}")
        for argv_ in st[key]:
            print(f"      {' '.join(argv_)}")
    if lay["no_body"] and not a.undo:
        # No body directory holds the pending set here, so the one place both sides use is said with the plan.
        print(f"\nAfterwards, for everything {a.operator} runs that wakes the being (a seat, a feeder):\n"
              f"      SAGE_WAKE_DOOR={lay['wake_door']}\n      SAGE_PENDING_EVENTS={lay['pending_events']}")
    if why:
        print("\nNot started. Nothing changed:")
        for w in why:
            print(f" - {w}")
        return 1
    if not a.apply:
        print("\nAll checks pass. Dry run: nothing changed. Add --apply (as root).")
        return 0
    if os.geteuid() != 0:
        print("run with sudo", file=sys.stderr)
        return 1
    if not a.undo:
        eu.install(eu.render(lay), lay)
    failed = run_steps(order, _run, key)
    if failed:
        print(f"\nStopped at '{failed}'. It and the steps before it were put back; read the lines above before "
              f"trying again. The unit files written under {lay['unit_dir']} were left in place; nothing starts them.")
        return 1
    print("\nThe being is back under the operator's units." if a.undo else
          f"\n{a.member} is running as {lay['name']}. Check: systemctl --user -M {lay['name']}@ list-units ; ps -u {lay['name']}"
          f"\nA waker of {a.operator}'s that was already running (the presence feeder) knocks only after a restart; "
          f"one that does not still starts {a.operator}'s beat unit, which the guard now skips.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
