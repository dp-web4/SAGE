"""A `run` result cut to fit the window keeps the end of what the script PRINTED (#976).

The kept tail was the last characters of the whole JSON body, and a run result ends in ~2 KB of
note about the sandbox. cbp-being, 2026-12-20 17:21Z: a 1,203-character table of five rows was cut
after the third, with 800 characters of note kept in its place. The being wrote the missing fourth
row in from the others, 1.0000; the run had printed 0.7415.
"""
import json
import re
from types import SimpleNamespace

import pytest

from sage.gateway import being_tool_loop as L

NOTE = "Ran in a sandbox with no network and no home. " + "Nothing else is mounted in there. " * 60
ROWS = "".join(f"{'=' * 50}\nDropout rate: {r}\n{'=' * 50}\n  Train Loss: 0.5, Train Acc: 0.9\n"
               f"  Val Loss:   0.6, Val Acc:  {a}\n  Best Val Acc: {a}\n\n"
               for r, a in (("0.0", "1.0000"), ("0.1", "1.0000"), ("0.2", "1.0000"), ("0.3", "0.7415"), ("0.5", "1.0000")))


def result(stdout, stderr="", **lead):
    return json.dumps({**lead, "script": "a.py", "files": ["a.py"], "exit": 0, "stdout": stdout, "stderr": stderr,
                       "note": NOTE, "changed_in_your_grants": [], "same_as_before": "The same run as before."})


def convo(*bodies):
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    for b in bodies:
        msgs += [{"role": "assistant", "content": "", "tool_calls": []}, {"role": "tool", "content": b}]
    return msgs


def cut(*bodies, root=None):
    """Compact with no room at all, so everything that may be cut is cut."""
    return L.compact_convo(convo(*bodies), SimpleNamespace(num_ctx=100), reserve=99, spill_root=root)


def test_the_newest_result_shows_the_whole_output_when_it_fits(tmp_path):
    body = result(ROWS)
    out, elided = cut(body, root=str(tmp_path))
    text = out[3]["content"]
    assert elided and elided[-1].get("newest") and L._ELIDED_SIGIL in text
    joined = re.sub(r"\n\[… .*? …\]\n", "", text, flags=re.S)
    assert joined == body[:L._output_ends(body)[1]], "head and tail together are the output, with no gap"
    assert "Val Acc:  0.7415" in joined and "Dropout rate: 0.5" in joined
    assert "Nothing the script printed is missing" in text and "Nothing else is mounted" not in text
    assert elided[-1]["chars"] == len(body) - len(joined) and elided[-1]["kept"] == len(joined)


def test_a_longer_output_keeps_its_end_and_says_some_is_cut():
    body = result("first line\n" + "x" * 5000 + "\nFinal accuracy: 0.4936")
    out, elided = cut(body)
    text = out[3]["content"]
    assert "Final accuracy: 0.4936" in text and "Part of what the script printed is in the cut" in text
    assert "Nothing the script printed is missing" not in text
    assert elided[-1]["chars"] == len(body) - elided[-1]["kept"]


def test_an_older_result_keeps_pytests_verdict():
    body = result("F" * 900 + "\n2 failed, 1 passed in 0.16s")
    out, _ = cut(body, "short newest result")
    assert L._ELIDED_SIGIL in out[3]["content"] and "2 failed, 1 passed in 0.16s" in out[3]["content"]


def test_a_headline_is_still_kept_whole():
    head = "Exit 1. " + "h" * 400
    out, _ = cut(result("y" * 3000 + " last words", headline=head), "short newest result")
    assert head in out[3]["content"] and "last words" in out[3]["content"]


def test_a_long_stderr_does_not_crowd_out_stdout_when_the_exit_is_0():
    body = result("F" * 900 + "\n2 failed, 1 passed in 0.16s", stderr="some warning " * 60)
    text = cut(body, "short newest result")[0][3]["content"]
    assert "2 failed, 1 passed in 0.16s" in text and "END of its stdout" in text


def test_a_failed_run_with_no_headline_keeps_the_end_of_stderr():
    """sys.exit("message") has no traceback, so no headline: the message is the verdict."""
    body = result("p" * 900, stderr="w" * 900 + " no such dataset: iris2").replace('"exit": 0', '"exit": 1')
    text = cut(body, "short newest result")[0][3]["content"]
    assert "no such dataset: iris2" in text and "END of its output" in text


def test_a_headline_past_the_end_of_stdout_never_repeats_text():
    body = result("short", stderr="e" * 900, headline="Exit 1. " + "h" * 400)
    text = cut(body, "short newest result")[0][3]["content"]
    head, tail = re.split(r"\n\[… .*? …\]\n", text, flags=re.S)
    assert body.startswith(head) and len(head) <= body.rindex(tail)


def test_a_script_that_prints_the_field_names_does_not_move_the_cut():
    printed = 'a", "note": "b' + "z" * 3000 + ' the real end'
    body = result(printed)
    assert json.loads(body[:L._output_ends(body)[1]] + "}")["stdout"] == printed
    assert "the real end" in cut(body)[0][3]["content"]


@pytest.mark.parametrize("body", ["plain text " * 400, json.dumps({"headline": "h", "note": "n" * 4000}),
                                  json.dumps({"stdout_lines": 3, "text": "t" * 4000}), "[1, 2]" * 900],
                         ids=["prose", "headline-and-note", "other-json", "list"])
def test_any_other_result_is_cut_at_its_own_two_ends(body):
    assert L._output_ends(body)[1] == len(body)
    text = cut(body)[0][3]["content"]
    assert text.startswith(body[:800]) and text.endswith(body[-800:])


def test_the_collapsed_pointer_ends_with_the_output(tmp_path):
    """Later still, an old stub becomes a pointer that quotes the stub's last line."""
    bodies = [result("w" * 3000 + f" verdict {n}") for n in range(L.COMPACT_STUBS_KEPT + 3)]
    out, elided = cut(*bodies, root=str(tmp_path))
    assert any(e.get("collapsed") for e in elided)
    assert L._COLLAPSED_SIGIL in out[3]["content"] and "verdict 0" in out[3]["content"]


def test_the_real_run_effector_still_writes_the_fields_in_this_order():
    """The cut depends on `note` coming after stdout and stderr; this fails if that order changes."""
    import inspect
    from sage.gateway import hestia_dispatch, reference_f1a
    src = inspect.getsource(reference_f1a) + inspect.getsource(hestia_dispatch)
    assert re.search(r'"stdout":.{0,400}?"stderr":.{0,600}?"note":', src, flags=re.S)
