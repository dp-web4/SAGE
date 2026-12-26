"""A run whose script exits non-zero reaches the reflect turn as FAILED, not "ok"."""
import pytest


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


# cbp-being 2026-12-11 16:49Z, scratch/test_bceloss.py: pytest.main() without sys.exit, so exit 0 over
# 6 failures; pytest's short summary cut every message to "RuntimeError: all ..." before the tail kept it.
def _failure(name, *e_lines):
    return (f"________________________________ {name} ________________________________\n\n"
            "    def test():\n>       loss = F.binary_cross_entropy(logits, targets)\n\n"
            + "".join(f"E       {ln}\n" for ln in e_lines)
            + "\n/tmp/.local/lib/python3.12/site-packages/torch/nn/functional.py:3569: RuntimeError\n")


RANGE = "RuntimeError: all elements of input should be between 0 and 1"
SIZE = ("ValueError: Using a target size (torch.Size([1, 0])) that is different to the input size "
        "(torch.Size([0, 1])) is deprecated. Please ensure they have the same size.")
NAMES = ["1d_targets_accepted", "2d_targets_accepted", "1d_targets_raises_error",
         "edge_case_empty_batch", "edge_case_all_zeros", "edge_case_all_ones"]
PYTEST_EXIT0 = {
    "script": "test_bceloss.py", "files": ["test_bceloss.py"], "exit": 0, "stderr": "",
    "stdout": ("============================= test session starts ==============================\n"
               "collecting ... collected 9 items\n\n"
               + "".join(f"test_bceloss.py::test_bceloss_{n} FAILED\n" for n in NAMES)
               + "\n=================================== FAILURES ===================================\n"
               + "".join(_failure(n, SIZE if "empty" in n else RANGE) for n in NAMES)
               + "=========================== short test summary info ============================\n"
               + "".join(f"FAILED test_bceloss.py::test_bceloss_{n} - "
                         + ("ValueError: Usin...\n" if "empty" in n else "RuntimeError: all ...\n") for n in NAMES)
               + "========================= 6 failed, 3 passed in 0.29s ==========================\n")}


def test_an_exit_0_pytest_runs_messages_ride_once_each_and_a_cut_one_says_so():
    from sage.gateway.heartbeat import _record_line
    line = _record_line(I("run", {"path": "scratch/test_bceloss.py"}), E(True, PYTEST_EXIT0))
    assert "6 failed, 3 passed" in line                               # the tail is unchanged
    assert len(SIZE) > 140 and len(RANGE) < 140
    assert (f"(pytest's error lines, first line of each failure: {RANGE}; "
            f"{SIZE[:140]} [… {len(SIZE) - 140} more chars])") in line
    assert "uncut" not in line
    assert line.count("all elements of input should be between 0 and 1") == 1


def test_pytest_errors_clause_bounds_and_absence():
    from sage.gateway.heartbeat import _pytest_errors_clause, _record_line
    # no E lines (a clean pytest run, a plain script): nothing added, the old line is byte-identical
    assert _pytest_errors_clause("3 passed\n") == ""
    ok = {**RUN_FAIL, "exit": 0, "stdout": "3 passed\n", "stderr": ""}
    assert _record_line(I("run", {"path": "t.py"}), E(True, ok)).endswith("exit 0. stdout: 3 passed")
    # a failure's continuation E lines are not counted as another failure
    two = "E       ValueError: first line\nE       second line of the same message\nE       KeyError: 'x'\n"
    assert _pytest_errors_clause(two) == \
        " (pytest's error lines, first line of each failure: ValueError: first line [… more lines])"
    # an untyped assert line is skipped; the typed line in the same block is taken
    assert _pytest_errors_clause("E       assert 0.5 > 1.0\nE       AssertionError: boom\n") == \
        " (pytest's error lines, first line of each failure: AssertionError: boom)"
    # more than three distinct messages: three shown, the rest counted
    many = "".join(f"E   RuntimeError: m{i}\n\nx.py:1: RuntimeError\n" for i in range(5))
    assert _pytest_errors_clause(many).endswith("RuntimeError: m1; RuntimeError: m2; and 2 other messages)")
    # stdout the run box cut: the clause says the lines come from the kept part
    cut = "E   RuntimeError: kept\n[… 21981 more bytes not shown. Print less, or print a summary …]\n"
    assert _pytest_errors_clause(cut) == (" (pytest's error lines, first line of each failure, from the part of stdout the run kept;"
                                          " other failures' messages may differ: RuntimeError: kept)")


@pytest.mark.parametrize("line", [
    "Failed: DID NOT RAISE <class 'ValueError'>",
    "Exception: plain",
    "_pytest.outcomes.Exit: stopping",
    "torch.cuda.OutOfMemoryError: no room",
    "KeyError: 'x'",
])
def test_a_typed_error_line_is_read_with_or_without_a_prefix(line):
    """Nova on #978: the pattern wanted a character before the suffix, so `Failed:` and `Exception:` were
    silently left in the middle of stdout."""
    from sage.gateway.heartbeat import _pytest_errors_clause
    assert _pytest_errors_clause(f"E       {line}\n") == \
        f" (pytest's error lines, first line of each failure: {line})"


def test_a_line_that_names_no_error_type_is_still_not_one():
    from sage.gateway.heartbeat import _pytest_errors_clause
    for ln in ("E       assert 1 == 2", "E        +  where 1 = f()", "E       note: Failed", "Exception: x", "E"):
        assert _pytest_errors_clause(ln + "\n") == "", ln


def test_the_budget_marks_a_message_only_when_it_is_over():
    from sage.gateway.heartbeat import PYTEST_ERROR_CHARS, _pytest_errors_clause
    at = "ValueError: " + "v" * (PYTEST_ERROR_CHARS - len("ValueError: "))
    assert _pytest_errors_clause(f"E   {at}\n").endswith(f": {at})")
    assert _pytest_errors_clause(f"E   {at}v\n").endswith(f": {at} [… 1 more chars])")
    # two messages alike up to the budget are two messages
    two = _pytest_errors_clause(f"E   {at}one\n\nE   {at}other\n")
    assert two.count("more chars]") == 2
