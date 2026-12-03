#!/usr/bin/env python3
"""Publish hestia's installed shared law where a being's own account can read it (SAGE #834).

A being's gate client imports the law the seats on its box enforce (`hestia_gate_core` and the modules beside
it). hestia installs that law inside the operator's hestia home, `$HESTIA_HOME/shared`, a link to one
content-addressed build. The home is closed to other accounts, and has to be: hestia refuses its caller map
otherwise. So a being that runs under its own uid cannot import the law at all, and every intent fails closed
with `gate.unreachable: No module named 'hestia_gate_core'` (Thor, 2026-12-03, the first beat of the first being
cut over to its own account: three writes refused, nothing persisted, no witness).

This copies the ACTIVE installed build, byte for byte, to a directory outside the operator's home:

    <root>/builds/<digest>/...      one build, named by the digest of its contents
    <root>/current -> builds/<digest>

and the being's units name `<root>/current` as HESTIA_SHARED_DIR (`entity_units.py --hestia-shared`).

    python3 publish_hestia_shared.py                 dry run: what is installed, what is published, whether they differ
    python3 publish_hestia_shared.py --apply         publish the installed build and point `current` at it
    python3 publish_hestia_shared.py --check         exit 1 when the published law is not the installed law
    python3 publish_hestia_shared.py --print-unit    a user path unit that re-publishes when hestia's deploy flips the link

Run it as the operator (the account whose hestia home it is). It needs no root when <root> is the operator's.
THE COPY IS ONLY EVER THE INSTALLED LAW. It is never edited, never taken from a checkout, and a being judged by a
copy that differs from the installed law is judged by another law than its seats: `--check` and the readiness row
"hestia's law" in entity_units say so, and hestia's deploy flips the link every few hours on some machines, so
install the path unit or the copy goes stale without anyone touching it.

It refuses to publish into a root that anyone but its owner can write (the being must not be able to change the
law it is judged by), follows no link inside the build, and copies regular files only.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import stat
import sys
from typing import Dict, Tuple

ROOT = "/var/lib/sage/hestia/shared"
CORE = "hestia_gate_core.py"


def installed_dir(home: str = "") -> str:
    """The active installed build: `$HESTIA_HOME/shared` (default ~/.hestia), resolved through its link."""
    home = os.path.expanduser(home or os.environ.get("HESTIA_HOME") or "~/.hestia")
    return os.path.realpath(os.path.join(home, "shared"))


def digests(path: str) -> Dict[str, str]:
    """{name: sha256} for the regular files directly in `path`. A link or a subdirectory is not law and is left
    out; `__pycache__` is the interpreter's, not hestia's."""
    out = {}
    for name in sorted(os.listdir(path)):
        full = os.path.join(path, name)
        st = os.lstat(full)
        if stat.S_ISREG(st.st_mode):
            with open(full, "rb") as f:
                out[name] = hashlib.sha256(f.read()).hexdigest()
    return out


def build_id(files: Dict[str, str]) -> str:
    """One name for a set of files: the digest of its sorted `sha256  name` lines."""
    text = "".join(f"{h}  {n}\n" for n, h in sorted(files.items()))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def compare(installed: str, published: str) -> Tuple[bool, str]:
    """(same, why). `published` is the directory the being imports from (the `current` link)."""
    if not os.path.isdir(installed):
        return False, f"no installed law at {installed}"
    want = digests(installed)
    if CORE not in want:
        return False, f"the installed law at {installed} has no {CORE}"
    if not os.path.isdir(published):
        return False, f"nothing is published at {published}"
    have = digests(published)
    if have == want:
        return True, f"the published law is the installed law (build {build_id(want)}, {len(want)} files)"
    missing = sorted(set(want) - set(have))
    extra = sorted(set(have) - set(want))
    changed = sorted(n for n in set(want) & set(have) if want[n] != have[n])
    parts = [f"{len(v)} {k} ({', '.join(v[:4])}{', ...' if len(v) > 4 else ''})"
             for k, v in (("missing", missing), ("not in the installed law", extra), ("different", changed)) if v]
    return False, (f"the published law (build {build_id(have)}) is not the installed law (build {build_id(want)}): "
                   + "; ".join(parts))


def _others_can_write(path: str) -> bool:
    st = os.stat(path)
    return bool(st.st_mode & 0o022) or st.st_uid != os.geteuid()


def publish(installed: str, root: str, apply: bool, say=print) -> int:
    want = digests(installed) if os.path.isdir(installed) else {}
    if CORE not in want:
        say(f"refused: no installed law at {installed} (no {CORE} there)")
        return 1
    bid = build_id(want)
    builds = os.path.join(root, "builds")
    dest = os.path.join(builds, bid)
    link = os.path.join(root, "current")
    say(f"installed  {installed} (build {bid}, {len(want)} files)")
    say(f"publish to {dest}, then {link} -> builds/{bid}")
    same, why = compare(installed, link)
    say(("nothing to do: " if same else "now: ") + why)
    if same or not apply:
        if not apply and not same:
            say("Dry run: nothing changed. Add --apply.")
        return 0
    parent = os.path.dirname(root.rstrip("/")) or "/"
    for d in (root, builds):
        if os.path.islink(d):
            say(f"refused: {d} is a link")
            return 1
    if not os.path.isdir(root):
        if _others_can_write(parent):
            say(f"refused: {parent} is writable by another account or is not yours; the law's directory must be "
                "one only its publisher can change")
            return 1
        os.mkdir(root, 0o755)
    os.chmod(root, 0o755)
    if _others_can_write(root):
        say(f"refused: {root} is not yours alone to write")
        return 1
    os.makedirs(builds, mode=0o755, exist_ok=True)
    os.chmod(builds, 0o755)
    if not (os.path.isdir(dest) and digests(dest) == want):
        stage = f"{dest}.staging.{os.getpid()}"
        os.mkdir(stage, 0o755)
        for name in want:
            with open(os.path.join(installed, name), "rb") as f:
                data = f.read()
            fd = os.open(os.path.join(stage, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.chmod(os.path.join(stage, name), 0o644)
        if digests(stage) != want:
            say(f"refused: the staged copy at {stage} does not match the installed law; left for inspection")
            return 1
        if os.path.exists(dest):
            os.rename(dest, f"{dest}.mismatch.{os.getpid()}")      # a build whose bytes left its name is never reused
        os.rename(stage, dest)
    tmp = f"{link}.new.{os.getpid()}"
    os.symlink(os.path.join("builds", bid), tmp)
    os.replace(tmp, link)                                           # one atomic flip, as hestia's own install does
    same, why = compare(installed, link)
    say(("done: " if same else "FAILED: ") + why)
    return 0 if same else 1


def unit_text(script: str, python: str, root: str) -> str:
    return f"""# ~/.config/systemd/user/sage-hestia-shared.path   (then: systemctl --user enable --now sage-hestia-shared.path)
[Unit]
Description=Re-publish hestia's law for beings with their own accounts when the installed build changes

[Path]
PathChanged=%h/.hestia/shared
PathChanged=%h/.hestia/shared.builds
Unit=sage-hestia-shared.service

[Install]
WantedBy=default.target

# ~/.config/systemd/user/sage-hestia-shared.service
[Unit]
Description=Publish hestia's installed shared law to {root}

[Service]
Type=oneshot
ExecStart={python} {script} --root {root} --apply
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--hestia-home", default="", help="the operator's hestia home (default $HESTIA_HOME, else ~/.hestia)")
    ap.add_argument("--root", default=ROOT, help=f"where the published law lives (default {ROOT})")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--check", action="store_true", help="exit 1 when the published law is not the installed law")
    ap.add_argument("--print-unit", action="store_true")
    a = ap.parse_args(argv)
    if a.print_unit:
        print(unit_text(os.path.abspath(__file__), sys.executable, a.root))
        return 0
    inst = installed_dir(a.hestia_home)
    if a.check:
        same, why = compare(inst, os.path.join(a.root, "current"))
        print(why)
        return 0 if same else 1
    return publish(inst, a.root, a.apply)


if __name__ == "__main__":
    sys.exit(main())
