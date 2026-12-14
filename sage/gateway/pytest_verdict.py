"""A run's test verdict, read from pytest's own report rather than the script's exit code.

AN EXIT CODE IS THE SCRIPT'S, NOT ITS TESTS' (dp, 2026-12-14: "it needs to see the full results not just
exit code"). A test file that ends `pytest.main([__file__, "-v"])` without `sys.exit(...)` exits 0 whatever
its tests do. On cbp-being, of 350 beats whose last run printed pytest's "N failed" line, 156 recorded that
run as a pass when it exited 0 (wake-log census, 2026-12-14). The run's receipt led with "ok: ran
test_x.py, exit 0", and the summary "1 failed, 19 passed" sat at the end of a cut stdout tail.

So when a run's output carries pytest's summary line and that line reports a failure, an error, or no tests
at all, the run is not a pass, and the receipt says so first: the counts, the failing tests by name, and why
the exit code said 0. Only what pytest printed is used; nothing is inferred from a script's source.

The alternative, running every `test_*.py` under `python -m pytest` so the exit code is right, changes what
the being's own script does (its `if __name__ == "__main__"` block, its argv, its prints outside tests). This
reads the report the script already prints, and leaves the run as the being wrote it.
"""
import re

#: pytest's final summary line: "==== 1 failed, 19 passed in 0.11s ====", "==== no tests ran in 0.01s ====",
#: "==== 1 error in 0.20s ====" (a collection error). The run's LAST such line is its result.
SUMMARY = re.compile(
    r"^=+ ((?:\d+ (?:failed|passed|errors?|skipped|xfailed|xpassed|warnings?|deselected|rerun)(?:, )?)+"
    r"|no tests ran)(?: in [\d.]+s)?(?: \([^)]*\))? =+\s*$", re.M)
_NOT_A_PASS = re.compile(r"\b\d+ (?:failed|errors?)\b|^no tests ran$")
#: short test summary ("FAILED t.py::test_a - ValueError: ...") and -v lines ("t.py::test_a FAILED [ 50%]")
_SHORT = re.compile(r"^(FAILED|ERROR) (\S+)(?: - .*)?$", re.M)
_VERBOSE = re.compile(r"^(\S+::\S+) (FAILED|ERROR)\b", re.M)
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


def exit0_verdict(rc, stdout, stderr="") -> str:
    """For a run that exited 0 while pytest reported it not passing: the verdict sentence. Else ''."""
    if rc != 0:
        return ""
    line = summary(stdout, stderr)
    if not not_a_pass(line):
        return ""
    names = failing_tests(stdout, stderr)
    shown = ", ".join(names[:NAMES_SHOWN])
    more = f", and {len(names) - NAMES_SHOWN} more" if len(names) > NAMES_SHOWN else ""
    which = f" Failing: {shown}{more}." if names else ""
    return (f"FAILED: pytest reported {line}, so this run is not a pass.{which} The script exited 0 only "
            f"because pytest's result was not passed to sys.exit (a bare `pytest.main(...)` call), so exit 0 "
            f"says the script ended, not that its tests passed.")
