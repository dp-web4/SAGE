"""search: context lines, paging past the shown cap, and a file-name search.

A being asked for these on 2026-11-27: "matches are capped at 40 with no paging and no context",
and "a filename search -- I keep hunting for files via content search". The 40 is the
dispatcher's SEARCH_LINES_SHOWN, so paging (`skip`) happens there, on the output of the command
the law judged; `context` adds one option group to that command; `names` composes a fixed
listing and the pattern is matched against it in Python, as a glob.

Hermetic: real git, grep and find on temp dirs, a fake witness chain."""
import os
import shlex
import subprocess
import sys
import types

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway import being_gate_client as B  # noqa: E402
from sage.gateway import hestia_dispatch as H  # noqa: E402
from sage.gateway.being_gate_client import BeingIntent  # noqa: E402
from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D  # noqa: E402


# ---- the composed command ----------------------------------------------------------------

WT = {"worktree": "/wt"}


def test_a_search_without_the_new_arguments_composes_the_string_it_always_did(tmp_path):
    assert B.search_command({"pattern": "x"}, WT) == (
        "git --no-pager -C /wt grep -n -I -E --max-count=30 -e x -- /wt")
    assert B.search_command({"pattern": "x", "context": "0", "skip": "", "names": "false"}, WT) == (
        "git --no-pager -C /wt grep -n -I -E --max-count=30 -e x -- /wt")
    assert B.search_command({"pattern": "x", "path": str(tmp_path)}, {}) == (
        f"grep -r -n -I -E -s --max-count=30 --exclude-dir=.git -e x -- {os.path.realpath(tmp_path)}")


def test_context_is_one_option_group_in_both_forms_and_is_clamped_like_n(tmp_path):
    assert B.search_command({"pattern": "def x(", "context": 3}, WT) == (
        "git --no-pager -C /wt grep -n -I -F --max-count=30 --context=3 --heading --break "
        "-e 'def x(' -- /wt")
    assert B.search_command({"pattern": "x", "context": "2", "path": str(tmp_path)}, {}) == (
        f"grep -r -n -I -E -s --max-count=30 --context=2 --null --exclude-dir=.git -e x -- "
        f"{os.path.realpath(tmp_path)}")
    assert "--context=5 " in B.search_command({"pattern": "x", "context": 99}, WT)
    assert "--context" not in B.search_command({"pattern": "x", "context": -4}, WT)
    for key in ("context", "skip"):
        with pytest.raises(ValueError) as e:
            B.search_command({"pattern": "x", key: "three"}, WT)
        assert f"search '{key}' must be a number" in str(e.value)


def test_skip_never_reaches_the_judged_command(tmp_path):
    for ctx, extra in ((WT, {}), ({}, {"path": str(tmp_path)})):
        plain = B.search_command({"pattern": "x", **extra}, ctx)
        assert B.search_command({"pattern": "x", "skip": 80, **extra}, ctx) == plain
    assert B.search_page({"skip": "40"}) == (0, 40, False)
    assert B.search_page({"skip": -3, "context": "", "names": "TRUE"}) == (0, 0, True)


HOSTILE = ["-rf", "--upload-pack=x", "a b; rm -rf /", "$(id)", "`id`", "../../etc", "'; id; '"]


@pytest.mark.parametrize("pattern", HOSTILE)
def test_a_names_pattern_is_never_part_of_the_command(pattern, tmp_path):
    assert B.search_command({"pattern": pattern, "names": True}, WT) == (
        "git --no-pager -C /wt ls-files -z --cached --others --exclude-standard -- /wt")
    assert B.search_command({"pattern": pattern, "names": "true", "path": str(tmp_path)}, {}) == (
        f"find {os.path.realpath(tmp_path)} -name .git -prune -o -not -type d -print")


@pytest.mark.parametrize("pattern", HOSTILE + ["seed, posture = compose"])
def test_a_content_pattern_with_context_is_still_one_quoted_argv(pattern, tmp_path):
    for cmd in (B.search_command({"pattern": pattern, "context": 3}, WT),
                B.search_command({"pattern": pattern, "context": 3, "path": str(tmp_path)}, {})):
        argv = shlex.split(cmd)
        assert argv[argv.index("-e") + 1] == B.search_regex(pattern)[1]
        assert argv[-2] == "--" and argv.count("--") == 1


