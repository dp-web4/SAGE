"""A ruling written onto an escalation note must reach the shared record (SAGE #1050)."""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway import heartbeat  # noqa: E402


def git(d, *a):
    return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, check=True).stdout


def checkout(tmp_path):
    bare, work = tmp_path / "bare.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(work)], check=True, capture_output=True)
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false"),
                 ("core.hooksPath", "/dev/null")):
        git(work, "config", k, v)
    esc = work / "escalations"
    esc.mkdir()
    (esc / "a.md").write_text("request scope-abc\n")
    (esc / "b.md").write_text("request scope-other\n")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "seed")
    git(work, "push", "-q", "origin", "HEAD:main")
    return bare, work, esc


def write_ruling(esc):
    return heartbeat.note_resolutions(esc, [("scope-abc", "/x", "refused")], "2026-12-29 11:00 UTC", "beat-1")


def test_the_ruling_is_pushed_and_nothing_else_is_swept_in(tmp_path):
    bare, work, esc = checkout(tmp_path)
    (esc / "b.md").write_text("a seat is still editing this\n")
    git(work, "add", "escalations/b.md")                      # staged by a sibling, not ours to commit
    names = write_ruling(esc)
    assert names == ["a.md"]
    assert heartbeat.land_resolutions(esc, names, "cbp-being") == {}
    assert "**refused**" in git(bare, "show", "main:escalations/a.md")
    assert git(bare, "show", "--format=", "--name-only", "main").split() == ["escalations/a.md"]
    assert git(work, "status", "--porcelain").strip() == "M  escalations/b.md"


def test_a_failed_push_is_reported_and_does_not_raise(tmp_path, capsys):
    bare, work, esc = checkout(tmp_path)
    git(work, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    unlanded = heartbeat.land_resolutions(esc, write_ruling(esc), "cbp-being")
    assert list(unlanded) == ["a.md"] and "git" in unlanded["a.md"]
    assert "NOT landed" in capsys.readouterr().err


def test_no_new_ruling_makes_no_commit(tmp_path):
    bare, work, esc = checkout(tmp_path)
    before = git(work, "rev-parse", "HEAD")
    assert heartbeat.land_resolutions(esc, [], "cbp-being") == {}
    assert git(work, "rev-parse", "HEAD") == before


def test_the_beat_lands_what_it_writes():
    """The defect was a missing call, so check the call: it follows the write."""
    src = Path(heartbeat.__file__).read_text()
    write = src.index("noted = note_resolutions(")
    assert write < src.index("land_resolutions(esc_dir, noted, args.member)", write)
