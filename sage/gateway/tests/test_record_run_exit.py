"""A run whose script exits non-zero reaches the reflect turn as FAILED, not "ok"."""


class I:
    def __init__(self, effector, args): self.effector, self.args = effector, args


class E:
    def __init__(self, ok, result=None):
        self.ok, self.refused, self.error, self.result, self.pending = ok, False, None, result, False


RUN_FAIL = {"script": "test_chat_handler.py", "files": ["test_chat_handler.py"], "exit": 1, "stdout": "",
            "stderr": "Traceback (most recent call last):\n  File \"/work/test_chat_handler.py\", line 6, "
                      "in <module>\n    import chat_handler\nModuleNotFoundError: No module named 'chat_handler'",
            "note": "Exit 1. stderr holds a Python traceback."}


def test_a_failed_script_is_recorded_as_failed_with_its_last_line():
    from sage.gateway.heartbeat import _record_line
    line = _record_line(I("run", {"path": "scratch/test_chat_handler.py"}), E(True, RUN_FAIL))
    assert "-> ran, and the script FAILED (exit 1): ModuleNotFoundError: No module named 'chat_handler'" in line
    assert "-> ok" not in line


def test_a_clean_run_and_non_run_results_are_unchanged():
    from sage.gateway.heartbeat import _record_line
    ok_run = {**RUN_FAIL, "exit": 0, "stderr": "", "stdout": "3 passed"}
    assert "-> ok: " in _record_line(I("run", {"path": "t.py"}), E(True, ok_run))
    assert _record_line(I("memory_write", {"path": "j.md"}), E(True, "wrote 3 lines")).endswith("-> ok: wrote 3 lines")
    # Only a real integer exit on a run is a process failure; bool/string lookalikes and
    # non-run result dictionaries must not be reclassified.
    assert "-> ok" in _record_line(I("run", {"path": "t.py"}), E(True, {"exit": "1"}))
    assert "-> ok" in _record_line(I("run", {"path": "t.py"}), E(True, {"exit": True}))
    assert "-> ok" in _record_line(I("memory_read", {"path": "x"}), E(True, {"exit": 1}))


# cbp-being 2026-11-30 15:26Z: trained, printed its accuracy, then crashed in the plot call.
RUN_FAIL_AFTER_OUTPUT = {
    "script": "xor-visualization-final.py", "files": ["xor-visualization-final.py"], "exit": 1,
    "stdout": "Generating XOR data...\nEpoch [2000/2000], Loss: 0.000119\nFinal Accuracy: 0.5000\n",
    "stderr": "Traceback (most recent call last):\n  File \"/work/xor-visualization-final.py\", line 413, "
              "in forward\nRuntimeError: mat1 and mat2 shapes cannot be multiplied (180000x1 and 2x16)",
    "note": "Exit 1."}


def test_a_failed_run_keeps_the_last_line_it_printed():
    from sage.gateway.heartbeat import _record_line
    line = _record_line(I("run", {"path": "xor-visualization-final.py"}), E(True, RUN_FAIL_AFTER_OUTPUT))
    assert "FAILED (exit 1): RuntimeError: mat1 and mat2 shapes cannot be multiplied" in line
    assert line.endswith("(stdout ended: Final Accuracy: 0.5000)")


def test_a_failed_run_with_no_stderr_or_no_stdout_is_unchanged():
    from sage.gateway.heartbeat import _record_line
    # stdout already IS the reason when stderr is empty: not shown twice
    only_out = {**RUN_FAIL_AFTER_OUTPUT, "stderr": ""}
    line = _record_line(I("run", {"path": "t.py"}), E(True, only_out))
    assert line.endswith("FAILED (exit 1): Final Accuracy: 0.5000") and "stdout ended" not in line
    # nothing printed: no stdout clause
    assert "stdout ended" not in _record_line(I("run", {"path": "t.py"}), E(True, RUN_FAIL))


# Measured 2026-11-30, cbp-being scratch/power-iter-drops.py: 20 rising rate rows then a summary.
RATES = [0.1662, 0.2772, 0.2660, 0.2749, 0.2855, 0.2960, 0.3064, 0.3164, 0.3256, 0.3336,
         0.3402, 0.3455, 0.3495, 0.3525, 0.3547, 0.3562, 0.3574, 0.3582, 0.3587, 0.3635]
LONG_OK = {"script": "power-iter-drops.py", "files": ["power-iter-drops.py"], "exit": 0, "stderr": "",
           "stdout": "Convergence achieved at iteration 27\n"
                     + "".join(f"  rates[{i}] = {r:.4f}\n" for i, r in enumerate(RATES))
                     + "\nConvergence rate analysis:\n  Expected rate (λ₂/λ₁)² = 0.360000000000000\n"
                     + "  Observed rate ≈ 0.319201128696129\n\nConvergence plot saved to power-iter-convergence.png\n"}


def test_a_clean_runs_long_stdout_keeps_its_end_and_names_the_cut():
    from sage.gateway.heartbeat import _record_line
    line = _record_line(I("run", {"path": "scratch/power-iter-drops.py"}), E(True, LONG_OK))
    assert "-> ok: ran power-iter-drops.py, exit 0." in line
    assert "rates[0] = 0.1662" in line                       # the head is still there
    assert "rates[18] = 0.3587" in line                      # the rows near the end now arrive
    assert "Observed rate ≈ 0.319201128696129" in line       # and the summary the script printed last
    assert "chars of stdout not shown here" in line          # the cut says it is a cut
    assert '"files"' not in line                             # JSON keys no longer eat the budget


def test_a_short_clean_run_shows_all_its_stdout_and_its_last_stderr_line():
    from sage.gateway.heartbeat import _record_line
    ok = {**RUN_FAIL, "exit": 0, "stdout": "3 passed\n", "stderr": "warn a\nUserWarning: tight_layout"}
    line = _record_line(I("run", {"path": "t.py"}), E(True, ok))
    assert line.endswith("-> ok: ran test_chat_handler.py, exit 0. stdout: 3 passed (stderr ends: UserWarning: tight_layout)")
    assert "not shown" not in line
    empty = _record_line(I("run", {"path": "t.py"}), E(True, {**ok, "stdout": "", "stderr": ""}))
    assert empty.endswith("exit 0. no stdout")