@pytest.mark.parametrize("bad,says", [
    ({"pattern": "a\nb"}, "single line"), ({"pattern": "   "}, "pattern"),
    ({"pattern": "*", "path": "../escape"}, "plain path"),
    ({"pattern": "*", "path": "has space"}, "whitespace"),
    ({"pattern": "*", "path": "-rf"}, "plain path"),
    # CARRIER: an absolute path is accepted inside the reach (search_command's `outside`), so
    # /etc is refused by the reach rule, exactly as a content search refuses it on this carrier
    ({"pattern": "*", "path": "/etc"}, "outside anything you can reach"),
])
def test_names_and_context_refuse_what_a_content_search_refuses(bad, says):
    for extra in ({"names": True}, {"context": 3}):
        with pytest.raises(ValueError) as e:
            B.search_command({**bad, **extra}, WT)
        assert says in str(e.value)


def test_a_names_path_with_a_space_in_the_tree_is_one_quoted_argv(tmp_path):
    spaced = tmp_path / "my tree"
    spaced.mkdir()
    argv = shlex.split(B.search_command({"pattern": "*", "names": True}, {"worktree": str(spaced)}))
    assert argv[3] == str(spaced) and argv[-1] == str(spaced)


def test_the_reach_target_is_read_from_a_names_command_and_from_no_other_find(tmp_path):
    cmd = B.search_command({"pattern": "*", "names": True, "path": str(tmp_path)}, {})
    assert B.reach_search_target(cmd) == os.path.realpath(tmp_path)
    assert B.reach_search_target(f"find {tmp_path} -delete") is None
    assert B.reach_search_target(f"find {tmp_path} -name .git -prune -o -type f -exec cat") is None


def test_names_lists_the_home_by_a_relative_or_an_absolute_path_without_a_worktree(tmp_path):
    # 2026-12-10 (dp: "let's fix the tool"): the home is searched, a relative path is the home's
    home = tmp_path / "home"
    (home / "scratch").mkdir(parents=True)
    for path in (str(home / "scratch"), "scratch"):
        cmd = B.search_command({"pattern": "*", "names": True, "path": path},
                               {"worktree": None, "memory_root": str(home)})
        assert B.reach_search_target(cmd) == os.path.realpath(home / "scratch"), path
    with pytest.raises(ValueError) as e:
        B.search_command({"pattern": "*", "names": True, "path": "../scratch"},
                         {"worktree": None, "memory_root": str(home)})
    assert "plain path" in str(e.value)


def test_with_a_worktree_a_relative_path_is_the_worktrees_and_an_absolute_home_path_the_homes(tmp_path):
    home = tmp_path / "home"
    (home / "scratch").mkdir(parents=True)
    ctx = {"worktree": "/wt", "memory_root": str(home)}
    rel = B.search_command({"pattern": "x", "path": "scratch"}, ctx)
    # CARRIER DIVERGENCE (carry 2026-12-17): on legion/mission-artifact a home-rooted RELATIVE name (notes/, scratch/, conversations/) is the home's even with a worktree (being_gate_client.search_command, HOME_ROOTED, measured 09-15/16); main reads it as the worktree's.
    assert rel.startswith("grep -r") and B.reach_search_target(rel) == os.path.realpath(home / "scratch")
    ab = B.search_command({"pattern": "x", "path": str(home / "scratch")}, ctx)
    assert ab.startswith("grep -r ") and B.reach_search_target(ab) == os.path.realpath(home / "scratch")
    with pytest.raises(ValueError) as e:   # outside both: the worktree's refusal, as before
        B.search_command({"pattern": "x", "path": str(tmp_path)}, ctx)
    # carrier: an absolute path outside worktree+reach gets the reach refusal (_reach_refusal)
    assert "outside anything you can reach" in str(e.value)


# ---- the dispatcher, on a worktree ---------------------------------------------------------

