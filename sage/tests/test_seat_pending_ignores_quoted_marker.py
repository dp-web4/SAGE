"""pub-being seq 2523, 2026-12-03: a recap turn ("I have asked the seat about this same
subject 50 times before... - seq 2403: [request_run] I did not run...") quoted MARKER inside
its own prose. `pending()` matched it with a bare substring check and listed it as an
unanswered request forever: `request_path()` took its first line (not a path), so nothing
could ever close it, and the hourly supervisor signal fired on it every run."""
import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
spec = importlib.util.spec_from_file_location("seat_run_requests", REPO / "sage/scripts/seat_run_requests.py")
srr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srr)

REL = "scratch/investigate-witchand-secret-handshake-new.py"


def test_a_recap_quoting_marker_is_not_itself_a_pending_request(monkeypatch, tmp_path):
    (tmp_path / "scratch").mkdir()
    (tmp_path / REL).write_text("print(1)\n")
    recap = (
        "I have asked the seat about this same subject 50 times before, since 2026-11-04.\n"
        f"- seq 2403 ({REL}): seq 2408: {srr.MARKER} I did not run {REL}. "
        "this file has not changed since I answered it at seq 2400 (same bytes, same sha)"
    )
    turns = [{"from": "pub-being", "seq": 2523, "ts": "2026-12-03T11:14:12Z", "text": recap}]
    monkeypatch.setattr(srr.conv, "recent", lambda inst, cid, limit=400: turns)
    monkeypatch.setattr(srr, "_seat_id", lambda: "pub-claude")
    assert srr.pending(tmp_path, "pub-claude") == []


def test_a_real_request_whose_first_line_is_the_marker_still_shows(monkeypatch, tmp_path):
    (tmp_path / "scratch").mkdir()
    (tmp_path / REL).write_text("print(1)\n")
    turns = [{"from": "pub-being", "seq": 9001, "ts": "2026-12-03T12:00:00Z",
              "text": f"{srr.MARKER} {REL}\nwhy: check it"}]
    monkeypatch.setattr(srr.conv, "recent", lambda inst, cid, limit=400: turns)
    monkeypatch.setattr(srr, "_seat_id", lambda: "pub-claude")
    out = srr.pending(tmp_path, "pub-claude")
    assert len(out) == 1 and out[0]["seq"] == 9001
