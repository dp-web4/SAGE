"""search with no worktree reads a grant outside the home (CBP, 2026-10-21).

cbp-being holds read grants on the governance snapshot and has no worktree. Its `search` calls
there -- `GateDecision(` across governance/hestia, `StateGuard` across its plugins -- were refused
15 times in 12 beats with "search reads a code-repository checkout", each costing an explore
step, and memory_read find only looks inside one file the being already knows. Now, with no
worktree, a search given an absolute path outside the home is a fixed read-only grep over it:
judged by the law like git grep, confined by the dispatcher to the verdict's reach, witnessed.

The home too, since 2026-12-10 (dp: "let's fix the tool"). #505 left the home to memory_read find;
cbp-being then needed one line of its own scratch/test_bceloss.py and was refused twice in one beat
(05:23 UTC): the relative path was "not an absolute path", the absolute one "inside your home". A
relative path now resolves against the home, as memory_read resolves it, and an absolute path in
the home is searched; `..`, a leading `-` and a link out of the home are refused. Paths outside
the home still need a grant. Hermetic: real grep on temp dirs, a fake witness chain."""
import os
import subprocess
import sys
import types

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway import being_gate_client as B  # noqa: E402
from sage.gateway.being_gate_client import BeingIntent  # noqa: E402
from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D  # noqa: E402


@pytest.fixture
def tree(tmp_path):
    home = tmp_path / "home"
    (home / "notes").mkdir(parents=True)
    (home / "notes" / "n.md").write_text("GateDecision in my notes\n")
    gov = tmp_path / "gov" / "plugins"
    (gov / "_shared").mkdir(parents=True)
    (gov / "_shared" / "single_gate.py").write_text(
        "class GateDecision:\n    pass\nd = GateDecision(verdict_available=False)\n")
    (gov / ".git").mkdir()
    (gov / ".git" / "x").write_text("GateDecision inside .git\n")
    other = tmp_path / "other"
    other.mkdir()
    (other / "secret.py").write_text("GateDecision elsewhere\n")
    return types.SimpleNamespace(home=str(home), gov=str(gov), other=str(other))


def _disp(t, reach, command=None):
    d = D.__new__(D)
    d.worktree = None
    d.memory_root = t.home
    d._verdict = types.SimpleNamespace(command=command, granted_reach=tuple(reach), granted=())
    d._call = lambda name, args: {"actionId": "act-r"} if name == "hestia_begin_action" else {}
    return d


def _cmd(args, t):
    return B.search_command(args, {"worktree": None, "memory_root": t.home})


def _search(d, t, args):
    """Dispatch as the real path does: the verdict carries the exact command the gate composed
    and judged for these args (being_gate_client composes with the same home)."""
    d._verdict.command = _cmd(args, t)
    return d._do_search(BeingIntent("search", args))


def test_with_no_worktree_and_a_granted_absolute_path_the_seat_composes_a_read_only_grep(tree):
    cmd = _cmd({"pattern": r"GateDecision\(", "path": tree.gov}, tree)
    assert cmd.startswith("grep -r -n -I -E -s --max-count=30 --exclude-dir=.git -e ")
    assert B.reach_search_target(cmd) == os.path.realpath(tree.gov)
    assert "'GateDecision\\(' --" in cmd, "the pattern is one quoted argv element"


def test_no_path_still_refuses_and_says_where_search_reads_here(tree):
    with pytest.raises(ValueError) as e:
        _cmd({"pattern": "x"}, tree)
    msg = str(e.value)
    assert msg == B.NO_WORKTREE_REFUSAL["search"]
    assert "absolute path" in msg and "Reach you hold" in msg and "memory_read" in msg


@pytest.mark.parametrize("path", ["notes", "notes/n.md", "./notes", "notes/"])
def test_a_relative_path_resolves_against_the_home(tree, path):
    # cbp-being's first call (2026-12-10 05:23Z) was `scratch/test_bceloss.py`: the heartbeat
    # tells it to name its files bare, and memory_read resolves them inside the home.
    cmd = _cmd({"pattern": "x", "path": path}, tree)
    assert B.reach_search_target(cmd) == os.path.realpath(os.path.join(tree.home, path))


def test_an_absolute_path_in_the_home_is_searched(tree):
    cmd = _cmd({"pattern": "x", "path": os.path.join(tree.home, "notes")}, tree)
    assert B.reach_search_target(cmd) == os.path.realpath(os.path.join(tree.home, "notes"))
    whole = _cmd({"pattern": "x", "path": tree.home}, tree)
    assert B.reach_search_target(whole) == os.path.realpath(tree.home)


