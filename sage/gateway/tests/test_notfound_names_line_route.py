"""A multi-line old that is not in the file: the refusal names the start_line/end_line route,
which needs no copying, and that route then lands the same fix.

Measured 2026-12-12 on cbp-being (scratch/test_bceloss.py): 7 old-text memory_edits in a row after
03:12Z matched only their first line, the rest rewritten from memory, and none landed. Since 12-01
line-only edits changed the file 80 of 88 times; old of 5+ lines 347 of 1211.
"""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway.being_gate_client import BeingIntent  # noqa: E402
from sage.gateway.reference_f1a import ReferenceF1aDispatcher  # noqa: E402

ALLOW = SimpleNamespace(decision="allow", rule="", reason="ok", innate=False, stage="local-law")

SRC = (
    "def test_bceloss_probabilities():\n"
    '    """Test BCELoss with probability targets."""\n'
    "    logits = torch.randn(4, 3)\n"
    "    loss = BCELoss()(logits, torch.rand(4, 3))\n"
    "    assert loss.item() >= 0\n"
)
# first line right, the rest recalled rather than copied
OLD = (
    "def test_bceloss_probabilities():\n"
    '    """Test BCELoss with probabilities in [0, 1]."""\n'
    "    logits = torch.randn(10, 10)\n"
)
NEW = (
    "def test_bceloss_probabilities():\n"
    '    """Test BCELoss with probability targets."""\n'
    "    logits = torch.sigmoid(torch.randn(4, 3))\n"
)


def _disp(name="t.py", src=SRC):
    root = Path(tempfile.mkdtemp(prefix="notfound-line-route-"))
    (root / "scratch").mkdir()
    f = root / "scratch" / name
    f.write_text(src)
    return ReferenceF1aDispatcher(memory_root=root), f


def test_multiline_miss_names_the_line_route_and_changes_nothing():
    d, f = _disp()
    env = d(BeingIntent("memory_edit", {"path": "scratch/t.py", "old": OLD, "new": NEW}), ALLOW)
    assert env.ok is False and "that text is not in" in env.error, env
    assert "start_line and end_line" in env.error and "with no old" in env.error, env.error
    assert f.read_text() == SRC


def test_one_line_miss_does_not_add_the_note():
    d, f = _disp()
    env = d(BeingIntent("memory_edit", {"path": "scratch/t.py",
                                        "old": "    logits = torch.randn(10, 10)",
                                        "new": "    logits = torch.sigmoid(torch.randn(4, 3))"}), ALLOW)
    assert env.ok is False and "that text is not in" in env.error, env
    assert "with no old" not in env.error, env.error


def test_todo_miss_keeps_its_own_door_only():
    d, f = _disp(name="todo.md", src="- [ ] a\n- [ ] b\n")
    env = d(BeingIntent("memory_edit", {"path": "scratch/todo.md", "old": "- [ ] a\n- [ ] c",
                                        "new": "- [x] a"}), ALLOW)
    assert env.ok is False and "with no old" not in env.error, env.error


def test_the_named_route_lands_the_fix_and_quotes_what_it_removed():
    d, f = _disp()
    env = d(BeingIntent("memory_edit", {"path": "scratch/t.py", "start_line": 1, "end_line": 3,
                                        "new": NEW}), ALLOW)
    assert env.ok is True, env
    assert f.read_text() == NEW + "    loss = BCELoss()(logits, torch.rand(4, 3))\n    assert loss.item() >= 0\n"
    assert "torch.randn(4, 3)" in str(env.result), env.result
