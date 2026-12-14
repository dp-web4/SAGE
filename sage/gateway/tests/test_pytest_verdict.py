"""A test run's verdict is pytest's own report, not the script's exit code (dp, 2026-12-14).

cbp-being, 2026-12-14: scratch/test_bcelw_logits.py ends `pytest.main([__file__, "-v"])` with the return
code dropped, so every run exits 0. The reflect record read "ok: ran test_bcelw_logits.py, exit 0 ... stdout
ends: 1 failed, 19 passed". Over 350 beats whose last run printed pytest's "N failed", 156 recorded a pass.
"""
import os
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway import pytest_verdict as V  # noqa: E402


class I:
    def __init__(self, effector, args): self.effector, self.args = effector, args


class E:
    def __init__(self, ok, result=None):
        self.ok, self.refused, self.error, self.result, self.pending = ok, False, None, result, False


# The shape of the 2026-12-14 run (-v, one failure of twenty), as pytest prints it with CI=1 (#982).
BCELW = ("============================= test session starts ==============================\n"
         "collecting ... collected 20 items\n\n"
         + "".join(f"test_bcelw_logits.py::test_ok_{i} PASSED{' ' * 20}[{5 * (i + 1):3d}%]\n" for i in range(19))
         + "test_bcelw_logits.py::test_bce_loss_raises_on_out_of_range FAILED       [100%]\n\n"
         "=================================== FAILURES ===================================\n"
         "____________________ test_bce_loss_raises_on_out_of_range _____________________\n"
         "E       AssertionError: Regex pattern did not match.\n\n"
         "=========================== short test summary info ============================\n"
         "FAILED test_bcelw_logits.py::test_bce_loss_raises_on_out_of_range - AssertionError: Regex pattern did not match.\n"
         "========================= 1 failed, 19 passed in 0.11s =========================\n")
RUN0 = {"script": "test_bcelw_logits.py", "files": ["test_bcelw_logits.py"], "exit": 0, "stdout": BCELW,
        "stderr": ""}


def test_an_exit_0_run_that_pytest_failed_is_recorded_failed_with_counts_and_names():
    from sage.gateway.heartbeat import _record_line
    line = _record_line(I("run", {"path": "scratch/test_bcelw_logits.py"}), E(True, RUN0))
    assert "-> FAILED: pytest reported 1 failed, 19 passed, so this run is not a pass." in line
    assert "Failing: test_bcelw_logits.py::test_bce_loss_raises_on_out_of_range." in line
    assert "not passed to sys.exit" in line
    assert "-> ok" not in line
    assert "ran test_bcelw_logits.py, exit 0." in line            # what it printed still follows


def test_a_run_pytest_passed_or_a_plain_script_is_unchanged():
    from sage.gateway.heartbeat import _record_line
    green = {**RUN0, "stdout": "collected 20 items\n\n========================= 20 passed in 0.10s =========================\n"}
    assert "-> ok: ran test_bcelw_logits.py, exit 0." in _record_line(I("run", {"path": "t.py"}), E(True, green))
    plain = {**RUN0, "script": "s.py", "stdout": "Final Accuracy: 0.5000\n3 failed attempts, retrying\n"}
    assert "-> ok: ran s.py, exit 0. stdout: Final Accuracy: 0.5000 | 3 failed attempts, retrying" in \
        _record_line(I("run", {"path": "s.py"}), E(True, plain))
    # a non-zero exit keeps its own FAILED line: pytest's verdict is only added where the exit code lied
    red = {**RUN0, "exit": 1, "stderr": ""}
    line = _record_line(I("run", {"path": "t.py"}), E(True, red))
    assert "the script FAILED (exit 1)" in line and "not passed to sys.exit" not in line