def test_a_relative_path_the_home_does_not_hold_says_so_and_how_to_name_one(tree):
    # it is the home's, not a guess at a grant: a grant is named by its absolute path
    with pytest.raises(ValueError) as e:
        _cmd({"pattern": "x", "path": "governance/hestia"}, tree)
    msg = str(e.value)
    assert "does not exist in your home" in msg and "relative to your home" in msg


@pytest.mark.parametrize("path", ["../other", "notes/../../other", "-notes", "--include=x",
                                  "notes/../n.md"])
def test_dotdot_and_a_leading_dash_are_refused(tree, path):
    with pytest.raises(ValueError) as e:
        _cmd({"pattern": "x", "path": path}, tree)
    assert "plain path" in str(e.value)


def test_an_absolute_dotdot_out_of_the_home_is_refused(tree):
    with pytest.raises(ValueError) as e:
        _cmd({"pattern": "x", "path": os.path.join(tree.home, "..", "other")}, tree)
    assert "plain path" in str(e.value)


def test_a_link_out_of_the_home_is_refused_by_either_spelling(tree):
    os.symlink(tree.other, os.path.join(tree.home, "notes", "out"))
    for path in ("notes/out", os.path.join(tree.home, "notes", "out"),
                 "notes/out/secret.py", os.path.join(tree.home, "notes", "out", "secret.py")):
        with pytest.raises(ValueError) as e:
            _cmd({"pattern": "x", "path": path}, tree)
        assert "leads outside it" in str(e.value), path


def test_a_link_inside_a_searched_home_folder_is_not_followed(tree):
    # grep -r (not -R) does not enter a link it meets while walking: the law judged the home
    os.symlink(tree.other, os.path.join(tree.home, "notes", "out"))
    d = _disp(tree, [])
    r = _search(d, tree, {"pattern": "GateDecision", "path": "notes"})
    assert r.ok, r.error
    assert r.result["matches"] == 1 and r.result["lines"][0].endswith("n.md:1:GateDecision in my notes")


def test_the_home_is_searched_with_no_grant_in_the_verdict(tree):
    # the law judged the target against the member's grants (its standing home grant); the
    # dispatcher admits the home as memory_read's own confinement does
    d = _disp(tree, [])
    rel = _search(d, tree, {"pattern": "GateDecision", "path": "notes/n.md"})
    assert rel.ok and rel.result["matches"] == 1 and rel.result["lines"] == ["1:GateDecision in my notes"]
    ab = _search(d, tree, {"pattern": "GateDecision", "path": os.path.join(tree.home, "notes")})
    assert ab.ok and ab.result["matches"] == 1 and ab.witness_id == "act-r"


def test_outside_the_home_a_path_with_no_grant_is_still_refused(tree):
    d = _disp(tree, [])
    calls = _recording(d)
    r = _search(d, tree, {"pattern": "GateDecision", "path": tree.other})
    assert not r.ok and "outside the reach you hold" in r.error
    assert calls == [], "no witness opened, no grep run"


def test_the_literal_y_onehot_search_finds_its_line(tree):
    """The third refusal cbp-being recorded at 05:23Z ("no line contains that literal text") was
    not search's: no search text says that (it is memory_read find's wording), and search never
    reached the file that beat, refused on the path both times. The pattern itself runs as an
    ERE unchanged and finds the def, plain and with the trailing paren (literal fallback)."""
    scratch = os.path.join(tree.home, "scratch")
    os.mkdir(scratch)
    with open(os.path.join(scratch, "test_bceloss.py"), "w") as f:
        f.write("import torch\n\nx = y_onehot(y)\n\ndef y_onehot(y, n=2):\n    return y\n")
    assert B.search_regex("def y_onehot") == ("-E", "def y_onehot", "")
    d = _disp(tree, [])
    for pattern in ("def y_onehot", "def y_onehot("):
        r = _search(d, tree, {"pattern": pattern, "path": "scratch/test_bceloss.py"})
        assert r.ok, r.error
        assert r.result["lines"] == ["5:def y_onehot(y, n=2):"], (pattern, r.result)
    whole = _search(d, tree, {"pattern": "y_onehot", "path": "scratch"})
    assert whole.ok and whole.result["matches"] == 2


def test_a_path_that_does_not_exist_is_said_so_not_searched(tree):
    with pytest.raises(ValueError) as e:
        _cmd({"pattern": "x", "path": tree.gov + "/nope"}, tree)
    assert "does not exist" in str(e.value)


