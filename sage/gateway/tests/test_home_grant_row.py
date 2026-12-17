"""Readiness asks the gate, as the being, whether its grants give it read and write in its own instance (thor
2026-12-04; NOVA on #940).

thor-being's instance moved to its own home and nobody granted it that path: two days of mrh.path refusals on its
own journal, with every readiness row ok. The probe (run as the being) lists grant roots with the gate's own
`scope_roots_with_modes`: full grants as rwed, narrowed ones with their modes, each recursive or exact. These tests
inject that list. The row claims the grant table only, not a live act.
"""
from sage.gateway import entity_units as eu

INST = "/home/thor-being/instance"
FILE = f"{INST}/{eu.HOME_PROBE_FILE}"
LAY = {"uid": 3000, "member": "thor-being", "instance": INST}
LIVE = {"member_id": "thor-being", "source": "daemon-live", "in_scope": [f"path:{INST}/**"], "in_scope_modes": []}
GRANTED = {**LIVE, "roots": [[INST, True, "rwed"]]}          # what thor-being's gate listed on 12-04


def rows(snap, why=""):
    return {r["what"]: r for r in eu.gate_as_being_rows(LAY, ask=lambda lay: (snap, why))}


def both(snap):
    r = rows(snap)
    return r[eu.GATE_AS_BEING_ROW], r[eu.HOME_GRANT_ROW]


def test_a_full_recursive_grant_passes_both_rows():
    member, home = both(GRANTED)
    assert member["ok"] and home["ok"] and not home.get("unknown")
    assert home["where"] == FILE


def test_an_empty_grant_table_is_a_named_block_not_silence():
    """The 12-02..12-04 state: hestia knew the being and granted it nothing."""
    member, home = both({**LIVE, "in_scope": [], "roots": []})
    assert member["ok"] and not home["ok"] and not home.get("unknown")
    assert "give nothing there" in home["why"]
    assert "request_scope" in home["fix"] and "reroot" in home["fix"]
    assert f"BLOCKED  {eu.HOME_GRANT_ROW}" in eu.describe([member, home])


def test_another_members_policy_blocks_both_rows_even_with_a_grant_listed():
    member, home = both({**GRANTED, "member_id": "claude-code"})
    assert not member["ok"] and not home["ok"] and "not this member's live policy" in home["why"]


def test_a_cached_policy_blocks_both_rows_even_with_a_grant_listed():
    member, home = both({**GRANTED, "source": "cache"})
    assert not member["ok"] and not home["ok"]


def test_a_read_only_narrowed_grant_does_not_pass():
    member, home = both({**LIVE, "roots": [[INST, True, "r"]]})
    assert member["ok"] and not home["ok"] and "give r there" in home["why"]


def test_a_write_only_grant_does_not_pass_either():
    assert not both({**LIVE, "roots": [[INST, True, "w"]]})[1]["ok"]


def test_rw_from_two_grants_together_passes():
    assert both({**LIVE, "roots": [[INST, True, "r"], ["/home/thor-being", True, "w"]]})[1]["ok"]


def test_an_exact_grant_on_the_directory_does_not_reach_its_files():
    member, home = both({**LIVE, "roots": [[INST, False, "rwed"]]})
    assert not home["ok"]


def test_not_root_stays_unknown_and_does_not_block():
    r = rows(None, "not shown by this check: only root can ask hestia as the being's uid; run the check as root")
    for what in (eu.GATE_AS_BEING_ROW, eu.HOME_GRANT_ROW):
        assert r[what]["ok"] and r[what]["unknown"]


def test_no_snapshot_for_the_beings_uid_blocks_both():
    r = rows(None, "hestia returned no policy snapshot to the being's uid")
    assert not r[eu.GATE_AS_BEING_ROW]["ok"] and not r[eu.HOME_GRANT_ROW]["ok"]
    assert not r[eu.HOME_GRANT_ROW].get("unknown")


def test_held_modes_is_by_path_component_and_recursion():
    assert eu.held_modes(FILE, [[INST, True, "rwed"]]) == "rwed"
    assert eu.held_modes(FILE, [["/home/thor-being", True, "rw"]]) == "rw"
    assert eu.held_modes(FILE, [[INST, False, "rwed"]]) == ""
    assert eu.held_modes(FILE, [[INST + "2", True, "rwed"]]) == ""
    assert eu.held_modes(FILE, [["/home/thor-being/inst", True, "rwed"]]) == ""
    assert eu.held_modes(INST, [[INST, False, "rw"]]) == "rw"


def test_a_grant_reached_through_a_link_is_compared_by_real_path(tmp_path):
    """The law copy's `current` links into shared/builds/<hash>; the gate hands the root resolved (thor 12-05)."""
    build = tmp_path / "shared" / "builds" / "bd195d"
    build.mkdir(parents=True)
    (build / "hestia_gate_core.py").write_text("")
    (tmp_path / "shared" / "current").symlink_to(build)
    via_link = str(tmp_path / "shared" / "current" / "hestia_gate_core.py")
    assert eu.held_modes(via_link, [[str(build), True, "r"]]) == "r"
    assert eu.held_modes(via_link, [[str(tmp_path / "shared" / "current"), True, "r"]]) == "r"
    assert eu.held_modes(str(build / "x.py"), [[str(tmp_path / "shared" / "current"), True, "r"]]) == "r"
