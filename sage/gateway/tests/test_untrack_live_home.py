"""scripts/untrack_live_home.py: a commit that stops tracking a being's files must not empty its home.

The first test is the CONTROL: the same commit, taken by a plain pull, does delete the files. If git ever
stops doing that, the tool is not needed and this says so.
"""
import os
import subprocess
import sys

import pytest

TOOL = os.path.join(os.path.dirname(__file__), "..", "..", "..", "scripts", "untrack_live_home.py")
HOME = "sage/instances/x-model"
FILES = [f"{HOME}/todo.md", f"{HOME}/log.jsonl", f"{HOME}/notes/a b.md", f"{HOME}/notes/deleted.md"]


def git(d, *args):
    r = subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "core.hooksPath=/dev/null", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def tool(*args):
    return subprocess.run([sys.executable, TOOL, *map(str, args)], capture_output=True, text=True)


def build(tmp_path, ignore=f"{HOME}/\n"):
    """hub (bare), dev (makes the untracking commit on a branch), live (the being's checkout)."""
    hub, dev, live = tmp_path / "hub.git", tmp_path / "dev", tmp_path / "live"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(hub)], check=True)
    subprocess.run(["git", "clone", "-q", str(hub), str(dev)], check=True, capture_output=True)
    git(dev, "checkout", "-q", "-B", "main")
    for n in FILES + ["code.py"]:
        (dev / n).parent.mkdir(parents=True, exist_ok=True)
        (dev / n).write_text("published\n")
    (dev / ".gitignore").write_text(ignore)
    git(dev, "add", "-f", ".")
    git(dev, "commit", "-q", "-m", "base")
    git(dev, "push", "-q", "origin", "main")
    subprocess.run(["git", "clone", "-q", str(hub), str(live)], check=True)
    git(dev, "checkout", "-q", "-b", "untrack")
    git(dev, "rm", "-q", "--cached", *FILES)
    (dev / "code.py").write_text("newer\n")
    git(dev, "commit", "-q", "-a", "-m", "untrack")
    git(dev, "push", "-q", "origin", "untrack")
    git(live, "fetch", "-q", "origin")
    return dev, live


def merge(dev):
    git(dev, "push", "-q", "origin", "untrack:main")


def prepare(live, backup):
    return tool("prepare", "--repo", live, "--home", HOME, "--commit", "origin/untrack", "--backup", backup)


def finish(live, backup):
    return tool("finish", "--repo", live, "--backup", backup)


def test_control_a_plain_pull_deletes_the_files(tmp_path):
    dev, live = build(tmp_path)
    merge(dev)
    git(live, "pull", "-q", "--ff-only", "origin", "main")
    assert not any((live / n).exists() for n in FILES)


@pytest.mark.parametrize("by", ["finish", "a scheduled pull, then finish"])
def test_every_file_stays_with_what_the_being_wrote(tmp_path, by):
    dev, live = build(tmp_path)
    (live / FILES[0]).write_text("published\nbefore\n")
    (live / FILES[3]).unlink()
    backup = tmp_path / "copies"
    r = prepare(live, backup)
    assert r.returncode == 0, r.stderr
    assert "listed 4, copied 3, already absent 1, vanished 0" in r.stdout
    assert os.stat(backup).st_mode & 0o077 == 0
    assert (backup / "files" / FILES[0]).read_text() == "published\nbefore\n"
    with open(live / FILES[1], "a") as f:
        f.write("during\n")
    merge(dev)
    if by != "finish":
        git(live, "pull", "-q", "--ff-only", "origin", "main")
    r = finish(live, backup)
    assert r.returncode == 0, r.stderr
    assert "unchanged 2, written to since 1, vanished 0" in r.stdout
    assert (live / FILES[0]).read_text() == "published\nbefore\n"
    assert (live / FILES[1]).read_text() == "published\nduring\n"
    assert not (live / FILES[3]).exists(), "a file the being deleted came back"
    assert (live / "code.py").read_text() == "newer\n"
    assert git(live, "status", "--porcelain") == ""


def test_a_vanished_file_fails_the_check_and_is_named(tmp_path):
    dev, live = build(tmp_path)
    assert prepare(live, tmp_path / "c").returncode == 0
    merge(dev)
    (live / FILES[0]).unlink()
    r = finish(live, tmp_path / "c")
    assert r.returncode != 0 and FILES[0] in r.stderr


def test_finish_before_the_merge_changes_nothing(tmp_path):
    _, live = build(tmp_path)
    assert prepare(live, tmp_path / "c").returncode == 0
    r = finish(live, tmp_path / "c")
    assert r.returncode != 0 and "is the pull request merged?" in r.stderr
    assert all((live / n).exists() for n in FILES)


@pytest.mark.parametrize("why", ["no ignore rule", "something staged"])
def test_prepare_refuses_and_leaves_the_index_alone(tmp_path, why):
    _, live = build(tmp_path, ignore="" if why == "no ignore rule" else f"{HOME}/\n")
    if why == "something staged":
        (live / "code.py").write_text("a sibling's edit\n")
        git(live, "add", "code.py")
    before = git(live, "ls-files", "-s")
    r = prepare(live, tmp_path / "c")
    assert r.returncode != 0 and r.stderr.startswith("STOP: ")
    assert git(live, "ls-files", "-s") == before
    assert not (tmp_path / "c").exists()
