"""SAGE #834 S4 groundwork: the units a being runs as itself, the readiness check, and the read-only code deploy.

Nothing here touches a real account, /opt or systemd: the account is a stand-in passwd entry, files go under
tmp_path, and the deploy script runs against a three-file repository made for the test.
"""
import configparser
import os
import subprocess
from collections import namedtuple
from pathlib import Path

from sage.gateway import entity_units as eu

PW = namedtuple("PW", "pw_name pw_uid pw_gecos pw_dir")
DEPLOY = Path(__file__).resolve().parents[1] / "systemd" / "deploy_code.sh"
SETTINGS = "entity.conf"


def _lay(tmp_path, **kw):
    acct = PW("widget-01", 3000, "", str(tmp_path / "home" / "widget-01"))
    args = dict(body_dir=str(tmp_path / "body"), code=str(tmp_path / "opt" / "current"), machine="host")
    args.update(kw)
    return eu.layout(acct, "widget-being", "some-model:4b", **args)


def _unit(text):
    c = configparser.ConfigParser(strict=False, interpolation=None)
    c.optionxform = str
    c.read_string(text)
    return c


def test_every_path_in_the_units_comes_from_the_account_or_the_deploy(tmp_path):
    lay = _lay(tmp_path)
    files = eu.render(lay)
    home, code = lay["home"], lay["code"]
    assert set(os.path.basename(p) for p in files) == {SETTINGS, "sage-heartbeat.service", "sage-heartbeat.timer",
                                                       "sage-daemon.service", "membot.service", "sage-seat-runner.service",
                                                       "sage-heartbeat-wake.path", "sage-heartbeat-wake.service",
                                                       "50-sage-caps.conf"}
    for path, text in files.items():
        assert "/home/dp" not in text and "ai-workspace" not in text, path         # nobody else's home
        assert "User=" not in text and "sudo" not in text, path                    # user units; no privilege
    beat = _unit(files[os.path.join(lay["unit_dir"], "sage-heartbeat.service")])["Service"]
    assert beat["WorkingDirectory"] == code and beat["EnvironmentFile"] == lay["env_file"]
    assert f"--member widget-being --model some-model:4b --instance {home}/instance" in beat["ExecStart"]
    assert beat["StandardOutput"] == f"append:{home}/instance/heartbeat.log"
    said = files[lay["env_file"]]
    assert f"HOME={home}\n" in said and f"PYTHONPATH={code}\n" in said and f"SAGE_BODY_DIR={tmp_path / 'body'}\n" in said
    assert "HESTIA_SOCKET" not in said
    with_socket = eu.render(_lay(tmp_path, hestia_socket="/run/hestia/h.sock"))[lay["env_file"]]
    assert "HESTIA_SOCKET=/run/hestia/h.sock\n" in with_socket


def test_each_unit_is_capped_and_the_slice_cap_is_their_sum(tmp_path):
    lay = _lay(tmp_path)
    files = eu.render(lay)
    total = 0
    for unit, name in (("sage-heartbeat", "sage-heartbeat.service"), ("sage-daemon", "sage-daemon.service"),
                       ("membot", "membot.service"), ("sage-heartbeat", "sage-seat-runner.service")):
        s = _unit(files[os.path.join(lay["unit_dir"], name)])["Service"]
        high, mx = eu.CAPS[unit]
        assert s["MemoryHigh"] == f"{high}M" and s["MemoryMax"] == f"{mx}M" and high < mx
        assert s["UMask"] == "0007"                      # its group (the seat, until S2a) can write what it makes
        total += mx
    sl = _unit(files[lay["slice_dropin"]])["Slice"]
    assert sl["MemoryMax"] == f"{total}M"
    assert lay["slice_dropin"] == "/etc/systemd/system/user-3000.slice.d/50-sage-caps.conf"
    caps_dir = Path(eu.__file__).resolve().parent / "systemd" / "caps"          # the measured files are the source
    for unit, name in (("sage-heartbeat", "sage-heartbeat"), ("sage-daemon", "sage-daemon"), ("membot", "membot-sprout")):
        measured = _unit((caps_dir / f"{name}.caps.conf").read_text())["Service"]
        assert (measured["MemoryHigh"], measured["MemoryMax"]) == tuple(f"{v}M" for v in eu.CAPS[unit]), unit


