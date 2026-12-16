"""A consolidation BLOCK is the bold directive only (SAGE #934).

The bare `\\b(BLOCK|BLOCKER):` search matched session prose: "a code block: S-P-R-O-U-T ..." refused every pub raising
session from 2026-12-02, and "It produced a JSON block: ..." every HUB session from 2026-07-29."""
from pathlib import Path
from types import SimpleNamespace

from sage.raising.scripts.ollama_raising_session import OllamaRaisingSession


def _check(tmp_path, text):
    (tmp_path / "raising_log.md").write_text(text)
    fake = SimpleNamespace(instance=SimpleNamespace(root=Path(tmp_path)))
    return OllamaRaisingSession._check_consolidation_blockers(fake)


def test_prose_that_says_block_colon_does_not_block(tmp_path):
    log = ("## Session 528\n\npub produced a clean vertical stack in a code block: S-P-R-O-U-T.\n\n"
           "It produced a JSON block: eval_count 12.\n")
    assert _check(tmp_path, log) is None


def test_the_bold_directive_still_blocks(tmp_path):
    log = "## Session 528\n\n**BLOCK:** identity drift; do not run the next session until reviewed.\n"
    out = _check(tmp_path, log)
    assert out and "identity drift" in out


def test_bold_that_wraps_the_text_blocks(tmp_path):
    # The form the consolidator actually writes (legion S4-S15), per cbp's review of #1002.
    log = "## Session 15\n\n**BLOCK: do not run Session 16 until the identity anchor is fixed.**\n"
    out = _check(tmp_path, log)
    assert out and "identity anchor is fixed." in out and not out.endswith("*")


def test_hard_blocker_blocks(tmp_path):
    log = "## Session 15\n\n**HARD BLOCKER: the model path is wrong**\n"
    out = _check(tmp_path, log)
    assert out and "model path is wrong" in out


def test_resolution_does_not_clear_a_later_hard_blocker(tmp_path):
    log = ("## Session 14\n\n**BLOCK: stop.**\n\n## Block Resolution\n\nUNBLOCKED by operator.\n\n"
           "## Session 15\n\n**HARD BLOCKER: stop again**\n")
    out = _check(tmp_path, log)
    assert out and "stop again" in out


def test_resolution_after_the_block_clears_it(tmp_path):
    log = ("## Session 14\n\n**BLOCK: stop.**\n\n## Block Resolution\n\nUNBLOCKED by operator.\n\n"
           "## Session 15\n\nA normal session.\n")
    assert _check(tmp_path, log) is None


def test_no_log_is_no_block(tmp_path):
    fake = SimpleNamespace(instance=SimpleNamespace(root=Path(tmp_path)))
    assert OllamaRaisingSession._check_consolidation_blockers(fake) is None
