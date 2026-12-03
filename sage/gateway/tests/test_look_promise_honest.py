"""memory_read promises a picture only when the model can be shown one (cbp-being, 2026-11-30 09:06Z).

Its read of its own xor-visualization.png was told "attached to your NEXT beat as a picture"; the next beat
withheld it because the model server lists no vision for qwen3.8-distill:4b. The promise and the capability
are now checked at the same moment: a definite no is said at read time, and nothing is selected for the next
beat. An unanswered vision question is not a no. A raising session, which is not a beat, never promises.
"""
from sage.gateway import heartbeat
from sage.gateway.tests.test_850_names_and_image_calibration import _solid, RED


# --- the read promises a picture only if the model can be shown one (cbp-being, 2026-11-30) ------

def _ref(tmp_path, refusal):
    from sage.gateway.reference_f1a import ReferenceF1aDispatcher
    return ReferenceF1aDispatcher(str(tmp_path), image_refusal=refusal)


def _read(d, path):
    from sage.gateway.being_gate_client import BeingIntent
    from sage.gateway.tests.test_being_self import _ALLOW
    return d(BeingIntent("memory_read", {"path": path}), _ALLOW)


def test_a_model_that_reads_images_is_promised_the_picture(tmp_path):
    _solid(tmp_path / "plot.png", RED)
    env = _read(_ref(tmp_path, lambda: None), "plot.png")
    assert env.ok and "NEXT beat" in env.result and env.looked == "plot.png"


def test_a_model_without_vision_is_told_now_and_nothing_is_selected(tmp_path):
    _solid(tmp_path / "plot.png", RED)
    why = heartbeat.image_refusal_for("textonly:4b", reads=lambda m: False)
    env = _read(_ref(tmp_path, lambda: why), "plot.png")
    assert env.ok and env.looked is None
    assert "NEXT beat" not in env.result and "will NOT be shown" in env.result and "textonly:4b" in env.result
    last = {"explore": {"trace": [{"effector": "memory_read", "ok": True, "result": env.result}]}}
    assert heartbeat.looked_file_paths(last, tmp_path) == []


def test_a_check_that_raises_is_said_not_promised(tmp_path):
    _solid(tmp_path / "plot.png", RED)

    def boom():
        raise RuntimeError("down")
    env = _read(_ref(tmp_path, boom), "plot.png")
    assert env.looked is None and "could not be checked" in env.result


def test_no_check_given_keeps_the_promise_as_before(tmp_path):
    _solid(tmp_path / "plot.png", RED)
    env = _read(_ref(tmp_path, None), "plot.png")
    assert env.looked == "plot.png" and "NEXT beat" in env.result


def test_an_unanswered_vision_question_is_not_a_refusal(monkeypatch):
    monkeypatch.setitem(heartbeat._VISION_UNKNOWN, "busy:4b", "TimeoutError: timed out")
    monkeypatch.setattr(heartbeat, "model_reads_images", lambda m, *a, **k: False)
    assert heartbeat.image_refusal_for("busy:4b") is None
    assert heartbeat.image_refusal_for("sure:4b", reads=lambda m: True) is None


def test_the_live_beat_wires_the_check_into_its_dispatcher():
    import inspect
    from sage.gateway import governed_turn
    src = inspect.getsource(governed_turn)
    assert "image_refusal=lambda: _image_refusal(model)" in src


def test_a_raising_session_never_promises_a_picture():
    from sage.raising.scripts import ollama_raising_session as R
    import inspect
    assert R._RAISING_IMAGE_REFUSAL() and "not a heartbeat" in R._RAISING_IMAGE_REFUSAL()
    assert inspect.getsource(R).count("image_refusal=_RAISING_IMAGE_REFUSAL") == 2