def test_readiness_answers_for_the_accounts_uid_and_names_what_each_block_needs(tmp_path):
    lay = _lay(tmp_path, model_url="http://127.0.0.1:9")                # nothing listens on the discard port
    rows = eu.readiness(lay)
    by = {r["what"]: r for r in rows}
    assert not any(r["ok"] for r in rows if r["what"] != "the interpreter")   # nothing of its own exists yet
    assert "deploy_code.sh" in by["the code it runs"]["fix"]
    assert "cannot tell which uid" in by["hestia's socket (it is known there by its uid)"]["why"]
    said = eu.describe(rows)
    assert "BLOCKED" in said and "blocked." in said

    body = tmp_path / "body"
    body.mkdir(mode=0o750)                                               # the operator's own directory
    (body / "perception.json").write_text("{}")
    blocked = {r["what"]: r for r in eu.readiness(lay)}["the body's perception (read)"]
    assert not blocked["ok"] and "SAGE_BODY_DIR" in blocked["fix"]
    all_ok = [dict(r, ok=True, why="", fix="") for r in rows]
    assert "reachable by the account" in eu.describe(all_ok) and "BLOCKED" not in eu.describe(all_ok)


def test_install_writes_the_beings_files_as_its_own_and_starts_nothing(tmp_path, monkeypatch):
    lay = _lay(tmp_path)
    lay["slice_dropin"] = str(tmp_path / "etc" / "user-3000.slice.d" / "50-sage-caps.conf")
    owned, ran = [], []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ran.append(a))
    did = eu.install(eu.render(lay), lay, chown=lambda p, u, g: owned.append((str(p), u, g)))
    assert len(did) == 10 and all(os.path.exists(p) for p in did) and not ran
    assert did[-1] == lay["wake_door"]
    assert all(u == g == 3000 for _, u, g in owned)
    paths = {p for p, _, _ in owned}
    assert lay["env_file"] in paths and lay["unit_dir"] in paths and lay["home"] in paths
    assert not any(p.startswith(str(tmp_path / "etc")) for p in paths)   # the slice cap stays root's


def test_without_an_account_the_command_says_to_make_one_first(tmp_path, capsys):
    (tmp_path / "instance.json").write_text('{"lct_id": "lct-with-no-account-on-this-machine"}')
    assert eu.main(["check", "--instance", str(tmp_path), "--member", "w", "--model", "m", "--body-dir", "/b"]) == 2
    assert "setup_entity_user.sh first" in capsys.readouterr().err


_IDENT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, env={**os.environ, **_IDENT})


def _deploy(repo, root, *args):
    return subprocess.run(["bash", str(DEPLOY), *args], capture_output=True, text=True,
                          env={**os.environ, "SAGE_CODE_ROOT": str(root), "SAGE_CODE_REPO": str(repo)})