def test_the_dispatcher_runs_the_judged_grep_inside_the_grant(tree):
    d = _disp(tree, [(os.path.realpath(tree.gov), True)])
    r = _search(d, tree, {"pattern": r"GateDecision\(", "path": tree.gov})
    assert r.ok and r.witness_id == "act-r"
    assert r.result["matches"] == 1
    assert r.result["lines"][0].endswith("single_gate.py:3:d = GateDecision(verdict_available=False)")
    assert not any(".git" in ln for ln in r.result["lines"]), ".git is skipped"


def _recording(d):
    calls = []
    d._call = lambda name, args: calls.append(name) or {"actionId": "x"}
    return calls


def test_a_verdict_with_no_command_authorizes_nothing_even_inside_the_reach(tree):
    # Review hold on #505: `judged is not None and judged != cmd` let a command-less verdict
    # through, so a matching reach grant alone ran a freshly composed grep.
    d = _disp(tree, [(os.path.realpath(tree.gov), True)], command=None)
    calls = _recording(d)
    r = d._do_search(BeingIntent("search", {"pattern": "GateDecision", "path": tree.gov}))
    assert not r.ok and "nothing authorized this search" in r.error
    assert calls == [], "no witness opened, no grep run"
    d._verdict.command = ""
    r = d._do_search(BeingIntent("search", {"pattern": "GateDecision", "path": tree.gov}))
    assert not r.ok and "nothing authorized this search" in r.error and calls == []


def test_no_verdict_at_all_authorizes_nothing(tree):
    d = _disp(tree, [(os.path.realpath(tree.gov), True)])
    del d._verdict
    calls = _recording(d)
    r = d._do_search(BeingIntent("search", {"pattern": "GateDecision", "path": tree.gov}))
    assert not r.ok and "nothing authorized this search" in r.error and calls == []


def test_a_target_outside_the_verdicts_reach_is_refused_and_nothing_runs(tree):
    # judged == executed holds here (the law, by hypothesis, allowed it); the reach still refuses
    d = _disp(tree, [(os.path.realpath(tree.gov), True)])
    calls = _recording(d)
    r = _search(d, tree, {"pattern": "GateDecision", "path": tree.other})
    assert not r.ok and "outside the reach you hold" in r.error
    assert calls == [], "no witness opened, no grep run"


def test_an_exact_grant_covers_itself_only(tree):
    f = os.path.join(tree.gov, "_shared", "single_gate.py")
    d = _disp(tree, [(os.path.realpath(f), False)])
    ok = _search(d, tree, {"pattern": "class", "path": f})
    assert ok.ok and ok.result["matches"] == 1
    no = _search(d, tree, {"pattern": "class", "path": tree.gov})
    assert not no.ok and "outside the reach" in no.error


def test_a_judged_command_that_differs_is_refused(tree):
    d = _disp(tree, [(os.path.realpath(tree.gov), True)], command="grep -r -e x -- /")
    calls = _recording(d)
    r = d._do_search(BeingIntent("search", {"pattern": "x", "path": tree.gov}))
    assert not r.ok and "law judged is not the command" in r.error and calls == []


def test_no_match_is_a_bounded_absence_and_a_bad_regex_is_never_one(tree):
    d = _disp(tree, [(os.path.realpath(tree.gov), True)])
    miss = _search(d, tree, {"pattern": "zzz_absent", "path": tree.gov})
    assert miss.ok and miss.result["matches"] == 0 and "WHAT WAS SEARCHED" in miss.result["note"]
    # `a(` is not a valid regex, so it is searched as literal text and answers (search_mode);
    # a pattern git's ERE rejects but Python's re accepts still never runs, and is no absence.
    lit = _search(d, tree, {"pattern": "a(", "path": tree.gov})
    assert lit.ok and "literal text" in lit.result["literal"], lit
    bad = _search(d, tree, {"pattern": "[[:foo:]]", "path": tree.gov})
    assert not bad.ok and "not an absence" in bad.error


def test_search_is_not_marked_unavailable_on_a_seat_with_no_worktree():
    from sage.gateway import toolset
    un = toolset.unavailable({"inventory": {"verbs": []}}, None, {})
    assert "search" not in un
    assert "git_read" in un, "the other worktree verbs still say they cannot work here"


def test_the_gate_composes_a_reach_search_for_a_seat_with_no_worktree(tree):
    c = B.BeingGateClient.__new__(B.BeingGateClient)
    c.worktree = None
    c.memory_root = tree.home
    ev_cmd = B._REGISTRY["search"]["compose"]({"pattern": "x", "path": tree.gov}, c._compose_ctx())
    assert B.reach_search_target(ev_cmd) == os.path.realpath(tree.gov)


