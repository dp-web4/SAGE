"""One open todo item cannot take the window (heartbeat.TODO_ITEM_SHOWN).

MEASURED ON CBP-BEING, 2026-11-30. A 21:01Z item was the being's reasoning pasted whole (6,031 chars), shown
in full every beat for 48 h. Over 140 beats explore averaged 2.76 steps while it was shown (n=41, two beats
with zero steps: preflight window_full) against 7.09 while it was not (n=99). The view now cuts a long item,
says how much was cut, and names the `all:` line that closes it, and that line must actually close it.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from sage.gateway import heartbeat as hb  # noqa: E402

NOW = datetime(2026, 11, 30, 2, 30, tzinfo=timezone.utc)

LONG = ("Fix runtime error: ValueError: x and y must have same first dimension, but have shapes (39,) and (28,). "
        "The issue is that Q[:, :5] @ np.diag(eigenvalues) produces a (100, 5) matrix. "
        + "I think the correct formula is: A_5 = Q[:, :5] @ np.diag(eigenvalues) @ Q[:, :5].T.T. " * 60
        + "Let me just try it.")
SHORT = "Run the modified power-iter-drops.py script to observe intermediate rates."


def _todo(tmp_path, extra=""):
    (tmp_path / "todo.md").write_text(
        "2026-11-29 21:01 UTC\n"
        f"- [ ] {LONG}\n"
        "2026-11-30 02:13 UTC\n"
        f"- [ ] {SHORT}\n" + extra)
    return hb.todo_view(tmp_path, now=NOW)


def test_a_long_item_is_cut_and_says_how_much_was_cut(tmp_path):
    view = _todo(tmp_path)
    line = next(l for l in view.splitlines() if "x and y must" in l)
    assert len(line) < hb.TODO_ITEM_SHOWN + 400
    assert f"{len(LONG) - hb.TODO_ITEM_SHOWN} more chars of this item not shown" in line
    assert "memory_read todo.md has it whole" in line
    assert len(view) < len(LONG)


def test_a_short_item_is_shown_whole_and_unchanged(tmp_path):
    view = _todo(tmp_path)
    assert f"- [ ] {SHORT} (since 2026-11-30 02:13 UTC)" in view.splitlines()


def test_the_named_close_line_closes_that_item_and_no_other(tmp_path):
    view = _todo(tmp_path)
    line = next(l for l in view.splitlines() if "x and y must" in l)
    phrase = line.split("`all: ", 1)[1].split("`", 1)[0]
    assert "(" not in phrase and "," not in phrase
    after = _todo(tmp_path, f"2026-11-30 02:31 UTC\ndone:\n- [x] all: {phrase}\n")
    assert not [l for l in after.splitlines() if l.startswith("- [ ]") and "x and y must" in l]
    assert "closed 1 open item(s)" in after
    assert SHORT in after and "still open (1)" in after
