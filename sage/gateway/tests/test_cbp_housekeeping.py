"""cbp_housekeeping.sh: the record is mirrored first, no job stops another, and nothing is stashed.

Drives the real script against a throwaway origin and clone, with the mirror and daemon scripts
replaced by recorders and lsof stubbed on PATH.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "cbp_housekeeping.sh"
_ENV = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t"}
INSTANCE = "sage/instances/cbp-qwen3.8-distill-4b"


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env=_ENV, check=True).stdout.strip()


def _commit(repo, path, text, msg):
    f = Path(repo) / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    _git(repo, "add", path)
    _git(repo, "commit", "-qm", msg)


def _exe(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def world(tmp_path):
    origin, seed, sage = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "SAGE"
    calls = tmp_path / "calls"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "init", "-q", "-b", "main", str(seed))
    _commit(seed, "code.txt", "1\n", "code")
    _commit(seed, f"{INSTANCE}/journal.md", "old\n", "state")
    _git(seed, "remote", "add", "origin", str(origin))
    _git(seed, "push", "-q", "origin", "main")
    _git(tmp_path, "clone", "-q", str(origin), str(sage))
    (tmp_path / "private-context").mkdir()
    _exe(sage / "scripts/mirror_being_private.sh",
         f'#!/bin/bash\necho "mirror $SAGE_BEING $(basename "$SAGE_INSTANCE") $SAGE_INSTANCE_LEGACY_NAME" >> "{calls}"\n'
         'exit "${MIRROR_RC:-0}"\n')
    _exe(sage / "sage/scripts/ensure_daemon_rs.sh",
         f'#!/bin/bash\necho "daemon $SAGE_MACHINE $SAGE_BEING" >> "{calls}"\n')
    shutil.copy(SCRIPT, sage / "sage/scripts/cbp_housekeeping.sh")
    _exe(sage / "bin/sage-daemon", "#!/bin/bash\nexit 0\n")
    _exe(tmp_path / "stubs/lsof", '#!/bin/bash\n[ -n "${LISTENING:-}" ] && echo 4242\nexit 0\n')
    env = {**_ENV, "PATH": f"{tmp_path / 'stubs'}:{os.environ['PATH']}", "SAGE_DIR": str(sage),
           "SAGE_DAEMON_BIN": str(sage / "bin/sage-daemon"), "LISTENING": "1"}
    env.pop("PRIVATE_CONTEXT", None)
    return dict(seed=seed, sage=sage, calls=calls, env=env)


def _run(w, **env):
    r = subprocess.run(["bash", str(w["sage"] / "sage/scripts/cbp_housekeeping.sh")],
                       env={**w["env"], **env}, capture_output=True, text=True)
    return r, (w["calls"].read_text().splitlines() if w["calls"].exists() else [])


def _push(w, path, text):
    _commit(w["seed"], path, text, "new")
    _git(w["seed"], "push", "-q", "origin", "main")


def test_a_normal_run_mirrors_and_pulls(world):
    _push(world, "code.txt", "2\n")
    r, calls = _run(world)
    assert r.returncode == 0, r.stderr
    assert calls == ["mirror cbp-being cbp-qwen3.8-distill-4b cbp-qwen3.8-distill-4b"]
    assert (world["sage"] / "code.txt").read_text() == "2\n"


def test_a_failed_mirror_is_reported_and_stops_nothing(world):
    _push(world, "code.txt", "2\n")
    r, calls = _run(world, MIRROR_RC="1", LISTENING="")
    assert r.returncode == 1 and "mirror FAILED" in r.stderr
    assert calls[1] == "daemon cbp cbp-being"
    assert (world["sage"] / "code.txt").read_text() == "2\n"


def test_a_missing_daemon_binary_is_never_built(world):
    r, calls = _run(world, LISTENING="", SAGE_DAEMON_BIN=str(world["sage"] / "bin/absent"))
    assert r.returncode == 1 and "cargo-serial" in r.stderr
    assert not any(c.startswith("daemon") for c in calls)


def test_the_beings_uncommitted_state_survives_a_refused_pull(world):
    live = world["sage"] / INSTANCE / "journal.md"
    live.write_text("written this beat\n")
    _push(world, f"{INSTANCE}/journal.md", "from origin\n")
    before = _git(world["sage"], "rev-parse", "HEAD")
    r, calls = _run(world)
    assert r.returncode == 1 and "unchanged" in r.stderr
    assert live.read_text() == "written this beat\n"
    assert _git(world["sage"], "rev-parse", "HEAD") == before
    assert _git(world["sage"], "stash", "list") == ""
    assert calls[0].startswith("mirror")
