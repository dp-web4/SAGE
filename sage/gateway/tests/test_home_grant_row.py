"""Readiness asks the gate, as the being, whether its own instance directory is admitted (thor 2026-12-04).

thor-being's instance moved to its own home and nobody granted it that path: two days of mrh.path refusals on its
own journal, with every readiness row ok. The snapshot below is the shape thor-being's gate fetched on 12-04.
"""
from sage.gateway import entity_units as eu

INST = "/home/thor-being/instance"
LAY = {"uid": 3000, "member": "thor-being", "instance": INST}
GRANTED = {"member_id": "thor-being", "source": "daemon-live", "in_scope": [f"path:{INST}/**"], "in_scope_modes": []}


def rows(snap, why=""):
    return {r["what"]: r for r in eu.gate_as_being_rows(LAY, ask=lambda lay: (snap, why))}


def test_a_granted_home_passes_both_rows():
    r = rows(GRANTED)
    assert r[eu.GATE_AS_BEING_ROW]["ok"] and r[eu.HOME_GRANT_ROW]["ok"]
    assert not r[eu.HOME_GRANT_ROW].get("unknown")


def test_an_empty_grant_table_is_a_named_block_not_silence():
    """The 12-02..12-04 state: hestia knew the being, and granted it nothing."""
    r = rows({**GRANTED, "in_scope": []})
    assert r[eu.GATE_AS_BEING_ROW]["ok"]
    home = r[eu.HOME_GRANT_ROW]
    assert not home["ok"] and not home.get("unknown")
    assert "request_scope" in home["fix"] and "reroot" in home["fix"]
    assert f"BLOCKED  {eu.HOME_GRANT_ROW}" in eu.describe(list(r.values()))


def test_the_policy_of_another_member_is_not_the_beings():
    r = rows({**GRANTED, "member_id": "claude-code"})
    assert not r[eu.GATE_AS_BEING_ROW]["ok"]


def test_a_cached_or_degraded_snapshot_does_not_pass():
    assert not rows({**GRANTED, "source": "cache"})[eu.GATE_AS_BEING_ROW]["ok"]


def test_not_root_stays_unknown_and_does_not_block():
    r = rows(None, "not shown by this check: only root can ask hestia as the being's uid; run the check as root")
    for what in (eu.GATE_AS_BEING_ROW, eu.HOME_GRANT_ROW):
        assert r[what]["ok"] and r[what]["unknown"]


def test_no_snapshot_for_the_beings_uid_blocks_both():
    r = rows(None, "hestia returned no policy snapshot to the being's uid")
    assert not r[eu.GATE_AS_BEING_ROW]["ok"] and not r[eu.HOME_GRANT_ROW]["ok"]
    assert not r[eu.HOME_GRANT_ROW].get("unknown")


def test_admits_is_by_path_component_not_by_string_prefix():
    assert eu._admits(INST, [f"path:{INST}/**"])
    assert eu._admits(INST, [f"path:{INST}"])
    assert eu._admits(INST, ["path:/home/thor-being/**"])
    assert not eu._admits(INST, ["path:/home/thor-being/inst/**"])
    assert not eu._admits(INST, [f"path:{INST}2/**"])
    assert not eu._admits(INST, ["path:/home/thor-being"])          # the parent alone, not recursive
    assert not eu._admits(INST, [f"repo:{INST}", None])