def _git(wt, *args):
    subprocess.run(["git", "-C", str(wt), *args], check=True, capture_output=True)


def _worktree(tmp_path, files):
    wt = tmp_path / "wt"
    for rel, text in files.items():
        f = wt / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    _git(wt, "add", "-A")
    d = D.__new__(D)
    d.worktree = str(wt)
    d.memory_root = str(tmp_path / "home")
    d._verdict = types.SimpleNamespace(command=None)
    d._call = lambda name, args: {"actionId": "act-s"} if name == "hestia_begin_action" else {}
    return d, wt


def _search(d, **args):
    """As the real path does: the verdict carries the command the GATE composed for these args
    (its ctx holds more than the dispatcher's), so every call here also checks the two agree."""
    d._verdict.command = B.search_command(args, {"worktree": d.worktree, "memory_root": d.memory_root,
                                                 "member": "test-being", "game_stepper": None,
                                                 "camera_source": None})
    r = d._do_search(BeingIntent("search", args))
    assert r.ok, r.error
    return r.result


BODY = "a = 1\nb = 2\nneedle one\nc = 3\nd = 4\ne = 5\nf = 6\ng = 7\nh = 8\nneedle two\ni = 9\n"


def test_context_lines_are_told_from_match_lines(tmp_path):
    # the file name is the trap: `pkg/f-2-x.py-2-...` cannot be parsed back from git's plain form
    d, _ = _worktree(tmp_path, {"pkg/f-2-x.py": BODY, "top.py": "needle only\n"})
    r = _search(d, pattern="needle", context=1)
    assert r["lines"] == [
        "pkg/f-2-x.py-2-b = 2", "pkg/f-2-x.py:3:needle one", "pkg/f-2-x.py-4-c = 3", "--",
        "pkg/f-2-x.py-9-h = 8", "pkg/f-2-x.py:10:needle two", "pkg/f-2-x.py-11-i = 9", "--",
        "top.py:1:needle only"]
    assert r["matches"] == 3 and r["shown"] == 3 and r["truncated"] is None
    assert "file:LINE:text is a match" in r["context"] and "file-LINE-text is context" in r["context"]
    plain = _search(d, pattern="needle")
    assert plain["lines"] == ["pkg/f-2-x.py:3:needle one", "pkg/f-2-x.py:10:needle two",
                              "top.py:1:needle only"]
    assert "context" not in plain and "per_file_cap" not in plain


def test_a_context_line_that_looks_like_a_match_stays_a_context_line(tmp_path):
    d, _ = _worktree(tmp_path, {"a.py": "x:1:fake\nneedle\n7-also fake\n"})
    r = _search(d, pattern="needle", context=2)
    assert r["lines"] == ["a.py-1-x:1:fake", "a.py:2:needle", "a.py-3-7-also fake"]
    assert r["matches"] == 1


def test_a_long_context_line_is_cut_like_a_match_line(tmp_path):
    d, _ = _worktree(tmp_path, {"a.py": "y" * 5000 + "\nneedle\n"})
    r = _search(d, pattern="needle", context=1)
    assert "line cut here" in r["lines"][0] and len(r["lines"][0]) < H.SEARCH_LINE_CHARS + 80


def test_skip_pages_past_the_forty_shown_and_names_the_next_page(tmp_path):
    files = {f"m{i}.py": "".join(f"needle {i}.{j}\n" for j in range(25)) for i in range(5)}
    d, _ = _worktree(tmp_path, files)
    first = _search(d, pattern="needle")
    assert first["matches"] == 125 and first["shown"] == 40 == H.SEARCH_LINES_SHOWN
    assert first["truncated"] == ("showing matches 1-40 of 125; send skip=40 for the next, or "
                                  "narrow the path or the pattern")
    seen, skip = list(first["lines"]), 40
    while skip < 125:
        page = _search(d, pattern="needle", skip=str(skip))
        assert page["truncated"].startswith(f"showing matches {skip + 1}-{skip + page['shown']} of 125")
        seen += page["lines"]
        skip += page["shown"]
    assert page["truncated"].endswith("these are the last") and page["shown"] == 5
    assert len(seen) == 125 == len(set(seen)), "every match is shown once across the pages"
    past = _search(d, pattern="needle", skip=500)
    assert past["lines"] == [] and past["matches"] == 125
    assert past["truncated"] == "skip=500 is past the last of 125 matches; send a smaller skip"


