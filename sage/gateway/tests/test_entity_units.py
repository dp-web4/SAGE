"""SAGE #834 S4 groundwork: the units a being runs as itself, the readiness check, and the read-only code deploy.

Nothing here touches a real account, /opt or systemd: the account is a stand-in passwd entry, files go under
tmp_path, and the deploy script runs against a three-file repository made for the test.
"""
import configparser
import fcntl
import os
import re
import subprocess
import sys
import time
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


def test_prune_removes_only_copies_neither_link_names_nor_a_running_process_uses(tmp_path):
    repo, root = tmp_path / "repo", tmp_path / "opt"
    (repo / "sage").mkdir(parents=True)
    (repo / "sage" / "a.py").write_text("v0\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "zero")
    assert _deploy(repo, root, "--prune").returncode == 1                  # nothing deployed: nothing to judge by
    names = []
    for n in (1, 2, 3, 4):
        (repo / "sage" / "a.py").write_text(f"v{n}\n")
        _git(repo, "commit", "-q", "-am", f"n{n}")
        assert _deploy(repo, root, "--apply").returncode == 0
        names.append(os.readlink(root / "current"))
    oldest, running, previous, current = names
    (root / "0123456789ab.partial").mkdir()                                # an unfinished deploy
    (root / "membot").mkdir()                                              # not a deploy's name: never touched
    os.symlink(oldest, root / "abcdefabcdef")                              # a link with a deploy's name: never followed
    # A process in `running`, started after the last switch (so it is no stale starter, only a user of a copy).
    time.sleep(1.1)
    user = subprocess.Popen(["sleep", "60"], cwd=str(root / running))
    try:
        dry = _deploy(repo, root, "--prune")
        assert dry.returncode == 0, dry.stderr
        assert f"would remove  {oldest}" in dry.stdout and "would remove  0123456789ab.partial" in dry.stdout
        assert f"in use    {running}, by pid {user.pid} (sleep): kept" in dry.stdout
        offered = dry.stdout.split("kept     ")[0]
        assert f"would remove  {running}" not in offered and current not in offered and previous not in offered
        assert "abcdefabcdef" not in offered and "membot" not in offered
        assert (root / oldest).is_dir() and "dry run: nothing changed" in dry.stdout
        r = _deploy(repo, root, "--prune", "--apply", _switch(root))
        assert r.returncode == 0, r.stderr
        assert not (root / oldest).exists() and not (root / "0123456789ab.partial").exists()
        assert (root / running).is_dir() and (root / current).is_dir() and (root / previous).is_dir()
        assert (root / "membot").is_dir() and os.path.islink(root / "abcdefabcdef")
    finally:
        user.kill()
        user.wait()
    gone = _deploy(repo, root, "--prune", "--apply", _switch(root))                       # once nothing runs from it, it goes
    assert gone.returncode == 0 and f"removed   {running}" in gone.stdout
    assert _deploy(repo, root, "--rollback").returncode == 0               # previous is still there to go back to
    assert os.readlink(root / "current") == previous and _deploy(repo, root, "--verify").returncode == 0
    again = _deploy(repo, root, "--prune", "--apply", _switch(root))
    assert again.returncode == 0 and "nothing to prune" in again.stdout
    assert _deploy(repo, root, "--prune", "--verify").returncode == 2      # prune goes alone or with --apply


def _switch(root):
    """The confirmation of the last switch, as the dry run prints it: <copy>#<generation>-<nonce>."""
    gen, copy, nonce, _ns = (root / ".switch").read_text().split()
    return f"--confirm-quiescent={copy}#{gen}-{nonce}"


def _three_deploys(tmp_path, between=None):
    repo, root = tmp_path / "repo", tmp_path / "opt"
    (repo / "sage").mkdir(parents=True)
    (repo / "sage" / "a.py").write_text("v0\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "zero")
    names = []
    for n in (1, 2, 3):
        (repo / "sage" / "a.py").write_text(f"v{n}\n")
        _git(repo, "commit", "-q", "-am", f"n{n}")
        assert _deploy(repo, root, "--apply").returncode == 0
        names.append(os.readlink(root / "current"))
        if n == 1 and between:
            between(root)
    return repo, root, names


def test_a_process_started_before_the_last_switch_stops_the_prune_even_holding_no_file_of_a_copy(tmp_path):
    # The blind spot the first version named: a Python process that has finished importing holds nothing open in
    # the copy it imported from. It is seen only by its command line naming `current`, and it started before the
    # switch, so it may run any copy that was current then. Nothing is removed while it runs.
    started = []

    def start(root):
        started.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)",
                                         str(root / "current" / "sage" / "a.py")], cwd=str(root.parent)))
        time.sleep(1.1)                                                    # the next switch is a later second

    repo, root, (oldest, previous, current) = _three_deploys(tmp_path, start)
    proc = started[0]
    try:
        dry = _deploy(repo, root, "--prune")
        assert dry.returncode == 0, dry.stderr
        assert f"pid {proc.pid} (python" in dry.stdout and "(--apply would refuse while it runs)" in dry.stdout
        r = _deploy(repo, root, "--prune", "--apply", _switch(root))
        assert r.returncode == 1 and "nothing removed" in r.stderr and f"pid {proc.pid}" in r.stdout
        assert (root / oldest).is_dir()                                    # its copy may be the one it runs
    finally:
        proc.kill()
        proc.wait()
    r = _deploy(repo, root, "--prune", "--apply", _switch(root))                          # gone: today's processes all resolved current
    assert r.returncode == 0 and f"removed   {oldest}" in r.stdout and "started before" not in r.stdout
    assert (root / current).is_dir() and (root / previous).is_dir()


