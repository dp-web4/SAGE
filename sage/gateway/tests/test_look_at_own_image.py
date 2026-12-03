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


def _beat(*looked, phase="explore", ok=True):
    """A saved beat whose memory_reads promised `looked` (the record's own field, as heartbeat._trace saves it)."""
    return {"t0": 1.0, phase: {"trace": [{"effector": "memory_read", "args": {"path": rel}, "ok": ok,
                                          "looked": rel, "result": None} for rel in looked]}}


def _saved(d, *paths, phase="explore"):
    """Real memory_reads through the dispatcher, saved the way heartbeat._trace saves them."""
    trace = []
    for path in paths:
        intent = BeingIntent("memory_read", {"path": path})
        env = d(intent, _ALLOW)
        trace.append({"effector": intent.effector, "args": dict(intent.args), "ok": env.ok,
                      **({"looked": env.looked} if getattr(env, "looked", None) else {}),
                      "result": env.result})
    return {"t0": 1.0, phase: {"trace": trace}}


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

def test_the_previous_beats_image_reads_are_found_through_the_real_read():
    d, home = _disp()
    _png(home / "xor-visualization.png")
    _png(home / "scratch" / "plot.png")
    (home / "notes.md").write_text("words")
    last = _saved(d, "xor-visualization.png", "notes.md", "missing.png", "scratch/plot.png")
    got = heartbeat.looked_file_paths(last, home)
    assert got == [(home / "xor-visualization.png").resolve(), (home / "scratch" / "plot.png").resolve()]


def test_a_read_through_path_repair_rides_the_file_it_actually_read():
    # Nova on #850: '/scratch/image.png' is read through memory_read's tail repair as the home's
    # scratch/image.png, and the receipt promises it. The producer must pick up THAT file, not drop it
    # by re-resolving the raw absolute argument.
    d, home = _disp()
    expected = _png(home / "scratch" / "image.png").resolve()
    last = _saved(d, "/scratch/image.png")
    rec = last["explore"]["trace"][0]
    assert rec["ok"] and "NEXT beat" in rec["result"], rec
    assert rec["looked"] == "scratch/image.png"
    assert heartbeat.looked_file_paths(last, home) == [expected]


def test_the_promise_and_the_picture_agree():
    # whatever memory_read answered: a NEXT-beat promise if and only if a selected file
    d, home = _disp()
    _png(home / "a.png", size=(16, 16))
    (home / "b.bin").write_bytes(bytes(64))
    for path in ("a.png", "/a.png", "b.bin", "nope.png"):
        last = _saved(d, path)
        rec = last["explore"]["trace"][0]
        promised = isinstance(rec["result"], str) and "NEXT beat" in rec["result"]
        assert promised == bool(heartbeat.looked_file_paths(last, home)), (path, rec["result"])


def test_a_record_cannot_point_the_producer_outside_the_home(tmp_path):
    home = tmp_path / "home"
    _png(home / "a.png", size=(16, 16))
    outside = _png(tmp_path / "elsewhere.png", size=(16, 16))
    assert heartbeat.looked_file_paths(_beat(str(outside), "../elsewhere.png"), home) == []
    # a read that promised nothing (no `looked`) is not selected from its raw argument
    raw = {"t0": 1.0, "explore": {"trace": [{"effector": "memory_read", "args": {"path": "a.png"}, "ok": True}]}}
    assert heartbeat.looked_file_paths(raw, home) == []


def test_a_refused_read_or_another_verb_is_not_a_request_to_see(tmp_path):
    home = tmp_path / "home"
    _png(home / "a.png")
    assert heartbeat.looked_file_paths(_beat("a.png", ok=False), home) == []
    other = {"t0": 1.0, "explore": {"trace": [{"effector": "memory_write", "args": {"path": "a.png"}, "ok": True}]}}
    assert heartbeat.looked_file_paths(other, home) == []
    assert heartbeat.looked_file_paths(None, home) == []


def test_at_most_the_two_most_recent_files_ride_each_once(tmp_path):
    home = tmp_path / "home"
    for n in "abc":
        _png(home / f"{n}.png", size=(16, 16))
    last = _beat("a.png", "b.png", "c.png", "a.png")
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


def test_a_file_that_failed_beside_one_that_rode_is_still_named():
    seed, _ = heartbeat.compose(True, looks=[("A", _meta("a.png")),
                                             (None, _meta("broken.png", carried=False,
                                                          why="could not be decoded as an image (OSError)"))],
                                **_kwargs())
    text = seed[1]["content"]
    assert seed[1]["images"] == ["A"]
    assert "1 file you read last beat is attached" in text
    assert "Not attached: broken.png (could not be decoded as an image (OSError))." in text


# --- the window --------------------------------------------------------------------------------

