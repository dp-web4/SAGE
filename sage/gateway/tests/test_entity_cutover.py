"""SAGE #834 S4: the cutover refuses before changing anything, runs in order, and undoes itself on a failure.

No command is run: the steps are data, and the runner is a list that records them.
"""
import json
import os
import sys
import subprocess
from collections import namedtuple

import pytest

from sage.gateway import entity_cutover as ec
from sage.gateway import entity_units as eu

PW = namedtuple("PW", "pw_name pw_uid pw_gecos pw_dir")
STOP = ["sage-heartbeat.timer", "sage-daemon.service", "membot-host.service"]


def _lay(tmp_path):
    acct = PW("widget-01", 3000, "", str(tmp_path / "home" / "widget-01"))
    return eu.layout(acct, "widget-being", "m:4b", body_dir=str(tmp_path / "body"), code=str(tmp_path / "opt"),
                     machine="host")


def _ok_rows(lay):
    return [dict(r, ok=True, why="", fix="") for r in eu.readiness(lay)]


def test_the_steps_stop_the_old_before_moving_and_start_the_new_last(tmp_path):
    lay = _lay(tmp_path)
    todo = ec.steps(lay, "/old/instance", "op", STOP)
    flat = [" ".join(c) for st in todo for c in st["do"]]
    order = [next(i for i, c in enumerate(flat) if c.startswith(p)) for p in
             ("systemctl --user -M op@ stop", "systemctl --user -M op@ disable sage-heartbeat.timer",
              "sh -c systemctl --user -M op@ is-active sage-heartbeat.service", "mv -T /old/instance",
              "chown -R 3000:3000", "ln -s", "loginctl enable-linger widget-01", "systemctl --user -M widget-01@ enable --now")]
    assert order == sorted(order), flat
    assert f"mv -T /old/instance {lay['instance']}" in flat and f"ln -s {lay['instance']} /old/instance" in flat
    assert not any("sudo" in c or "usermod" in c or "visudo" in c for c in flat)
    assert all(st["undo"] for st in todo if "confirm" not in st["what"])     # every changing step has its way back
    undo = [" ".join(c) for st in todo for c in st["undo"]]
    assert f"mv -T {lay['instance']} /old/instance" in undo and "chown -R op: " + lay["instance"] in undo
    by_ids = [" ".join(c) for st in ec.steps(lay, "/old/instance", "op", STOP, operator_ids="2002:2002") for c in st["undo"]]
    assert "chown -R 2002:2002 " + lay["instance"] in by_ids                 # the operator's own uid and primary group
    assert "systemctl --user -M op@ start " + " ".join(STOP) in undo


def test_it_refuses_for_each_unmet_condition_and_names_it(tmp_path):
    lay = _lay(tmp_path)
    old = tmp_path / "instance"
    old.mkdir()
    rows = _ok_rows(lay)
    assert ec.refusals(lay, str(old), rows, "inactive", GOOD, True) == []
    assert "a beat is running" in ec.refusals(lay, str(old), rows, "activating", GOOD, True)[0]
    assert "could not be read" in ec.refusals(lay, str(old), rows, "unknown", GOOD, True)[0]     # not knowing is not rest
    assert ec.refusals(lay, str(old), rows, "failed", GOOD, True) == []
    assert "no standing grant" in ec.refusals(lay, str(old), rows, "inactive", NONE, True)[0]
    assert "could not say" in ec.refusals(lay, str(old), rows, "inactive", {"error": "HTTP 401"}, True)[0]
    assert "--record-still-in-home" in ec.refusals(lay, str(old), rows, "inactive", GOOD, False)[0]
    blocked = [dict(r, ok=False, fix="x") for r in rows]
    why = ec.refusals(lay, str(old), blocked, "inactive", GOOD, True)
    assert len(why) == len(rows) - 2 and not any(c in w for c in ec.CREATED_BY_CUTOVER for w in why)   # what it makes itself
    unnamed = [dict(r, ok=False) for r in eu.readiness(lay) if r["what"] == eu.WAKE_DOOR_ROW]
    assert "no --seat-uid" in unnamed[0]["why"]                         # nobody named to wake it is still a refusal
    assert len(ec.refusals(lay, str(old), unnamed, "inactive", GOOD, True)) == 1
    assert "not a real directory" in ec.refusals(lay, str(tmp_path / "absent"), rows, "inactive", GOOD, True)[0]
    os.makedirs(lay["instance"])
    assert any("will not be written over" in w for w in ec.refusals(lay, str(old), rows, "inactive", GOOD, True))


