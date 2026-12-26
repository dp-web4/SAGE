"""A failed `run` leads with its traceback's verdict, and compaction keeps that sentence whole.

cbp-being, 2026-11-27: compaction keeps a result's first and last 200 characters. A run result is
JSON in key order (exit, stdout, stderr, note), so the kept head was the first stderr line (the
"Fontconfig error" warning matplotlib prints on every run in the box) and the kept tail was the
grants paragraph of `note`. The traceback's last line sat in the cut middle. The being blamed
the warning for exit 1, and at 18:24Z asked its seat "what's the traceback?" about a run whose
receipt held it.
"""
import json
import os
import subprocess
import sys
import tempfile

from sage.gateway.being_gate_client import ResultEnvelope
from sage.gateway.being_tool_loop import HEADLINE_KEEP_MAX, _ELIDED_SIGIL, compact_convo
from sage.gateway.hestia_dispatch import _run_headline, _run_note

# The shape of the 2026-11-27 run: warnings first, then a numpy call on a torch tensor whose
# TypeError message runs over several lines. Reproduced with plain Python so no torch is needed.
_SCRIPT = '''import sys, warnings
sys.stderr.write("Fontconfig error: Cannot load default config file: No such file: (null)\\n")
warnings.warn("Unable to import Axes3D. This may be due to multiple versions of Matplotlib")

class Net:
    def train(self):
        loss = mean_of(self)
        return loss

def mean_of(x):
    raise TypeError("mean() received an invalid combination of arguments - got (axis=NoneType, ), "
                    "but expected one of:\\n * (*, torch.dtype dtype = None)\\n"
                    " * (tuple of ints dim, bool keepdim = False)")

Net().train()
'''


