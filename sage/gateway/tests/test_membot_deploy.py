"""SAGE #834: the memory server's read-only copy, and the unit an entity runs it from.

Nothing here touches /opt, a real account or systemd: the deploy script runs against a small repository made for
the test, with a stand-in environment whose interpreter is a link to this machine's own.
"""
import os
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

from sage.gateway import entity_units as eu

PW = namedtuple("PW", "pw_name pw_uid pw_gecos pw_dir")
DEPLOY = Path(__file__).resolve().parents[1] / "systemd" / "deploy_membot.sh"
_IDENT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, env={**os.environ, **_IDENT})


def _deploy(root, *args):
    return subprocess.run(["bash", str(DEPLOY), *args], capture_output=True, text=True,
                          env={**os.environ, "SAGE_MEMBOT_ROOT": str(root)})


def _repo(tmp_path):
    repo = tmp_path / "membot"
    (repo / "cartridges").mkdir(parents=True)
    (repo / "membot_server.py").write_text("print('v1')\n")
    (repo / "cartridges" / "shipped.cart.npz").write_text("shipped\n")
    (repo / ".gitignore").write_text("venv/\nmembot.log\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "one")
    (repo / "membot.log").write_text("the operator's own run\n")          # untracked: not copied
    (repo / "venv" / "bin").mkdir(parents=True)                          # a stand-in environment
    os.symlink(sys.executable, repo / "venv" / "bin" / "python")
    (repo / "venv" / "lib").mkdir()
    (repo / "venv" / "lib" / "a_package.py").write_text("x = 1\n")
    return repo


def test_the_copy_is_one_commit_plus_the_environment_and_can_be_checked_and_rolled_back(tmp_path):
    repo, root = _repo(tmp_path), tmp_path / "opt" / "membot"
    dry = _deploy(root, "--repo", str(repo))
    assert dry.returncode == 0 and "dry run: nothing changed" in dry.stdout and not root.exists()
    assert "files     3 tracked" in dry.stdout and f"{repo}/venv -> " in dry.stdout
    r = _deploy(root, "--repo", str(repo), "--apply")
    assert r.returncode == 0, r.stderr
    cur = root / "current"
    assert (cur / "membot_server.py").read_text() == "print('v1')\n"
    assert (cur / "cartridges" / "shipped.cart.npz").exists()             # shipped cartridges stay readable
    assert not (cur / "membot.log").exists()                              # nothing untracked but the environment
    assert (cur / ".venv" / "lib" / "a_package.py").exists() and os.path.islink(cur / ".venv" / "bin" / "python")
    ran = subprocess.run([str(cur / ".venv" / "bin" / "python"), str(cur / "membot_server.py")],
                         capture_output=True, text=True)
    assert ran.stdout == "v1\n"                                           # the copied environment's interpreter runs
    v = _deploy(root, "--repo", str(repo), "--verify")
    assert v.returncode == 0 and "is not checked" in v.stdout             # says the environment is outside the check

    first = os.readlink(cur)
    (repo / "membot_server.py").write_text("print('v2')\n")
    _git(repo, "commit", "-q", "-am", "two")
    assert _deploy(root, "--repo", str(repo), "--apply").returncode == 0
    assert (cur / "membot_server.py").read_text() == "print('v2')\n" and os.readlink(root / "previous") == first

    target = cur.resolve() / "membot_server.py"                           # a changed tracked file is found
    os.chmod(target, 0o644)
    target.write_text("tampered\n")
    bad = _deploy(root, "--repo", str(repo), "--verify")
    assert bad.returncode == 1 and "DIFFERS" in bad.stderr
    assert _deploy(root, "--rollback").returncode == 0 and os.readlink(cur) == first

    loose = cur.resolve() / ".venv" / "lib" / "a_package.py"              # the environment: who can write it
    os.chmod(loose, 0o666)
    w = _deploy(root, "--repo", str(repo), "--verify")
    assert w.returncode == 1 and "can be written by others" in w.stderr
    os.chmod(loose, 0o644)

    os.unlink(cur)                                                        # no current: rollback says so, moves nothing
    gone = _deploy(root, "--rollback")
    assert gone.returncode == 1 and "no current deploy" in gone.stderr and os.path.islink(root / "previous")


def test_prune_removes_only_copies_that_neither_current_nor_previous_names(tmp_path):
    repo, root = _repo(tmp_path), tmp_path / "opt" / "membot"
    assert _deploy(root, "--prune").returncode == 1                       # nothing deployed: nothing to judge by
    names = []
    for n in (1, 2, 3):
        (repo / "membot_server.py").write_text(f"print('n{n}')\n")
        _git(repo, "commit", "-q", "-am", f"n{n}")
        assert _deploy(root, "--repo", str(repo), "--apply").returncode == 0
        names.append(os.readlink(root / "current"))
    oldest, previous, current = names
    (root / "0123456789ab.partial").mkdir()                               # an unfinished deploy
    (root / "notes").mkdir()                                              # not a deploy's name: never touched
    (root / "keep.txt").write_text("x\n")
    os.symlink(oldest, root / "abcdefabcdef")                             # a link with a deploy's name: never followed
    dry = _deploy(root, "--prune")
    assert dry.returncode == 0, dry.stderr
    assert f"would remove  {oldest}" in dry.stdout and "would remove  0123456789ab.partial" in dry.stdout
    offered = dry.stdout.split("kept")[0]
    assert current not in offered and previous not in offered and "abcdefabcdef" not in offered
    assert (root / oldest).is_dir() and "dry run: nothing changed" in dry.stdout
    r = _deploy(root, "--prune", "--apply")
    assert r.returncode == 0, r.stderr
    assert not (root / oldest).exists() and not (root / "0123456789ab.partial").exists()
    assert (root / current).is_dir() and (root / previous).is_dir()
    assert (root / "notes").is_dir() and (root / "keep.txt").exists() and os.path.islink(root / "abcdefabcdef")
    assert _deploy(root, "--repo", str(repo), "--rollback").returncode == 0   # previous is still there to go back to
    assert os.readlink(root / "current") == previous
    assert _deploy(root, "--repo", str(repo), "--verify").returncode == 0
    os.remove(root / "current")
    os.symlink(str(root / previous), root / "current")                    # rewritten as a full path: still kept
    full = _deploy(root, "--prune", "--apply")
    assert full.returncode == 0 and (root / previous).is_dir() and (root / current).is_dir()
    again = _deploy(root, "--prune", "--apply")
    assert again.returncode == 0 and "nothing to prune" in again.stdout
    assert _deploy(root, "--prune", "--verify").returncode == 2           # prune goes alone or with --apply


def test_no_environment_is_said_and_a_real_deploy_needs_root_and_a_checkout(tmp_path):
    repo, root = _repo(tmp_path), tmp_path / "opt" / "membot"
    (repo / "venv" / "bin" / "python").unlink()
    dry = _deploy(root, "--repo", str(repo))
    assert "none found" in dry.stdout and "cannot start from this deploy" in dry.stdout
    assert _deploy(root, "--apply").returncode == 2                       # no checkout named
    r = _deploy(root, "--repo", str(repo), "--apply")                     # a copy that could not start is not made
    assert r.returncode == 1 and "no environment" in r.stderr and not root.exists()
    named = _deploy(root, "--repo", str(repo), "--venv", str(tmp_path / "nowhere"))
    assert named.returncode == 2 and "is not a virtual environment" in named.stderr
    assert _deploy(root, "--repo", str(repo), "--verify").returncode == 1  # nothing deployed: said, not a crash
    assert "no deploy" in _deploy(root, "--repo", str(repo), "--verify").stderr
    if os.geteuid() != 0:
        r = subprocess.run(["bash", str(DEPLOY), "--repo", str(repo), "--apply"], capture_output=True, text=True,
                           env={k: v for k, v in os.environ.items() if k != "SAGE_MEMBOT_ROOT"})
        assert r.returncode == 1 and "run with sudo" in r.stdout


def test_the_script_never_runs_git_as_root_and_installs_nothing():
    text = DEPLOY.read_text()
    code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    assert 'runuser -u "$owner" -- git' in code and "safe.directory" not in code
    for word in ("pip", "curl", "wget", "apt"):                          # copied, never built or fetched as root
        assert word not in code.split(), word


def test_the_entitys_memory_unit_runs_the_copy_and_writes_only_in_its_home(tmp_path):
    acct = PW("widget-01", 3000, "", str(tmp_path / "home" / "widget-01"))
    lay = eu.layout(acct, "widget-being", "some-model:4b", body_dir=str(tmp_path / "body"),
                    code="/opt/sage/current", machine="host")
    assert lay["membot_dir"] == "/opt/sage/membot/current"                # beside the SAGE copies, not inside one
    unit = eu.render(lay)[os.path.join(lay["unit_dir"], "membot.service")]
    assert "WorkingDirectory=/opt/sage/membot/current\n" in unit          # a directory that exists before it starts
    assert f"Environment=MEMBOT_DATA_DIR={acct.pw_dir}/membot\n" in unit
    assert "ExecStart=/opt/sage/membot/current/.venv/bin/python /opt/sage/membot/current/membot_server.py " in unit
    assert " --host 127.0.0.1 " in unit      # the server defaults to every interface; a writable store must not
    named = eu.layout(acct, "widget-being", "m", body_dir="b", code="/opt/sage/current", membot_dir="/srv/mem")
    assert named["membot_dir"] == "/srv/mem"
    whats = [r["what"] for r in eu.readiness(lay)]
    assert "the memory server's code" in whats and "the memory server's environment" in whats