def test_undo_is_refused_where_the_cutover_was_not_done(tmp_path):
    lay = _lay(tmp_path)
    old = tmp_path / "instance"
    old.mkdir()
    why = ec.refusals(lay, str(old), [], "inactive", NONE, False, undo=True)
    assert any("not a link" in w for w in why) and any("is missing" in w for w in why)
    old.rmdir()
    os.makedirs(lay["instance"])
    os.symlink(lay["instance"], old)
    assert ec.refusals(lay, str(old), [], "inactive", NONE, False, undo=True) == []
    assert "a beat is running" in ec.refusals(lay, str(old), [], "active", NONE, False, undo=True)[0]


def test_a_failed_step_puts_back_the_ones_before_it_newest_first(tmp_path):
    lay = _lay(tmp_path)
    todo = ec.steps(lay, "/old/instance", "op", STOP)
    ran, said = [], []

    def run(argv):
        ran.append(" ".join(argv))
        if argv[0] == "ln":
            raise subprocess.CalledProcessError(1, argv)

    failed = ec.run_steps(todo, run, say=said.append)
    assert failed == "leave the old path as a link to the new one"
    after = ran[ran.index(f"ln -s {lay['instance']} /old/instance") + 1:]
    assert after == ["rm /old/instance",                                        # the failed step itself, first
                     f"chown -R op: {lay['instance']}", f"mv -T {lay['instance']} /old/instance",
                     "systemctl --user -M op@ enable sage-heartbeat.timer", "systemctl --user -M op@ start " + " ".join(STOP)]
    assert not any("enable-linger" in c or "widget-01@" in c for c in ran)      # nothing after the failure ran
    assert said[-1].startswith("putting back: stop op's units")


def test_all_steps_done_reports_no_failure_and_undo_runs_them_backwards(tmp_path):
    lay = _lay(tmp_path)
    todo = ec.steps(lay, "/old/instance", "op", STOP)
    ran = []
    assert ec.run_steps(todo, lambda a: ran.append(" ".join(a)), say=lambda s: None) is None
    assert "systemctl --user -M widget-01@ enable --now " + " ".join(ec.OWN_UNITS) in ran
    assert ran[-1] == "systemctl --user -M op@ daemon-reload"                  # the operator's side is wired last
    back = []
    assert ec.run_steps(list(reversed(todo)), lambda a: back.append(" ".join(a)), key="undo", say=lambda s: None) is None
    assert back[0].startswith("rm -f /home/op/") and back[-1].startswith("systemctl --user -M op@ start")
    assert back.index("systemctl --user -M op@ unset-environment SAGE_WAKE_DOOR SAGE_PENDING_EVENTS") < next(
        i for i, c in enumerate(back) if c.startswith("systemctl --user -M widget-01@ disable --now"))


def test_the_operators_copies_are_guarded_and_its_wakers_pointed_at_the_door(tmp_path):
    """sprout 2026-12-03, before the first cutover: the cutover stopped the operator's units but left them able to
    start. A reboot brings back the enabled daemon as the operator, and a waker not told about the door starts the
    operator's beat unit: a second being, as the operator, beside the one in its own account."""
    lay = _lay(tmp_path)
    home = str(tmp_path / "op")
    wire = ec.steps(lay, "/old/instance", "op", STOP, operator_ids="2002:2002", operator_home=home)[-1]
    files = ec.operator_files(lay, "/old/instance", home, ["sage-heartbeat.service", "sage-daemon.service",
                                                           "membot-host.service"])
    guards = [p for p in files if p.endswith("/90-moved-to-widget-01.conf")]
    assert sorted(os.path.basename(os.path.dirname(p)) for p in guards) == [     # services only; the beat unit too
        "membot-host.service.d", "sage-daemon.service.d", "sage-heartbeat.service.d"]
    assert all(files[p].endswith("[Service]\nExecCondition=/bin/sh -c 'test ! -L /old/instance'\n") for p in guards)
    door = f"SAGE_WAKE_DOOR={lay['wake_door']}"
    pending = f"SAGE_PENDING_EVENTS={tmp_path / 'body' / 'pending_events.json'}"   # the same set the units name
    assert files[f"{home}/.config/environment.d/60-sage-wake-door-widget-01.conf"] == f"{door}\n{pending}\n"
    assert any(f"SAGE_PENDING_EVENTS={tmp_path / 'body' / 'pending_events.json'}" in t for t in eu.render(lay).values())
    flat = [" ".join(c) for c in wire["do"]]
    assert f"systemctl --user -M op@ set-environment {door} {pending}" in flat
    assert sum(c.startswith("chown 2002:2002 ") for c in flat) == len(files) == 4
    assert wire["undo"][0] == ["rm", "-f", *files]
    # The writes are real commands: run them (not install/chown, which need root) and read back the bytes.
    for argv in wire["do"]:
        if argv[0] == "install":
            os.makedirs(argv[-1], exist_ok=True)
        elif argv[0] == "sh":
            subprocess.run(argv, check=True)
    assert all(open(p).read() == t for p, t in files.items())


