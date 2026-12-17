"""A multi-line old whose FIRST line is sent without its indent still matches (memory_edit
matches old as a substring), so the miss is a LATER line. The refusal must say so, not
"Your first line is not in the file".

Measured 2026-12-01 18:22Z on cbp-being (scratch/visualize_decision_boundary.py): old was
'X_grid, _ = np.meshgrid(x1, x2)\\nX_grid = X_grid.reshape(-1, 2)'; the file has both lines
with 4 leading spaces. The refusal said the first line was not in the file and listed the lines
that assign X_grid. Its new text was the right fix; its next say explained the stop with invented
arithmetic. 255 refusals in its history had this shape.
"""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway.being_gate_client import BeingIntent  # noqa: E402
from sage.gateway.reference_f1a import ReferenceF1aDispatcher, _where_it_diverged  # noqa: E402

ALLOW = SimpleNamespace(decision="allow", rule="", reason="ok", innate=False, stage="local-law")

SRC = (
    "def visualize():\n"
    "    x1 = np.linspace(-1, 1, 400)\n"
    "    x2 = np.linspace(-1, 1, 400)\n"
    "    X_grid, _ = np.meshgrid(x1, x2)\n"
    "    X_grid = X_grid.reshape(-1, 2)\n"
    "\n"
    "X_grid = X_grid.reshape(-1, 2)\n"
)
OLD = "X_grid, _ = np.meshgrid(x1, x2)\nX_grid = X_grid.reshape(-1, 2)"
NEW = ("xx, yy = np.meshgrid(x1, x2)\n"
       "X_grid = np.column_stack([xx.ravel(), yy.ravel()])")


def test_the_measured_refusal_names_line_two_and_its_spaces():
    root = Path(tempfile.mkdtemp(prefix="first-line-tail-"))
    (root / "scratch").mkdir()
    f = root / "scratch" / "vis.py"
    f.write_text(SRC)
    d = ReferenceF1aDispatcher(memory_root=root)
    env = d(BeingIntent("memory_edit", {"path": "scratch/vis.py", "old": OLD, "new": NEW}), ALLOW)
    assert env.ok is False and "that text is not in" in env.error, env
    assert "Your first line is not in the file" not in env.error, env.error
    assert "Your first line IS in the file: it is the end of line 4" in env.error, env.error
    assert "The miss is your line 2" in env.error and "file's line 5" in env.error, env.error
    assert "starts with 4, yours with 0" in env.error, env.error
    assert f.read_text() == SRC, "a refusal changes nothing"


def test_indented_old_lands_the_same_fix():
    root = Path(tempfile.mkdtemp(prefix="first-line-tail-"))
    (root / "scratch").mkdir()
    f = root / "scratch" / "vis.py"
    f.write_text(SRC)
    d = ReferenceF1aDispatcher(memory_root=root)
    old = OLD.replace("\n", "\n    ")
    new = NEW.replace("\n", "\n    ")
    env = d(BeingIntent("memory_edit", {"path": "scratch/vis.py", "old": old, "new": new}), ALLOW)
    assert env.ok, env
    assert "    X_grid = np.column_stack([xx.ravel(), yy.ravel()])\n" in f.read_text()


def test_a_word_difference_on_line_two_is_named_without_the_spaces_note():
    text = "    a = 1\n    b = 2\n"
    msg = _where_it_diverged(text, "a = 1\n    b = 3")
    assert "end of line 1" in msg and "The miss is your line 2" in msg, msg
    assert "differ only in the spaces" not in msg, msg


def test_a_first_line_with_no_tail_match_keeps_the_old_message():
    text = "    a = 1\n    b = 2\n"
    msg = _where_it_diverged(text, "q = 9\n    b = 2")
    assert "IS in the file" not in msg, msg


def test_a_non_space_prefix_is_not_claimed_as_a_tail_match():
    # 'x = 1' ends 'max = 1'; only a whitespace prefix (indent) counts here.
    text = "max = 1\nb = 2\n"
    msg = _where_it_diverged(text, "x = 1\nb = 3")
    assert "IS in the file" not in msg, msg
