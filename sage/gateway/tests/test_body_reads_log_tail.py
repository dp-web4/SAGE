"""The state block finds the previous body reading from the end of heartbeats.jsonl, never by loading the whole log.

cbp-being, 2026-12-16: the log was 790 MB, and every beat read all of it for its last three records. On a machine short of
memory that evicts the page cache, so the disk is read again each time."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway import heartbeat  # noqa: E402

SRC = Path(heartbeat.__file__).read_text(encoding="utf-8")


def test_the_last_records_are_found_in_a_long_log(tmp_path):
    log = tmp_path / "heartbeats.jsonl"
    filler = json.dumps({"ts": "old", "pad": "x" * 60_000})
    last = json.dumps({"ts": "new", "body": {"cpu": 1}})
    log.write_text((filler + "\n") * 60 + last + "\n")
    lines = heartbeat._read(log, heartbeat.BODY_TAIL_CHARS).splitlines()[-3:]
    assert json.loads(lines[-1])["body"] == {"cpu": 1}
    assert json.loads(lines[0])["ts"] == "old", "the third record from the end arrives whole"


def test_only_the_tail_is_read(tmp_path, monkeypatch):
    log = tmp_path / "heartbeats.jsonl"
    with open(log, "wb") as f:
        f.truncate(3_000_000_000)          # sparse: 3 GB in name only
        f.seek(0, 2)
        f.write(b"\n" + json.dumps({"body": {"cpu": 2}}).encode() + b"\n")
    lines = heartbeat._read(log, heartbeat.BODY_TAIL_CHARS).splitlines()[-3:]
    assert json.loads(lines[-1])["body"] == {"cpu": 2}


def test_no_whole_log_read_is_left_in_the_beat():
    assert ".readlines()" not in SRC
    for i, line in enumerate(SRC.splitlines(), 1):
        assert not ("heartbeats.jsonl" in line and "read_text" in line and not line.strip().startswith("cost")), (i, line)
