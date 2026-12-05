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


# NOVA on #953: framing must not be inferred from filename punctuation; whitespace-only names are names; .git is pruned
# as find prunes it, the target itself included. Each case is checked against the old find command, not a hand list.

def test_a_single_file_named_with_a_trailing_colon_is_listed(tmp_path):
    f = tmp_path / "report:"
    f.write_text("x")
    one = os.path.realpath(f)
    assert listed_by_ls(one) == listed_by_find(one) == [one]
    plain = tmp_path / "normal.txt"                          # control
    plain.write_text("x")
    assert listed_by_ls(os.path.realpath(plain)) == [os.path.realpath(plain)]


def test_colon_and_whitespace_names_inside_a_folder_are_kept(tmp_path):
    d = tmp_path / "d"
    (d / "sub:").mkdir(parents=True)
    for name in ("report:", " ", "  two  ", "sub:/inner"):
        (d / name).write_text("x")
    target = os.path.realpath(d)
    got = listed_by_ls(target)
    assert got == listed_by_find(target)
    assert f"{target}/report:" in got and f"{target}/ " in got and f"{target}/sub:/inner" in got


def test_a_git_folder_or_gitfile_as_the_target_lists_nothing_as_find_did(tmp_path):
    (tmp_path / ".git" / "objects").mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("x")
    (tmp_path / "w").mkdir()
    (tmp_path / "w" / ".git").write_text("gitdir: x")
    for t in (tmp_path / ".git", tmp_path / "w" / ".git"):
        assert listed_by_ls(os.path.realpath(t)) == listed_by_find(os.path.realpath(t)) == []
    inside = os.path.realpath(tmp_path / ".git" / "objects")   # find tests basenames: below .git still lists
    (tmp_path / ".git" / "objects" / "o1").write_text("x")
    assert listed_by_ls(inside) == listed_by_find(inside)


def test_the_command_uses_only_options_gnu_and_bsd_ls_share(tmp_path):
    argv = shlex.split(B.search_command({"pattern": "*", "names": True, "path": str(tmp_path)}, {}))
    assert argv[:3] == ["ls", "-R1Ap", "--"] and not any(a.startswith("--") and a != "--" for a in argv)