def _guard_rc(lay, old, home):
    """Run only the guard the cutover writes, as systemd hands it to /bin/sh."""
    text = next(iter(ec.operator_files(lay, str(old), str(home), ["sage-heartbeat.service"]).values()))
    cmd = text.split("ExecCondition=", 1)[1].strip()
    return subprocess.run(["/bin/sh", "-c", cmd.split("-c ", 1)[1][1:-1]]).returncode


# Every character the allowlist accepts, in one name: the guard must still read it as one pathname.
_EVERY_ALLOWED = "in-st.ance_2@a+b,c:d=e"


def test_the_guard_skips_the_operators_unit_only_while_the_cutover_holds(tmp_path):
    lay = _lay(tmp_path)
    for name in ("instance", _EVERY_ALLOWED):
        old = tmp_path / name
        old.mkdir()
        assert not any("written into the guard" in w for w in ec.refusals(lay, str(old), [], "inactive", GOOD, True))
        assert _guard_rc(lay, old, tmp_path) == 0, name                  # a directory: before, or after undo
        old.rmdir()
        os.symlink(lay["instance"], old)
        assert _guard_rc(lay, old, tmp_path) == 1, name                  # the cutover's link: skipped


_MISREAD = ["in stance", "in\tstance", "in\nstance", "in'stance", 'in"stance', "in%stance", "in$stance", "in\\stance",
            "instance;true", "instance&&true", "instance||true", "instance|true", "instance&", "in`true`stance",
            "in(stance)", "in{a,b}", "in*", "in?stance", "in[s]tance", "~instance", "in#stance", "in!stance",
            "in<stance", "in>stance"]


@pytest.mark.parametrize("name", _MISREAD)
def test_an_old_path_the_guard_would_misread_is_refused(tmp_path, name):
    lay = _lay(tmp_path)
    old = tmp_path / name
    old.mkdir()
    assert any("written into the guard" in w for w in ec.refusals(lay, str(old), [], "inactive", GOOD, True)), name


def test_the_refused_names_are_ones_the_guard_really_misreads(tmp_path):
    # The control for the list above: the ones that reach the shell intact show why a denylist was not enough.
    lay = _lay(tmp_path)
    for name in ("instance;true", "instance||true"):
        old = tmp_path / name
        os.symlink(lay["instance"], old)
        assert _guard_rc(lay, old, tmp_path) == 0, name                  # a link, yet the guard lets the unit run


def test_without_an_account_or_an_operator_the_command_stops_first(tmp_path, capsys, monkeypatch):
    (tmp_path / "instance.json").write_text('{"lct_id": "lct-with-no-account-on-this-machine"}')
    base = ["--instance", str(tmp_path), "--member", "w", "--model", "m", "--body-dir", "/b"]
    assert ec.main(base + ["--operator", "op"]) == 2
    assert "setup_entity_user.sh first" in capsys.readouterr().err


# The cutover takes the machine arguments entity_units.py takes (#899) and hands them on. With none given, the
# units it would install and every line it prints are what they were: both digests were taken from that code.
_FIXED = PW("widget-01", 3000, "", "/home/widget-01")
# The units' digest changed on purpose twice (2026-12-03): SAGE_MACHINE now comes from the member id
# (`widget-being` -> `widget`) instead of the hostname (`host`), so the being's name matches its mesh name (#930,
# 6019 -> 6021 characters); and for #924, the daemon unit's SAGE_NUM_CTX_FILE (two lines, pinned in
# test_entity_units). And a third time for #938: the beat and seat runner units' TasksMax 64 -> 512 and the
# account slice's 256 -> 1152 (6182 -> 6185 characters; the plan is unchanged).
_UNITS_BEFORE = "62aa6469e8761d60e0495103f09795bb72c8161c1e5242f58b0146b1cd6312dc"
# The plan's digest changed on purpose twice: when the operator-side step was added (guard + wake door), and for
# #924, when the grant-moving step and hestia's answer ("hestia would move: ...") were added.
_PLAN_BEFORE = "aa6b05f0704e49e4471569b7ce1147d01fac205f2f5a3a4b3085a20551504269"
_OLD = ["--hestia-socket", "/run/hestia/h.sock", "--operator", "op", "--stop", "sage-heartbeat.timer",
        "--stop", "sage-daemon.service", "--record-still-in-home"]
