#!/usr/bin/env python3
"""Take a commit that stops tracking a being's files into the LIVE checkout, without losing a file.

When such a commit arrives by `git pull`, git DELETES each file that is unchanged there, and refuses the
pull if any has changed. A refused pull sends cbp_raising.sh to its stash fallback, which takes the whole
list off the disk and then fails to put it back. In the live checkout those files are the being's home.

Dropping them from the index first makes git leave them alone, PROVIDED an ignore rule covers them
(without one, git refuses the pull). Both were tried on throwaway clones: tests/test_untrack_live_home.py.

    untrack_live_home.py prepare --repo R --home sage/instances/X --commit REV --backup DIR
    (merge the pull request)
    untrack_live_home.py finish  --repo R --backup DIR

REV is the commit that does the untracking; the list is what it removes under --home. `prepare` copies
every file to DIR with checksums, then drops them from the index. `finish` fast-forwards to origin/main
and compares. A file the being wrote to meanwhile has changed, which is fine; a VANISHED one is the
failure, and its copy is in DIR/files. DIR holds private files: keep it on this machine, outside any repo.

Nothing here merges a pull request or deletes a file. Undo `prepare` with `git reset -q`.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys


def stop(why):
    sys.exit(f"STOP: {why}")


def git(repo, *args, stdin=None, ok=(0,)):
    r = subprocess.run(["git", "-C", repo, *args], input=stdin, capture_output=True, text=True)
    if r.returncode not in ok:
        stop(f"git {args[0]} failed ({r.returncode}): {r.stderr.strip()[:600]}")
    return r.stdout


def names0(text):
    return {n for n in text.split("\0") if n}


def fingerprint(path):
    """None when there is no such file: the being may have deleted it, and that is its business."""
    if not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return {"sha256": h.hexdigest(), "size": os.path.getsize(path)}


def prepare(a):
    if git(a.repo, "ls-files", "-u"):
        stop("unmerged paths in this checkout")
    if git(a.repo, "diff", "--cached", "--name-only"):
        stop("something is already staged here; it is someone else's work")
    base = git(a.repo, "merge-base", "HEAD", a.commit).strip()
    names = sorted(names0(git(a.repo, "diff", "-z", "--name-only", "--no-renames", "--diff-filter=D",
                              base, a.commit, "--", a.home)))
    if not names:
        stop(f"{a.commit} removes nothing under {a.home}")
    listing = "\0".join(names) + "\0"
    missing = set(names) - names0(git(a.repo, "ls-files", "-z"))
    if missing:
        stop(f"not tracked here: {sorted(missing)[:5]}")
    bare = set(names) - names0(git(a.repo, "check-ignore", "--no-index", "-z", "--stdin", stdin=listing, ok=(0, 1)))
    if bare:
        stop(f"no ignore rule covers {sorted(bare)[:5]}; the fast-forward would be refused")

    os.makedirs(a.backup, mode=0o700)  # an existing directory is an error: never mix two runs
    os.chmod(a.backup, 0o700)
    copies = {}
    for n in names:
        src, dst = os.path.join(a.repo, n), os.path.join(a.backup, "files", n)
        if os.path.isfile(src):
            os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
            shutil.copy2(src, dst)
        copies[n] = fingerprint(dst)
    with open(os.path.join(a.backup, "checksums.json"), "w") as f:
        json.dump(copies, f, indent=1)

    git(a.repo, "rm", "--cached", "-q", "--pathspec-from-file=-", "--pathspec-file-nul", stdin=listing)
    gone = [n for n in names if copies[n] and not os.path.isfile(os.path.join(a.repo, n))]
    absent = sum(c is None for c in copies.values())
    print(f"listed {len(names)}, copied {len(names) - absent}, already absent {absent}, vanished {len(gone)}")
    if gone:
        stop(f"vanished: {gone}")
    print("prepared: merge the pull request now, then run finish")


def finish(a):
    with open(os.path.join(a.backup, "checksums.json")) as f:
        copies = json.load(f)
    git(a.repo, "fetch", "-q", "origin")
    still = set(copies) & names0(git(a.repo, "ls-tree", "-r", "-z", "--name-only", "origin/main"))
    if still:
        stop(f"origin/main still tracks {len(still)} of them; is the pull request merged?")
    if git(a.repo, "rev-parse", "HEAD") != git(a.repo, "rev-parse", "origin/main"):
        back = set(copies) & names0(git(a.repo, "ls-files", "-z"))
        if back:
            stop(f"{len(back)} are in the index again and the fast-forward could delete them: {sorted(back)[:5]}")
        git(a.repo, "merge", "--ff-only", "-q", "origin/main")
    now = {n: fingerprint(os.path.join(a.repo, n)) for n in copies}
    had = [n for n in copies if copies[n]]
    vanished = [n for n in had if not now[n]]
    same = sum(now[n] == copies[n] for n in had)
    print(f"unchanged {same}, written to since {len(had) - same - len(vanished)}, vanished {len(vanished)}")
    for n in had:
        if now[n] and now[n]["size"] < copies[n]["size"]:
            print(f"  smaller than its copy, check that the being did it: {n}")
    if vanished:
        stop(f"vanished, copies are in {a.backup}/files: {vanished}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="step", required=True)
    one, two = sub.add_parser("prepare"), sub.add_parser("finish")
    for s in (one, two):
        s.add_argument("--repo", required=True)
        s.add_argument("--backup", required=True)
    one.add_argument("--home", required=True)
    one.add_argument("--commit", required=True)
    args = p.parse_args()
    {"prepare": prepare, "finish": finish}[args.step](args)