# -- what the law is handed: one target, in the command and in `path` (Nova on #974) -----------------

def _gated(tree, args, worktree=None):
    """(tool_input the single gate received, verdict) for a search through the real gate adapter, with the
    code workspace, the home and any worktree all distinct."""
    from sage.gateway.tests.test_being_gate_client import _sg_client
    c, calls = _sg_client("allow")
    c.memory_root, c.worktree = tree.home, worktree
    c._core = types.SimpleNamespace(NormalizedEvent=lambda **kw: types.SimpleNamespace(**kw))
    v = c.gate(BeingIntent("search", args))
    return (calls[-1][0]["tool_input"] if calls else None), v


@pytest.fixture
def worktree(tmp_path):
    wt = tmp_path / "wt dir"                    # a space: the target is read from argv, not from text
    (wt / "notes").mkdir(parents=True)
    (wt / "notes" / "n.md").write_text("x in the worktree\n")
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    return str(wt)


@pytest.mark.parametrize("extra", [{}, {"names": True}, {"context": 2}])
def test_the_law_is_handed_the_path_the_command_reads(tree, worktree, extra):
    """The pair is compared for every form of path, so a later change that resolves one and not the other
    fails here, whichever side it is on."""
    home_file, wt_file = (os.path.realpath(os.path.join(r, "notes", "n.md")) for r in (tree.home, worktree))
    gov = os.path.realpath(tree.gov)
    for wt, path, want in (
            (None, "notes/n.md", home_file), (None, "./notes/n.md", home_file),
            (None, home_file, home_file), (None, tree.gov, gov),
            # CARRIER DIVERGENCE (carry 2026-12-17): on legion/mission-artifact a home-rooted RELATIVE name (notes/, scratch/, conversations/) is the home's even with a worktree (being_gate_client.search_command, HOME_ROOTED, measured 09-15/16); main reads it as the worktree's.
            (worktree, "notes/n.md", home_file), (worktree, home_file, home_file)):
        ti, v = _gated(tree, {"pattern": "n*", "path": path, **extra}, wt)
        assert not v.blocks, (wt, path, v)
        read = B.search_judged_path(ti["command"])
        assert ti["path"] == read == want, (wt, path, ti)
        assert ti["command"] == v.command, "and that command is the one the dispatcher will run"


def test_a_home_search_is_allowed_on_the_home_grant_alone_by_the_real_path_normalizer(tree, tmp_path):
    """hestia's own normalized_event, fed by the real adapter: distinct workspace and home, no worktree,
    only the home granted. Relative and absolute spellings must ask for the same reach, none of it under
    the workspace."""
    import importlib
    shared = os.path.join(os.environ.get("HESTIA_HOME", os.path.expanduser("~/.hestia")), "shared")
    if os.path.isdir(shared) and shared not in sys.path:
        sys.path.insert(0, shared)
    try:
        sg = importlib.import_module("hestia_single_gate")
    except Exception:
        pytest.skip("hestia_single_gate not importable here")
    ws = tmp_path / "code"; (ws / "notes").mkdir(parents=True)
    (ws / "notes" / "n.md").write_text("a decoy of the same name\n")
    home = os.path.realpath(tree.home)
    seen = []
    for path in ("notes/n.md", os.path.join(tree.home, "notes", "n.md")):
        ti, v = _gated(tree, {"pattern": "GateDecision", "path": path})
        assert not v.blocks, v
        ev = sg.normalized_event(sg.GateEvent(tool="search", tool_input=ti, cwd=str(ws), raw={}))
        rooted = [os.path.realpath(os.path.join(str(ws), p)) for p in ev.paths]
        assert rooted and all(p == home or p.startswith(home + os.sep) for p in rooted), (path, ev.paths)
        seen.append((rooted, ev.command))
    assert seen[0] == seen[1], "the two spellings are one act to the law"


def test_a_search_command_whose_target_cannot_be_read_back_is_refused(tree, monkeypatch):
    for cmd in ("grep -r -e x -- /a /b", "git grep -e x", "grep -r -e x -- notes/n.md", ""):
        with pytest.raises(ValueError):
            B.search_judged_path(cmd)
    spec = dict(B._REGISTRY["search"], compose=lambda args, ctx: "git grep -e x")
    monkeypatch.setitem(B._REGISTRY, "search", spec)
    ti, v = _gated(tree, {"pattern": "x", "path": "notes/n.md"})
    assert ti is None and v.blocks and v.rule == "gate.raised", "refused before the law is asked"
