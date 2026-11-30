"""SAGE #834 S4: the cutover refuses before changing anything, runs in order, and undoes itself on a failure.

No command is run: the steps are data, and the runner is a list that records them.
"""
import os
import subprocess
from collections import namedtuple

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
    assert ec.refusals(lay, str(old), rows, "inactive", True, True) == []
    assert "a beat is running" in ec.refusals(lay, str(old), rows, "activating", True, True)[0]
    assert "could not be read" in ec.refusals(lay, str(old), rows, "unknown", True, True)[0]     # not knowing is not rest
    assert ec.refusals(lay, str(old), rows, "failed", True, True) == []
    assert "--grant-moved" in ec.refusals(lay, str(old), rows, "inactive", False, True)[0]
    assert "--record-still-in-home" in ec.refusals(lay, str(old), rows, "inactive", True, False)[0]
    blocked = [dict(r, ok=False, fix="x") for r in rows]
    why = ec.refusals(lay, str(old), blocked, "inactive", True, True)
    assert len(why) == len(rows) - 2 and not any(c in w for c in ec.CREATED_BY_CUTOVER for w in why)   # what it makes itself
    unnamed = [dict(r, ok=False) for r in eu.readiness(lay) if r["what"] == eu.WAKE_DOOR_ROW]
    assert "no --seat-uid" in unnamed[0]["why"]                         # nobody named to wake it is still a refusal
    assert len(ec.refusals(lay, str(old), unnamed, "inactive", True, True)) == 1
    assert "not a real directory" in ec.refusals(lay, str(tmp_path / "absent"), rows, "inactive", True, True)[0]
    os.makedirs(lay["instance"])
    assert any("will not be written over" in w for w in ec.refusals(lay, str(old), rows, "inactive", True, True))


def test_undo_is_refused_where_the_cutover_was_not_done(tmp_path):
    lay = _lay(tmp_path)
    old = tmp_path / "instance"
    old.mkdir()
    why = ec.refusals(lay, str(old), [], "inactive", False, False, undo=True)
    assert any("not a link" in w for w in why) and any("is missing" in w for w in why)
    old.rmdir()
    os.makedirs(lay["instance"])
    os.symlink(lay["instance"], old)
    assert ec.refusals(lay, str(old), [], "inactive", False, False, undo=True) == []
    assert "a beat is running" in ec.refusals(lay, str(old), [], "active", False, False, undo=True)[0]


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
    assert ran[-1] == "systemctl --user -M widget-01@ enable --now " + " ".join(ec.OWN_UNITS)
    back = []
    assert ec.run_steps(list(reversed(todo)), lambda a: back.append(" ".join(a)), key="undo", say=lambda s: None) is None
    assert back[0].startswith("systemctl --user -M widget-01@ disable --now") and back[-1].startswith("systemctl --user -M op@ start")


def test_without_an_account_or_an_operator_the_command_stops_first(tmp_path, capsys, monkeypatch):
    (tmp_path / "instance.json").write_text('{"lct_id": "lct-with-no-account-on-this-machine"}')
    base = ["--instance", str(tmp_path), "--member", "w", "--model", "m", "--body-dir", "/b"]
    assert ec.main(base + ["--operator", "op"]) == 2
    assert "setup_entity_user.sh first" in capsys.readouterr().err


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
