"""Before the move, the two rows that read the being's own files are answered for the OLD path (pub, 2026-12-15).

readiness() asks about <home>/instance, which the cutover itself makes. On pub the dry run refused twice for that
alone: the seat-conversation row read an empty directory ("no conversation with it has a notify map") while the
conversation and its notify map were in the old directory, and the home-grant row asked about a path no grant names
yet while the being's grant on the old path is the one the grant step re-roots."""
from collections import namedtuple

from sage.gateway import entity_cutover as ec
from sage.gateway import entity_units as eu

PW = namedtuple("PW", "pw_name pw_uid pw_gecos pw_dir")


def _lay(tmp_path):
    acct = PW("widget-01", 3000, "", str(tmp_path / "home" / "widget-01"))
    return eu.layout(acct, "widget-being", "m:4b", body_dir=str(tmp_path / "body"), code=str(tmp_path / "opt"),
                     machine="host")


def _rows(lay):
    return [{"what": eu.HOME_GRANT_ROW, "where": lay["instance"], "ok": False, "why": "nothing there", "fix": "x"},
            {"what": eu.SEAT_CONV_ROW, "where": lay["instance"], "ok": False, "why": "no notify", "fix": "y"},
            {"what": "the model server", "where": "http://127.0.0.1:11434", "ok": False, "why": "down", "fix": "z"}]


def test_before_the_move_the_two_rows_are_answered_for_the_old_path(tmp_path):
    lay = _lay(tmp_path)
    old = tmp_path / "old" / "instance"
    old.mkdir(parents=True)
    seen = []

    def again(l):
        seen.append(l["instance"])
        return [{"what": eu.HOME_GRANT_ROW, "where": l["instance"], "ok": True, "why": "", "fix": ""},
                {"what": eu.SEAT_CONV_ROW, "where": l["instance"], "ok": True, "why": "", "fix": ""},
                {"what": "something else", "where": "-", "ok": False, "why": "", "fix": ""}]

    out = ec.premove_rows(lay, str(old), _rows(lay), again=again)
    assert seen == [str(old)], "asked once, for the old path"
    by = {r["what"]: r for r in out}
    assert by[eu.HOME_GRANT_ROW]["ok"] and by[eu.SEAT_CONV_ROW]["ok"]
    assert f"answered for {old}" in by[eu.SEAT_CONV_ROW]["why"]
    assert not by["the model server"]["ok"], "every other row is left as readiness answered it"
    assert "something else" not in by, "only the two rows are taken from the second answer"
    assert not any(w.startswith("not reachable by the account: " + eu.SEAT_CONV_ROW)
                   for w in ec.refusals(lay, str(old), out, "inactive", {"matched": 1}, True))


def test_a_real_failure_at_the_old_path_still_refuses(tmp_path):
    lay = _lay(tmp_path)
    old = tmp_path / "old" / "instance"
    old.mkdir(parents=True)
    again = lambda l: [{"what": eu.SEAT_CONV_ROW, "where": l["instance"], "ok": False, "why": "no notify", "fix": "y"}]
    out = ec.premove_rows(lay, str(old), _rows(lay), again=again)
    why = ec.refusals(lay, str(old), out, "inactive", {"matched": 1}, True)
    assert any(eu.SEAT_CONV_ROW in w for w in why)


def test_after_the_move_nothing_is_re_answered(tmp_path):
    lay = _lay(tmp_path)
    old = tmp_path / "old" / "instance"
    old.mkdir(parents=True)
    import os
    os.makedirs(lay["instance"])
    called = []
    out = ec.premove_rows(lay, str(old), _rows(lay), again=lambda l: called.append(1) or [])
    assert out == _rows(lay) and not called


def test_before_the_cutover_the_runner_row_asks_only_whether_the_seat_reaches_its_directory(tmp_path):
    lay = _lay(tmp_path)
    old = tmp_path / "old" / "instance"
    old.mkdir(parents=True)
    sock = ec.er_socket(lay)
    import os
    os.makedirs(os.path.dirname(sock), mode=0o770)
    row = {"what": eu.SEAT_RUNNER_ROW, "where": f"{sock} (for uid {os.getuid()}, in the being's group)", "ok": False,
           "why": "No such file", "fix": "f"}
    out = ec.premove_rows(lay, str(old), [row], again=lambda l: [])
    assert out[0]["ok"] and out[0]["deferred"], out[0]
    assert out[0]["why"].startswith("deferred:") and "after the units start" in out[0]["why"]