def test_a_file_that_reached_the_per_file_cap_is_named_because_skip_cannot_reach_past_it(tmp_path):
    d, _ = _worktree(tmp_path, {"big.py": "needle\n" * 50, "small.py": "needle\n"})
    r = _search(d, pattern="needle")
    assert r["matches"] == 31, "git capped big.py at n=30 before any paging"
    assert "cap of 30 matches per file" in r["per_file_cap"] and "first: big.py" in r["per_file_cap"]
    assert "larger n (up to 60)" in r["per_file_cap"]
    assert "per_file_cap" not in _search(d, pattern="needle", n=60)
    assert "cap of 30" in _search(d, pattern="needle", context=1, path="big.py")["per_file_cap"]


def test_with_context_a_page_is_counted_in_matches_and_fits_the_same_line_budget(tmp_path):
    body = "".join(f"needle {i}\n" + "pad\n" * 9 for i in range(12))
    d, _ = _worktree(tmp_path, {"a.py": body})
    first = _search(d, pattern="needle", context=3)
    assert first["matches"] == 12 and first["shown"] == 5       # 40 // (2*3 + 1)
    assert first["truncated"].startswith("showing matches 1-5 of 12; send skip=5 for the next")
    assert len([ln for ln in first["lines"] if ln != "--"]) <= H.SEARCH_LINES_SHOWN
    second = _search(d, pattern="needle", context=3, skip=5)
    hits = [ln for ln in second["lines"] if ln.startswith("a.py:")]
    assert [h.split(":", 2)[2] for h in hits] == [f"needle {i}" for i in range(5, 10)]


def test_a_dispatcher_that_would_run_a_different_search_refuses(tmp_path):
    d, _ = _worktree(tmp_path, {"a.py": "needle\n"})
    for judged_args, sent in (({"pattern": "needle"}, {"pattern": "needle", "context": 2}),
                              ({"pattern": "needle"}, {"pattern": "needle", "names": True}),
                              ({"pattern": "needle", "names": True}, {"pattern": "needle"})):
        d._verdict.command = B.search_command(judged_args, {"worktree": d.worktree})
        r = d._do_search(BeingIntent("search", sent))
        assert not r.ok and "not the command this dispatcher would execute" in r.error


def test_names_lists_a_worktree_by_glob_with_folders_shallowest_first(tmp_path):
    d, wt = _worktree(tmp_path, {"README.md": "x\n", "pkg/gate_client.py": "x\n",
                                 "pkg/deep/the_gate.py": "x\n", "pkg/deep/notes.txt": "x\n",
                                 ".gitignore": "ignored/\n", "ignored/secret.py": "x\n"})
    (wt / "pkg" / "new_untracked.py").write_text("x\n")      # written, never added
    r = _search(d, pattern="*", names="true")
    assert r["lines"] == [".gitignore", "README.md", "pkg/", "pkg/deep/", "pkg/gate_client.py",
                          "pkg/new_untracked.py", "pkg/deep/notes.txt", "pkg/deep/the_gate.py"]
    assert not any(".git/" in ln or "ignored" in ln for ln in r["lines"])
    assert "NAMES" in r["note"] and "not file contents" in r["note"] and r["truncated"] is None
    assert _search(d, pattern="*gate*.py", names=True)["lines"] == [
        "pkg/gate_client.py", "pkg/deep/the_gate.py"]
    assert _search(d, pattern="gate", names=True)["names"] == "*gate*", "no wildcard: contains"
    assert _search(d, pattern=".", names=True)["matches"] == 8
    assert _search(d, pattern="deep/*.py", names=True, path="pkg")["lines"] == ["pkg/deep/the_gate.py"]
    assert _search(d, pattern="*", names=True, path="pkg/deep")["lines"] == [
        "pkg/deep/notes.txt", "pkg/deep/the_gate.py"]
    assert _search(d, pattern="*", names=True, path="README.md")["lines"] == ["README.md"]
    none = _search(d, pattern="*.rs", names=True)
    assert none["matches"] == 0 and none["lines"] == [] and "8 names were looked at" in none["note"]


