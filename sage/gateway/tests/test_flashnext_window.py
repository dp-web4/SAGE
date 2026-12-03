"""flashnext declares its window (Thor, 2026-12-03).

With no config the harness sent its 8192 floor; thor-being's first prompt was estimated at 11,297 tokens and the
explore turn was stopped at preflight with zero steps. The server's window is 131,072.
"""
from __future__ import annotations

from sage.gateway import governed_turn as gt
from sage.irp.adapters.model_capabilities import load_capabilities


def test_the_untagged_name_gets_the_declared_window_and_think_budget():
    caps = load_capabilities("flashnext")
    assert caps.family == "flashnext"
    assert caps.resolve_num_ctx("flashnext", 8192) == 32768
    assert gt.resolve_num_ctx("flashnext", 8192) == 32768
    assert gt.resolve_num_ctx("flashnext", 65536) == 65536          # never lowers a caller's larger floor
    assert caps.resolve_num_predict("flashnext", True, 3000) == 8000
    assert caps.think_default is True


def test_the_first_beats_prompt_now_fits_with_the_think_budget():
    window = gt.resolve_num_ctx("flashnext", 8192)
    assert 11297 + 8000 < window


def test_other_models_keep_what_they_had():
    assert gt.resolve_num_ctx("qwen3.8-distill:2b", 8192) == 16384
    assert gt.resolve_num_ctx("no-such-model:1b", 8192) == 8192
