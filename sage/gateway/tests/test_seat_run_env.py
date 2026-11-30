"""A seat-approved run does not inherit the seat's environment (#834): only named, non-secret variables pass.

The child still runs as the seat's uid, so this is not a file wall. It pins that what a seat's session holds
only in its environment (tokens, agent sockets, the gate's home) does not reach the being's code.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "seat_run_requests.py"
_spec = importlib.util.spec_from_file_location("seat_run_requests", _SCRIPT)
srr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srr)

_HELD = {"CLAUDE_CODE_MESSAGING_TOKEN": "t0ken", "SSH_AUTH_SOCK": "/run/agent.sock", "HESTIA_HOME": "/h",
         "GNOME_KEYRING_CONTROL": "/run/keyring", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/bus",
         "GH_TOKEN": "ghp_x", "ANTHROPIC_API_KEY": "sk-x", "SAGE_SEAT": "widget-claude", "MEMBOT_URL": "http://x",
         "XDG_RUNTIME_DIR": "/run/user/1"}


def _child_environ(env: dict) -> dict:
    r = subprocess.run([sys.executable, "-c", "import os, json, sys; sys.stdout.write(json.dumps(dict(os.environ)))"],
                       env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_what_the_seat_holds_only_in_its_environment_does_not_reach_the_child(monkeypatch):
    for k, v in _HELD.items():
        monkeypatch.setenv(k, v)
    seen = _child_environ(srr.child_env(False, "/tmp"))
    assert not set(_HELD) & set(seen), sorted(set(_HELD) & set(seen))
    assert not any(v in seen.values() for v in _HELD.values())


def test_no_passed_name_is_shaped_like_a_secret_or_a_session():
    for name in srr.RUN_ENV_PASS:
        assert not any(w in name for w in ("TOKEN", "SECRET", "KEY", "PASS", "AUTH", "SESSION", "CRED", "SOCK")), name
        assert not name.startswith(("HESTIA", "CLAUDE", "ANTHROPIC", "SAGE_", "GH_", "GITHUB", "SSH", "DBUS")), name


def test_the_child_can_still_find_programs_libraries_and_the_home(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/lib")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("HF_HOME", "/cache/hf")
    monkeypatch.setenv("PYTHONPATH", "/site")
    seen = _child_environ(srr.child_env(False, "/being/home"))
    assert seen["PATH"] and seen["LD_LIBRARY_PATH"] == "/opt/lib" and seen["LANG"] == "C.UTF-8"
    assert seen["HF_HOME"] == "/cache/hf" and seen["PYTHONPATH"].split(":") == ["/being/home", "/site"]
    assert seen["PYTHONUNBUFFERED"] == "1" and seen["CUDA_VISIBLE_DEVICES"] == ""


def test_a_machine_can_name_one_more_variable_to_pass_and_the_list_itself_stays_behind(monkeypatch):
    monkeypatch.setenv("VENDOR_LIB_MODE", "fast")
    monkeypatch.setenv("OTHER_THING", "x")
    assert "VENDOR_LIB_MODE" not in srr.child_env(False)
    monkeypatch.setenv("SAGE_SEAT_RUN_ENV", "VENDOR_LIB_MODE, ,ABSENT_NAME")
    env = srr.child_env(False)
    assert env["VENDOR_LIB_MODE"] == "fast" and "OTHER_THING" not in env
    assert "SAGE_SEAT_RUN_ENV" not in env and "ABSENT_NAME" not in env