def test_an_attached_image_costs_the_preflight_and_a_withheld_one_does_not():
    from types import SimpleNamespace
    from sage.gateway import being_tool_loop as B
    assert B.IMAGE_TOKENS == heartbeat.FRAME_TOKENS
    llm = SimpleNamespace(preflight_cpt_measured=2.9)
    base = [{"role": "system", "content": "s" * 2900}, {"role": "user", "content": "u" * 2900}]
    with_two = [base[0], dict(base[1], images=["A", "B"])]
    text_only = B.preflight_tokens(base, 0, llm)
    assert B.preflight_tokens(with_two, 0, llm) - text_only == 2 * B.IMAGE_TOKENS
    withheld = heartbeat.compose(True, looks=[(None, _meta(carried=False, why="x"))], **_kwargs())[0]
    assert "images" not in withheld[1]
    assert B.preflight_tokens(withheld, 0, llm) == B.preflight_tokens(
        [{k: v for k, v in m.items() if k != "images"} for m in withheld], 0, llm)


def test_the_seed_fitter_sees_two_file_images_at_the_edge(tmp_path):
    # Nova's reproduction on #850: 7,900 text tokens in an 8,192 window, plus two file images.
    from types import SimpleNamespace
    from sage.gateway import being_tool_loop as B
    home = tmp_path / "home"
    looks = heartbeat.looked_files([_png(home / "first.png", size=(64, 64)),
                                    _png(home / "second.png", size=(64, 64))], home)
    llm = SimpleNamespace(preflight_cpt_measured=2.9)
    seed, second = heartbeat.compose(True, looks=looks, **dict(_kwargs(), header="", state=""))
    seed[1]["content"] += "x" * (int(7900 * 2.9) - B._convo_chars(seed))
    assert len(seed[1]["images"]) == 2
    fitted = heartbeat.fit_seed_to_preflight(
        lambda rung, digest, recall: (seed, second),
        lambda rendered: B.preflight_tokens(rendered[0], 0, llm),
        num_ctx=8192, rung_index=0, digest="", recall="", cpt=2.9)
    assert fitted[-1] is not None, "two attached images at the window's edge must make the fitter act"


def test_a_seed_that_will_not_fit_sheds_its_file_pictures_not_the_beat(tmp_path):
    # Nova's edge case again, through the fallback main applies when the fitter still refuses: the file
    # pictures go, the seed fits, and the being is told why it is not seeing them.
    from types import SimpleNamespace
    from sage.gateway import being_tool_loop as B
    home = tmp_path / "home"
    looks = heartbeat.looked_files([_png(home / "first.png", size=(64, 64)),
                                    _png(home / "second.png", size=(64, 64))], home)
    llm = SimpleNamespace(preflight_cpt_measured=2.9)
    pad = "x" * int(7900 * 2.9)

    def render(lk):
        seed, second = heartbeat.compose(True, looks=lk, **dict(_kwargs(), header="", state=""))
        seed[1]["content"] += pad[:max(0, int(7900 * 2.9) - B._convo_chars(seed))]
        return seed, second

    def fit(lk):
        return heartbeat.fit_seed_to_preflight(lambda rung, digest, recall: render(lk),
                                               lambda rendered: B.preflight_tokens(rendered[0], 0, llm),
                                               num_ctx=8192, rung_index=0, digest="", recall="", cpt=2.9)
    assert fit(looks)[-1].get("still_refused")
    shed = heartbeat.withhold_for_room(looks)
    fitted = fit(shed)
    assert not (fitted[-1] or {}).get("still_refused")
    seed = fitted[0][0]
    assert "images" not in seed[1]
    assert "the window had no room for it this beat" in seed[1]["content"]
    assert "withhold_for_room" in heartbeat.main.__code__.co_names or any(
        "withhold_for_room" in getattr(c, "co_names", ()) for c in heartbeat.main.__code__.co_consts)


def test_main_charges_the_file_images_to_the_part_wise_fitters():
    import dis
    import types as _t

    def _globals(code, seen):
        for ins in dis.get_instructions(code):
            if ins.opname == "LOAD_GLOBAL":
                seen.add(ins.argval)
        for c in code.co_consts:
            if isinstance(c, _t.CodeType):
                _globals(c, seen)
        return seen
    assert {"FRAME_TOKENS", "attached_images"} <= _globals(heartbeat.main.__code__, set())


def test_a_text_model_never_gets_the_picture(tmp_path):
    home = tmp_path / "home"
    p = _png(home / "a.png", size=(16, 16))
    looks = heartbeat.frames_the_model_can_read(heartbeat.looked_files([p], home), "text-model",
                                                reads=lambda m: False)
    assert looks[0][0] is None and not looks[0][1]["carried"]