def test_a_names_listing_is_capped_and_pages_like_matches(tmp_path):
    d, _ = _worktree(tmp_path, {f"f{i:03d}.py": "x\n" for i in range(95)})
    first = _search(d, pattern="*.py", names=True)
    assert first["matches"] == 95 and first["shown"] == 40 and first["lines"][0] == "f000.py"
    assert first["truncated"].startswith("showing names 1-40 of 95; send skip=40 for the next")
    last = _search(d, pattern="*.py", names=True, skip=80)
    assert last["lines"][0] == "f080.py" and last["shown"] == 15
    assert last["truncated"] == "showing names 81-95 of 95; these are the last"


def test_names_on_a_path_that_is_not_in_the_worktree_is_not_an_empty_folder(tmp_path):
    d, _ = _worktree(tmp_path, {"a.py": "x\n"})
    d._verdict.command = None
    r = d._do_search(BeingIntent("search", {"pattern": "*", "names": True, "path": "scratch"}))
    assert not r.ok and "no file or folder at scratch" in r.error and "instance home" in r.error
    # CARRIER DIVERGENCE (carry 2026-12-17): on legion/mission-artifact a home-rooted RELATIVE name (notes/, scratch/, conversations/) is the home's even with a worktree (being_gate_client.search_command, HOME_ROOTED, measured 09-15/16); main reads it as the worktree's.
    assert "is read in your home" in r.error


def test_with_a_worktree_the_dispatcher_searches_the_home_by_absolute_path(tmp_path):
    d, _ = _worktree(tmp_path, {"a.py": "needle in the worktree\n"})
    (tmp_path / "home" / "scratch").mkdir(parents=True)
    (tmp_path / "home" / "scratch" / "s.py").write_text("needle in the home\n")
    args = {"pattern": "needle", "path": str(tmp_path / "home" / "scratch")}
    d._verdict = types.SimpleNamespace(
        command=B.search_command(args, {"worktree": d.worktree, "memory_root": d.memory_root}),
        granted_reach=(), granted=())
    r = d._do_search(BeingIntent("search", args))
    assert r.ok, r.error
    assert r.result["matches"] == 1 and r.result["lines"][0].endswith("s.py:1:needle in the home")
    d._verdict.command = B.search_command({"pattern": "needle"}, {"worktree": d.worktree})
    wt = d._do_search(BeingIntent("search", {"pattern": "needle"}))
    assert wt.ok and wt.result["lines"] == ["a.py:1:needle in the worktree"], "the worktree, as before"


# ---- the dispatcher, with no worktree (a grant outside the home) -------------------------------