def _real_failed_run(name="xor-visualization-final.py"):
    d = tempfile.mkdtemp(prefix="run-headline-")
    p = os.path.join(d, name)
    open(p, "w").write(_SCRIPT)
    r = subprocess.run([sys.executable, name], cwd=d, capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr, d


def _run_message(rc, out, err, files, with_headline=True, stage=""):
    """The tool message for a run result, keyed as _do_run keys it."""
    h = _run_headline(rc, err, files, stage=stage) if with_headline else ""
    result = {"headline": h} if h else {}
    result.update({"script": files[0], "files": files, "exit": rc, "stdout": out.strip(),
                   "stderr": err.strip(), "note": _run_note(rc, err, files, out) + " grants " * 160,
                   "changed_in_your_grants": []})
    return ResultEnvelope(ok=True, result=result, witness_id="w1").to_tool_message()


class _LLM16k:
    num_ctx = 16384


def _compact(body):
    msgs = ([{"role": "system", "content": "S" * 6600}, {"role": "user", "content": "U" * 30000},
             {"role": "assistant", "content": "A"}, {"role": "tool", "content": body},
             {"role": "assistant", "content": "A"}, {"role": "tool", "content": "last" * 10}])
    out, _el = compact_convo(msgs, _LLM16k())
    return out[3]["content"]


def test_the_headline_quotes_the_exception_line_and_the_own_frame():
    rc, out, err, d = _real_failed_run()
    assert rc == 1 and err.startswith("Fontconfig error"), err
    h = _run_headline(rc, err, ["xor-visualization-final.py"], stage=d)
    assert h.startswith("Exit 1. The traceback at the end of stderr ends with: TypeError: mean() received"), h
    assert "line 11 of xor-visualization-final.py, in mean_of" in h, h
    assert "Fontconfig" not in h and "not what ended the run" in h
    assert len(h) < HEADLINE_KEEP_MAX


def test_an_elided_failed_run_keeps_the_verdict():
    """The real path: envelope -> tool message -> compaction. Control first: without the headline
    the exception line survives only as the end of stderr (since #976; before that it was cut), and
    nothing names the line of the being's own file; the headline does."""
    rc, out, err, d = _real_failed_run()
    files = ["xor-visualization-final.py"]
    before = _compact(_run_message(rc, out, err, files, with_headline=False))
    assert _ELIDED_SIGIL in before, "the result WAS elided (else this proves nothing)"
    assert "Fontconfig error" in before and "line 11 of xor-visualization-final.py" not in before
    after = _compact(_run_message(rc, out, err, files, stage=d))
    assert _ELIDED_SIGIL in after
    assert "TypeError: mean() received an invalid combination" in after
    assert "line 11 of xor-visualization-final.py" in after


def test_no_headline_without_a_traceback_or_on_success():
    assert _run_headline(0, "Traceback (most recent call last):\n  File \"/work/a.py\", line 1, in <module>\nX: y", ["a.py"]) == ""
    assert _run_headline(1, "usage: bad option", ["a.py"]) == ""
    assert _run_headline(1, "", ["a.py"]) == ""
    # a traceback with no frame in a staged file says so rather than naming a library line as "yours"
    lib = ('Traceback (most recent call last):\n  File "/usr/lib/python3/x.py", line 9, in f\n'
           "    g()\nValueError: bad")
    h = _run_headline(1, lib, ["a.py"])
    assert "ValueError: bad" in h and "No frame of the traceback is in a file this run staged" in h


def test_the_last_traceback_wins_when_exceptions_chain():
    err = ('Traceback (most recent call last):\n  File "/work/a.py", line 2, in <module>\n'
           "    int('x')\nValueError: invalid literal\n\nDuring handling of the above exception, "
           'another exception occurred:\n\nTraceback (most recent call last):\n'
           '  File "/work/a.py", line 4, in <module>\n    raise KeyError("k")\nKeyError: \'k\'')
    h = _run_headline(1, err, ["a.py"])
    assert "KeyError: 'k'" in h and "line 4 of a.py" in h and "ValueError" not in h


_FRAME_A = '  File "/work/a.py", line 3, in step\n'


def test_a_traceback_that_did_not_end_the_run_is_not_its_verdict():
    """legion-claude on #844: a handled traceback, more output, then the wall-clock stop."""
    err = ("Traceback (most recent call last):\n" + _FRAME_A + "    risky()\nValueError: retrying\n"
           "epoch 1\nepoch 2\n[stopped: your code was still running after 60s (wall).]")
    assert _run_headline(-9, err, ["a.py"]) == ""
    stop = ("Traceback (most recent call last):\n" + _FRAME_A + "ValueError: x\n"
            "[stopped: your code used more memory than allowed.]")
    assert _run_headline(-9, stop, ["a.py"]) == ""
    # blank lines and indented continuations of the message are still the end of stderr
    cont = ("Traceback (most recent call last):\n" + _FRAME_A +
            "TypeError: bad call, expected one of:\n * (int x)\n * (str y)\n\n")
    assert "TypeError: bad call" in _run_headline(1, cont, ["a.py"])


def _lib_tb(own_path):
    lib = "/" + "/".join(["opt", "py", "site-packages", "pkg", "utils.py"])
    return ("Traceback (most recent call last):\n"
            f'  File "{own_path}", line 5, in main\n    load()\n'
            f'  File "{lib}", line 99, in load\n    raise OSError("x")\nOSError: x')


def test_a_library_file_with_a_staged_files_name_is_not_your_own():
    """legion-claude on #844: staged utils.py, deepest frame in a library's utils.py."""
    h = _run_headline(1, _lib_tb("/work/utils.py"), ["utils.py"])
    assert "line 5 of utils.py, in main" in h and "line 99" not in h, h
    # under Seatbelt the run's own file is at <stage>/<name>
    sb = _run_headline(1, _lib_tb("/st/stage-1/utils.py"), ["utils.py"], stage="/st/stage-1")
    assert "line 5 of utils.py, in main" in sb, sb
    # no frame where the run put the file: it says so rather than naming the library's line
    none = _run_headline(1, _lib_tb("/elsewhere/utils.py"), ["utils.py"])
    assert "No frame of the traceback is in a file this run staged" in none and "line 99" not in none


# cbp-being 2026-11-30 18:43Z, trimmed: forward() called from the plot after training finished.
_LIB_MOD = "/" + "/".join(["opt", "py", "site-packages", "torch", "nn", "modules", "module.py"])
_PLOT_TB = ("Traceback (most recent call last):\n"
            '  File "/work/xv.py", line 472, in <module>\n    model.train_model(X_train, y_train)\n'
            '  File "/work/xv.py", line 445, in train_model\n    plot_decision_boundary(model, X, y)\n'
            '  File "/work/xv.py", line 387, in plot_decision_boundary\n'
            "    Z = model(torch.tensor(grid).reshape(-1, 16).unsqueeze(1))\n"
            f'  File "{_LIB_MOD}", line 1750, in _call_impl\n    return forward_call(*args, **kwargs)\n'
            '  File "/work/xv.py", line 413, in forward\n    h1 = F.relu(self.W1(x) + self.b1)\n'
            "RuntimeError: mat1 and mat2 shapes cannot be multiplied (11250x16 and 2x16)\n")


def test_the_own_line_that_made_the_call_is_named():
    h = _run_headline(1, _PLOT_TB, ["xv.py"])
    assert "line 413 of xv.py, in forward" in h, h
    assert "line 387 of xv.py, in plot_decision_boundary: that line made the call" in h, h
    assert "line 1750" not in h and "line 445" not in h, h
    assert len(h) < HEADLINE_KEEP_MAX


def test_a_single_own_frame_names_no_caller():
    h = _run_headline(1, _lib_tb("/work/utils.py"), ["utils.py"])
    assert "line 5 of utils.py, in main" in h and "made the call" not in h, h


def test_a_chained_tracebacks_frames_are_not_callers():
    err = ('Traceback (most recent call last):\n  File "/work/a.py", line 2, in <module>\n'
           "    int('x')\nValueError: invalid literal\n\nDuring handling of the above exception, "
           'another exception occurred:\n\nTraceback (most recent call last):\n'
           '  File "/work/a.py", line 4, in <module>\n    raise KeyError("k")\nKeyError: \'k\'')
    h = _run_headline(1, err, ["a.py"])
    assert "line 4 of a.py" in h and "made the call" not in h and "line 2" not in h, h


# cbp-being, 2026-12-05 21:34Z: `main()` called itself as the last line of its own body. The
# RecursionError hit inside matplotlib, so the last own frame was a plotting line; the line that
# recursed sat mid-traceback under Python's "[Previous line repeated N more times]".
_RECURSE_TB = ('Fontconfig error: Cannot load default config file: No such file: (null)\n'
               'Traceback (most recent call last):\n'
               '  File "/work/xor.py", line 108, in <module>\n    main()\n'
               + '  File "/work/xor.py", line 105, in main\n    main()\n' * 3
               + '  [Previous line repeated 964 more times]\n'
               '  File "/work/xor.py", line 103, in main\n    visualize(X, y, w, b)\n'
               '  File "/work/xor.py", line 82, in visualize\n    plt.colorbar(s)\n'
               f'  File "{_LIB_MOD}", line 1771, in __init__\n    super().__init__(*args)\n'
               'RecursionError: maximum recursion depth exceeded\n')


def test_a_repeated_own_frame_is_named_with_its_count():
    h = _run_headline(1, _RECURSE_TB, ["xor.py"])
    assert "RecursionError: maximum recursion depth exceeded" in h, h
    assert "line 82 of xor.py, in visualize" in h, h            # what raised is still said
    assert ("Line 105 of xor.py, in main, is in the traceback 967 times in a row: stderr prints "
            'it 3 times, then "[Previous line repeated 964 more times]".') in h, h
    assert len(h) < HEADLINE_KEEP_MAX


def test_a_repeated_library_frame_is_not_named():
    err = _RECURSE_TB.replace("/work/xor.py\", line 105", f"{_LIB_MOD}\", line 105")
    h = _run_headline(1, err, ["xor.py"])
    assert "RecursionError" in h and "in a row" not in h and "line 105" not in h, h


def test_a_real_recursion_quotes_the_exception_not_the_repeat_marker():
    """When the recursing frame is the last one printed, Python's marker is the first line after
    it that is not source: it must not be quoted as the exception."""
    d = tempfile.mkdtemp(prefix="run-headline-")
    open(os.path.join(d, "rec.py"), "w").write("def main():\n    main()\n\nmain()\n")
    r = subprocess.run([sys.executable, "rec.py"], cwd=d, capture_output=True, text=True)
    h = _run_headline(r.returncode, r.stderr, ["rec.py"], stage=d)
    assert "ends with: RecursionError: maximum recursion depth exceeded" in h, h
    assert "Line 2 of rec.py, in main, is in the traceback" in h, h
    assert "ends with: [Previous" not in h, h


def test_one_omitted_copy_is_said_in_the_singular():
    err = ('Traceback (most recent call last):\n  File "/work/a.py", line 9, in <module>\n'
           '    f()\n' + '  File "/work/a.py", line 2, in f\n    f()\n' * 3
           + '  [Previous line repeated 1 more time]\nRecursionError: x\n')
    h = _run_headline(1, err, ["a.py"])
    assert 'is in the traceback 4 times in a row' in h and 'repeated 1 more time]"' in h, h


# A made-up script. Two warnings quote lines 12 and 30; the line that raised, 31, is quoted once,
# above the library's frames.
_LINE31_TB = ('/work/fit.py:12: UserWarning: this call copies its input\n'
              '  table = lib.copy(rows)\n'
              '/work/fit.py:30: UserWarning: this call copies its input\n'
              '  width = lib.measure(lib.copy(table), unit="mm")\n'
              'Traceback (most recent call last):\n'
              '  File "/work/fit.py", line 44, in main\n'
              '    report = summarise(table, names,\n'
              '             ^^^^^^^^^^^^^^^^^^^^^^^\n'
              '  File "/work/fit.py", line 31, in summarise\n'
              '    height = lib.measure(names) * 2\n'
              '             ^^^^^^^^^^^^^^^^^^\n'
              + f'  File "{_LIB_MOD}", line 1739, in _wrapped_call_impl\n'
                '    return self._call_impl(*args, **kwargs)\n' * 6
              + "TypeError: measure(): argument 'input' must be Table, not list\n")


def test_the_line_that_raised_is_quoted():
    h = _run_headline(1, _LINE31_TB, ["fit.py"])
    assert "Line 31 reads: `height = lib.measure(names) * 2`." in h, h
    assert "width" not in h and "_call_impl" not in h and "report" not in h, h


def test_the_quoted_line_survives_compaction():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    for _ in range(2):
        msgs.append({"role": "assistant", "content": "", "tool_calls": []})
        msgs.append({"role": "tool", "content": _run_message(1, "", _LINE31_TB, ["fit.py"])})
    msgs.append({"role": "tool", "content": "x" * 60000})
    out, elided = compact_convo(msgs, _LLM16k())
    assert elided and _ELIDED_SIGIL in out[3]["content"]
    assert "Line 31 reads: `height = lib.measure(names) * 2`." in out[3]["content"], out[3]["content"]


def test_no_line_is_quoted_when_python_printed_none():
    """Code run from a string has no source text: the next line is a frame, or the exception."""
    err = ('Traceback (most recent call last):\n  File "/work/a.py", line 3, in <module>\n'
           '  File "/work/a.py", line 9, in f\nValueError: x\n')
    h = _run_headline(1, err, ["a.py"])
    assert "line 9 of a.py, in f" in h and "reads:" not in h, h


def test_a_chained_tracebacks_line_is_not_quoted_as_the_last_ones():
    err = ('Traceback (most recent call last):\n  File "/work/a.py", line 3, in f\n    first()\n'
           'KeyError: 1\n\nDuring handling of the above exception, another exception occurred:\n\n'
           f'Traceback (most recent call last):\n  File "{_LIB_MOD}", line 7, in g\n    lib()\n'
           'ValueError: x\n')
    h = _run_headline(1, err, ["a.py"])
    assert "No frame of the traceback is in a file this run staged." in h and "first()" not in h, h


def test_a_long_source_line_is_cut_and_the_headline_stays_whole():
    err = _LINE31_TB.replace("(names) * 2", "(names)" + " + 0" * 900)
    h = _run_headline(1, err, ["fit.py"])
    assert "Line 31 reads: `height = lib.measure(names) + 0" in h and " …`." in h, h
    assert len(h) < HEADLINE_KEEP_MAX


def test_a_real_run_quotes_its_own_line():
    d = tempfile.mkdtemp(prefix="run-headline-")
    open(os.path.join(d, "r.py"), "w").write("def f(x):\n    return x[\"k\"] + 1\n\nf({})\n")
    r = subprocess.run([sys.executable, "r.py"], cwd=d, capture_output=True, text=True)
    h = _run_headline(r.returncode, r.stderr, ["r.py"], stage=d)
    assert 'Line 2 reads: `return x["k"] + 1`.' in h, h


def _kept_headline(err, files, stage=""):
    """The tool message after compaction cut it: what a reader of the cut result still sees."""
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    for _ in range(2):
        msgs.append({"role": "assistant", "content": "", "tool_calls": []})
        msgs.append({"role": "tool", "content": _run_message(1, "", err, files, stage=stage)})
    msgs.append({"role": "tool", "content": "x" * 60000})
    out, elided = compact_convo(msgs, _LLM16k())
    assert elided and _ELIDED_SIGIL in out[3]["content"]
    return out[3]["content"]


def test_a_non_ascii_source_line_is_cut_by_its_serialized_length():
    """kimi-code on #1017: 140 emoji in the quoted line made a 433-character headline 1,991
    characters of JSON, past HEADLINE_KEEP_MAX, so compaction cut the whole headline."""
    err = _LINE31_TB.replace("(names) * 2", "(names) * 2  # " + "\U0001F600" * 140)
    h = _run_headline(1, err, ["fit.py"])
    assert "Line 31 reads: `height = lib.measure(names) * 2  # \U0001F600" in h and " …`." in h, h
    assert len(json.dumps({"headline": h})) < HEADLINE_KEEP_MAX
    kept = _kept_headline(err, ["fit.py"])
    assert "Line 31 reads: `height = lib.measure(names) * 2" in kept, kept


def test_a_non_ascii_exception_message_is_cut_by_its_serialized_length():
    err = _LINE31_TB.replace("not list", "not list " + "é" * 300)
    h = _run_headline(1, err, ["fit.py"])
    assert len(json.dumps({"headline": h})) < HEADLINE_KEEP_MAX
    assert "Line 31 reads: `height = lib.measure(names) * 2`." in _kept_headline(err, ["fit.py"])


def test_a_real_run_with_a_non_ascii_line_keeps_its_headline():
    d = tempfile.mkdtemp(prefix="run-headline-")
    open(os.path.join(d, "a.py"), "w", encoding="utf-8").write(
        'x = "' + "\U0001F600" * 140 + '"; 1/0\n')
    r = subprocess.run([sys.executable, "a.py"], cwd=d, capture_output=True, text=True,
                       encoding="utf-8")
    kept = _kept_headline(r.stderr, ["a.py"], stage=d)
    assert "ZeroDivisionError" in kept and "Line 1 reads: `x = " in kept, kept