def test_the_deploy_is_one_commit_without_instance_records_and_can_be_checked_and_rolled_back(tmp_path):
    repo, root = tmp_path / "repo", tmp_path / "opt"
    (repo / "sage" / "gateway").mkdir(parents=True)
    (repo / "sage" / "instances" / "a-being").mkdir(parents=True)
    (repo / "sage" / "gateway" / "heartbeat.py").write_text("v1\n")
    (repo / "sage" / "instances" / "resolver.py").write_text("code\n")
    (repo / "sage" / "instances" / "a-being" / "journal.md").write_text("a being's own words\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "one")
    (repo / "sage" / "untracked.py").write_text("not committed\n")

    dry = _deploy(repo, root)
    assert dry.returncode == 0 and "dry run: nothing changed" in dry.stdout and not root.exists()
    assert "files     2 tracked under sage/" in dry.stdout and dry.stderr == ""      # the being's journal is not counted
    r = _deploy(repo, root, "--apply")
    assert r.returncode == 0, r.stderr
    cur = root / "current"
    assert (cur / "sage" / "gateway" / "heartbeat.py").read_text() == "v1\n"
    assert (cur / "sage" / "instances" / "resolver.py").exists()
    assert not (cur / "sage" / "instances" / "a-being").exists()          # a being's record is not code
    assert not (cur / "sage" / "untracked.py").exists()
    assert _deploy(repo, root, "--verify").returncode == 0
    assert _deploy(repo, root, "--apply").returncode == 0                 # again: the same deploy, no previous
    assert not (root / "previous").exists()

    first = os.readlink(cur)
    (repo / "sage" / "gateway" / "heartbeat.py").write_text("v2\n")
    _git(repo, "commit", "-q", "-am", "two")
    assert _deploy(repo, root, "--apply").returncode == 0
    assert (cur / "sage" / "gateway" / "heartbeat.py").read_text() == "v2\n" and os.readlink(root / "previous") == first

    target = cur.resolve() / "sage" / "gateway" / "heartbeat.py"         # a changed file is found
    os.chmod(target, 0o644)
    target.write_text("tampered\n")
    v = _deploy(repo, root, "--verify")
    assert v.returncode == 1 and "DIFFERS" in v.stderr

    second = os.readlink(cur)
    assert _deploy(repo, root, "--rollback").returncode == 0
    assert os.readlink(cur) == first and (cur / "sage" / "gateway" / "heartbeat.py").read_text() == "v1\n"
    assert os.readlink(root / "previous") == second
    assert _deploy(repo, root, "--rollback").returncode == 0               # a second rollback returns
    assert os.readlink(cur) == second


def test_verify_sees_a_changed_mode_and_a_deploy_does_not_build_on_leftovers(tmp_path):
    repo, root = tmp_path / "repo", tmp_path / "opt"
    (repo / "sage").mkdir(parents=True)
    (repo / "sage" / "a.py").write_text("v1\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "one")
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    left = root / (sha[:12] + ".partial") / "sage"
    left.mkdir(parents=True)
    (left / "planted.py").write_text("left by an interrupted deploy\n")
    assert _deploy(repo, root, "--apply").returncode == 0
    assert not (root / "current" / "sage" / "planted.py").exists()
    assert _deploy(repo, root, "--verify").returncode == 0
    os.chmod((root / "current").resolve() / "sage" / "a.py", 0o666)       # same bytes, writable by all
    assert _deploy(repo, root, "--verify").returncode == 1


def test_the_script_never_runs_git_as_root_or_turns_off_gits_ownership_check():
    src = DEPLOY.read_text()
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    assert "safe.directory" not in code
    assert 'runuser -u "$owner" -- git' in code
    assert code.count("git ") == 2                                         # only the two forms of g()


def test_a_real_deploy_needs_root():
    if os.geteuid() == 0:
        return
    env = {k: v for k, v in os.environ.items() if k != "SAGE_CODE_ROOT"}
    r = subprocess.run(["bash", str(DEPLOY), "--apply"], capture_output=True, text=True, env=env)
    assert r.returncode == 1 and "run with sudo" in r.stdout


def test_before_the_account_is_made_check_answers_for_the_planned_one(tmp_path, capsys):
    (tmp_path / "instance.json").write_text('{"lct_id": "lct-with-no-account-on-this-machine"}')
    rc = eu.main(["check", "--instance", str(tmp_path), "--member", "w", "--model", "m", "--body-dir", str(tmp_path / "b"),
                  "--alias", "widget-planned-acct", "--registry", str(tmp_path / "entities.json"),
                  "--model-url", "http://127.0.0.1:9"])
    out = capsys.readouterr().out
    assert rc == 1 and "No account yet" in out and "widget-planned-acct, uid" in out
    assert "/home/widget-planned-acct/instance" in out and "BLOCKED" in out
    assert not (tmp_path / "entities.json").exists()                     # a check writes nothing


def test_the_runner_unit_serves_only_the_seats_named_and_listens_in_the_beings_home(tmp_path):
    lay = _lay(tmp_path, seat_uids=[2002, 2002])
    unit = _unit(eu.render(lay)[os.path.join(lay["unit_dir"], "sage-seat-runner.service")])["Service"]
    assert f"--socket {lay['home']}/.local/state/sage/seat-run.sock --root {lay['home']}/instance --scope --allow-uid 2002" in unit["ExecStart"]
    assert unit["ExecStart"].count("--allow-uid") == 1
