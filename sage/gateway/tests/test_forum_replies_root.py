"""The forum the beat READS replies from is the one its asks were PUBLISHED to (thor 2026-12-04).

A deployed being runs from /opt/sage/<rev>, so `<workspace>/../shared-context` is /opt/sage/shared-context, which
does not exist; the publisher (fleet_paths.shared_context_root) falls back to ~/ai-workspace/shared-context. Before
this, thor-being's first beat with a clone said "no shared-context forum here" beside the forum it pushes to.
"""
from pathlib import Path

import pytest

from sage.gateway import fleet_paths
from sage.gateway import forum_replies as fr

ME = "thor-being"


@pytest.fixture
def deployed(tmp_path, monkeypatch):
    """/opt/sage/<rev> as the workspace (nothing beside it), and the being's clone under its home."""
    workspace = tmp_path / "opt" / "sage" / "fa64ccac85ae"
    workspace.mkdir(parents=True)
    home = tmp_path / "home" / "thor-being"
    forum = home / "ai-workspace" / "shared-context" / "forum"
    forum.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SAGE_SHARED_CONTEXT", raising=False)
    return workspace, forum, home / "instance"


def test_a_deployed_being_reads_the_forum_its_publisher_writes(deployed):
    workspace, forum, instance = deployed
    got = fr.for_beat(instance, str(workspace), ME, fetch=False)
    assert got.get("why") != "no shared-context forum here", got
    # the publisher's root, for the same seat, is the same directory
    assert fleet_paths.shared_context_root(base=workspace.parent) / "forum" == forum


def test_the_seat_override_is_honoured_on_the_read_side_too(deployed, tmp_path, monkeypatch):
    workspace, _, instance = deployed
    elsewhere = tmp_path / "repos" / "shared-context"
    (elsewhere / "forum").mkdir(parents=True)
    monkeypatch.setenv("SAGE_SHARED_CONTEXT", str(elsewhere))
    assert fleet_paths.shared_context_root(base=workspace.parent) == elsewhere
    assert fr.for_beat(instance, str(workspace), ME, fetch=False).get("why") != "no shared-context forum here"


def test_beside_the_workspace_still_wins_over_home(deployed, tmp_path):
    workspace, _, _ = deployed
    beside = workspace.parent / "shared-context" / "forum"
    beside.mkdir(parents=True)
    assert fleet_paths.shared_context_root(base=workspace.parent) / "forum" == beside


def test_no_forum_anywhere_is_still_said(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "nohome"))
    monkeypatch.delenv("SAGE_SHARED_CONTEXT", raising=False)
    got = fr.for_beat(tmp_path / "i", str(tmp_path / "opt" / "sage" / "rev"), ME, fetch=False)
    assert got["block"] == "" and got["why"] == "no shared-context forum here"
