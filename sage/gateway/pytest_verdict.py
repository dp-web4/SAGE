"""A run's pytest report, kept apart from the run's process result.

AN EXIT CODE IS THE PROCESS'S, NOT ITS TESTS' (dp, 2026-12-14: "it needs to see the full results not just
exit code"). A test file that ends `pytest.main([__file__, "-v"])` without `sys.exit(...)` exits 0 whatever
its tests do. On cbp-being, of 350 beats whose last run printed pytest's "N failed" line, 156 recorded that
run as a pass when it exited 0 (wake-log census, 2026-12-14): the receipt led with "ok: ran test_x.py, exit 0"
and the counts sat at the end of a cut stdout tail.

TWO FACTS, NOT ONE (Nova's review of #989). The process result (the exit code) is what the run verb witnesses,
and it is not changed here. pytest's report is a second fact, read from the run's own output, and it is said
beside the exit code, never in place of it. It is read as THIS run's report only when the script the run
staged imports or invokes pytest (static evidence from its source, the line named). A program that prints a
pytest footer as data (a log it cats, a string it holds) gets no test verdict: its stdout already shows the
text, and calling it a result would repeat data as a fact.

A CAUSE IS SAID ONLY WITH EVIDENCE BEYOND THE OUTPUT. When the script's own source calls `pytest.main(...)`
and throws its value away (or keeps it in a name no `sys.exit` is given), that line is named. Otherwise the
receipt says what to check, not why.

The alternative, running every `test_*.py` under `python -m pytest` so the exit code is right, changes what
the being's own script does (its `__main__` block, its argv, its prints outside tests).
"""
import ast
import re

#: pytest's final summary line: "==== 1 failed, 19 passed in 0.11s ====", "==== no tests ran in 0.01s ====",
#: "==== 1 error in 0.20s ====" (a collection error). The output's LAST such line is the report.
SUMMARY = re.compile(
    r"^=+ ((?:\d+ (?:failed|passed|errors?|skipped|xfailed|xpassed|warnings?|deselected|rerun)(?:, )?)+"
    r"|no tests ran)(?: in [\d.]+s)?(?: \([^)]*\))? =+\s*$", re.M)
_NOT_A_PASS = re.compile(r"\b\d+ (?:failed|errors?)\b|^no tests ran$")
#: short test summary ("FAILED t.py::test_a - ValueError: ...") and -v lines ("t.py::test_a FAILED [ 50%]")
_SHORT = re.compile(r"^(FAILED|ERROR) (\S+)(?: - .*)?$", re.M)
_VERBOSE = re.compile(r"^(\S+::\S+) (FAILED|ERROR)\b", re.M)
#: a shell or argv word that runs pytest: "pytest ...", "python -m pytest ...", "py.test"
_PYTEST_WORD = re.compile(r"(?:^|[\s;&|(\"'])(?:python3?\s+-m\s+)?(?:pytest|py\.test)(?=$|[\s;&|)\"'])")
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


def runs_pytest(source: str) -> int:
    """The first line of the script that imports or invokes pytest, else 0. Python: an `import pytest`
    (or from it), or a string that runs pytest (a subprocess argv). Anything else: a pytest command word."""
    tree = _parse(source)
    if tree is None:
        for n, ln in enumerate(str(source or "").splitlines(), 1):
            if not ln.lstrip().startswith("#") and _PYTEST_WORD.search(ln):
                return n
        return 0
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == "pytest" or a.name.startswith("pytest.") for a in node.names):
            lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "pytest":
            lines.append(node.lineno)
        elif (isinstance(node, ast.Constant) and isinstance(node.value, str)
              and (node.value in ("pytest", "py.test") or _PYTEST_WORD.search(node.value))):
            lines.append(node.lineno)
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
    parent = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node
    exit_names = set()
    for node in ast.walk(tree):
        if _is_exit_call(node):
            for arg in list(node.args) + [k.value for k in node.keywords]:
                exit_names |= {n.id for n in ast.walk(arg) if isinstance(n, ast.Name)}
    for node in sorted((n for n in ast.walk(tree) if isinstance(n, ast.Call)), key=lambda n: n.lineno):
        f = node.func
        if not (isinstance(f, ast.Attribute) and f.attr == "main"
                and isinstance(f.value, ast.Name) and f.value.id == "pytest"):
            continue
        up = parent.get(node)
        if isinstance(up, ast.Expr):
            return (f"line {node.lineno} of {name} calls pytest.main(...) as a statement, so its result is "
                    f"thrown away and the script's exit code does not carry it")
        if (isinstance(up, ast.Assign) and len(up.targets) == 1 and isinstance(up.targets[0], ast.Name)
                and up.targets[0].id not in exit_names):
            t = up.targets[0].id
            return (f"line {node.lineno} of {name} keeps pytest.main(...)'s result in `{t}`, and no exit call "
                    f"in the file is given `{t}`, so the script's exit code does not carry it")
    return ""


def run_report(rc, stdout, stderr="", source="", name="") -> dict:
    """pytest's report of this run, for a run that exited 0 and whose script imports or invokes pytest; else {}.
    Keys: evidence (where each fact comes from), summary, tests_passed, failing, why_exit_0 ('' when unknown)."""
    if rc != 0:
        return {}
    line = summary(stdout, stderr)
    at = runs_pytest(source) if line else 0
    if not at:
        return {}
    names = failing_tests(stdout, stderr)
    return {"evidence": (f"pytest's last summary line in this run's output; line {at} of {name} imports or "
                         f"invokes pytest. The process result is the exit code, a separate fact"),
            "summary": line, "tests_passed": not not_a_pass(line), "failing": names,
            "why_exit_0": discarded_main(source, name)}


def report_sentence(report) -> str:
    """The being-facing sentence for a report whose tests did not pass, else ''. Facts first, cause only
    when the report holds one from the script's source, otherwise the check to make."""
    if not isinstance(report, dict) or report.get("tests_passed", True) or not report.get("summary"):
        return ""
    names = [str(n) for n in report.get("failing") or []]
    shown = ", ".join(names[:NAMES_SHOWN])
    more = f", and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
    which = f" Failing: {shown}{more}." if names else ""
    why = report.get("why_exit_0") or ""
    cause = (f" Why the exit code is 0: {why}." if why else
             " The output alone does not say why the exit code is 0: if the script calls pytest.main, pass its"
             " result to sys.exit so the exit code carries the tests' result.")
    return (f"pytest's report in this run's output: {report['summary']}, so the tests did NOT pass."
            f"{which}{cause}")
