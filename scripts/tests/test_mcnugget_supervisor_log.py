"""McNugget's supervisor cannot empty its own log (HUB's report, 2026-12-17).

Step 3b opened the log with "w", which empties it, and then failed to encode an entry that ended in
half a character. These tests run the script's real step 3b on a scratch log, in the C locale.

Run: python3 -m pytest scripts/tests/test_mcnugget_supervisor_log.py
"""
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "sage" / "scripts" / "mcnugget_supervisor.sh"
OLD = "# McNugget supervisor log\n\n## 2026-01-01\n- 05:39 UTC \u2014 an older entry\n"
DASH = "\u2014".encode()


def _step_3b():
    s = SCRIPT.read_text(encoding="utf-8")
    return s[s.index("# === 3b."):s.index("# === 3c.")]


def _run(tmp_path, gov_line, before=OLD):
    log = tmp_path / "supervisor" / "log_mcnugget.md"
    log.parent.mkdir(exist_ok=True)
    if before is not None:
        log.write_text(before, encoding="utf-8")
    env = {b"PATH": os.environb[b"PATH"], b"LC_ALL": b"C", b"PRIVATE": os.fsencode(tmp_path),
           b"REPO_LINE": b"repos synced", b"GOV_LINE": gov_line}
    p = subprocess.run(["bash", "-c", "set -u\n" + _step_3b()], env=env, capture_output=True, timeout=30)
    return log, p


@pytest.mark.parametrize("cut", [1, 2, 3])
def test_an_entry_cut_inside_a_character_keeps_the_log(tmp_path, cut):
    log, p = _run(tmp_path, b"; synced to 470a1de9d Autonomous cycle " + DASH[:cut])
    text = log.read_text(encoding="utf-8")
    assert "an older entry" in text, "the log lost its history"
    assert "synced to 470a1de9d" in text, "the new entry is missing"
    assert text.index("synced to 470a1de9d") < text.index("an older entry"), "newest goes on top"
    assert b"evidence emitted" in p.stdout


def test_a_failed_write_keeps_the_log_and_says_so(tmp_path):
    # A directory where the temporary file goes makes the write fail.
    (tmp_path / "supervisor" / "log_mcnugget.md.tmp").mkdir(parents=True)
    log, p = _run(tmp_path, b"; fine")
    assert log.read_text(encoding="utf-8") == OLD
    assert b"evidence emitted" not in p.stdout
    assert b"NOT emitted" in p.stderr


@pytest.mark.parametrize("before", ["", None])
def test_an_empty_or_missing_log_is_started_again(tmp_path, before):
    log, _ = _run(tmp_path, b"; fine", before)
    assert log.read_text(encoding="utf-8").startswith("# McNugget supervisor log")
    assert not (log.parent / "log_mcnugget.md.tmp").exists()