def test_a_runner_row_with_no_seat_uid_is_not_deferred_and_still_refuses(tmp_path):
    lay = _lay(tmp_path)
    old = tmp_path / "old" / "instance"
    old.mkdir(parents=True)
    row = {"what": eu.SEAT_RUNNER_ROW, "where": ec.er_socket(lay), "ok": False,
           "why": "no --seat-uid: no seat account is named to run its files", "fix": "f"}
    out = ec.premove_rows(lay, str(old), [row], again=lambda l: [])
    assert out == [row]
    assert any(eu.SEAT_RUNNER_ROW in w for w in ec.refusals(lay, str(old), out, "inactive", {"matched": 1}, True))


# AFTER THE UNITS START, A DEFERRED ROW IS ASKED AGAIN, and the cutover is complete only if it answers (NOVA on
# #996): a reachable directory before the start is a prerequisite, not a runner that accepts a connection.
_WHERE = "/home/widget-01/run/runner.sock (for uid 2002, in the being's group)"
_DEFERRED = {"what": eu.SEAT_RUNNER_ROW, "where": _WHERE, "ok": True, "deferred": True, "why": "deferred: ...",
             "fix": ""}


def _runner(ok):
    return lambda lay: [{"what": eu.SEAT_CONV_ROW, "where": "-", "ok": True, "why": "", "fix": ""},
                        {"what": eu.SEAT_RUNNER_ROW, "where": _WHERE, "ok": ok,
                         "why": "" if ok else "nothing accepts a connection there", "fix": ""}]


def test_post_start_a_runner_that_answers_is_complete_and_one_that_never_does_is_named():
    naps = []
    assert ec.post_start({}, [_DEFERRED], again=_runner(True), sleep=naps.append) == [] and naps == []
    left = ec.post_start({}, [_DEFERRED], again=_runner(False), tries=3, pause=0.5, sleep=naps.append)
    assert len(left) == 1 and _WHERE in left[0] and "nothing accepts a connection" in left[0]
    assert naps == [0.5, 0.5], "asked three times, with a pause between"


def test_post_start_a_runner_that_comes_up_late_is_complete_and_nothing_deferred_asks_nothing():
    answers = iter([False, False, True])
    assert ec.post_start({}, [_DEFERRED], again=lambda l: _runner(next(answers))(l), sleep=lambda s: None) == []
    called = []
    assert ec.post_start({}, [{**_DEFERRED, "deferred": False}], again=called.append) == [] and not called


def _apply(monkeypatch, capsys, tmp_path, runner_ok):
    from sage.gateway.tests.test_entity_cutover import _main
    ran = []
    monkeypatch.setattr(ec, "premove_rows", lambda lay, old, rows: [_DEFERRED])
    monkeypatch.setattr(ec.os, "geteuid", lambda: 0)
    monkeypatch.setattr(ec.eu, "install", lambda units, lay: None)
    monkeypatch.setattr(ec, "_run", ran.append)
    monkeypatch.setattr(ec.eu, "seat_run_rows", _runner(runner_ok))
    monkeypatch.setattr(ec.time, "sleep", lambda s: None)
    rc, out, err, lay = _main(monkeypatch, capsys, tmp_path, "--body-dir", "/b", "--apply")
    assert ran, "the steps ran"
    return rc, out


def test_a_cutover_whose_preflight_passes_but_whose_runner_never_answers_is_incomplete(tmp_path, monkeypatch, capsys):
    rc, out = _apply(monkeypatch, capsys, tmp_path, runner_ok=False)
    assert rc == 3 and "INCOMPLETE" in out and _WHERE in out
    assert "is running as" not in out, "not claimed complete"


def test_a_cutover_whose_runner_answers_after_the_start_is_complete(tmp_path, monkeypatch, capsys):
    rc, out = _apply(monkeypatch, capsys, tmp_path, runner_ok=True)
    assert rc == 0 and "is running as" in out and "INCOMPLETE" not in out
    assert "Deferred until the units start" in out
