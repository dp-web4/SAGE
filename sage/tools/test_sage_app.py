"""sage_app's data layer (the window itself needs a display and is exercised by hand)."""
import json

from sage.tools import sage_app


def _fake(routes):
    calls = []

    def fetch(path, body=None, timeout=3.0):
        calls.append(path)
        for prefix, val in routes.items():
            if path.startswith(prefix):
                return val
        return {}, "HTTP 404"
    fetch.calls = calls
    return fetch


def test_gather_falls_back_to_the_first_conversation_and_reads_the_stream(tmp_path):
    (tmp_path / "output_stream.jsonl").write_text(
        json.dumps({"k": "beat", "t": 1.0, "beat": "b1"}) + "\n" + json.dumps({"k": "end", "t": 2.0}) + "\n")
    f = _fake({
        "/health": ({"model": "m"}, None), "/status": ({}, None), "/body": ({"line": "x"}, None),
        "/conversations/dp": ({"meta": {"id": "dp"}, "turns": []}, None),
        "/conversations": ({"instance": str(tmp_path), "conversations": [{"id": "dp"}, {"id": "room"}]}, None),
    })
    snap = sage_app.gather("gone", fetch=f)
    assert snap["conv_id"] == "dp"                     # a vanished selection never targets another by index
    assert f.calls[-1].startswith("/conversations/dp?limit=")
    assert [e["k"] for e in snap["events"]] == ["beat", "end"]


def test_gather_without_daemon_reads_only_the_stream(tmp_path):
    f = _fake({})
    snap = sage_app.gather("dp", instance_override=str(tmp_path), fetch=f, with_daemon=False)
    assert f.calls == [] and snap["events"] == [] and snap["instance"] == str(tmp_path)


def test_gather_body_error_is_unavailable_not_zero():
    f = _fake({"/health": ({}, None), "/status": ({}, None), "/body": ({}, "URLError: refused"),
               "/conversations": ({}, "URLError: refused")})
    snap = sage_app.gather(None, fetch=f)
    assert snap["body"] == {"unavailable": "URLError: refused"}
    assert snap["conv_id"] is None and snap["conv"] == {}


def test_overview_unsensed_memory_is_none_not_zero():
    ov = sage_app.overview({"atp_level": 40}, {}, {"unavailable": "no answer"})
    assert ov["ram_frac"] is None and ov["ram_text"] == "memory not sensed"
    assert abs(ov["atp_frac"] - 0.4) < 1e-9
    assert any("not sensed" in l for l in ov["lines"])


def test_overview_memory_and_beat():
    gib = 1024 ** 3
    body = {"line": "CPU 5%", "memory": {"total_bytes": {"value": 8 * gib}, "used_bytes": {"value": 6 * gib},
                                         "available_bytes": {"value": 512 * 1024 ** 2}}}
    status = {"metabolic_state": "wake", "atp_percentage": 150,
              "beats": {"current": {"phase": "act", "age_secs": 12, "beat_id": "b"}}}
    ov = sage_app.overview({}, status, body)
    assert ov["ram_frac"] == 0.75 and "512 MiB available" in ov["ram_text"]
    assert ov["atp_frac"] == 1.0                       # clamped for the bar; the label keeps the number
    assert ov["state"] == "wake" and "phase act" in ov["beat"]
    rest = sage_app.overview({}, {"beats": {"since_last_beat_end_secs": 300}}, {})
    assert rest["beat"].startswith("resting") and "5m" in rest["beat"]


def test_conversation_label_shows_waiting():
    assert sage_app.conversation_label({"id": "dp", "count": 3, "awaiting_being": 2}) == "dp  (3)  +2"
    assert sage_app.conversation_label({"id": "room", "count": 1}) == "room  (1)"


def test_desktop_entry_runs_the_module_from_the_checkout():
    e = sage_app.desktop_entry("/repo", "/usr/bin/python3")
    assert "Exec=/usr/bin/python3 -m sage.tools.sage_app\n" in e
    assert "Path=/repo\n" in e and e.startswith("[Desktop Entry]\n") and "Terminal=false" in e


def test_install_desktop_writes_under_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = sage_app.install_desktop()
    assert path == str(tmp_path / ".local" / "share" / "applications" / "sage.desktop")
    assert "-m sage.tools.sage_app" in open(path).read()
