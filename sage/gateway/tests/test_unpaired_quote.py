"""An unpaired triple quote is reported where it is, not at the last quote in the file.

cbp-being, 2026-12-16: lines 132-133 of its script held the tail of an old docstring. Every receipt and
every run named line 327, whose docstring is complete, and it spent 90 minutes there."""
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway.hestia_dispatch import _unpaired_quote_headline  # noqa: E402
from sage.gateway.heartbeat import _PARSE_VERDICT  # noqa: E402
from sage.gateway.reference_f1a import _python_status  # noqa: E402
from sage.gateway.unpaired_quote import explain, locate  # noqa: E402

GOOD = 'def {0}():\n    """Do {0}."""\n    return 1\n\n\n'
#: The shape on disk: whole functions, the tail of an old one, whole functions.
LEFTOVER = (GOOD.format("one") + "    Each epoch processes all training data.\n    \"\"\"\n    total = 0\n\n\n"
            + GOOD.format("two") + GOOD.format("three"))


def _error(src):
    with pytest.raises(SyntaxError) as e:
        compile(src, "x.py", "exec")
    return e.value


def test_the_leftover_docstring_tail_is_named():
    err = _error(LEFTOVER)
    assert err.lineno == 17, "Python names the last docstring, which is complete"
    line, what = locate(LEFTOVER, err)
    assert line == 6 and "Each epoch processes all training data." in what, (line, what)


def test_the_lone_quote_left_after_that_line_is_removed():
    src = LEFTOVER.replace("    Each epoch processes all training data.\n", "")
    line, what = locate(src, _error(src))
    assert line == 6 and "from line 6 to line 11" in what, (line, what)


def test_a_docstring_that_was_never_closed():
    src = GOOD.format("one") + 'def two():\n    """Do two.\n    return 2\n\n\n' + GOOD.format("three")
    line, what = locate(src, _error(src))
    assert line == 7 and "does not close until line 12" in what, (line, what)


def test_when_nothing_above_is_wrong_the_line_is_not_blamed():
    src = GOOD.format("one") + 'x = """open\n'
    err = _error(src)
    assert locate(src, err) is None
    line, said = explain(src, err)
    assert line == err.lineno and "may be fine" in said and "fixed" not in said, said


def test_other_syntax_errors_read_as_before(tmp_path):
    p = tmp_path / "x.py"
    p.write_text("def f(:\n")
    s = _python_status(p)
    assert "SyntaxError at line 1: " in s and s.endswith("It cannot run until that line is fixed."), s


def test_the_write_receipt_names_the_real_line_and_reflect_still_reads_it(tmp_path):
    p = tmp_path / "x.py"
    p.write_text(LEFTOVER)
    s = _python_status(p)
    assert "cannot parse x.py now: SyntaxError at line 6: " in s, s
    assert "Python's own message names line 17 instead" in s, s
    assert _PARSE_VERDICT.search(s)


def test_the_run_headline_names_the_real_line():
    stderr = ('  File "/work/x.py", line 17\n    """Do three."""\n                ^\n'
              "SyntaxError: unterminated triple-quoted string literal (detected at line 21)\n")
    said = _unpaired_quote_headline(1, stderr, [("x.py", LEFTOVER.encode())])
    assert said.startswith("Exit 1. Python could not parse x.py, so nothing in it ran. Line 6: "), said


def test_the_run_headline_is_silent_about_anything_else():
    staged = [("x.py", LEFTOVER.encode())]
    last = "SyntaxError: unterminated triple-quoted string literal (detected at line 21)"
    assert _unpaired_quote_headline(0, last, staged) == ""
    assert _unpaired_quote_headline(1, "SyntaxError: invalid syntax", staged) == ""
    assert _unpaired_quote_headline(1, f'  File "/usr/lib/other.py", line 3\n{last}', staged) == ""


def test_a_very_large_file_is_not_searched():
    src = LEFTOVER + GOOD.format("more") * 300
    assert locate(src, _error(src)) is None