# What hestia answers about the being's grants (#924), unless a test says otherwise: one grant would follow it.
GOOD = {"matched": 1, "moved": [{"plugin_id": "widget-being", "from": "/old/instance", "to": "/home/widget-01/instance"}]}
NONE = {"matched": 0, "moved": []}


def _main(monkeypatch, capsys, tmp_path, *argv, grant=None):
    """The command against a stand-in account and operator; (exit code, stdout, stderr, the layout it built)."""
    import pwd
    import socket
    lays = []
    old = tmp_path / "instance"
    old.mkdir(exist_ok=True)
    monkeypatch.setattr(ec.ea, "instance_lct", lambda instance: "lct:widget")
    monkeypatch.setattr(ec.ea, "find_account", lambda lct: _FIXED)
    monkeypatch.setattr(pwd, "getpwnam", lambda name: namedtuple("Op", "pw_uid pw_gid pw_dir")(2002, 2002, "/home/op"))
    monkeypatch.setattr(socket, "gethostname", lambda: "host")
    monkeypatch.delenv("HESTIA_HOME", raising=False)               # the plan names the operator's own hestia home
    monkeypatch.setattr(ec, "_beat_state", lambda operator, unit: "inactive")
    monkeypatch.setattr(eu, "readiness", lambda lay: lays.append(lay) or [])
    asked = []
    monkeypatch.setattr(ec, "grant_plan", lambda cmd, member, old, dest, **kw: asked.append((cmd, member, old, dest))
                        or (GOOD if grant is None else grant))
    monkeypatch.chdir(tmp_path)
    rc = ec.main(["--instance", "instance", "--member", "widget-being", "--model", "some-model:4b", *_OLD, *argv])
    said = capsys.readouterr()
    _main.asked = asked
    return rc, said.out.replace(str(tmp_path), "<tmp>").replace(sys.executable, "<python>"), said.err, (lays or [None])[0]


def test_with_no_new_argument_the_units_and_the_plan_are_byte_for_byte_what_they_were(tmp_path, monkeypatch, capsys):
    import hashlib
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--body-dir", "/var/lib/sage/body",
                              "--speak-socket", "/var/lib/sage/body/speak.sock")
    assert rc == 0 and not err and "Dry run: nothing changed" in out
    text = "".join(f"### {p}\n{t}" for p, t in eu.render(lay).items())
    assert len(text) == 6185 and hashlib.sha256(text.encode()).hexdigest() == _UNITS_BEFORE
    assert hashlib.sha256(out.encode()).hexdigest() == _PLAN_BEFORE, out
    assert "Afterwards, for everything" not in out and not lay["pending_dir"]  # a body's directory holds its set,
    assert "SAGE_PENDING_EVENTS=/var/lib/sage/body/pending_events.json" in out  # which the operator's wakers are given


def test_a_machine_with_no_body_can_plan_a_cutover_and_its_facts_reach_the_units(tmp_path, monkeypatch, capsys):
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--no-body", "--python", "/srv/env/bin/python",
                              "--beat-arg=--max-steps", "--beat-arg=0", "--cap", "sage-heartbeat=14000:16000")
    assert rc == 0 and not err and "Dry run: nothing changed" in out
    files = eu.render(lay)
    beat = files["/home/widget-01/.config/systemd/user/sage-heartbeat.service"]
    assert "ExecStart=/srv/env/bin/python -m sage.gateway.heartbeat " in beat and beat.count("--max-steps 0\n") == 1
    assert "MemoryHigh=14000M\nMemoryMax=16000M\n" in beat and "--max-steps 8" not in beat
    said = files[lay["env_file"]]
    assert "SAGE_BODY_DIR" not in said and "SAGE_SPEAK_SOCKET" not in said
    # One pending set, said twice: in the being's settings, and to the operator for the wakers' side.
    pending = "/home/widget-01/.local/state/sage/pending/pending_events.json"
    assert f"SAGE_PENDING_EVENTS={pending}\n" in said
    assert f"SAGE_PENDING_EVENTS={pending}\n" in out and "SAGE_WAKE_DOOR=/home/widget-01/.local/state/sage/wake\n" in out
    assert lay["seat_uids"] == [2002]                                         # the operator is the waker asked about
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--no-body", "--pending-events", "/srv/sage/pending_events.json")
    assert rc == 0 and "SAGE_PENDING_EVENTS=/srv/sage/pending_events.json\n" in out and not lay["pending_dir"]


