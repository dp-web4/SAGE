"""A pytest report in a run's output is said beside its exit code, labelled as read (dp 2026-12-14; Nova, #989).

cbp-being, 2026-12-14: scratch/test_bcelw_logits.py ends `pytest.main([__file__, "-v"])` with the result thrown
away, so every run exits 0. The reflect record read "ok: ran test_bcelw_logits.py, exit 0 ... stdout ends:
1 failed, 19 passed". Over 350 beats whose last run printed pytest's "N failed", 156 recorded a pass.

Nova's controls: the witnessed outcome stays the process result; output that only replays a pytest report gets
no report, an import or a printed command is not an invocation, and nothing ever says this run's tests failed.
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

NEVER = "did NOT pass"       # the old wording that stated a current-run test failure as a fact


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
ALIASED = BARE_MAIN.replace("import pytest", "import pytest as pt").replace("    pytest.main(", "    pt.main(")
FROM_MAIN = BARE_MAIN.replace("import pytest", "from pytest import main as run_tests").replace(
    "    pytest.main(", "    run_tests(")
KEPT_NOT_EXITED = BARE_MAIN.replace('    pytest.main([__file__, "-v"])',
                                    '    rc = pytest.main([__file__, "-v"])\n    print("pytest returned", int(rc))')
EXITED = "import sys\n" + BARE_MAIN.replace('    pytest.main([__file__, "-v"])',
                                            '    sys.exit(pytest.main([__file__, "-v"]))')
ALL_PASS = BARE_MAIN.replace("assert 1 == 2", "assert 2 == 2")
SUBPROCESS_THEN_WORK = '''import subprocess, sys
subprocess.run([sys.executable, "-m", "pytest", "inner_test.py"])
print("then the real task ran and finished")
'''
INNER = "def test_inner_bad():\n    assert 0\n"
FOOTER = ("=========================== short test summary info ============================\n"
          "FAILED test_old.py::test_x - AssertionError\n"
          "============================== 1 failed in 0.10s ===============================\n")
OLD_FULL = ("============================= test session starts ==============================\n"
            "platform linux -- Python 3.12.3, pytest-8.3.4, pluggy-1.5.0\n"
            "collected 1 item\n\ntest_old.py F                                                            [100%]\n\n"
            + FOOTER)


def _real(source, name, extra=None):
    """Run a script with the host python, CI=1 as the run box sets it (#982). (rc, stdout, stderr)."""
    d = tempfile.mkdtemp(prefix="pytest-verdict-")
    open(os.path.join(d, name), "w").write(source)
    for n, body in (extra or {}).items():
        open(os.path.join(d, n), "w").write(body)
    r = subprocess.run([sys.executable, name], cwd=d, capture_output=True, text=True, env={**os.environ, "CI": "1"})
    return r.returncode, r.stdout, r.stderr


def _record(name, rc, out, err, report=None):
    from sage.gateway.heartbeat import _record_line
    res = {"script": name, "files": [name], "exit": rc, "stdout": out, "stderr": err}
    if report:
        res["test_report"] = report
    return _record_line(I("run", {"path": name}), E(True, res))


# ---- output that replays a pytest report: no report (Nova's negative controls) ----

@pytest.mark.parametrize("label,source,name,extra", [
    ("cat of a log, footer only", 'print(open("old_run.log").read())\n', "archive.py", {"old_run.log": FOOTER}),
    ("literal footer", "REPORT = " + repr(FOOTER) + "\nprint(REPORT)\n", "notes.py", None),
    ("import pytest, cat of a log with a session header", 'import pytest\nprint(open("old_run.log").read())\n',
     "helpers.py", {"old_run.log": OLD_FULL}),
    ("import pytest, cat of a log, footer only", 'import pytest\nprint(open("old_run.log").read())\n',
     "helpers.py", {"old_run.log": FOOTER}),
    ("import pytest, a printed pytest command, then a literal report with a header",
     'import pytest\nprint("run it with: pytest -q")\nprint(' + repr(OLD_FULL) + ")\n", "howto.py", None),
    ("a pytest command string that is never run", 'CMD = "python -m pytest -q"\nprint(CMD)\nprint('
     + repr(OLD_FULL) + ")\n", "doc.py", None),
])
def test_output_that_replays_a_pytest_report_gets_no_report(label, source, name, extra):
    rc, out, err = _real(source, name, extra)
    assert rc == 0 and "1 failed in 0.10s" in out, label            # the footer IS in its output
    assert V.run_report(rc, out, err, source, name) == {}, label
    line = _record(name, rc, out, err)
    assert f"-> ok: ran {name}, exit 0." in line and NEVER not in line, label


def test_an_invocation_in_a_branch_that_never_runs_is_read_but_labelled_and_states_no_failure():
    source = "import pytest\nif False:\n    pytest.main([])\nprint(" + repr(OLD_FULL) + ")\n"
    rc, out, err = _real(source, "dead.py")
    rep = V.run_report(rc, out, err, source, "dead.py")
    assert rep["verified"] is False and "Not verified as tests this run executed" in rep["evidence"]
    said = V.report_sentence(rep)
    assert "not verified as tests this run executed" in said and NEVER not in said


# ---- a real invocation: the report, labelled, beside the exit code ----

@pytest.mark.parametrize("source,name", [(BARE_MAIN, "test_bare.py"), (ALIASED, "test_alias.py"),
                                         (FROM_MAIN, "test_from.py")])
def test_a_discarded_pytest_main_exits_0_and_its_report_and_cause_are_said(source, name):
    rc, out, err = _real(source, name)
    assert rc == 0, err                                               # the exit code the being was given
    rep = V.run_report(rc, out, err, source, name)
    assert rep["summary"] == "1 failed, 1 passed" and rep["report_says_passed"] is False
    assert rep["failing"] == [f"{name}::test_bad"] and rep["verified"] is False
    assert rep["why_exit_0"].startswith(f"line 10 of {name} calls pytest.main(...) as a statement")
    assert f"line 10 of {name} invokes pytest" in rep["evidence"]
    said = V.report_sentence(rep)
    assert said.startswith("The output carries a pytest report saying 1 failed, 1 passed, read from the output")
    assert f"Failing in that report: {name}::test_bad." in said and f"In the source, line 10 of {name}" in said
    assert NEVER not in said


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
    line = _record("test_exited.py", rc, out, err)
    assert "the script FAILED (exit 1)" in line and "pytest report" not in line


def test_all_passed_is_ok():
    rc, out, err = _real(ALL_PASS, "test_green.py")
    rep = V.run_report(rc, out, err, ALL_PASS, "test_green.py")
    assert rc == 0 and rep["report_says_passed"] is True and V.report_sentence(rep) == ""
    assert "-> ok: ran test_green.py, exit 0." in _record("test_green.py", 0, out, err, rep)


def test_a_child_pytest_run_then_more_work_is_reported_with_no_cause():
    rc, out, err = _real(SUBPROCESS_THEN_WORK, "drive.py", {"inner_test.py": INNER})
    assert rc == 0 and "then the real task ran" in out
    rep = V.run_report(rc, out, err, SUBPROCESS_THEN_WORK, "drive.py")
    assert rep["report_says_passed"] is False and rep["why_exit_0"] == ""
    assert "line 2 of drive.py invokes pytest" in rep["evidence"]
    said = V.report_sentence(rep)
    assert "If that report is this run's, pass pytest's result to sys.exit" in said and "In the source" not in said


def test_the_session_block_decides_what_is_read():
    src = "import pytest\npytest.main([])\n"
    head = "============================= test session starts ==============================\n"
    coll = head + ("ERROR test_imports.py - ModuleNotFoundError: No module named 'torchh'\n"
                   "=============================== 1 error in 0.20s ===============================\n")
    rep = V.run_report(0, coll, "", src, "t.py")
    assert rep["report_says_passed"] is False and rep["failing"] == ["test_imports.py"]
    assert V.run_report(0, head + "===== no tests ran in 0.01s =====\n", "", src, "t.py")["report_says_passed"] is False
    # a summary with no header before it, or a header after the last summary: no block
    assert V.run_report(0, "===== 2 failed in 0.1s =====\n", "", src, "t.py") == {}
    assert V.run_report(0, "===== 2 failed in 0.1s =====\n" + head, "", src, "t.py") == {}
    # a replayed old session BEFORE this run's: only the last session's block, and its names, are read
    two = OLD_FULL + head + "===== 5 passed in 0.1s =====\n"
    rep = V.run_report(0, two, "", src, "t.py")
    assert rep["report_says_passed"] is True and rep["failing"] == []
    many = head + "".join(f"FAILED t.py::test_{i} - ValueError: x\n" for i in range(11)) + "== 11 failed in 1s ==\n"
    said = V.report_sentence(V.run_report(0, many, "", src, "t.py"))
    assert "t.py::test_7, and 3 more." in said and "t.py::test_8" not in said


def test_what_counts_as_invoking_pytest():
    sp = "import subprocess, sys, os\n"
    yes = {"import pytest\npytest.main([])\n": 2, "import pytest as pt\nx = 1\npt.main(['-q'])\n": 3,
           "from pytest import main\nmain([])\n": 2,
           # the program position (Nova on #989): pytest itself, or an interpreter with -m pytest
           sp + "subprocess.run(['pytest', 'x.py'])\n": 2,
           sp + "subprocess.run(['/usr/local/bin/py.test'])\n": 2,
           sp + "subprocess.run([sys.executable, '-m', 'pytest', 'x.py'])\n": 2,
           sp + "subprocess.run([sys.executable, '-u', '-B', '-m', 'pytest'])\n": 2,
           sp + "subprocess.check_call(['python3.12', '-m', 'pytest'])\n": 2,
           sp + "subprocess.run('pytest -q x.py', shell=True)\n": 2,
           sp + "subprocess.Popen(args='cd t && python3 -m pytest -q', shell=True)\n": 2,
           sp + "os.system('python -m pytest -q')\n": 2, sp + "subprocess.run('pytest')\n": 2,
           "cd x && pytest -q\n": 1, "FOO=1 python -m pytest\n": 1, "ls && pytest\n": 1}
    for src, line in yes.items():
        assert V.invokes_pytest(src) == line, src
    no = ["import pytest\n", "import pytest\n@pytest.fixture\ndef f(): pass\n", "print('run pytest -q')\n",
          "CMD = 'pytest -q'\n", "import os as pytest\npytest.main = 1\n", "LOG = 'pytest_run.log'\n",
          "# pytest.main()\nprint(1)\n", "echo 'run pytest later'\n", "import unittest\nunittest.main()\n",
          # pytest as ANOTHER program's argument is not pytest running (Nova on #989)
          sp + "subprocess.run(['echo', 'pytest'])\n", sp + "subprocess.run(['echo', 'python -m pytest -q'])\n",
          sp + "subprocess.run(['cat', 'pytest'])\n", sp + "subprocess.run(['cat', 'pytest.log'])\n",
          sp + "subprocess.run(['grep', 'pytest', 'run.log'])\n", sp + "subprocess.run(['printf', '%s', 'pytest'])\n",
          sp + "subprocess.run(['ls', '.pytest_cache'])\n", sp + "subprocess.run(['env', 'pytest'])\n",
          sp + "subprocess.run(['echo', '-m', 'pytest'])\n",
          sp + "subprocess.run([sys.executable, '-c', 'import pytest'])\n",
          sp + "subprocess.run([sys.executable, 'pytest'])\n", sp + "subprocess.run(['python', '-m', 'pytest_cov'])\n",
          sp + "subprocess.run('pytest -q')\n",                     # no shell: the program is named "pytest -q"
          sp + "subprocess.run('echo pytest', shell=True)\n", sp + "os.system('echo pytest; grep pytest x')\n",
          sp + "os.system('echo \"python -m pytest\"')\n", sp + "subprocess.run(cmd)\n",
          sp + "subprocess.run([prog, '-m', 'pytest'])\n", sp + "print(subprocess.run)\n",
          # a command the source builds by an expression is unknown, so not an invocation (conservative)
          sp + "subprocess.run(sys.executable + ' -m pytest x.py', shell=True)\n",
          "echo pytest\n", "grep -r pytest .\n", "cat pytest.log\n", "printf '%s\\n' pytest\n", "ls pytest_cache\n"]
    for src in no:
        assert V.invokes_pytest(src) == 0, src


# Nova on #989 at eed7d3b: a spawn whose program is not pytest, beside an archived full session report
@pytest.mark.parametrize("call", ['subprocess.run(["echo", "pytest"])',
                                  'subprocess.run(["echo", "python -m pytest -q"])',
                                  'subprocess.run(["cat", "pytest"], stderr=subprocess.DEVNULL)',
                                  'subprocess.run("echo pytest", shell=True)'])
def test_a_spawn_of_another_program_naming_pytest_beside_an_old_report_gets_no_report(call):
    source = f"import subprocess, sys\n{call}\nprint({OLD_FULL!r})\n"
    rc, out, err = _real(source, "spawn.py")
    assert rc == 0 and "test session starts" in out and "1 failed in 0.10s" in out
    assert V.run_report(rc, out, err, source, "spawn.py") == {}
    line = _record("spawn.py", rc, out, err)
    assert "-> ok: ran spawn.py, exit 0." in line and NEVER not in line


# ...and the positive controls: pytest in the program position, as argv and as a shell command
@pytest.mark.parametrize("call", ['subprocess.run(["pytest", "inner_test.py"])',
                                  'subprocess.run([sys.executable, "-m", "pytest", "inner_test.py"])',
                                  'subprocess.run("python3 -m pytest inner_test.py", shell=True)'])
def test_a_spawn_whose_program_is_pytest_is_read_labelled(call):
    source = f"import subprocess, sys\n{call}\nprint('then other work')\n"
    rc, out, err = _real(source, "spawn.py", {"inner_test.py": INNER})
    assert rc == 0 and "test session starts" in out, (out, err)
    rep = V.run_report(rc, out, err, source, "spawn.py")
    assert rep["verified"] is False and rep["report_says_passed"] is False
    assert rep["failing"] == ["inner_test.py::test_inner_bad"] and rep["why_exit_0"] == ""
    assert "line 2 of spawn.py invokes pytest" in rep["evidence"]
    assert "not verified as tests this run executed" in V.report_sentence(rep)


def test_the_record_line_puts_both_facts_first():
    rep = {"verified": False, "evidence": "e", "summary": "1 failed, 19 passed", "report_says_passed": False,
           "failing": ["test_x.py::test_bad"],
           "why_exit_0": "line 9 of test_x.py calls pytest.main(...) as a statement, so pytest's result does not "
                         "reach the script's exit code"}
    out = "collected 20 items\n===== 1 failed, 19 passed in 0.1s =====\n"
    line = _record("test_x.py", 0, out, "", rep)
    assert ("-> ran test_x.py, exit 0: the process succeeded. The output carries a pytest report saying "
            "1 failed, 19 passed, read from the output") in line
    assert "In the source, line 9 of test_x.py" in line
    assert "stdout: collected 20 items" in line and "-> ok" not in line and NEVER not in line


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
    assert r.result["headline"].startswith("Exit 0: the process succeeded. The output carries a pytest report "
                                           "saying 1 failed, 1 passed, read from the output")
    assert list(r.result)[0] == "headline"                             # first, so compaction keeps it whole
    assert r.result["test_report"]["verified"] is False
    assert r.result["test_report"]["why_exit_0"].startswith("line 10 of test_bare.py")


def test_the_run_verb_gives_an_imported_pytest_printing_an_old_report_nothing(tmp_path):
    source = 'import pytest\nprint(' + repr(OLD_FULL) + ")\n"
    r, outcome = _box_run(tmp_path, "notes.py", source)
    assert r.result["exit"] == 0 and "1 failed in 0.10s" in r.result["stdout"]
    assert outcome["success"] is True
    assert "headline" not in r.result and "test_report" not in r.result
