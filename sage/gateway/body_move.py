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
write and traverse on it by ACL, and default ACLs on every directory in it naming both the entity and the
operator, so a file either side creates later is readable by the other. The entity joins no group of the
operator's. Reach outside its home by ACL is how every such grant is written.

IT REFUSES BEFORE CHANGING ANYTHING if the source is not a real directory, the destination exists, the two are
on different filesystems (a rename would become a copy, and what holds the files open would keep writing the
old ones), or `setfacl` is missing for a grant. `--stop` names the operator's units that write the directory;
they are stopped for the moment between the rename and the link and started again after. A move with no
`--stop` is refused unless `--nothing-writes-it` is given: a writer that runs in that moment recreates the old
path, and the link step then fails and the move is put back.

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


def missing_ancestors(dst: str) -> List[str]:
    """The directories above `dst` that do not exist yet, outermost first: the only ones this tool may set a mode
    on. One that already exists (/tmp, /srv, /opt/x) keeps the mode it has (nomad on #880)."""
    out, d = [], Path(dst).parent
    while not d.exists():
        out.append(str(d))
        d = d.parent
    return list(reversed(out))


def move_steps(src: str, dst: str, operator_ids: str, operator: str, stop_units: List[str],
               was_mode: str = "") -> List[dict]:
    """`was_mode` is the directory's mode before the move, when known, so undo can put it back."""
    out = []
    if stop_units:
        out.append({"what": f"stop what writes the body's directory ({', '.join(stop_units)})",
                    "do": [ec._user(operator, "stop", *stop_units)], "undo": [ec._user(operator, "start", *stop_units)]})
    made = missing_ancestors(dst)
    if made:
        out.append({"what": f"make {made[-1]}, readable by all, for the machine's own state",
                    "do": [["mkdir", "-p", made[-1]]] + [["chmod", "0755", d] for d in made], "undo": []})
    out += [
        {"what": f"move the directory to {dst}", "do": [["mv", "-T", src, dst]], "undo": [["mv", "-T", dst, src]]},
        {"what": "keep it the operator's, closed to others",
         "do": [["chown", operator_ids, dst], ["chmod", "0750", dst]],
         "undo": [["chmod", was_mode, dst]] if was_mode else []},
        # -T: the old path must not exist. Every writer of this directory makes it if it is missing, and plain
        # `ln -s` would then succeed by putting the link INSIDE the new empty directory, leaving two copies
        # with nothing said (nomad on #880). With -T that is a failure, and the move is put back.
        {"what": f"leave {src} as a link to it", "do": [["ln", "-sT", dst, src]], "undo": [["rm", src]]},
    ]
    if stop_units:
        out.append({"what": "start them again", "do": [ec._user(operator, "start", *stop_units)],
                    "undo": [ec._user(operator, "stop", *stop_units)]})
    return out


def _device(path: str) -> int:
    return os.stat(path).st_dev


def move_refusals(src: str, dst: str, undo: bool = False, stop_units=(), nothing_writes: bool = False) -> List[str]:
    why = []
    if undo:
        if not os.path.islink(src):
            why.append(f"{src} is not a link: the move was not done here")
        elif os.path.realpath(src) != os.path.realpath(dst):
            why.append(f"{src} is a link to {os.readlink(src)}, not to {dst}")
        if not os.path.isdir(dst):
            why.append(f"{dst} is missing")
        return why
    if os.path.islink(src) or not os.path.isdir(src):
        why.append(f"{src} is not a real directory (already moved, or the wrong path)")
    if os.path.lexists(dst):
        why.append(f"{dst} already exists: it will not be written over")
    if not stop_units and not nothing_writes:
        why.append("no --stop: name the units that write the directory, so nothing recreates the old path between "
                   "the rename and the link. If nothing is running that writes it, say so with --nothing-writes-it")
    if not why:
        near = Path(dst).parent
        while not near.exists():
            near = near.parent
        if _device(src) != _device(str(near)):
            why.append(f"{src} and {near} are on different filesystems: the move would be a copy, and a program "
                       f"holding the old files open would keep writing them")
    return why