def test_a_prune_removes_only_on_the_operators_word_because_the_scan_cannot_see_every_user(tmp_path):
    # The blind spot that remains after every scan (NOVA's re-review): a process that started before the switch and
    # refers to no copy by anything the scan reads. Here one sits in a directory outside the tree, naming no copy.
    hidden = []

    def start(root):
        hidden.append(subprocess.Popen(["sleep", "60"], cwd=str(root.parent)))
        time.sleep(1.1)

    repo, root, (oldest, previous, current) = _three_deploys(tmp_path, start)
    try:
        dry = _deploy(repo, root, "--prune")
        assert dry.returncode == 0 and f"pid {hidden[0].pid}" not in dry.stdout   # the scan does not see it
        assert "current last moved at" in dry.stdout and f"--apply {_switch(root)}\n" in dry.stdout
        r = _deploy(repo, root, "--prune", "--apply")                      # so the scan alone never permits removal
        assert r.returncode == 1 and "Nothing removed" in r.stderr and "does not prove" in r.stderr
        assert (root / oldest).is_dir() and not (root / ".prune.log").exists()
    finally:
        hidden[0].kill()
        hidden[0].wait()
    for wrong in ((_switch(root),), ("--prune", _switch(root)), ("--apply", _switch(root))):
        r = _deploy(repo, root, *wrong)
        assert r.returncode == 2 and "goes only with --prune --apply" in r.stderr, wrong
    for bare in ("--confirm-quiescent", "--confirm-quiescent="):              # a confirmation names its switch
        r = _deploy(repo, root, "--prune", "--apply", bare)
        assert r.returncode == 2 and "names the switch it confirms" in r.stderr, bare
    assert (root / oldest).is_dir()
    r = _deploy(repo, root, "--prune", "--apply", _switch(root))   # the operator's word, recorded
    assert r.returncode == 0 and f"removed   {oldest}" in r.stdout
    log = (root / ".prune.log").read_text().splitlines()
    assert len(log) == 1 and "confirmed-quiescent-by=" in log[0] and f"removed={oldest}" in log[0]
    assert f"kept={current} {previous}" in log[0]
    again = _deploy(repo, root, "--prune", "--apply", _switch(root))
    assert again.returncode == 0 and "nothing to prune" in again.stdout
    assert len((root / ".prune.log").read_text().splitlines()) == 1        # nothing removed, nothing logged


def test_a_confirmation_holds_only_for_the_switch_it_names_even_when_current_comes_back_to_the_same_copy(tmp_path):
    # NOVA on #1055 r3: bind the operator's word to the switch. Processes started after one switch may predate the
    # next, so a word given before `current` moved again is refused, even when it moved back to the same copy.
    # NOVA on #1062: a time is a bucket, not an identity. Here two switches follow at once, with no sleep, so they
    # may share any clock reading; the generation and nonce still tell them apart.
    repo, root, (oldest, previous, current) = _three_deploys(tmp_path)
    said = _switch(root)
    for _ in range(2):                                                     # away and straight back, same instant
        assert _deploy(repo, root, "--rollback").returncode == 0
    assert os.readlink(root / "current") == current and _switch(root) != said
    assert _switch(root).split("#")[0] == said.split("#")[0]              # same copy, a later switch
    r = _deploy(repo, root, "--prune", "--apply", said)
    assert r.returncode == 1 and "is not the last switch" in r.stderr and "Nothing removed" in r.stderr
    assert _deploy(repo, root, "--apply").returncode == 0 and os.readlink(root / "current") == current
    r = _deploy(repo, root, "--prune", "--apply", said)                    # a redeploy of the same copy, too
    assert r.returncode == 1 and "is not the last switch" in r.stderr
    assert (root / oldest).is_dir() and not (root / ".prune.log").exists()
    r = _deploy(repo, root, "--prune", "--apply", _switch(root))
    assert r.returncode == 0 and f"removed   {oldest}" in r.stdout
    log = (root / ".prune.log").read_text()
    assert f"switch={_switch(root).split('=', 1)[1]} " in log


