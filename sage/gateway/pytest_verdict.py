"""A pytest report in a run's output, said beside the run's exit code and labelled as what it is.

AN EXIT CODE IS THE PROCESS'S, NOT ITS TESTS' (dp, 2026-12-14: "it needs to see the full results not just
exit code"). A test file that ends `pytest.main([__file__, "-v"])` without `sys.exit(...)` exits 0 whatever
its tests do. On cbp-being, of 350 beats whose last run printed pytest's "N failed" line, 156 recorded that
run as a pass when it exited 0 (wake-log census, 2026-12-14): the receipt led with "ok: ran test_x.py, exit 0"
and the counts sat at the end of a cut stdout tail.

TWO FACTS, AND ONE OF THEM IS ONLY READ (Nova's reviews of #989). The process result (the exit code) is what
the run verb witnesses, and it is not changed here. A pytest report is a second fact, and it is read from the
output: nothing here observes pytest executing, so the report is never stated as "this run's tests failed".
It is said as what the output reports, with that boundary named. Two gates decide whether it is read at all:

* the output holds pytest's own session block: a "test session starts" header, then the summary line after
  it in the same stream (the block from the last header to the last summary after it);
* the script's source contains a pytest INVOCATION: a `pytest.main(...)` call (through any name the pytest
  module or its `main` was imported as), or a subprocess / os.system call whose arguments run pytest. An
  import alone is not one, and neither is a string that only mentions a pytest command (printed, documented).

A program that prints an archived pytest report gets nothing, unless it also invokes pytest; and even then
the report stays labelled as read, not verified. A branch that never runs is not detectable statically,
which is the reason for that label, not a reason to drop it.

A CAUSE IS SAID ONLY FROM THE SOURCE. When the script calls `pytest.main(...)` as a bare statement, or keeps
its result in a name no exit call is given, that line is named: a fact about the file. Otherwise the text
gives the check to make.

The alternative, running every `test_*.py` under `python -m pytest` so the exit code is right, changes what
the being's own script does. Verifying that pytest ran (a result file pytest writes during the run) would
change the sandboxed command the law judges and add a writable mount; that is a separate proposal.
"""
import ast
import re

#: pytest's final summary line: "==== 1 failed, 19 passed in 0.11s ====", "==== no tests ran in 0.01s ====",
#: "==== 1 error in 0.20s ====" (a collection error).
SUMMARY = re.compile(
    r"^=+ ((?:\d+ (?:failed|passed|errors?|skipped|xfailed|xpassed|warnings?|deselected|rerun)(?:, )?)+"
    r"|no tests ran)(?: in [\d.]+s)?(?: \([^)]*\))? =+\s*$", re.M)
HEADER = re.compile(r"^=+ test session starts =+\s*$", re.M)
_NOT_A_PASS = re.compile(r"\b\d+ (?:failed|errors?)\b|^no tests ran$")
#: short test summary ("FAILED t.py::test_a - ValueError: ...") and -v lines ("t.py::test_a FAILED [ 50%]")
_SHORT = re.compile(r"^(FAILED|ERROR) (\S+)(?: - .*)?$", re.M)
_VERBOSE = re.compile(r"^(\S+::\S+) (FAILED|ERROR)\b", re.M)
#: a command that runs pytest: "pytest ...", "python -m pytest ...", "py.test"
_PYTEST_CMD = re.compile(r"(?:^|[\s;&|(])(?:python3?\s+-m\s+)?(?:pytest|py\.test)(?=$|[\s;&|)])")
#: a shell line whose command (first word, or one after ; && || |) runs pytest
_SHELL_PYTEST = re.compile(r"(?:^|[;&|]\s*)(?:\w+=\S*\s+)*(?:python3?\s+-m\s+)?(?:pytest|py\.test)(?=$|\s)")
_SPAWN = {"run", "call", "check_call", "check_output", "Popen", "system", "popen", "getoutput",
          "getstatusoutput", "execv", "execvp", "execl", "execlp", "spawnv", "spawnvp"}
_EXITS = {"exit", "_exit", "SystemExit"}
NAMES_SHOWN = 8


def summary(*texts) -> str:
    """The last pytest summary line in these texts ('1 failed, 19 passed'), else ''. Later texts win."""
    found = ""
    for text in texts:
        hits = SUMMARY.findall(str(text or ""))
        if hits:
            found = hits[-1].rstrip(", ")
    return found


def session_block(*texts) -> tuple:
    """(block, summary) for the last pytest session in one stream: its last 'test session starts' header and
    the last summary line after it. ('', '') when no stream holds both, in that order. Later texts win."""
    found = ("", "")
    for text in texts:
        text = str(text or "")
        heads = list(HEADER.finditer(text))
        if not heads:
            continue
        block = text[heads[-1].start():]
        hits = SUMMARY.findall(block)
        if hits:
            found = (block, hits[-1].rstrip(", "))
    return found


def not_a_pass(line: str) -> bool:
    """True when a summary line reports a failure, an error, or that no tests ran."""
    return bool(line) and bool(_NOT_A_PASS.search(line))


def failing_tests(*texts) -> list:
    """The failing and erroring tests by node id, in the order pytest printed them, each once."""
    names: list = []
    for text in texts:
        text = str(text or "")
        for _kind, node in _SHORT.findall(text):
            if node not in names:
                names.append(node)
        for node, _kind in _VERBOSE.findall(text):
            if node not in names:
                names.append(node)
    return names


