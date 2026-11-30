"""The cortex and the beat find the body's directory by one variable (SAGE #834 S4 groundwork).

A being with its own account has a different "~" from the cortex's. Each side used to spell the directory from
its own home in a few places; SAGE_BODY_DIR now moves all of them together, and unset nothing moves.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
_PROBE = ("from sage.gateway import being_join as bj, body\n"
          "from sage.embodiment import liveness_binding as lb, presence as pr\n"
          "print('\\n'.join([bj.PRESENCE_LOG, bj.BEAT_WAKE_MARKER, lb.PERCEPTION, lb.JOURNAL, lb.PRESENCE_LOG,\n"
          "                 lb.OUT_DEFAULT, body.PERCEPTION_PATH, body.GAZE_PATH, pr.PRESENCE_LOG]))\n")


def _paths(body_dir):
    env = {k: v for k, v in os.environ.items() if k != "SAGE_BODY_DIR"}
    if body_dir:
        env["SAGE_BODY_DIR"] = body_dir
    env["PYTHONPATH"] = str(ROOT)
    r = subprocess.run([sys.executable, "-c", _PROBE], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def test_set_every_path_follows_it():
    got = _paths("/var/lib/sage/body")
    assert len(got) == 9 and all(p.startswith("/var/lib/sage/body/") for p in got), got
    assert got[0] == got[4] == got[8]                      # the beat, the binding and the feeder: one presence log


def test_unset_every_path_is_where_it_was():
    for p in _paths(""):
        assert os.path.expanduser(p).startswith(os.path.expanduser("~/.sprout/")), p


def test_the_cortex_spells_the_directory_once():
    src = (ROOT / "sage" / "embodiment" / "visual_cortex.py").read_text()      # not imported: it needs a camera stack
    spelled = [l for l in src.splitlines() if re.search(r'expanduser\("~/\.sprout', l)]
    assert len(spelled) == 1 and spelled[0].startswith("_BODY = "), spelled
    for name in ("STATE_PATH", "GAZE_PATH", "DISPARITY_PATH", "JOURNAL_PATH"):
        line = next(l for l in src.splitlines() if l.startswith(name + " = "))
        assert "os.path.join(_BODY," in line, line