def grant_steps(directory: str, entity: str, operator: str) -> List[dict]:
    """Read, write and traverse for one account on the directory and what is in it now, and default entries so
    what is created later is readable from both sides. The mask is set with it, or a tighter mask would cut it.

    THE DEFAULT NAMES THE OPERATOR TOO (hub on #880). The being writes by temp file and replace, so each write is
    a new file owned by the being. A default that named only the being would leave the cortex as "other" on that
    file, with nothing: the being's gaze would stop reaching the cortex, silently. Files the cortex creates need
    the being's entry; files the being creates need the operator's.
    THE DEFAULT IS SET ON EVERY DIRECTORY, not only the top one (nomad): a file created later in an existing
    subdirectory takes that subdirectory's default.
    A WRITER THAT CREATES ITS FILE 0600 DEFEATS THIS: under a default ACL the mask comes from the create mode, so
    a tempfile.mkstemp file gets mask --- and neither named entry applies. The cortex's perception write used
    mkstemp and now sets the mode before it writes; the other writers open their temp files with the ordinary
    mode. test_body_move.py scans the body's writers so a new mkstemp without a chmod fails there.
    """
    acl = f"u:{entity}:rwX"
    both = f"u:{entity}:rwX,u:{operator}:rwX,m::rwX"
    return [{"what": f"grant {entity} reach on {directory} and what is in it",
             "do": [["setfacl", "-R", "-m", f"{acl},m::rwX", directory]],
             "undo": [["setfacl", "-R", "-x", f"u:{entity}", directory]]},
            {"what": f"and make what is created there later, in it or below, readable by {entity} and by {operator}",
             "do": [["setfacl", "-R", "-d", "-m", both, directory]],
             "undo": [["setfacl", "-R", "-d", "-x", f"u:{entity},u:{operator}", directory]]}]


def grant_refusals(directory: str, entity: str, operator: str = "") -> List[str]:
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
    if operator:
        try:
            import pwd
            op_uid = pwd.getpwnam(operator).pw_uid
            if not why and os.stat(directory).st_uid != op_uid:
                # The access entries leave the operator out because the operator owns the directory.
                why.append(f"{directory} is not owned by {operator}: the grant gives the operator no entry of its "
                           f"own on existing files, on the grounds that it owns them")
        except KeyError:
            why.append(f"no account named {operator}")
    if shutil.which("setfacl") is None:
        why.append("setfacl is not installed")
    # Mode bits only: an ancestor that already lets the entity through by ACL is refused too. Closed is the
    # safer error here.
    for anc in Path(directory).resolve().parents:
        try:
            st = os.stat(anc)
        except OSError:
            continue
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
    ap.add_argument("--nothing-writes-it", action="store_true",
                    help="move without --stop: you have made sure nothing that writes the directory is running")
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
        was = f"{os.stat(src).st_mode & 0o7777:04o}" if os.path.isdir(src) and not os.path.islink(src) else ""
        todo = move_steps(src, dst, f"{op.pw_uid}:{op.pw_gid}", a.operator, a.stop, was_mode=was)
        order = list(reversed(todo)) if a.undo else todo
        if a.undo:
            print("Note: the directory's mode before the move is not recorded; it comes back at 0750.")
        return _show("Putting the body's directory back:" if a.undo else f"Moving the body's directory to {dst}:",
                     order, key, move_refusals(src, dst, a.undo, a.stop, a.nothing_writes_it), a.apply)
    if not (a.dir and a.entity and a.operator):
        print("grant needs --dir, --entity and --operator (the account the cortex runs as)", file=sys.stderr)
        return 2
    directory = os.path.abspath(os.path.expanduser(a.dir))
    todo = grant_steps(directory, a.entity, a.operator)
    order = list(reversed(todo)) if a.undo else todo
    return _show(f"{'Removing' if a.undo else 'Granting'} {a.entity}'s reach on {directory}:", order, key,
                 grant_refusals(directory, a.entity, a.operator), a.apply)


if __name__ == "__main__":
    sys.exit(main())