def test_no_confirmation_is_taken_while_the_switch_record_is_missing_unfinished_wrong_or_not_a_record(tmp_path):
    repo, root, (oldest, previous, current) = _three_deploys(tmp_path)
    rec = root / ".switch"
    good, said = rec.read_text(), _switch(root)
    gen, copy, nonce, ns = good.split()
    for text, why in (
        (None, "no switch record"),                                        # a tree switched before records
        (f"pending {int(gen) + 1} {previous} deadbeef\n", "did not finish"),  # a switch that stopped midway
        (f"{gen} {previous} {nonce} {ns}\n", f"names {previous}, but current is {current}"),
        ("not a record\n", "is not a switch record"),
    ):
        if text is None:
            rec.unlink()
        else:
            rec.write_text(text)
        for args in (("--prune",), ("--prune", "--apply", said)):
            r = _deploy(repo, root, *args)
            assert r.returncode == 1 and why in r.stderr and "nothing is removed" in r.stderr, (text, args)
        assert (root / oldest).is_dir()
    rec.write_text(good)
    assert _deploy(repo, root, "--apply").returncode == 0                  # a switch writes a fresh record
    assert int(_switch(root).split("#")[1].split("-")[0]) == int(gen) + 1
    assert _deploy(repo, root, "--prune", "--apply", _switch(root)).returncode == 0 and not (root / oldest).exists()