def test_a_body_is_named_or_said_absent_and_a_wrong_machine_argument_stops_the_command(tmp_path, monkeypatch, capsys):
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path)
    assert rc == 2 and "--body-dir is required" in err and "--no-body" in err and "SAGE_BODY_DIR" not in err
    assert not out and lay is None
    for bad, why in ((["--no-body", "--body-dir", "/b"], "cannot be given with"),
                     (["--no-body", "--speak-socket", "/b/speak.sock"], "cannot be given with"),
                     (["--body-dir", "/b", "--cap", "membot=500:400"], "not above MemoryMax"),
                     (["--body-dir", "/b", "--beat-arg=--max-steps 0"], "one argument"),
                     (["--body-dir", "/b", "--beat-arg=--max-steps", "--beat-arg=0", "--beat-arg=;",
                       "--beat-arg=/bin/true"], "second command"),
                     (["--body-dir", "/b", "--python", "python3"], "absolute path"),
                     (["--no-body", "--pending-events", "pending.json"], "absolute path")):
        rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, *bad)
        assert rc == 2 and why in err and not out and lay is None, bad


def test_the_pending_set_install_makes_is_not_held_against_the_cutover_and_a_named_one_is(tmp_path):
    acct = PW("widget-01", 3000, "", str(tmp_path / "home" / "widget-01"))
    old = tmp_path / "instance"
    old.mkdir()
    lay = eu.layout(acct, "widget-being", "m:4b", "", code=str(tmp_path / "opt"), machine="host", seat_uids=[2002],
                    no_body=True)
    pending = [r for r in eu.readiness(lay) if r["what"] == eu.PENDING_ROW]
    assert len(pending) == 2 and not any(r["ok"] for r in pending)           # the being, and the waker: not made yet
    assert ec.refusals(lay, str(old), pending, "inactive", GOOD, True) == []
    named = eu.layout(acct, "widget-being", "m:4b", "", code=str(tmp_path / "opt"), machine="host", seat_uids=[2002],
                      no_body=True, pending_events=str(tmp_path / "shared" / "pending_events.json"))
    why = ec.refusals(named, str(old), [r for r in eu.readiness(named) if r["what"] == eu.PENDING_ROW], "inactive", GOOD, True)
    assert len(why) == 2 and all(str(tmp_path / "shared") in w for w in why)  # the operator's to make: held


def test_a_beat_that_started_after_the_first_check_stops_the_cutover_before_anything_moves(tmp_path):
    """nomad on #878: a timer can fire between the check and the stop. The second check is a step, so its failure
    puts the stops back and nothing has been moved."""
    lay = _lay(tmp_path)
    todo = ec.steps(lay, "/old/instance", "op", STOP)
    check = ec.no_beat("op", "sage-heartbeat.service")
    assert check[:2] == ["sh", "-c"] and "is-active sage-heartbeat.service | grep -qxE 'inactive|failed'" in check[2]
    ran = []

    def run(argv):
        ran.append(" ".join(argv))
        if argv[0] == "sh":
            raise subprocess.CalledProcessError(1, argv)

    assert ec.run_steps(todo, run, say=lambda s: None) == "confirm no beat started in the meantime"
    assert not any(c.startswith(("mv ", "chown ", "ln ")) for c in ran)
    assert ran[-1] == "systemctl --user -M op@ start " + " ".join(STOP)


def test_a_second_machines_model_server_and_seats_reach_the_units(tmp_path, monkeypatch, capsys):
    """Without them the cutover installed units that call the default port and admit only the operator's uid."""
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--no-body")
    assert rc in (0, 1) and lay["model_url"] == "http://127.0.0.1:11434" and lay["seat_uids"] == [2002]
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--no-body", "--model-url", "http://127.0.0.1:11435",
                              "--seat-uid", "2003", "--seat-uid", "2004")
    assert rc in (0, 1) and lay["model_url"] == "http://127.0.0.1:11435" and lay["seat_uids"] == [2002, 2003, 2004]
    assert any("OLLAMA_HOST=http://127.0.0.1:11435\n" in text for text in eu.render(lay).values())
    for bad, why in ((["--model-url", "127.0.0.1:11435"], "http(s) URL"),
                     (["--model-url", "http://h/$x"], "http(s) URL"),
                     (["--seat-uid", "0"], "root is not a seat")):
        rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--no-body", *bad)
        assert rc == 2 and why in err and not out and lay is None, bad


