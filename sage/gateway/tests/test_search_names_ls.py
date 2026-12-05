"""search names:true outside the worktree lists with `ls -R`, not `find` (thor 2026-12-05).

hestia admits a shell command on a READ-ONLY grant only if every verb is on its read-only list (cat head tail grep wc
ls stat). thor-being, granted read on the law copy, was refused `search names:true` there because the listing was a
`find`. The `ls` listing must list exactly what the `find` listed: files only, .git pruned, dotfiles included, names
with spaces whole, a single-file target as itself.
"""
import os
import shlex
import subprocess

from sage.gateway import being_gate_client as B

OLD_FIND = ("-name", ".git", "-prune", "-o", "-not", "-type", "d", "-print")


def tree(root):
    for d in ("a/b", "c", ".hidden", ".git/objects", "d/.git/refs", "sp ace"):
        (root / d).mkdir(parents=True, exist_ok=True)
    for f in ("top.py", "a/x.py", "a/b/y.txt", "c/z.md", ".hidden/h", ".dotfile", ".git/HEAD", ".git/objects/o1",
              "d/.git/refs/r", "sp ace/w x.py", "d/keep.py"):
        (root / f).write_text("x")
    (root / "e").mkdir()
    (root / "e" / ".git").write_text("gitdir: elsewhere")          # a worktree's gitfile, pruned by find too
    (root / "link.py").symlink_to(root / "top.py")


def listed_by_find(target):
    out = subprocess.run(["find", target, *OLD_FIND], capture_output=True, text=True).stdout
    return sorted(ln for ln in out.splitlines() if ln.strip())


def listed_by_ls(target):
    cmd = B.search_command({"pattern": "*", "names": True, "path": target}, {})
    out = subprocess.run(shlex.split(cmd), capture_output=True, text=True).stdout
    return sorted(ln for ln in B.ls_recursive_files(out, os.path.realpath(target)).splitlines() if ln.strip())


def test_ls_lists_exactly_what_find_listed(tmp_path):
    tree(tmp_path)
    target = os.path.realpath(tmp_path)
    assert listed_by_ls(target) == listed_by_find(target)
    got = listed_by_ls(target)
    assert f"{target}/sp ace/w x.py" in got and f"{target}/.dotfile" in got
    assert not any("/.git/" in p or p.endswith("/.git") for p in got)


def test_a_subfolder_target_and_a_file_target(tmp_path):
    tree(tmp_path)
    sub = os.path.realpath(tmp_path / "a")
    assert listed_by_ls(sub) == listed_by_find(sub)
    one = os.path.realpath(tmp_path / "c" / "z.md")
    assert listed_by_ls(one) == listed_by_find(one) == [one]


def test_the_composed_listing_is_one_the_gate_reads_as_read_only(tmp_path):
    """The gate's rule, mirrored: every verb in the line on its read-only list, no redirect or substitution."""
    cmd = B.search_command({"pattern": "*", "names": True, "path": str(tmp_path)}, {})
    assert shlex.split(cmd)[0] == "ls"
    assert not any(tok in cmd for tok in (">", "<", "$(", "`", "|", ";", "&"))