def test_deploy_rollback_and_prune_share_one_lock_and_refuse_while_it_is_held(tmp_path):
    repo, root, (oldest, previous, current) = _three_deploys(tmp_path)
    (repo / "sage" / "a.py").write_text("v4\n")
    _git(repo, "commit", "-q", "-am", "n4")
    with open(root / ".deploy.lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)                   # another operation is mid-way
        for args in (("--apply",), ("--rollback",), ("--prune", "--apply", _switch(root))):
            r = _deploy(repo, root, *args)
            assert r.returncode == 1 and "holds" in r.stderr and "nothing changed" in r.stderr, args
        assert os.readlink(root / "current") == current and os.readlink(root / "previous") == previous
        assert (root / oldest).is_dir() and len([d for d in os.listdir(root) if re.fullmatch("[0-9a-f]{12}", d)]) == 3
        assert _deploy(repo, root, "--prune").returncode == 0              # a dry run changes nothing and needs no lock
        assert _deploy(repo, root, "--verify").returncode == 0
    assert _deploy(repo, root, "--prune", "--apply", _switch(root)).returncode == 0        # released: each goes through
    assert not (root / oldest).exists()
    assert _deploy(repo, root, "--apply").returncode == 0 and os.readlink(root / "previous") == current
    assert _deploy(repo, root, "--rollback").returncode == 0 and os.readlink(root / "current") == current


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


# A second machine's facts are parameters (no body, interpreter, beat arguments, caps). With none given, every
# rendered byte is what it was before they existed: the digest below was taken from that code.
# Re-pinned once, on purpose, for #924: the daemon unit gained exactly two lines (a comment and
# SAGE_NUM_CTX_FILE), 161 bytes; test_the_daemon_follows_the_window_the_beat_resolved pins them.
_FIXED = PW("widget-01", 3000, "", "/home/widget-01")
# #938: the beat and seat runner units' TasksMax 64 -> 512, the slice's 256 -> 1152 (6180 -> 6183 characters).
_BEFORE = "2bba01d995729803111b4faeeb7724d26d2324cefea622570cc5873fa1f2d0b5"


def _fixed(**kw):
    args = dict(code="/opt/sage/current", hestia_socket="/run/hestia/h.sock", machine="host", seat_uids=[2002])
    args.update(kw)
    return eu.layout(_FIXED, "widget-being", "some-model:4b", args.pop("body_dir", "/var/lib/sage/body"), **args)


def _main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(eu.ea, "instance_lct", lambda instance: "lct:widget")
    monkeypatch.setattr(eu.ea, "find_account", lambda lct: _FIXED)
    monkeypatch.delenv("SAGE_BODY_DIR", raising=False)
    rc = eu.main([argv[0], "--instance", "/i", "--member", "widget-being", "--model", "m", *argv[1:]])
    said = capsys.readouterr()
    return rc, said.out, said.err


def test_with_no_new_argument_the_render_is_byte_for_byte_what_it_was():
    import hashlib
    files = eu.render(_fixed(speak_socket="/var/lib/sage/body/speak.sock"))
    text = "".join(f"### {p}\n{t}" for p, t in files.items())
    assert len(text) == 6183 and hashlib.sha256(text.encode()).hexdigest() == _BEFORE
    beat = _unit(files["/home/widget-01/.config/systemd/user/sage-heartbeat.service"])["Service"]
    assert beat["ExecStart"].startswith("/usr/bin/python3 -m sage.gateway.heartbeat ") and beat["ExecStart"].endswith(" --max-steps 8")


def test_a_machine_with_no_body_names_none_and_is_not_blocked_on_one(tmp_path):
    lay = _lay(tmp_path, body_dir="", no_body=True, speak_socket="/ignored/speak.sock")
    said = eu.render(lay)[lay["env_file"]]
    assert "SAGE_BODY_DIR" not in said and "SAGE_SPEAK_SOCKET" not in said
    assert f"HOME={lay['home']}\n" in said and "SAGE_MODEL=some-model:4b\n" in said    # the rest is all there
    rows = eu.readiness(lay)
    body = [r for r in rows if r["what"].startswith("the body")]
    assert len(body) == 2 and all(r["ok"] and r["where"] == eu.NO_BODY for r in body)   # declared, not forgotten
    assert "--no-body" in eu.NO_BODY and eu.describe(rows).count(eu.NO_BODY) == 2
    with_body = [r for r in eu.readiness(_lay(tmp_path)) if r["what"].startswith("the body")]
    assert len(with_body) == 3 and not any(r["ok"] for r in with_body)                 # unchanged without it


def test_no_body_is_said_or_a_body_is_named_never_both_and_never_neither(monkeypatch, capsys):
    rc, out, err = _main(monkeypatch, capsys, "render")
    assert rc == 2 and "--body-dir is required" in err and "--no-body" in err and not out
    for other in (["--body-dir", "/b"], ["--speak-socket", "/b/speak.sock"]):
        rc, out, err = _main(monkeypatch, capsys, "render", "--no-body", *other)
        assert rc == 2 and "cannot be given with" in err and not out
    monkeypatch.setenv("SAGE_BODY_DIR", "/b")                                # the environment names one too
    monkeypatch.setattr(eu.ea, "instance_lct", lambda instance: "lct:widget")
    assert eu.main(["render", "--instance", "/i", "--member", "w", "--model", "m", "--no-body"]) == 2
    capsys.readouterr()
    rc, out, err = _main(monkeypatch, capsys, "render", "--no-body")
    assert rc == 0 and "sage-heartbeat.service" in out and "SAGE_BODY_DIR" not in out
    rc, out, err = _main(monkeypatch, capsys, "check", "--no-body", "--model-url", "http://127.0.0.1:9")
    assert rc == 1 and out.count("ok       the body") == 2 and "BLOCKED  the body" not in out


def test_the_interpreter_named_is_the_one_run_and_the_one_checked(tmp_path, monkeypatch, capsys):
    py = "/srv/env/bin/python"
    lay = _lay(tmp_path, python=py)
    files = eu.render(lay)
    for name in ("sage-heartbeat.service", "sage-heartbeat-wake.service", "sage-seat-runner.service"):
        assert _unit(files[os.path.join(lay["unit_dir"], name)])["Service"]["ExecStart"].startswith(py + " -m sage.gateway."), name
    assert eu.PYTHON not in "".join(files.values())
    mem = _unit(files[os.path.join(lay["unit_dir"], "membot.service")])["Service"]["ExecStart"]
    assert mem.startswith(f"{lay['membot_dir']}/.venv/bin/python ")           # the memory server keeps its own
    row = {r["what"]: r for r in eu.readiness(lay)}["the interpreter"]
    assert row["where"] == py and not row["ok"]                              # nothing is there: it is this one that is asked
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--python", py)
    assert rc == 0 and f"ExecStart={py} -m sage.gateway.heartbeat " in out and eu.PYTHON not in out


def test_beat_arguments_given_replace_the_default_ones(tmp_path, monkeypatch, capsys):
    lay = _lay(tmp_path, beat_args=["--max-steps", "0", "--idle-wake-s", "300"])
    beat = _unit(eu.render(lay)[os.path.join(lay["unit_dir"], "sage-heartbeat.service")])["Service"]["ExecStart"]
    assert beat.endswith(f"--instance {lay['home']}/instance --max-steps 0 --idle-wake-s 300") and "--max-steps 8" not in beat
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--beat-arg=--max-steps", "--beat-arg=0",
                         "--beat-arg=--resume-wake-s", "--beat-arg", "30")
    assert rc == 0 and "/instance --max-steps 0 --resume-wake-s 30\n" in out and "--max-steps 8" not in out
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--beat-arg=--max-steps 0")
    assert rc == 2 and "one argument" in err and not out


def test_a_beat_timeout_given_is_the_units_bound_and_the_one_the_beat_is_told(tmp_path, monkeypatch, capsys):
    lay = _lay(tmp_path, beat_timeout="7200")
    files = eu.render(lay)
    assert _unit(files[os.path.join(lay["unit_dir"], "sage-heartbeat.service")])["Service"]["TimeoutStartSec"] == "7200"
    assert "SAGE_BEAT_TIMEOUT_S=7200\n" in files[lay["env_file"]]
    # A machine whose beats are not bounded: the unit says so, and the beat is told of no bound at all (a word
    # in that variable would stop activity.py at import).
    lay = _lay(tmp_path, beat_timeout="infinity")
    files = eu.render(lay)
    assert _unit(files[os.path.join(lay["unit_dir"], "sage-heartbeat.service")])["Service"]["TimeoutStartSec"] == "infinity"
    assert "SAGE_BEAT_TIMEOUT_S" not in files[lay["env_file"]]
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--beat-timeout", "infinity")
    assert rc == 0 and "TimeoutStartSec=infinity\n" in out and "SAGE_BEAT_TIMEOUT_S" not in out
    for bad in ("0", "25min", "-5", "1500 "):
        rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", f"--beat-timeout={bad}")
        assert rc == 2 and "--beat-timeout" in err and not out, bad


