"""A settled entry about the eyes gets the cortex's per-eye reading beside it, read every beat (sprout-being 11-29:
it settled a dark-eye cause that a reboot would make false). Evidence only; the entry itself is never touched."""
import json
import os
import time

from sage.gateway import being_settled as bs
from sage.gateway import body


def _perc(tmp_path, cams, resting=None, age=0.0):
    p = tmp_path / "perception.json"
    p.write_text(json.dumps({"cameras": cams, "eyes_resting": resting or []}))
    t = time.time() - age
    os.utime(p, (t, t))
    return str(p)


def _cam(side, stalled):
    return {"side": side, "stalled": stalled}


def test_each_eye_is_said_by_side(tmp_path):
    p = _perc(tmp_path, {"0": _cam("left", True), "1": _cam("right", False)})
    assert bs._eye_fact(p) == "Your eyes, read now: left eye delivering no frames; right eye delivering frames."


def test_a_frozen_eye_is_not_said_to_deliver(tmp_path):
    # the cortex's own descriptor for frozen-but-not-stalled: "isn't refreshing (stale — can't confirm it's live)"
    p = _perc(tmp_path, {"0": {"side": "left", "frozen": True, "stalled": False}, "1": _cam("right", False)})
    assert bs._eye_fact(p) == ("Your eyes, read now: left eye not refreshing (same frame repeating); "
                               "right eye delivering frames.")


def test_a_resting_eye_is_resting_not_dark(tmp_path):
    p = _perc(tmp_path, {"1": _cam("right", False)}, resting=["left"])
    assert bs._eye_fact(p) == "Your eyes, read now: right eye delivering frames; left eye resting (kept closed)."


def test_a_silent_cortex_is_not_reported_as_eyes(tmp_path):
    p = _perc(tmp_path, {"0": _cam("left", False)}, age=600)
    f = bs._eye_fact(p)
    assert "has not reported for 10 min" in f and "not known this beat" in f
    assert "delivering" not in f


def test_no_cortex_reading_says_nothing(tmp_path):
    assert bs._eye_fact(str(tmp_path / "missing.json")) == ""


def test_a_malformed_reading_says_nothing(tmp_path):
    p = tmp_path / "perception.json"
    for bad in ([1, 2], {"cameras": [{"side": "left"}]}, {"cameras": {"0": {}}, "eyes_resting": 5}):
        p.write_text(json.dumps(bad))
        assert bs._eye_fact(str(p)) == ""


def test_named_only_by_question_or_answer():
    assert bs._eyes_named("What is causing my right eye to go dark?")
    assert bs._eyes_named("the camera verb works")
    assert not bs._eyes_named("UID 65534 on port 30001")
    assert not bs._eyes_named("a dataframe column")


def test_the_block_puts_it_beside_the_entry_and_follows_the_world(tmp_path, monkeypatch):
    inst = tmp_path / "inst"
    inst.mkdir()
    ok, _, _ = bs.settle(str(inst), {"question": "Why is my right eye dark?", "answer": "A sensor fault."})
    assert ok
    bs.settle(str(inst), {"question": "What port does the daemon use?", "answer": "8750."})
    p = _perc(tmp_path, {"0": _cam("left", True), "1": _cam("right", True)})
    monkeypatch.setattr(body, "PERCEPTION_PATH", p)
    dark = bs.render(str(inst))
    assert "(s1 names your eyes or camera. Your eyes, read now: left eye delivering no frames; " in dark
    # the world changes (the eyes come back); the entry does not, the fact beside it does
    _perc(tmp_path, {"0": _cam("left", False), "1": _cam("right", False)})
    back = bs.render(str(inst))
    assert "left eye delivering frames; right eye delivering frames." in back
    assert "A sensor fault." in back


def test_no_entry_about_eyes_no_line(tmp_path, monkeypatch):
    inst = tmp_path / "inst"
    inst.mkdir()
    bs.settle(str(inst), {"question": "What port does the daemon use?", "answer": "8750."})
    monkeypatch.setattr(body, "PERCEPTION_PATH", _perc(tmp_path, {"0": _cam("left", True)}))
    assert "Your eyes, read now" not in bs.render(str(inst))


def test_the_settle_receipt_carries_it(tmp_path, monkeypatch):
    inst = tmp_path / "inst"
    inst.mkdir()
    monkeypatch.setattr(body, "PERCEPTION_PATH", _perc(tmp_path, {"1": _cam("right", False)}))
    ok, msg, changed = bs.settle(str(inst), {"question": "Can I see with my camera?", "answer": "Yes."})
    assert ok and changed and msg.endswith("Your eyes, read now: right eye delivering frames.")