@pytest.fixture
def tree(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    gov = tmp_path / "gov"
    (gov / "plugins" / "_shared").mkdir(parents=True)
    (gov / "plugins" / "_shared" / "gate-1-core.py").write_text(BODY)
    (gov / "plugins" / "README.md").write_text("needle in the readme\n")
    (gov / "empty.txt").write_text("")
    (gov / ".git").mkdir()
    (gov / ".git" / "config").write_text("needle inside .git\n")
    other = tmp_path / "other"
    other.mkdir()
    (other / "secret.py").write_text("needle elsewhere\n")
    os.symlink(str(other), str(gov / "link_out"))
    return types.SimpleNamespace(home=str(home), gov=os.path.realpath(gov), other=str(other))


def _reach(t, args, granted=None):
    d = D.__new__(D)
    d.worktree = None
    d.memory_root = t.home
    d._verdict = types.SimpleNamespace(
        command=B.search_command(args, {"worktree": None, "memory_root": t.home}),
        granted_reach=((granted or t.gov, True),), granted=())
    d._call = lambda name, a: {"actionId": "act-r"} if name == "hestia_begin_action" else {}
    return d._do_search(BeingIntent("search", args))


def test_context_outside_a_worktree_tells_match_from_context_with_absolute_paths(tree):
    r = _reach(tree, {"pattern": "needle one", "path": tree.gov, "context": "1"})
    assert r.ok, r.error
    f = os.path.join(tree.gov, "plugins", "_shared", "gate-1-core.py")
    assert r.result["lines"] == [f"{f}-2-b = 2", f"{f}:3:needle one", f"{f}-4-c = 3"]
    assert r.result["matches"] == 1 and "context" in r.result
    one = _reach(tree, {"pattern": "needle two", "path": f, "context": 1})
    assert one.result["lines"] == ["9-h = 8", "10:needle two", "11-i = 9"], "one file: no path, as before"


def test_skip_pages_outside_a_worktree_too(tree):
    for i in range(3):
        with open(os.path.join(tree.gov, f"m{i}.py"), "w") as f:
            f.write("".join(f"needle {i}.{j}\n" for j in range(20)))
    first = _reach(tree, {"pattern": "needle [0-9]", "path": tree.gov}).result
    assert first["matches"] == 60 and first["shown"] == 40
    assert first["truncated"].startswith("showing matches 1-40 of 60; send skip=40 for the next")
    rest = _reach(tree, {"pattern": "needle [0-9]", "path": tree.gov, "skip": 40}).result
    assert rest["shown"] == 20 and rest["truncated"] == "showing matches 41-60 of 60; these are the last"
    assert not set(first["lines"]) & set(rest["lines"])


def test_names_outside_a_worktree_lists_the_grant_without_git_and_without_following_links(tree):
    r = _reach(tree, {"pattern": "*", "path": tree.gov, "names": True})
    assert r.ok, r.error
    j = lambda *p: os.path.join(tree.gov, *p)  # noqa: E731
    assert r.result["lines"] == [j("empty.txt"), j("link_out"), j("plugins/"), j("plugins", "README.md"),
                                 j("plugins", "_shared/"), j("plugins", "_shared", "gate-1-core.py")]
    assert not any(".git" in ln or "secret.py" in ln for ln in r.result["lines"]), \
        ".git is skipped, and a link is a name, never a folder to walk"
    assert ".git is skipped" in r.result["note"] and r.witness_id == "act-r"
    py = _reach(tree, {"pattern": "*.py", "path": tree.gov, "names": True}).result
    assert py["lines"] == [j("plugins", "_shared", "gate-1-core.py")] and py["names"] == "*.py"
    none = _reach(tree, {"pattern": "*.rs", "path": tree.gov, "names": True}).result
    assert none["matches"] == 0 and "6 names were looked at" in none["note"]


def test_a_names_listing_outside_a_worktree_is_capped_and_pages(tree):
    for i in range(70):
        open(os.path.join(tree.gov, f"n{i:02d}.cfg"), "w").close()
    first = _reach(tree, {"pattern": "*.cfg", "path": tree.gov, "names": True}).result
    assert first["matches"] == 70 and first["shown"] == 40
    assert first["truncated"].startswith("showing names 1-40 of 70; send skip=40")
    assert _reach(tree, {"pattern": "*.cfg", "path": tree.gov, "names": True, "skip": 40}).result["shown"] == 30


def test_names_outside_the_verdicts_reach_is_refused_and_nothing_runs(tree):
    r = _reach(tree, {"pattern": "*", "path": tree.other, "names": True}, granted=tree.gov)
    assert not r.ok and "outside the reach you hold" in r.error and r.witness_id is None


# ---- what the being is told ------------------------------------------------------------------

def test_the_schema_names_each_new_argument_with_one_example():
    desc, props, required = B._TOOL_SCHEMAS["search"]
    assert required == ["pattern"]
    assert "e.g. 3" in props["context"] and "0-5" in props["context"]
    assert "e.g. 40" in props["skip"]
    assert "glob" in props["names"] and "'*gate*.py'" in props["names"]
    assert f"{H.SEARCH_LINES_SHOWN} at a time" in desc, "the page size the skip example assumes"
    assert max(len(props[k]) for k in ("context", "skip", "names")) <= 125