def test_the_daemon_follows_the_window_the_beat_resolved(tmp_path):
    # #924: with no window set the daemon asked Ollama's default while the beat asked the being's, and the
    # shared model reloaded at every switch. The daemon reads the file the beat writes, in the being's home.
    lay = _lay(tmp_path)
    text = eu.render(lay)[os.path.join(lay["unit_dir"], "sage-daemon.service")]
    envs = [ln.split("=", 1)[1] for ln in text.splitlines() if ln.startswith("Environment=")]
    from sage.gateway.heartbeat import NUM_CTX_FILE
    assert f"SAGE_NUM_CTX_FILE={lay['instance']}/{NUM_CTX_FILE}" in envs
    assert not any(e.startswith("SAGE_NUM_CTX=") for e in envs)     # a static window drifts on the first retune


def test_a_cap_given_changes_that_unit_and_the_slice_and_a_wrong_one_is_refused(tmp_path, monkeypatch, capsys):
    lay = _lay(tmp_path, caps=eu.parse_caps(["sage-heartbeat=14000:16000"]))
    files = eu.render(lay)
    for name in ("sage-heartbeat.service", "sage-seat-runner.service"):       # the runner is capped as a beat is
        s = _unit(files[os.path.join(lay["unit_dir"], name)])["Service"]
        assert (s["MemoryHigh"], s["MemoryMax"], s["MemorySwapMax"]) == ("14000M", "16000M", "256M"), name
    daemon = _unit(files[os.path.join(lay["unit_dir"], "sage-daemon.service")])["Service"]
    assert (daemon["MemoryHigh"], daemon["MemoryMax"]) == ("192M", "320M")   # the others keep theirs
    sl = _unit(files[lay["slice_dropin"]])["Slice"]
    assert (sl["MemoryHigh"], sl["MemoryMax"]) == (f"{14000 * 2 + 192 + 256}M", f"{16000 * 2 + 320 + 400}M")
    assert eu.CAPS["sage-heartbeat"] == (900, 1200)                           # the defaults are not written over
    for bad, why in (("sage-heart=1:2", "no unit named"), ("membot=500:400", "not above MemoryMax"),
                     ("membot=400", "UNIT=HIGH:MAX"), ("membot=a:b", "UNIT=HIGH:MAX"), ("membot=0:400", "above 0")):
        rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--cap", bad)
        assert rc == 2 and why in err and bad in err and not out, bad
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--cap", "membot=300:500", "--cap", "sage-daemon=200:400")
    assert rc == 0 and "MemoryHigh=300M\nMemoryMax=500M\n" in out and f"MemoryMax={1200 * 2 + 400 + 500}M" in out


def test_with_no_body_the_pending_set_is_one_place_beside_the_door_or_the_one_named(tmp_path, monkeypatch, capsys):
    lay = _lay(tmp_path, body_dir="", no_body=True)
    beside = os.path.join(lay["home"], ".local", "state", "sage", "pending")
    assert lay["pending_dir"] == beside and os.path.dirname(lay["wake_door"]) == os.path.dirname(beside)
    assert f"SAGE_PENDING_EVENTS={beside}/pending_events.json\n" in eu.render(lay)[lay["env_file"]]
    row = {r["what"]: r for r in eu.readiness(lay)}[eu.PENDING_ROW]
    assert row["where"] == beside and not row["ok"] and "install makes it" in row["fix"]   # not made yet: it is asked
    assert eu.PENDING_ROW not in {r["what"] for r in eu.readiness(_lay(tmp_path))}       # a body names it already
    assert not _lay(tmp_path)["pending_dir"]
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o700)
    lay = _lay(tmp_path, body_dir="", no_body=True, pending_events=str(shared / "pending_events.json"),
               seat_uids=[os.getuid()])
    assert f"SAGE_PENDING_EVENTS={shared}/pending_events.json\n" in eu.render(lay)[lay["env_file"]] and not lay["pending_dir"]
    mine, waker = [r for r in eu.readiness(lay) if r["what"] == eu.PENDING_ROW]
    assert mine["where"] == str(shared) and not mine["ok"] and "a group or an ACL" in mine["fix"]   # the being's uid, not ours
    assert waker["ok"] and f"for uid {os.getuid()}" in waker["where"]        # each side is asked on its own
    rc, out, err = _main(monkeypatch, capsys, "render", "--no-body", "--pending-events", "/srv/sage/pending_events.json")
    assert rc == 0 and "SAGE_PENDING_EVENTS=/srv/sage/pending_events.json\n" in out and "SAGE_BODY_DIR" not in out
    rc, out, err = _main(monkeypatch, capsys, "render", "--no-body")
    assert rc == 0 and "SAGE_PENDING_EVENTS=/home/widget-01/.local/state/sage/pending/pending_events.json\n" in out


