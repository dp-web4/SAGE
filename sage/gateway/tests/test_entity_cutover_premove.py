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
    assert out[0]["ok"], out[0]
    assert "after the cutover" in out[0]["why"]
