#!/usr/bin/env python3
"""Move the machine body's directory out of the operator's home, and grant an entity's account its reach there
(SAGE #834, S4).

The cortex writes the body's state (perception, gaze, the presence log, the pending set) into one directory.
By default that is `~/.sprout`, inside the operator's home, which an entity's account cannot enter and should
not be let into. So before a being runs as its own account the directory moves to a place of the machine's,
and the old path stays as a link to it. Everything the operator's account runs keeps working through the link
with no unit changed; the being's units are given the new path (SAGE_BODY_DIR).

    sudo python3 sage/gateway/body_move.py move  --from ~/.sprout --to /var/lib/sage/body --operator <you> [--stop <unit>]...
    sudo python3 sage/gateway/body_move.py grant --dir /var/lib/sage/body --entity <account>
    ... --apply       # do it; without it the steps and the checks are printed and nothing changes
    ... --undo --apply

`move` keeps the directory the operator's (same owner, mode 0750). `grant` gives one entity's account read,
write and traverse on it by ACL, and a default ACL so files the cortex creates later carry the same reach. The
entity joins no group of the operator's. Reach outside its home by ACL is how every such grant is written.

IT REFUSES BEFORE CHANGING ANYTHING if the source is not a real directory, the destination exists, the two are
on different filesystems (a rename would become a copy, and what holds the files open would keep writing the
old ones), or `setfacl` is missing for a grant. `--stop` names the operator's units that write the directory;
they are stopped for the moment between the rename and the link and started again after. Without it there is
an instant in which the old path does not exist.

If a step fails, it and the steps before it are put back, newest first.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sage.gateway import entity_cutover as ec  # noqa: E402  (its step runner and its systemctl line)


def move_steps(src: str, dst: str, operator_ids: str, operator: str, stop_units: List[str]) -> List[dict]:
    out = []
    if stop_units:
        out.append({"what": f"stop what writes the body's directory ({', '.join(stop_units)})",
                    "do": [ec._user(operator, "stop", *stop_units)], "undo": [ec._user(operator, "start", *stop_units)]})
    parent = os.path.dirname(dst)
    out += [
        {"what": f"make {parent}, readable by all, for the machine's own state",
         "do": [["mkdir", "-p", parent], ["chmod", "0755", parent]], "undo": []},
        {"what": f"move the directory to {dst}", "do": [["mv", "-T", src, dst]], "undo": [["mv", "-T", dst, src]]},
        {"what": "keep it the operator's, closed to others",
         "do": [["chown", operator_ids, dst], ["chmod", "0750", dst]], "undo": []},
        {"what": f"leave {src} as a link to it", "do": [["ln", "-s", dst, src]], "undo": [["rm", src]]},
    ]
    if stop_units:
        out.append({"what": "start them again", "do": [ec._user(operator, "start", *stop_units)],
                    "undo": [ec._user(operator, "stop", *stop_units)]})
    return out


def _device(path: str) -> int:
    return os.stat(path).st_dev


def move_refusals(src: str, dst: str, undo: bool = False) -> List[str]:
    why = []
    if undo:
        if not os.path.islink(src):
            why.append(f"{src} is not a link: the move was not done here")
        if not os.path.isdir(dst):
            why.append(f"{dst} is missing")
        return why
    if os.path.islink(src) or not os.path.isdir(src):
        why.append(f"{src} is not a real directory (already moved, or the wrong path)")
    if os.path.lexists(dst):
        why.append(f"{dst} already exists: it will not be written over")
    if not why:
        near = Path(dst).parent
        while not near.exists():
            near = near.parent
        if _device(src) != _device(str(near)):
            why.append(f"{src} and {near} are on different filesystems: the move would be a copy, and a program "
                       f"holding the old files open would keep writing them")
    return why


def grant_steps(directory: str, entity: str) -> List[dict]:
    """Read, write and traverse for one account on the directory and what is in it now, and a default entry so
    what is created later carries it. The mask is set with it, or a tighter mask would cut the grant."""
    acl = f"u:{entity}:rwX"
    return [{"what": f"grant {entity} reach on {directory} and what is in it",
             "do": [["setfacl", "-R", "-m", f"{acl},m::rwX", directory]],
             "undo": [["setfacl", "-R", "-x", f"u:{entity}", directory]]},
            {"what": f"and on what is created there later",
             "do": [["setfacl", "-d", "-m", f"{acl},m::rwX", directory]],
             "undo": [["setfacl", "-d", "-x", f"u:{entity}", directory]]}]


def grant_refusals(directory: str, entity: str) -> List[str]:
    why = []
    if os.path.islink(directory) or not os.path.isdir(directory):
        why.append(f"{directory} is not a real directory (give the moved directory, not the link to it)")
    try:
        import pwd
        home = pwd.getpwnam(entity).pw_dir
        if Path(directory).resolve() == Path(home).resolve() or Path(home).resolve() in Path(directory).resolve().parents:
            why.append(f"{directory} is inside {entity}'s own home: it needs no grant there")
    except KeyError:
        why.append(f"no account named {entity}: run setup_entity_user.sh first")
    if shutil.which("setfacl") is None:
        why.append("setfacl is not installed")
    else:
        for anc in Path(directory).resolve().parents:
            st = os.stat(anc)
            if not st.st_mode & 0o001 and str(anc) != "/":
                why.append(f"{anc} is closed to others (mode {st.st_mode & 0o777:04o}): {entity} could not reach "
                           f"{directory} through it. Move the directory out from under it first")
                break
    return why


def _show(title: str, order: List[dict], key: str, why: List[str], apply: bool) -> int:
    print(title)
    for i, st in enumerate(order, 1):
        print(f" {i}. {st['what']}")
        for argv in st[key]:
            print(f"      {' '.join(argv)}")
    if why:
        print("\nNot started. Nothing changed:")
        for w in why:
            print(f" - {w}")
        return 1
    if not apply:
        print("\nAll checks pass. Dry run: nothing changed. Add --apply (as root).")
        return 0
    if os.geteuid() != 0:
        print("run with sudo", file=sys.stderr)
        return 1
    failed = ec.run_steps(order, lambda argv: subprocess.run(argv, check=True), key)
    if failed:
        print(f"\nStopped at '{failed}'. It and the steps before it were put back.")
        return 1
    print("\nDone.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Move the body's directory out of the operator's home; grant an entity reach.")
    ap.add_argument("verb", choices=("move", "grant"))
    ap.add_argument("--from", dest="src", default="")
    ap.add_argument("--to", dest="dst", default="")
    ap.add_argument("--operator", default=os.environ.get("SUDO_USER", ""))
    ap.add_argument("--stop", action="append", default=[], help="an operator unit that writes the directory (repeatable)")
    ap.add_argument("--dir", default="")
    ap.add_argument("--entity", default="")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    key = "undo" if a.undo else "do"
    if a.verb == "move":
        if not (a.src and a.dst and a.operator):
            print("move needs --from, --to and --operator", file=sys.stderr)
            return 2
        import pwd
        try:
            op = pwd.getpwnam(a.operator)
        except KeyError:
            print(f"no account named {a.operator}", file=sys.stderr)
            return 2
        src, dst = os.path.abspath(os.path.expanduser(a.src)), os.path.abspath(os.path.expanduser(a.dst))
        todo = move_steps(src, dst, f"{op.pw_uid}:{op.pw_gid}", a.operator, a.stop)
        order = list(reversed(todo)) if a.undo else todo
        return _show("Putting the body's directory back:" if a.undo else f"Moving the body's directory to {dst}:",
                     order, key, move_refusals(src, dst, a.undo), a.apply)
    if not (a.dir and a.entity):
        print("grant needs --dir and --entity", file=sys.stderr)
        return 2
    directory = os.path.abspath(os.path.expanduser(a.dir))
    todo = grant_steps(directory, a.entity)
    order = list(reversed(todo)) if a.undo else todo
    return _show(f"{'Removing' if a.undo else 'Granting'} {a.entity}'s reach on {directory}:", order, key,
                 grant_refusals(directory, a.entity), a.apply)


if __name__ == "__main__":
    sys.exit(main())