def test_install_makes_the_pending_set_a_place_both_accounts_write_only_where_there_is_no_body(tmp_path):
    lay = _lay(tmp_path, body_dir="", no_body=True)
    lay["slice_dropin"] = str(tmp_path / "etc" / "user-3000.slice.d" / "50-sage-caps.conf")
    owned = []
    did = eu.install(eu.render(lay), lay, chown=lambda p, u, g: owned.append((str(p), u, g)))
    assert did[-2:] == [lay["wake_door"], lay["pending_dir"]]
    assert os.stat(lay["pending_dir"]).st_mode & 0o7777 == 0o2770            # setgid: what a waker makes is the group's
    lock = lay["pending_events"] + ".lock"
    assert os.stat(lock).st_mode & 0o7777 == 0o660 and (lock, 3000, 3000) in owned    # no waker's umask owns the lock
    assert all(os.stat(d).st_mode & 0o010 for d in (os.path.dirname(lay["pending_dir"]), os.path.join(lay["home"], ".local")))
    assert not os.path.exists(lay["pending_events"])                         # the set is its writers' to make
    eu.install(eu.render(lay), lay, chown=lambda p, u, g: None)              # again, over what is there
    with_body = _lay(tmp_path / "b")
    with_body["slice_dropin"] = str(tmp_path / "b" / "etc" / "50-sage-caps.conf")
    eu.install(eu.render(with_body), with_body, chown=lambda p, u, g: None)
    assert not os.path.exists(os.path.join(with_body["home"], ".local", "state", "sage", "pending"))


def test_install_run_again_follows_no_link_the_being_or_a_seat_planted(tmp_path):
    """install runs as root over the being's home, and is run again after cutover (the caps change through it).
    A link planted at the lock, on a directory of the way to the door, or at a unit file must not hand its target
    to the being (sprout on #904)."""
    import pytest
    lay = _lay(tmp_path, body_dir="", no_body=True)
    lay["slice_dropin"] = str(tmp_path / "etc" / "user-3000.slice.d" / "50-sage-caps.conf")
    files = eu.render(lay)
    eu.install(files, lay, chown=lambda p, u, g: None)
    victim = tmp_path / "victim"
    victim.mkdir()
    secret = victim / "secret"
    secret.write_text("root's")
    os.chmod(secret, 0o600)
    os.chmod(victim, 0o700)
    unit = next(p for p in files if p.startswith(lay["home"]) and p.endswith(".service"))
    state = os.path.join(lay["home"], ".local", "state")
    for planted, at in ((secret, lay["pending_events"] + ".lock"), (secret, unit), (victim, state)):
        moved = at + ".real"
        os.rename(at, moved)
        os.symlink(planted, at)
        owned = []
        with pytest.raises(SystemExit, match="symlink|regular"):
            eu.install(files, lay, chown=lambda p, u, g: owned.append(str(p)))
        assert os.stat(secret).st_mode & 0o7777 == 0o600 and secret.read_text() == "root's", at
        assert os.stat(victim).st_mode & 0o7777 == 0o700, at
        assert not any(os.path.realpath(p).startswith(str(victim)) for p in owned), at
        os.unlink(at)
        os.rename(moved, at)
    eu.install(files, lay, chown=lambda p, u, g: None)                       # with the links gone, it runs again


def test_an_argument_systemd_would_rewrite_is_refused(monkeypatch, capsys):
    for bad in ("--beat-arg=50%", "--beat-arg=$HOME", "--beat-arg='x'", '--beat-arg="x"', "--beat-arg=a\\b"):
        rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", bad)
        assert rc == 2 and "one argument" in err and not out, bad
    # a ";" on its own is systemd's command separator (a second command in a oneshot unit); inside an argument it
    # is an ordinary character and renders as given
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--beat-arg=--max-steps", "--beat-arg=0",
                         "--beat-arg=;", "--beat-arg=/bin/true")
    assert rc == 2 and "second command" in err and not out
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--beat-arg=--note", "--beat-arg=a;b")
    assert rc == 0 and " --note a;b\n" in out
    for flag, bad in (("--python", "python3"), ("--python", "/opt/my env/python"), ("--python", "/opt/%h/python"),
                      ("--pending-events", "pending.json")):
        rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", flag, bad)
        assert rc == 2 and "absolute path" in err and flag in err and not out, bad


