"""A still image the being reads in its home rides its next beat as a picture, named as a file.

cbp-being, 2026-11-27: it drew xor-visualization.png, read it, was told to "capture a new frame", and
asked dp four times for an image channel binding. Its model reads images; nothing ever showed it a file
it made. These pin the whole pipe: the read's reply, which reads count, the encoding, and the seed.
"""
import base64
import io
import json
from pathlib import Path

from PIL import Image

from sage.gateway import heartbeat
from sage.gateway.being_gate_client import BeingIntent
from sage.gateway.reference_f1a import lookable_kind
from sage.gateway.tests.test_being_self import _ALLOW, _disp


def _png(path: Path, size=(1400, 600), mode="RGBA"):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new(mode, size, (255, 0, 0, 128) if mode == "RGBA" else (255, 0, 0))
    im.save(path, "PNG")
    return path


def _beat(*reads, phase="explore", ok=True):
    return {"t0": 1.0, phase: {"trace": [{"effector": "memory_read", "args": a, "ok": ok, "result": None}
                                         for a in reads]}}


def _kwargs():
    return dict(name="cbp-being", machine="cbp", member="cbp-being", posture_text="posture",
                header="# Heartbeat", state="state", recall="", inbox="", digest="")


# --- the read's reply ---------------------------------------------------------------------------

def test_a_png_read_in_the_home_says_it_rides_the_next_beat_as_a_file():
    d, root = _disp()
    _png(root / "xor-visualization.png")
    env = d(BeingIntent("memory_read", {"path": "xor-visualization.png"}), _ALLOW)
    assert env.ok and "a PNG image" in env.result
    assert "NEXT beat" in env.result and "not as a look through your eyes" in env.result
    assert "capture a new frame" not in env.result
    assert "PNG" in env.result and "\x89PNG" not in env.result


def test_lookable_kinds_are_still_images_only():
    d, root = _disp()
    _png(root / "a.png")
    Image.new("RGB", (8, 8)).save(root / "b.gif", "GIF")
    Image.new("RGB", (8, 8)).save(root / "c.webp", "WEBP")
    (root / "d.pdf").write_bytes(b"%PDF-1.4 nothing")
    (root / "e.npy").write_bytes(b"\x93NUMPY\x01\x00")
    assert lookable_kind(root / "a.png") == "a PNG image"
    assert lookable_kind(root / "b.gif") == "a GIF image"
    assert lookable_kind(root / "c.webp") == "a WebP image"
    assert lookable_kind(root / "d.pdf") == "" and lookable_kind(root / "e.npy") == ""


# --- which reads count -------------------------------------------------------------------------

def test_the_previous_beats_image_reads_are_found_in_the_home_only(tmp_path):
    home = tmp_path / "home"
    _png(home / "xor-visualization.png")
    _png(home / "scratch" / "plot.png")
    (home / "notes.md").write_text("words")
    outside = _png(tmp_path / "elsewhere.png")
    last = _beat({"path": "xor-visualization.png"}, {"path": "notes.md"},
                 {"path": str(outside)}, {"path": "../elsewhere.png"}, {"path": "missing.png"})
    last["posture"] = {"trace": [{"effector": "memory_read", "args": {"path": "scratch/plot.png"}, "ok": True}]}
    got = heartbeat.looked_file_paths(last, home)
    assert got == [(home / "xor-visualization.png").resolve(), (home / "scratch" / "plot.png").resolve()]


def test_a_refused_read_or_another_verb_is_not_a_request_to_see(tmp_path):
    home = tmp_path / "home"
    _png(home / "a.png")
    assert heartbeat.looked_file_paths(_beat({"path": "a.png"}, ok=False), home) == []
    other = {"t0": 1.0, "explore": {"trace": [{"effector": "memory_write", "args": {"path": "a.png"}, "ok": True}]}}
    assert heartbeat.looked_file_paths(other, home) == []
    assert heartbeat.looked_file_paths(None, home) == []


def test_at_most_the_two_most_recent_files_ride_each_once(tmp_path):
    home = tmp_path / "home"
    for n in "abc":
        _png(home / f"{n}.png", size=(16, 16))
    last = _beat({"path": "a.png"}, {"path": "b.png"}, {"path": "c.png"}, {"path": "a.png"})
    assert [p.name for p in heartbeat.looked_file_paths(last, home)] == ["c.png", "a.png"]


# --- the encoding ------------------------------------------------------------------------------

def test_a_wide_transparent_png_becomes_a_capped_jpeg(tmp_path):
    home = tmp_path / "home"
    p = _png(home / "xor-visualization.png", size=(1950, 880))
    (b64, meta), = heartbeat.looked_files([p], home)
    assert meta["carried"] and meta["kind"] == "file" and meta["shown"] == "xor-visualization.png"
    raw = base64.b64decode(b64)
    assert raw[:3] == b"\xff\xd8\xff"
    im = Image.open(io.BytesIO(raw))
    assert max(im.size) == heartbeat.FRAME_MAX_EDGE and im.mode == "RGB"


def test_a_file_that_will_not_decode_says_why_and_rides_nothing(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    p = home / "broken.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)
    (b64, meta), = heartbeat.looked_files([p], home)
    assert b64 is None and not meta["carried"] and "could not be decoded" in meta["why"]


# --- the seed ----------------------------------------------------------------------------------

def _meta(shown="xor-visualization.png", carried=True, why=None):
    return {"kind": "file", "shown": shown, "written": "2026-11-27 15:45Z", "carried": carried, "why": why}


def test_a_file_alone_rides_and_is_named_as_a_file_not_as_eyes():
    for act_first in (True, False):
        seed, _ = heartbeat.compose(act_first, looks=[("FILEB64", _meta())], **_kwargs())
        msg = seed[1]
        assert msg["images"] == ["FILEB64"]
        text = msg["content"]
        assert "xor-visualization.png (written 2026-11-27 15:45Z)" in text
        assert "not a look through your eyes" in text and "as your first output" in text
        assert "confabulation" not in text  # a picture IS attached; only the room is unseen
        assert "no camera frame this beat" in text


def test_camera_frames_ride_first_and_the_file_line_says_after_them():
    seed, _ = heartbeat.compose(True, frames=["CAM"], frame_metas=[{"path": "/h/scratch/camera/f.jpg",
                                                                     "carried": True, "age_s": 30}],
                                looks=[("FILE", _meta())], **_kwargs())
    msg = seed[1]
    assert msg["images"] == ["CAM", "FILE"]
    assert "Vision: you CAN see this beat. 1 frame is attached" in msg["content"]
    assert "After the camera frame named above, 1 file you read" in msg["content"]


def test_a_file_that_did_not_ride_is_never_said_to():
    seed, _ = heartbeat.compose(True, looks=[(None, _meta(carried=False, why="your model cannot read images"))],
                                **_kwargs())
    msg = seed[1]
    assert "images" not in msg
    assert "is NOT attached (your model cannot read images)" in msg["content"]
    # and with no file at all, nothing new is said
    seed, _ = heartbeat.compose(True, **_kwargs())
    assert "Image:" not in seed[1]["content"]


def test_a_text_model_never_gets_the_picture(tmp_path):
    home = tmp_path / "home"
    p = _png(home / "a.png", size=(16, 16))
    looks = heartbeat.frames_the_model_can_read(heartbeat.looked_files([p], home), "text-model",
                                                reads=lambda m: False)
    assert looks[0][0] is None and not looks[0][1]["carried"]
