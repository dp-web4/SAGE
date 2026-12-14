"""pytest's report of a run is said beside its exit code, never in place of it (dp 2026-12-14; Nova on #989).

cbp-being, 2026-12-14: scratch/test_bcelw_logits.py ends `pytest.main([__file__, "-v"])` with the result thrown
away, so every run exits 0. The reflect record read "ok: ran test_bcelw_logits.py, exit 0 ... stdout ends:
1 failed, 19 passed". Over 350 beats whose last run printed pytest's "N failed", 156 recorded a pass.

Nova's controls: the witnessed outcome stays the process result; a program that prints a pytest footer as data
gets no test verdict; a cause is named only from the script's own source.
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


BARE_MAIN = '''import pytest

def test_ok():
    assert 1 == 1

def test_bad():
    assert 1 == 2

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
'''
KEPT_NOT_EXITED = BARE_MAIN.replace('    pytest.main([__file__, "-v"])',
                                    '    rc = pytest.main([__file__, "-v"])\n    print("pytest returned", int(rc))')
EXITED = "import sys\n" + BARE_MAIN.replace('    pytest.main([__file__, "-v"])',
                                            '    sys.exit(pytest.main([__file__, "-v"]))')
ALL_PASS = BARE_MAIN.replace("assert 1 == 2", "assert 2 == 2")
# a pytest run in a child process, then more work after it: the exit is the parent's, and its source holds
# no pytest.main, so no cause can be named
SUBPROCESS_THEN_WORK = '''import subprocess, sys
subprocess.run([sys.executable, "-m", "pytest", "inner_test.py"])
print("then the real task ran and finished")
'''
INNER = "def test_inner_bad():\n    assert 0\n"
# Nova's counterexample: a successful program that prints an old pytest failure report as data
OLD_REPORT = ("=========================== short test summary info ============================\n"
              "FAILED test_old.py::test_x - AssertionError\n"
              "============================== 1 failed in 0.10s ===============================\n")
PRINTS_A_LOG = 'print(open("old_run.log").read())\nprint("archived 1 log")\n'
PRINTS_A_LITERAL = "REPORT = " + repr(OLD_REPORT) + "\nprint(REPORT)\nprint('that was last week')\n"


def _real(source, name, extra=None):
    """Run a script with the host python, CI=1 as the run box sets it (#982). (rc, stdout, stderr)."""
    d = tempfile.mkdtemp(prefix="pytest-verdict-")
    open(os.path.join(d, name), "w").write(source)
    for n, body in (extra or {}).items():
        open(os.path.join(d, n), "w").write(body)
    r = subprocess.run([sys.executable, name], cwd=d, capture_output=True, text=True, env={**os.environ, "CI": "1"})
    return r.returncode, r.stdout, r.stderr


# ---- which output is this run's pytest report ----

@pytest.mark.parametrize("source,name,extra", [
    (PRINTS_A_LOG, "archive.py", {"old_run.log": OLD_REPORT}),
    (PRINTS_A_LITERAL, "notes.py", None),
])
def test_a_program_printing_an_old_pytest_report_as_data_gets_no_test_verdict(source, name, extra):
    rc, out, err = _real(source, name, extra)
    assert rc == 0 and "1 failed in 0.10s" in out                    # the footer IS in its output
    assert V.run_report(rc, out, err, source, name) == {}
    from sage.gateway.heartbeat import _record_line
    res = {"script": name, "files": [name], "exit": rc, "stdout": out, "stderr": err}
    assert "-> ok: ran " + name + ", exit 0." in _record_line(I("run", {"path": name}), E(True, res))


def test_a_bare_pytest_main_exits_0_and_its_report_and_cause_are_both_said():
    rc, out, err = _real(BARE_MAIN, "test_bare.py")
    assert rc == 0, err                                               # the exit code the being was given
    rep = V.run_report(rc, out, err, BARE_MAIN, "test_bare.py")
    assert rep["summary"] == "1 failed, 1 passed" and rep["tests_passed"] is False
    assert rep["failing"] == ["test_bare.py::test_bad"]
    assert rep["why_exit_0"].startswith("line 10 of test_bare.py calls pytest.main(...) as a statement")
    assert "line 1 of test_bare.py imports or invokes pytest" in rep["evidence"]
    said = V.report_sentence(rep)
    assert said.startswith("pytest's report in this run's output: 1 failed, 1 passed, so the tests did NOT pass.")
    assert "Why the exit code is 0: line 10 of test_bare.py" in said


def test_a_kept_result_that_no_exit_call_gets_is_named_with_its_name():
    rc, out, err = _real(KEPT_NOT_EXITED, "test_kept.py")
    assert rc == 0
    rep = V.run_report(rc, out, err, KEPT_NOT_EXITED, "test_kept.py")
    assert rep["why_exit_0"].startswith("line 10 of test_kept.py keeps pytest.main(...)'s result in `rc`")


def test_a_result_passed_to_sys_exit_exits_non_zero_and_nothing_changes():
    rc, out, err = _real(EXITED, "test_exited.py")
    assert rc == 1
    assert V.run_report(rc, out, err, EXITED, "test_exited.py") == {}
    assert V.discarded_main(EXITED, "test_exited.py") == ""            # and its source claims no cause
    kept_then_exited = "import sys, pytest\nrc = pytest.main([])\nprint(rc)\nsys.exit(rc)\n"
    assert V.discarded_main(kept_then_exited, "k.py") == ""
    from sage.gateway.heartbeat import _record_line
    res = {"script": "test_exited.py", "files": ["test_exited.py"], "exit": rc, "stdout": out, "stderr": err}
    line = _record_line(I("run", {"path": "test_exited.py"}), E(True, res))
    assert "the script FAILED (exit 1)" in line and "pytest's report" not in line


def test_all_passed_is_ok():
    rc, out, err = _real(ALL_PASS, "test_green.py")
    rep = V.run_report(rc, out, err, ALL_PASS, "test_green.py")
    assert rc == 0 and rep["tests_passed"] is True and V.report_sentence(rep) == ""
    from sage.gateway.heartbeat import _record_line
    res = {"script": "test_green.py", "files": ["test_green.py"], "exit": 0, "stdout": out, "stderr": err,
           "test_report": rep}
    assert "-> ok: ran test_green.py, exit 0." in _record_line(I("run", {"path": "test_green.py"}), E(True, res))


def test_a_child_pytest_run_then_more_work_reports_the_tests_and_names_no_cause():
    rc, out, err = _real(SUBPROCESS_THEN_WORK, "drive.py", {"inner_test.py": INNER})
    assert rc == 0 and "then the real task ran" in out
    rep = V.run_report(rc, out, err, SUBPROCESS_THEN_WORK, "drive.py")
    assert rep["tests_passed"] is False and rep["why_exit_0"] == ""
    assert "line 2 of drive.py imports or invokes pytest" in rep["evidence"]
    said = V.report_sentence(rep)
    assert "The output alone does not say why the exit code is 0: if the script calls pytest.main" in said
    assert "Why the exit code is 0" not in said


def test_collection_errors_and_no_tests_are_not_a_pass_and_the_last_summary_decides():
    src = "import pytest\n"
    coll = ("ERROR test_imports.py - ModuleNotFoundError: No module named 'torchh'\n"
            "=============================== 1 error in 0.20s ===============================\n")
    rep = V.run_report(0, coll, "", src, "t.py")
    assert rep["tests_passed"] is False and rep["failing"] == ["test_imports.py"]
    assert V.run_report(0, "===== no tests ran in 0.01s =====\n", "", src, "t.py")["tests_passed"] is False
    two = "===== 2 failed in 0.1s =====\n===== 5 passed in 0.1s =====\n"
    assert V.run_report(0, two, "", src, "t.py")["tests_passed"] is True
    many = "".join(f"FAILED t.py::test_{i} - ValueError: x\n" for i in range(11)) + "== 11 failed in 1s ==\n"
    said = V.report_sentence(V.run_report(0, many, "", src, "t.py"))
    assert "t.py::test_7, and 3 more." in said and "t.py::test_8" not in said


def test_what_counts_as_running_pytest():
    assert V.runs_pytest("x = 1\nfrom pytest import main\n") == 2
    assert V.runs_pytest("import os\nos.system('python -m pytest -q')\n") == 2
    assert V.runs_pytest("cd x && pytest -q\n") == 1                   # not Python: a command word
    for no in ("print('see pytest.ini')\n", "LOG = 'pytest_run.log'\n", "# pytest\nprint(1)\n",
               "print('rootdir: /x, plugins: pytest-8.0')\n"):
        assert V.runs_pytest(no) == 0, no


def test_the_record_line_puts_both_facts_first():
    from sage.gateway.heartbeat import _record_line
    rep = {"evidence": "e", "summary": "1 failed, 19 passed", "tests_passed": False,
           "failing": ["test_x.py::test_bad"], "why_exit_0": "line 9 of test_x.py calls pytest.main(...) as a statement"}
    res = {"script": "test_x.py", "files": ["test_x.py"], "exit": 0, "stderr": "",
           "stdout": "collected 20 items\n===== 1 failed, 19 passed in 0.1s =====\n", "test_report": rep}
    line = _record_line(I("run", {"path": "scratch/test_x.py"}), E(True, res))
    assert ("-> ran test_x.py, exit 0: the process succeeded. pytest's report in this run's output: "
            "1 failed, 19 passed, so the tests did NOT pass. Failing: test_x.py::test_bad.") in line
    assert "Why the exit code is 0: line 9 of test_x.py" in line
    assert "stdout: collected 20 items" in line and "-> ok" not in line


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


def _box_run(tmp_path, name, source):
    from sage.gateway import being_gate_client as B
    from sage.gateway.being_gate_client import BeingIntent
    if B.run_sandbox_kind() is None:
        pytest.skip("no run sandbox here")
    home = tmp_path.resolve() / "inst"; (home / "scratch").mkdir(parents=True)
    (home / "scratch" / name).write_text(source)
    calls: list = []
    r = _dispatcher(home, calls)._do_run(BeingIntent("run", {"path": f"scratch/{name}"}))
    assert r.ok, r.error
    outcome = [a for n, a in calls if n == "hestia_record_outcome"]
    return r, outcome[-1]


def test_the_run_verb_says_both_facts_and_witnesses_only_the_process(tmp_path):
    r, outcome = _box_run(tmp_path, "test_bare.py", BARE_MAIN)
    if "test session starts" not in r.result["stdout"]:
        pytest.skip("pytest is not importable inside this host's run box")
    assert r.result["exit"] == 0
    assert outcome["success"] is True                                  # the process succeeded: witnessed as such
    assert r.result["headline"].startswith("Exit 0: the process succeeded. pytest's report in this run's "
                                           "output: 1 failed, 1 passed, so the tests did NOT pass.")
    assert list(r.result)[0] == "headline"                             # first, so compaction keeps it whole
    assert r.result["test_report"]["why_exit_0"].startswith("line 10 of test_bare.py")


def test_the_run_verb_gives_a_printed_old_report_no_verdict(tmp_path):
    r, outcome = _box_run(tmp_path, "notes.py", PRINTS_A_LITERAL)
    assert r.result["exit"] == 0 and "1 failed in 0.10s" in r.result["stdout"]
    assert outcome["success"] is True
    assert "headline" not in r.result and "test_report" not in r.result