def test_a_collection_error_and_no_tests_are_not_a_pass():
    coll = ("==================================== ERRORS ====================================\n"
            "______________________ ERROR collecting test_imports.py _______________________\n"
            "E   ModuleNotFoundError: No module named 'torchh'\n"
            "=========================== short test summary info ============================\n"
            "ERROR test_imports.py - ModuleNotFoundError: No module named 'torchh'\n"
            "!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!\n"
            "=============================== 1 error in 0.20s ===============================\n")
    said = V.exit0_verdict(0, coll)
    assert said.startswith("FAILED: pytest reported 1 error, so this run is not a pass. Failing: test_imports.py.")
    none = "============================ no tests ran in 0.01s =============================\n"
    assert V.exit0_verdict(0, none).startswith("FAILED: pytest reported no tests ran,")
    assert V.exit0_verdict(0, "== 3 passed, 1 skipped in 0.1s ==\n") == ""
    assert V.exit0_verdict(1, coll) == ""                       # non-zero: the exit code already says it


def test_the_last_summary_decides_and_names_are_bounded():
    two = ("========================= 2 failed in 0.1s =========================\n"
           "========================= 5 passed in 0.1s =========================\n")
    assert V.summary(two) == "5 passed" and V.exit0_verdict(0, two) == ""
    many = "".join(f"FAILED t.py::test_{i} - ValueError: x\n" for i in range(11)) + "== 11 failed in 1s ==\n"
    said = V.exit0_verdict(0, many)
    assert "t.py::test_7, and 3 more." in said and "t.py::test_8" not in said


def test_the_beats_receipt_calls_no_tests_ran_not_a_pass_too():
    from sage.gateway.heartbeat import receipts_this_beat
    none = {**RUN0, "stdout": "============================ no tests ran in 0.01s =============================\n"}
    turn = types.SimpleNamespace(trace=[(I("run", {"path": "scratch/t.py"}), E(True, none))])
    out = receipts_this_beat(turn)
    assert out and "no tests ran (exit 0 only means the script ended; it is not a pass)" in out[0]


# A REAL PYTEST, so the parser is checked against pytest's own output, not a hand-written copy.
_BARE_MAIN = '''import pytest

def test_ok():
    assert 1 == 1

def test_bad():
    assert 1 == 2

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
'''


def test_a_real_bare_pytest_main_file_exits_0_and_is_read_as_failed():
    d = tempfile.mkdtemp(prefix="pytest-verdict-")
    open(os.path.join(d, "test_bare.py"), "w").write(_BARE_MAIN)
    r = subprocess.run([sys.executable, "test_bare.py"], cwd=d, capture_output=True, text=True,
                       env={**os.environ, "CI": "1"})
    assert r.returncode == 0, r.stderr                          # the lie this fixes
    said = V.exit0_verdict(r.returncode, r.stdout, r.stderr)
    assert said.startswith("FAILED: pytest reported 1 failed, 1 passed, so this run is not a pass.")
    assert "test_bare.py::test_bad" in said and "test_ok" not in said


def _dispatcher(home, calls):
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher as D
    d = D.__new__(D); d.memory_root = str(home); d.member = "test-being"
    d.worktree = None; d.workspace = None
    d._verdict = types.SimpleNamespace(command=None, granted=(), granted_reach=())

    def call(name, args):
        calls.append((name, args))
        return {"actionId": "w-run"}
    d._call = call
    return d


def test_the_run_verb_leads_with_pytests_verdict_and_records_no_success(tmp_path):
    from sage.gateway import being_gate_client as B
    from sage.gateway.being_gate_client import BeingIntent
    if B.run_sandbox_kind() is None:
        pytest.skip("no run sandbox here")
    home = tmp_path.resolve() / "inst"; (home / "scratch").mkdir(parents=True)
    (home / "scratch" / "test_bare.py").write_text(_BARE_MAIN)
    calls: list = []
    r = _dispatcher(home, calls)._do_run(BeingIntent("run", {"path": "scratch/test_bare.py"}))
    assert r.ok, r.error
    if "test session starts" not in r.result["stdout"]:
        pytest.skip("pytest is not importable inside this host's run box")
    assert r.result["exit"] == 0
    assert r.result["headline"].startswith("FAILED: pytest reported 1 failed, 1 passed")
    assert list(r.result)[0] == "headline"                     # first, so compaction keeps it whole
    outcome = [a for n, a in calls if n == "hestia_record_outcome"]
    assert outcome and outcome[-1]["success"] is False