def test_the_machine_name_is_the_members_mesh_name_never_the_raw_hostname(monkeypatch):
    # dp, 2026-12-03: Thor's static hostname is `localhost.localdomain`, and the daemon names the being
    # f"{SAGE_MACHINE}-being", so it came up as `localhost.localdomain-being`. "The being name should match what
    # it is in the hub mesh": the member id is that name.
    import socket
    monkeypatch.setattr(socket, "gethostname", lambda: "localhost.localdomain")
    assert eu.machine_name("", "thor-being") == ("thor", "")
    assert eu.machine_name("thor", "thor-being") == ("thor", "")
    m, why = eu.machine_name("sprout", "thor-being")
    assert not m and "disagree" in why and "thor-being" in why
    from sage.gateway import machine_config
    monkeypatch.setattr(machine_config, "detect_machine", lambda: "unknown")
    m, why = eu.machine_name("", "some-member")
    assert not m and "not a fleet name" in why and "--machine" in why, "a dotted hostname is refused, not used"
    monkeypatch.setattr(machine_config, "detect_machine", lambda: "legion")
    assert eu.machine_name("", "some-member") == ("legion", "")


def test_the_units_a_run_starts_in_have_room_for_its_threads():
    """#938: a run shares its unit's task count. OpenBLAS starts a thread per core, so at TasksMax=64 `import numpy`
    in a run died with 139 on a 32-core host. The beat and the seat runner get room; the rest keep 64; the slice is
    the sum (the beat's caps counted twice, as for memory, for the runner)."""
    files = eu.render(_fixed(speak_socket="/var/lib/sage/body/speak.sock"))
    def tasks(name):
        body = next(t for p, t in files.items() if p.endswith("/" + name))
        return int(re.search(r"^TasksMax=(\d+)$", body, re.M).group(1))
    assert tasks("sage-heartbeat.service") == tasks("sage-seat-runner.service") == eu.TASKS_MAX_RUNS >= 512
    assert tasks("sage-daemon.service") == tasks("membot.service") == eu.TASKS_MAX == 64
    slice_ = next(t for p, t in files.items() if ".slice.d/" in p)
    assert f"TasksMax={2 * eu.TASKS_MAX_RUNS + 2 * eu.TASKS_MAX}\n" in slice_


def test_the_seat_and_the_embedding_backend_are_named_or_left_as_they_were():
    """#931: the rendered units dropped SAGE_SEAT and fixed MEMBOT_EMBED_BACKEND=auto, so legion kept a second env file
    in drop-ins that `check` cannot see. Unnamed, the bytes are what they were (the pins above)."""
    plain = eu.render(_fixed())
    conf = next(t for p, t in plain.items() if p.endswith("entity.conf"))
    membot = next(t for p, t in plain.items() if p.endswith("membot.service"))
    assert "SAGE_SEAT=" not in conf and "Environment=MEMBOT_EMBED_BACKEND=auto\n" in membot
    named = eu.render(_fixed(seat="legion-claude", membot_embed="ollama"))
    assert "SAGE_SEAT=legion-claude\n" in next(t for p, t in named.items() if p.endswith("entity.conf"))
    assert "Environment=MEMBOT_EMBED_BACKEND=ollama\n" in next(t for p, t in named.items() if p.endswith("membot.service"))


def test_a_seat_or_backend_that_is_not_one_is_refused(monkeypatch, capsys):
    for bad, why in ((["--seat", "Legion Claude"], "<machine>-<model>"), (["--seat", "claude"], "<machine>-<model>"),
                     (["--seat", "a-b$c"], "<machine>-<model>"), (["--seat", "widget--claude"], "single dashes"),
                     (["--seat", "widget-claude-"], "single dashes"), (["--seat", "widget-gemma3."], "<machine>-<model>"),
                     (["--seat", "widget-.claude"], "<machine>-<model>"), (["--seat", "widget-qwen3..8"], "single dashes"),
                     (["--seat", "legion-claude"], "disagree"), (["--seat", "widgets-claude"], "disagree")):
        rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--machine", "widget", *bad)
        assert rc == 2 and why in err and not out, bad
    import pytest
    with pytest.raises(SystemExit):
        _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--membot-embed", "gpu")
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--machine", "widget",
                         "--seat", "widget-qwen3.8-27b", "--membot-embed", "st")
    assert rc == 0 and "SAGE_SEAT=widget-qwen3.8-27b\n" in out and "MEMBOT_EMBED_BACKEND=st\n" in out, err


