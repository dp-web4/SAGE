"""memory_read resolves the sage://conversation pointer the harness hands the being.

Measured 2026-12-01 00:22Z on cbp-being (beat heartbeat-0e3bd6462f32): its first act was
memory_read on `sage://conversation/cbp-claude#seq=18607` (a mesh reply's pointer from its inbox).
The answer was "no such path", so it read conversations/cbp-claude.jsonl from line 1, reached the
June raising turns at lines 36-55, and said a reply to those into the live seat thread.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict  # noqa: E402
from sage.gateway.reference_f1a import ReferenceF1aDispatcher  # noqa: E402

_ALLOW = GatewayVerdict("allow")


def _home(n=30):
    root = tempfile.mkdtemp(prefix="conv-pointer-")
    os.makedirs(os.path.join(root, "conversations"))
    with open(os.path.join(root, "conversations", "seat.jsonl"), "w") as f:
        for s in range(1, n + 1):
            f.write(json.dumps({"seq": s, "from": "a" if s % 2 else "b", "text": f"turn number {s}"}) + "\n")
    return root, ReferenceF1aDispatcher(memory_root=root)


def _read(d, path):
    r = d(BeingIntent("memory_read", {"path": path}), _ALLOW)
    assert r.ok, r.error
    return r.result


def test_single_seq_shows_that_turn_and_names_the_newest():
    _, d = _home()
    out = _read(d, "sage://conversation/seat#seq=17")
    assert "turn number 17" in out, out
    assert "turn number 16" not in out and "turn number 18" not in out, out
    assert "newest turn in that conversation is seq 30" in out, out
    assert "no such path" not in out, out


def test_range_shows_its_newest_turns_and_how_to_read_earlier():
    _, d = _home()
    out = _read(d, "sage://conversation/seat#seq=5-25")
    for s in range(18, 26):
        assert f"turn number {s}\"" in out, (s, out)
    assert "turn number 17\"" not in out and "turn number 26\"" not in out, out
    assert "start_line 5 and end_line 17" in out, out
    # the suggested call returns exactly the turns not shown
    earlier = _read_args(d, {"path": "conversations/seat.jsonl", "start_line": 5, "end_line": 17})
    assert "turn number 5\"" in earlier and "turn number 17\"" in earlier, earlier
    assert "turn number 18\"" not in earlier, earlier


def _read_args(d, args):
    r = d(BeingIntent("memory_read", args), _ALLOW)
    assert r.ok, r.error
    return r.result


def test_seq_missing_names_the_newest_and_reads_nothing():
    _, d = _home()
    out = _read(d, "sage://conversation/seat#seq=99")
    assert "no turn numbered 99" in out and "newest turn there is seq 30" in out, out
    assert "turn number 3" not in out and "text" not in out, out


def test_conversation_missing_says_so():
    _, d = _home()
    out = _read(d, "sage://conversation/nobody#seq=3")
    assert "conversations/nobody.jsonl" in out and "Nothing was read" in out, out


def test_a_path_that_is_not_a_pointer_is_unchanged():
    _, d = _home()
    out = _read(d, "sage://conversation/seat")
    assert "no such path" in out, out


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