# #924: the grant is asked of hestia and moved as a step, never taken on the operator's word.

class _Ran:
    def __init__(self, out, rc=0, err=""):
        self.stdout, self.returncode, self.stderr = out, rc, err


def test_hestia_is_asked_what_would_follow_the_being_as_a_dry_run(tmp_path):
    tool = tmp_path / "operator_scope.py"
    tool.write_text("")
    cmd = ["/usr/bin/python3", str(tool), "--home", "/home/op/.hestia"]
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        if argv[argv.index("--from") + 1] != "/old/instance":            # the ask about the new place: nothing there
            return _Ran('{"http": 200, "ok": true, "moved": [], "matched": 0}')
        return _Ran('signed in\n{"http": 200, "ok": true, "dry_run": true, "matched": 2, "moved": [{"from": "/o/a"}]}\n')
    plan = ec.grant_plan(cmd, "widget-being", "/old/instance", "/home/widget-01/instance", run=run)
    assert plan == {"matched": 2, "moved": [{"from": "/o/a"}]}
    argv = seen[0]
    assert argv[:4] == cmd and argv[4] == "reroot" and "--apply" not in argv             # a dry run: nothing moves
    assert "--json" in argv and "--allow-missing-target" in argv                         # the new place is not there yet
    assert argv[argv.index("--member") + 1] == "widget-being"
    assert (argv[argv.index("--from") + 1], argv[argv.index("--to") + 1]) == ("/old/instance", "/home/widget-01/instance")


def test_an_answer_that_is_not_a_plan_is_an_error_not_a_go(tmp_path):
    tool = tmp_path / "operator_scope.py"
    tool.write_text("")
    cmd = ["/usr/bin/python3", str(tool), "--home", "/h"]
    for ran, why in ((_Ran('{"http": 401, "error": "no operator session"}'), "HTTP 401"),
                     (_Ran("", 1, "operator.key: No such file"), "operator.key"),
                     (_Ran("not json"), "not json")):
        plan = ec.grant_plan(cmd, "m", "/a", "/b", run=lambda argv, **kw: ran)
        assert "matched" not in plan and why in plan["error"], (ran.stdout, plan)
    assert "is not there" in ec.grant_plan(["/usr/bin/python3", str(tmp_path / "absent.py")], "m", "/a", "/b")["error"]


def test_the_grant_moves_right_after_the_files_and_back_on_undo(tmp_path):
    lay = _lay(tmp_path)
    cmd = ["/usr/bin/python3", "/t/operator_scope.py", "--home", "/h"]
    todo = ec.steps(lay, "/old/instance", "op", STOP, scope_cmd=cmd)
    names = [st["what"] for st in todo]
    g = names.index(next(n for n in names if n.startswith("move hestia's standing grants")))
    assert names[g - 1] == "leave the old path as a link to the new one"
    assert names[g + 1].startswith("let ") and "start the being's own units" in names[g + 2]   # before the being runs
    do, undo = todo[g]["do"][0], todo[g]["undo"][0]
    assert "--apply" in do and "--allow-missing-target" not in do                            # the real one: the place exists
    assert (do[do.index("--from") + 1], do[do.index("--to") + 1]) == ("/old/instance", lay["instance"])
    assert (undo[undo.index("--from") + 1], undo[undo.index("--to") + 1]) == (lay["instance"], "/old/instance")
    assert not any(st["what"].startswith("move hestia") for st in ec.steps(lay, "/old/instance", "op", STOP))


def test_no_grant_to_follow_refuses_and_the_old_flag_no_longer_stands_in(tmp_path, monkeypatch, capsys):
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--body-dir", "/b", "--grant-moved", grant=NONE)
    assert rc == 1 and "no standing grant" in out and "Nothing changed" in out
    assert "--grant-moved is no longer read" in out
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--body-dir", "/b", grant={"error": "HTTP 401: no session"})
    assert rc == 1 and "HTTP 401" in out and "HESTIA_HOME" in out
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--body-dir", "/b")
    assert rc == 0 and "hestia would move: /old/instance -> /home/widget-01/instance" in out
    cmd, member, old, dest = _main.asked[0]
    assert member == "widget-being" and dest == "/home/widget-01/instance"
    assert cmd[1] == "/home/op/ai-workspace/hestia/tools/operator_scope.py" and cmd[2:] == ["--home", "/home/op/.hestia"]