def test_the_git_manager_socket_is_rendered_only_when_named_and_checked_for_the_account(tmp_path, monkeypatch, capsys):
    """git-manager M2 (#973): the being's PR verbs ask the manager in shadow only when SAGE_GIT_MANAGER_SOCKET is set,
    and entity.conf is rendered, never edited, so the socket has to be an argument. Unnamed, nothing changes (the
    byte pin above) and readiness does not ask about it; named, it is written and asked for the account's uid."""
    conf = lambda files: next(t for p, t in files.items() if p.endswith("entity.conf"))  # noqa: E731
    assert "SAGE_GIT_MANAGER_SOCKET" not in conf(eu.render(_fixed()))
    assert "SAGE_GIT_MANAGER_SOCKET=/run/git-manager/git.sock\n" in \
        conf(eu.render(_fixed(git_manager_socket="/run/git-manager/git.sock")))
    rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--git-manager-socket",
                         "/run/git-manager/git.sock")
    assert rc == 0 and "SAGE_GIT_MANAGER_SOCKET=/run/git-manager/git.sock\n" in out, err
    for bad in ("run/git-manager/git.sock", "/run/a b.sock", "/run/%h.sock"):
        rc, out, err = _main(monkeypatch, capsys, "render", "--body-dir", "/b", "--git-manager-socket", bad)
        assert rc == 2 and "--git-manager-socket" in err and not out, bad

    assert eu.GIT_MANAGER_ROW not in {r["what"] for r in eu.readiness(_lay(tmp_path))}
    closed = tmp_path / "gm.sock"
    closed.write_text("")
    closed.chmod(0o600)                                  # the operator's own: the account cannot reach it
    row = {r["what"]: r for r in eu.readiness(_lay(tmp_path, git_manager_socket=str(closed)))}[eu.GIT_MANAGER_ROW]
    assert not row["ok"] and "git manager" in row["fix"], row
    # Reach is asked for the ACCOUNT (uid 3000 here, its one group), read and write, as for hestia's socket. pytest's
    # own directories are closed to that uid, so the answer is taken from the stub; the question is what is pinned.
    asked = []
    real = eu.ea.can_reach
    monkeypatch.setattr(eu.ea, "can_reach", lambda p, uid, gids, want: (
        asked.append((p, uid, gids, want)) or (True, "")) if p == str(closed) else real(p, uid, gids, want))
    row = {r["what"]: r for r in eu.readiness(_lay(tmp_path, git_manager_socket=str(closed)))}[eu.GIT_MANAGER_ROW]
    assert row["ok"] and asked == [(str(closed), 3000, {3000}, os.R_OK | os.W_OK)], (row, asked)


def _installed(tmp_path):
    lay = _lay(tmp_path, body_dir="", no_body=True)
    lay["slice_dropin"] = str(tmp_path / "etc" / "user-3000.slice.d" / "50-sage-caps.conf")
    files = eu.render(lay)
    eu.install(files, lay, chown=lambda p, u, g: None)
    unit = next(p for p in files if p.startswith(lay["home"]) and p.endswith(".service"))
    return lay, files, unit


def test_a_fifo_planted_at_a_unit_file_is_refused_not_waited_on(tmp_path):
    """#905 (1): opening a FIFO with no reader for writing blocks, so the regular-file check never ran and the
    operator had to kill a sudo command. Opened O_NONBLOCK, it is refused at once."""
    import signal
    import pytest
    lay, files, unit = _installed(tmp_path)
    for at in (unit, lay["pending_events"] + ".lock"):
        os.rename(at, at + ".real")
        os.mkfifo(at)
        old = signal.signal(signal.SIGALRM, lambda *a: pytest.fail(f"install waited on the FIFO at {at}"))
        signal.alarm(5)
        try:
            with pytest.raises(SystemExit, match="regular"):
                eu.install(files, lay, chown=lambda p, u, g: None)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)
        os.unlink(at)
        os.rename(at + ".real", at)


def test_a_hard_link_planted_at_a_unit_file_is_refused_and_its_target_left_as_it_was(tmp_path):
    """#905 (2): O_NOFOLLOW does not see a hard link. One link is required, so a file of root's linked into the
    home is neither truncated nor given away, whether or not fs.protected_hardlinks is set."""
    import pytest
    lay, files, unit = _installed(tmp_path)
    secret = tmp_path / "secret"
    secret.write_text("root's")
    os.chmod(secret, 0o600)
    os.unlink(unit)
    os.link(secret, unit)
    owned = []
    with pytest.raises(SystemExit, match="2 links"):
        eu.install(files, lay, chown=lambda p, u, g: owned.append(str(p)))
    assert secret.read_text() == "root's" and os.stat(secret).st_mode & 0o7777 == 0o600
    assert unit not in owned


def test_by_default_ownership_changes_on_the_held_descriptor_not_by_name(tmp_path, monkeypatch):
    """#905 (2): the default gives each fresh directory and each file away with fchown on the descriptor that was
    checked, so a name swapped after the check cannot redirect it. No lchown or chown by name is called."""
    lay = _lay(tmp_path, body_dir="", no_body=True)
    lay["slice_dropin"] = str(tmp_path / "etc" / "user-3000.slice.d" / "50-sage-caps.conf")
    held = []
    monkeypatch.setattr(os, "fchown", lambda fd, u, g: held.append((os.readlink(f"/proc/self/fd/{fd}"), u, g)))
    for name in ("chown", "lchown"):
        monkeypatch.setattr(os, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError(f"os.{name} by name")))
    files = eu.render(lay)
    eu.install(files, lay)
    paths = {p for p, _, _ in held}
    assert all(u == g == 3000 for _, u, g in held)
    assert lay["home"] in paths and lay["env_file"] in paths and lay["wake_door"] in paths
    assert lay["pending_events"] + ".lock" in paths
    assert not any(p.startswith(str(tmp_path / "etc")) for p in paths)   # the slice cap stays root's
