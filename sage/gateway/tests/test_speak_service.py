"""SAGE #834: a being with its own account speaks through the machine's speak service.

No sound is made: the service is given a stand-in for gateway.body, and the being's side is pointed at a real
unix socket served in a thread. That audio really plays from the machine's account is a check on the machine.
"""
import os
import threading
import time
from pathlib import Path

import pytest

from sage.embodiment import speak_service as ss
from sage.gateway import body

BEING = 3000


class _Body:
    SPEAK_MAX_CHARS = body.SPEAK_MAX_CHARS
    clean_speech = staticmethod(body.clean_speech)

    def __init__(self, live=True, why="", fail=None):
        self.said, self._live, self._why, self._fail = [], live, why, fail

    def speak_provider(self):
        return {"live": self._live, "why": self._why}

    def speaker_name(self):
        return "Kitchen Speaker"

    def speak(self, text):
        if self._fail:
            raise self._fail
        self.said.append(text)
        return {"chars": len(text), "seconds": 1.2, "engine": "piper:test", "internal": "not passed on"}


def test_only_the_entities_named_are_spoken_for():
    b = _Body()
    got = ss.handle({"op": "speak", "text": "hello"}, 4444, [BEING], b)
    assert "uid 4444 is not an entity" in got["error"] and not b.said
    assert ss.handle({"op": "provider"}, 4444, [BEING], b) == {"error": "uid 4444 is not an entity this body speaks for"}


def test_the_words_are_cleaned_and_capped_on_the_side_that_makes_the_sound():
    b = _Body()
    got = ss.handle({"op": "speak", "text": "hello\x07  there\n"}, BEING, [BEING], b)
    assert got == {"chars": 11, "seconds": 1.2, "engine": "piper:test"} and b.said == ["hello there"]
    assert "no words" in ss.handle({"op": "speak", "text": " \n"}, BEING, [BEING], b)["error"]
    long = ss.handle({"op": "speak", "text": "a" * (body.SPEAK_MAX_CHARS + 1)}, BEING, [BEING], b)
    assert "more than one utterance" in long["error"] and len(b.said) == 1
    assert "provider, speaker or speak" in ss.handle({"op": "sing"}, BEING, [BEING], b)["error"]


def test_a_body_that_cannot_speak_or_a_failed_playback_is_an_answer_not_a_crash():
    mute = _Body(live=False, why="no audio output is connected")
    assert ss.handle({"op": "provider"}, BEING, [BEING], mute) == {"live": False, "why": "no audio output is connected"}
    assert "no audio output is connected" in ss.handle({"op": "speak", "text": "hi"}, BEING, [BEING], mute)["error"]
    broken = _Body(fail=RuntimeError("the speaker disconnected"))
    assert "RuntimeError: the speaker disconnected" in ss.handle({"op": "speak", "text": "hi"}, BEING, [BEING], broken)["error"]
    assert ss.handle({"op": "speaker"}, BEING, [BEING], _Body()) == {"name": "Kitchen Speaker"}


@pytest.fixture
def service(tmp_path):
    b = _Body()
    sock = str(tmp_path / "body" / ss.SOCKET_NAME)
    stop = {"n": 0}

    def run(n):
        for _ in range(n):
            ss.serve(sock, [os.getuid()], once=True, body=b)
    t = threading.Thread(target=run, args=(3,), daemon=True)
    t.start()
    for _ in range(100):
        if Path(sock).is_socket():
            break
        time.sleep(0.05)
    yield sock, b
    stop["n"] = 1


def test_with_the_socket_named_the_beings_speak_goes_to_the_machines_voice(service, monkeypatch):
    sock, b = service
    monkeypatch.setattr(body, "SPEAK_SOCKET", sock)
    played = []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: played.append(a))     # nothing may be played locally
    assert body.speak_provider() == {"live": True, "why": ""}
    time.sleep(0.2)
    done = body.speak("good morning")
    assert done == {"chars": 12, "seconds": 1.2, "engine": "piper:test"} and b.said == ["good morning"]
    time.sleep(0.2)
    assert body.speaker_name() == "Kitchen Speaker"
    assert not played


def test_an_unreachable_voice_service_means_the_body_cannot_speak_and_nothing_plays_locally(tmp_path, monkeypatch):
    monkeypatch.setattr(body, "SPEAK_SOCKET", str(tmp_path / "absent.sock"))
    played = []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: played.append(a))
    prov = body.speak_provider()
    assert prov["live"] is False and "voice service is not answering" in prov["why"]
    with pytest.raises(OSError):
        body.speak("hello")
    assert body.speaker_name() == "a speaker" and not played


def test_a_refusal_from_the_service_is_raised_with_its_reason(monkeypatch):
    monkeypatch.setattr(body, "SPEAK_SOCKET", "/x.sock")
    monkeypatch.setattr(body, "_voice_service", lambda req, timeout=5.0: {"error": "uid 3000 is not an entity this body speaks for"})
    with pytest.raises(RuntimeError, match="not an entity this body speaks for"):
        body.speak("hello")
    assert body.speak_provider() == {"live": False, "why": "uid 3000 is not an entity this body speaks for"}


def test_unset_speak_is_as_it_was(monkeypatch):
    monkeypatch.setattr(body, "SPEAK_SOCKET", "")
    asked = []
    monkeypatch.setattr(body, "_voice_service", lambda *a, **k: asked.append(a))
    assert body.speak_provider({"sinks": []}) == {"live": False, "why": "no audio output is connected"}
    assert not asked


def test_the_service_will_not_start_with_no_entity_named_or_pointed_at_itself(capsys, monkeypatch):
    assert ss.main(["serve", "--socket", "/x"]) == 2
    assert "nobody could speak" in capsys.readouterr().err
    monkeypatch.setenv("SAGE_SPEAK_SOCKET", "/x")
    assert ss.main(["serve", "--socket", "/x", "--allow-uid", "3000"]) == 2
    assert "it is the speak service" in capsys.readouterr().err


def test_the_beings_units_carry_the_socket_and_readiness_names_a_missing_voice(tmp_path):
    from collections import namedtuple
    from sage.gateway import entity_units as eu
    acct = namedtuple("PW", "pw_name pw_uid pw_gecos pw_dir")("widget-01", 3000, "", str(tmp_path / "home"))
    lay = eu.layout(acct, "widget-being", "m:4b", body_dir=str(tmp_path / "body"), code=str(tmp_path / "opt"),
                    machine="host", speak_socket="/var/lib/sage/body/speak.sock")
    assert "SAGE_SPEAK_SOCKET=/var/lib/sage/body/speak.sock\n" in eu.render(lay)[lay["env_file"]]
    none = eu.layout(acct, "widget-being", "m:4b", body_dir=str(tmp_path / "body"), code=str(tmp_path / "opt"), machine="host")
    assert "SAGE_SPEAK_SOCKET" not in eu.render(none)[none["env_file"]]
    row = next(r for r in eu.readiness(none) if r["what"].startswith("the body's voice"))
    assert not row["ok"] and "cannot reach the machine's audio session" in row["why"] and "speak_service" in row["fix"]