def test_undo_does_not_ask_hestia_first(tmp_path, monkeypatch, capsys):
    _main(monkeypatch, capsys, tmp_path, "--body-dir", "/b", "--undo")
    assert _main.asked == []


def test_a_hestia_that_cannot_see_into_the_home_is_a_refusal_before_anything_moves(tmp_path):
    """legion on #928: the real step has no --allow-missing-target, and hestia checks the target from its own
    process. A daemon outside the account's group cannot traverse the 0750 home, and the cutover would roll back."""
    tool = tmp_path / "operator_scope.py"
    tool.write_text("")
    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    cmd = [sys.executable, str(tool), "--home", "/h"]
    seen = []

    def run(blind):
        def ran(argv, **kw):
            seen.append(argv)
            if argv[argv.index("--to") + 1] in ("/old/instance", "/o"):     # the ask about the new place: nothing there
                return _Ran('{"http": 200, "ok": true, "moved": [], "matched": 0}')
            if "--allow-missing-target" in argv:
                return _Ran('{"http": 200, "dry_run": true, "matched": 1, "moved": [], "target_exists": false}')
            if blind:
                return _Ran('{"http": 400, "error": "not a directory on this host", "target_exists": false}', 1)
            return _Ran('{"http": 200, "dry_run": true, "matched": 1, "moved": [], "target_exists": true}')
        return ran
    plan = ec.grant_plan(cmd, "m", "/old/instance", str(home / "instance"), run=run(True), home=str(home),
                         account="widget-01")
    probe = seen[-1]
    assert "--apply" not in probe and "--allow-missing-target" not in probe
    assert probe[probe.index("--to") + 1] == str(home / ".config")
    assert "cannot see inside" in plan["blind"] and "widget-01" in plan["blind"]
    lay = {**_lay(tmp_path), "instance": str(home / "instance")}
    assert any("cannot see inside" in w for w in ec.refusals(lay, "/old/instance", [], "inactive", plan, True))
    assert "blind" not in ec.grant_plan(cmd, "m", "/old/instance", str(home / "instance"), run=run(False),
                                        home=str(home))
    bare = tmp_path / "bare"
    bare.mkdir()
    plan = ec.grant_plan(cmd, "m", "/o", str(bare / "instance"), run=run(True), home=str(bare))
    assert plan["probe"] == "" and "blind" not in plan                    # nothing to ask with: said, not refused


class _Hestia:
    """A stand-in for hestia's standing grants: {path: member}, re-rooted the way POST /api/scope/reroot does
    (every grant of the member at or under --from, at a segment boundary), dry run or applied."""
    def __init__(self, grants, refuse_apply=False):
        self.grants, self.refuse_apply = dict(grants), refuse_apply

    def __call__(self, argv, **kw):
        val = lambda flag: argv[argv.index(flag) + 1]
        src, dst, member = val("--from"), val("--to"), val("--member")
        hits = [p for p, m in self.grants.items() if m == member and (p == src or p.startswith(src + "/"))]
        moved = [{"plugin_id": member, "from": p, "to": dst + p[len(src):]} for p in hits]
        if "--apply" in argv:
            if self.refuse_apply and src != dst and hits and not src.startswith("/new"):
                raise subprocess.CalledProcessError(1, argv)               # the forward re-root is refused
            for m in moved:
                self.grants[m["to"]] = self.grants.pop(m["from"])
            return _Ran("")
        return _Ran(json.dumps({"http": 200, "ok": True, "dry_run": True, "matched": len(moved), "moved": moved}))


def _cutover_against(hestia, tmp_path, later_fails=False):
    """Readiness, then (if it says go) the grant step and a later step, run as the cutover runs them."""
    tool = tmp_path / "operator_scope.py"
    tool.write_text("")
    cmd = [sys.executable, str(tool), "--home", "/h"]
    plan = ec.grant_plan(cmd, "m", "/old/instance", "/new/instance", run=hestia)
    lay = {**_lay(tmp_path), "member": "m", "instance": "/new/instance"}
    why = [w for w in ec.refusals(lay, "/old/instance", [], "inactive", plan, True) if "grant" in w]
    if why:
        return why, None

    def run(argv):
        if argv == ["later"]:
            if later_fails:
                raise subprocess.CalledProcessError(1, argv)
            return
        hestia(argv)
    todo = [ec.grant_step(cmd, "m", "/old/instance", "/new/instance"), {"what": "later", "do": [["later"]], "undo": []}]
    return why, ec.run_steps(todo, run, say=lambda *a: None)


