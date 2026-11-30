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