def _parse(source: str):
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def _aliases(tree):
    """(names the pytest module is bound to, names pytest.main is bound to), from the file's imports."""
    mods, mains = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "pytest":
                    mods.add(a.asname or "pytest")
        elif isinstance(node, ast.ImportFrom) and node.module == "pytest":
            for a in node.names:
                if a.name == "main":
                    mains.add(a.asname or "main")
    return mods, mains


def _is_main_call(node, mods, mains) -> bool:
    f = node.func if isinstance(node, ast.Call) else None
    return ((isinstance(f, ast.Attribute) and f.attr == "main" and isinstance(f.value, ast.Name)
             and f.value.id in mods) or (isinstance(f, ast.Name) and f.id in mains))


def _runs_pytest_args(node) -> bool:
    """A spawn call (subprocess.*, os.system, ...) whose arguments run pytest."""
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
    if name not in _SPAWN:
        return False
    for arg in list(node.args) + [k.value for k in node.keywords]:
        strs = [n.value for n in ast.walk(arg) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        if any(s in ("pytest", "py.test") or _PYTEST_CMD.search(s) for s in strs):
            return True
    return False


def invokes_pytest(source: str) -> int:
    """The first line of the script that invokes pytest, else 0. Python: a pytest.main(...) call through
    any name it was imported as, or a spawn call whose arguments run pytest. An import alone, or a string
    that only names a pytest command, is not an invocation. Not Python: a shell command that runs pytest."""
    tree = _parse(source)
    if tree is None:
        for n, ln in enumerate(str(source or "").splitlines(), 1):
            if not ln.lstrip().startswith("#") and _SHELL_PYTEST.search(ln.strip()):
                return n
        return 0
    mods, mains = _aliases(tree)
    lines = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call)
             and (_is_main_call(n, mods, mains) or _runs_pytest_args(n))]
    return min(lines) if lines else 0


def _is_exit_call(node) -> bool:
    f = node.func if isinstance(node, ast.Call) else None
    return (isinstance(f, ast.Attribute) and f.attr in _EXITS) or (isinstance(f, ast.Name) and f.id in _EXITS)


def discarded_main(source: str, name: str) -> str:
    """Where the script's own source keeps pytest.main()'s result out of its exit code, named by line; else ''.
    Only two shapes are claimed: the call's value is thrown away (a bare statement), or it is kept in a name
    that no exit call (sys.exit, exit, os._exit, SystemExit) is ever given."""
    tree = _parse(source)
    if tree is None:
        return ""
    mods, mains = _aliases(tree)
    parent = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node
    exit_names = set()
    for node in ast.walk(tree):
        if _is_exit_call(node):
            for arg in list(node.args) + [k.value for k in node.keywords]:
                exit_names |= {n.id for n in ast.walk(arg) if isinstance(n, ast.Name)}
    calls = sorted((n for n in ast.walk(tree) if isinstance(n, ast.Call) and _is_main_call(n, mods, mains)),
                   key=lambda n: n.lineno)
    for node in calls:
        up = parent.get(node)
        if isinstance(up, ast.Expr):
            return (f"line {node.lineno} of {name} calls pytest.main(...) as a statement, so pytest's result "
                    f"does not reach the script's exit code")
        if (isinstance(up, ast.Assign) and len(up.targets) == 1 and isinstance(up.targets[0], ast.Name)
                and up.targets[0].id not in exit_names):
            t = up.targets[0].id
            return (f"line {node.lineno} of {name} keeps pytest.main(...)'s result in `{t}`, and no exit call "
                    f"in the file is given `{t}`, so pytest's result does not reach the script's exit code")
    return ""


def run_report(rc, stdout, stderr="", source="", name="") -> dict:
    """The pytest report an exit-0 run's output carries, when the output holds a pytest session block and the
    script invokes pytest; else {}. Keys: verified (always False: read from output, not observed), evidence,
    summary, report_says_passed, failing, why_exit_0 ('' when the source shows no cause)."""
    if rc != 0:
        return {}
    block, line = session_block(stdout, stderr)
    at = invokes_pytest(source) if line else 0
    if not at:
        return {}
    return {"verified": False,
            "evidence": (f"read from this run's output: a pytest 'test session starts' header and the summary "
                         f"line after it; line {at} of {name} invokes pytest. Not verified as tests this run "
                         f"executed. The process result is the exit code, a separate fact"),
            "summary": line, "report_says_passed": not not_a_pass(line), "failing": failing_tests(block),
            "why_exit_0": discarded_main(source, name)}


def report_sentence(report) -> str:
    """The being-facing sentence for a report that does not say passed, else ''. What the output reports,
    labelled as read; a cause only from the source, otherwise the check to make."""
    if not isinstance(report, dict) or report.get("report_says_passed", True) or not report.get("summary"):
        return ""
    names = [str(n) for n in report.get("failing") or []]
    shown = ", ".join(names[:NAMES_SHOWN])
    more = f", and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
    which = f" Failing in that report: {shown}{more}." if names else ""
    why = report.get("why_exit_0") or ""
    cause = (f" In the source, {why}." if why else
             " If that report is this run's, pass pytest's result to sys.exit so the exit code carries it.")
    return (f"The output carries a pytest report saying {report['summary']}, read from the output (a session"
            f" header, then that summary), not verified as tests this run executed.{which}{cause}")