def test_a_grant_already_at_the_new_place_refuses_before_anything_moves(tmp_path):
    """NOVA on #928: the undo re-roots everything under the new place back. With B granted there ahead of the
    move, a later failure (or a refused forward step, whose undo also runs) would sweep B to the old home."""
    for later_fails, refuse in ((True, False), (False, True)):
        h = _Hestia({"/old/instance/notes": "m", "/new/instance/existing": "m"}, refuse_apply=refuse)
        before = dict(h.grants)
        why, failed = _cutover_against(h, tmp_path, later_fails=later_fails)
        assert failed is None and any("already holds 1 grant" in w and "/new/instance/existing" in w for w in why)
        assert h.grants == before                                          # refused before anything moved


def test_without_a_grant_at_the_new_place_a_failure_puts_back_exactly_what_moved(tmp_path):
    for later_fails, refuse in ((True, False), (False, True)):
        h = _Hestia({"/old/instance/notes": "m", "/elsewhere": "m", "/new/instance/x": "other"}, refuse_apply=refuse)
        before = dict(h.grants)
        why, failed = _cutover_against(h, tmp_path, later_fails=later_fails)
        assert why == [] and failed is not None
        assert h.grants == before                                          # the control: restored, nothing else moved
    h = _Hestia({"/old/instance/notes": "m"})
    assert _cutover_against(h, tmp_path) == ([], None) and h.grants == {"/new/instance/notes": "m"}


def test_not_knowing_what_is_at_the_new_place_is_a_refusal(tmp_path):
    tool = tmp_path / "operator_scope.py"
    tool.write_text("")
    cmd = [sys.executable, str(tool), "--home", "/h"]

    def run(argv, **kw):
        if argv[argv.index("--from") + 1] == "/old/instance":
            return _Ran('{"http": 200, "dry_run": true, "matched": 1, "moved": []}')
        return _Ran('{"http": 401, "error": "no operator session"}')
    plan = ec.grant_plan(cmd, "m", "/old/instance", "/new/instance", run=run)
    assert "already holds grants under /new/instance" in plan["error"] and "no operator session" in plan["error"]


def test_a_count_that_is_not_a_number_is_a_refusal_not_a_crash(tmp_path):
    tool = tmp_path / "operator_scope.py"
    tool.write_text("")
    cmd = [sys.executable, str(tool), "--home", "/h"]
    for forward, back, why in (
            ('{"http": 200, "dry_run": true, "matched": "two", "moved": []}', '{"http": 200, "matched": 0}', "'two'"),
            ('{"http": 200, "dry_run": true, "matched": 1, "moved": []}', '{"http": 200, "matched": [1]}', "already holds grants")):
        def run(argv, **kw):
            return _Ran(forward if argv[argv.index("--from") + 1] == "/old/instance" else back)
        plan = ec.grant_plan(cmd, "m", "/old/instance", "/new/instance", run=run)
        assert "matched" not in plan and why in plan["error"], (forward, back, plan)


def test_a_count_that_parses_but_is_wrong_is_a_refusal_too(tmp_path):
    tool = tmp_path / "operator_scope.py"
    tool.write_text("")
    cmd = [sys.executable, str(tool), "--home", "/h"]
    good = '{"http": 200, "dry_run": true, "matched": 1, "moved": []}'
    for bad in ("2.5", "true", "-1"):
        for forward, back, why in (
                (f'{{"http": 200, "dry_run": true, "matched": {bad}, "moved": []}}', '{"http": 200, "matched": 0}', bad),
                (good, f'{{"http": 200, "matched": {bad}, "moved": []}}', "already holds grants")):
            def run(argv, **kw):
                return _Ran(forward if argv[argv.index("--from") + 1] == "/old/instance" else back)
            plan = ec.grant_plan(cmd, "m", "/old/instance", "/new/instance", run=run)
            assert "error" in plan and why.lower() in plan["error"].lower(), (forward, back, plan)
    assert [ec._count(v) for v in (None, 0, 3)] == [0, 0, 3]


def test_the_cutover_takes_the_seat_and_the_embedding_backend_to_the_units(tmp_path, monkeypatch, capsys):
    """#931: 'all three taken by the cutover, like the other machine arguments'."""
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--no-body", "--seat", "widget-claude",
                              "--membot-embed", "ollama")
    assert rc in (0, 1) and lay["seat"] == "widget-claude" and lay["membot_embed"] == "ollama", err
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--no-body", "--seat", "Widget")
    assert rc == 2 and "<machine>-<model>" in err and lay is None
