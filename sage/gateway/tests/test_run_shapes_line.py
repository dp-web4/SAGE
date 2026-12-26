"""A failed `run` names the shapes on its failing line, right after the exception (SAGE #915).

cbp-being, 2026-12-02..03, scratch/tone-classifier.py: the feature line gave every sample an extra
axis, so `outputs` was (N, 1, 2). The headline named the loss line, "Expected target size [1, 2],
got [1]", and for six beats running the being reshaped the labels, which were right; each edit
caused the next crash. run_hook/sitecustomize.py prints the shapes of the names on that line
before the traceback, and the headline quotes it. Plain Python stands in for torch: a value with
a tuple `.shape` and a `dtype` is all the hook reads.
"""
import os
import subprocess
import sys
import textwrap

import pytest

from sage.gateway import being_gate_client as B
from sage.gateway.hestia_dispatch import _run_headline

HOOK = os.path.join(os.path.dirname(B.__file__), "run_hook")

# The 2026-12-03 06:2xZ stop, reduced: model output with the extra middle axis, one label per sample.
_LOSS = '''
class T:
    def __init__(self, shape, dtype, secret):
        self.shape, self.dtype, self._secret = shape, dtype, secret
    def __repr__(self):
        return self._secret

criterion = eval(compile("lambda out, y: (_ for _ in ()).throw(RuntimeError("
                         "'Expected target size [1, 2], got [1]'))", "<torch loss>", "eval"))

def train_model():
    outputs = T((1, 1, 2), "torch.float32", "SECRET-OUTPUT-VALUES")
    batch_y = T((1,), "torch.int64", "SECRET-LABEL-VALUES")
    lr = 0.001
    loss = criterion(outputs, batch_y)

train_model()
'''

_CHAINED = '''
class T:
    shape, dtype = (3, 4), "float64"

def main():
    X = T()
    try:
        {}["k"]
    except KeyError:
        y = X.shape[5]

main()
'''

# Run the script as the box would see it: compiled under /work/<name>, the hook loaded at start-up
# from PYTHONPATH, the exception left uncaught so the interpreter's excepthook is what prints.
_DRIVER = textwrap.dedent('''
    import linecache, sys
    src = open(sys.argv[1]).read()
    fn = "/work/" + sys.argv[2]
    linecache.cache[fn] = (len(src), None, src.splitlines(True), fn)
    exec(compile(src, fn, "exec"), {"__name__": "__main__", "__file__": fn})
''')


def _run_boxed(tmp_path, src, name="tone-classifier.py"):
    script = tmp_path / name
    script.write_text(src)
    driver = tmp_path / "driver.py"
    driver.write_text(_DRIVER)
    env = dict(os.environ, PYTHONPATH=HOOK)
    p = subprocess.run([sys.executable, str(driver), str(script), name], env=env,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 1, p.stderr
    return p.stderr


def test_the_hook_prints_shapes_never_values(tmp_path):
    err = _run_boxed(tmp_path, _LOSS)
    lines = err.splitlines()
    i = lines.index("Traceback (most recent call last):")
    assert lines[i - 1] == ("[run: shapes on the failing line (line 15 of tone-classifier.py): "
                            "outputs (1, 1, 2) float32; batch_y (1,) int64]")
    assert "SECRET" not in err          # being records are private: no value reaches stderr
    assert "lr" not in lines[i - 1]     # a name without a shape is left out
    assert lines[-1] == "RuntimeError: Expected target size [1, 2], got [1]"   # the traceback still ends stderr


def test_the_headline_says_the_shapes_inside_its_first_200_characters(tmp_path):
    err = _run_boxed(tmp_path, _LOSS)
    h = _run_headline(1, err, ["tone-classifier.py"])
    clause = ("On that line (tone-classifier.py line 15) the run held: "
              "outputs (1, 1, 2) float32; batch_y (1,) int64.")
    assert clause in h, h
    assert h.index("outputs (1, 1, 2)") < 200, h
    assert "It was raised at line 15 of tone-classifier.py, in train_model" in h


def test_a_chained_exception_keeps_the_shapes_of_the_line_that_ended_the_run(tmp_path):
    err = _run_boxed(tmp_path, _CHAINED, name="prog.py")
    h = _run_headline(1, err, ["prog.py"])
    assert "During handling of the above exception" in err
    assert "On that line (prog.py line 10) the run held: X (3, 4) float64." in h, h


def _stderr(marker, between=""):
    return (f"some output\n{marker}\n{between}Traceback (most recent call last):\n"
            '  File "/work/a.py", line 7, in <module>\n    loss = f(x)\n'
            "ValueError: bad\n")


@pytest.mark.parametrize("marker,between", [
    ("[run: shapes on the failing line (line 3 of a.py): x (2,) float32]", ""),     # another line
    ("[run: shapes on the failing line (line 7 of b.py): x (2,) float32]", ""),     # another file
    ("[run: shapes on the failing line (line 7 of a.py): x (2,) float32]", "later output\n"),
])
def test_a_shapes_line_that_is_not_this_tracebacks_is_never_quoted(marker, between):
    h = _run_headline(1, _stderr(marker, between), ["a.py"])
    assert h.startswith("Exit 1. The traceback at the end of stderr ends with: ValueError: bad.")
    assert "the run held" not in h


def test_the_matching_line_is_quoted():
    h = _run_headline(1, _stderr("[run: shapes on the failing line (line 7 of a.py): x (2,) float32]"),
                      ["a.py"])
    assert "On that line (a.py line 7) the run held: x (2,) float32." in h


def test_the_bwrap_box_mounts_the_hook_read_only_and_puts_it_first_on_the_path(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "run_sandbox_kind", lambda: "bwrap")
    home = tmp_path / "home"
    (home / "scratch").mkdir(parents=True)
    (home / "scratch" / "a.py").write_text("print(1)\n")
    wt = tmp_path / "wt"
    wt.mkdir()
    cmd = B.run_command({"path": "scratch/a.py"},
                        {"memory_root": str(home), "member": "test-being", "worktree": str(wt)})
    assert f"--ro-bind-try {B.RUN_HOOK_DIR} {B.RUN_HOOK_MOUNT}" in cmd
    assert f"--setenv PYTHONPATH {B.RUN_HOOK_MOUNT}:{wt}" in cmd
    cmd = B.run_command({"path": "scratch/a.py"}, {"memory_root": str(home), "member": "test-being"})
    assert f"--setenv PYTHONPATH {B.RUN_HOOK_MOUNT} " in cmd
    assert os.path.isfile(os.path.join(B.RUN_HOOK_DIR, "sitecustomize.py"))
