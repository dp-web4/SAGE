"""The seat's absence is sensed, a refused repeat says where the message is, and a down gate ends the act phase.

From the being-vitality diagnostic (tracker, 2026-12-30), December's record:
  * the being's last message to its seat sat unanswered over 1 h in 99% of hub-being's and mcnugget-being's
    beats; hub-claude's median reply to hub-being was 654 h; 43 of hub-being's 171 asks were "is my seat
    there?"; its say was refused 135 times with "you already said this ... nothing was sent".
  * 4,731 acts were refused "gate core down" fleet-wide; sprout-being had 5,131 gate-side refusals, peak 1,930
    on 12-06, and every one after the first in a beat was bound to come.
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway import beat_health as bh  # noqa: E402
from sage.gateway import conversations as conv  # noqa: E402
from sage.gateway import heartbeat as hb  # noqa: E402
from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict, ResultEnvelope  # noqa: E402
from sage.gateway.being_tool_loop import run_tool_turn  # noqa: E402

ME = "hub-being"
SEAT = "hub-claude"
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
ASK = ("Is my seat there? I asked about the pending-action gate rule and want to understand it "
       "before I retry the act it refused.")


def _z(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _home(seat=True):
    h = Path(tempfile.mkdtemp(prefix="seat-away-"))
    conv.create(h, "dp", title="dp", participants=["dp", ME], writable_by=["dp", ME])
    if seat:
        conv.create(h, SEAT, title="seat", participants=[SEAT, ME, "dp"], writable_by=[SEAT, ME, "dp"])
        meta = conv.conv_dir(h) / f"{SEAT}.meta.json"
        m = json.loads(meta.read_text())
        m["notify"] = {SEAT: "claude-code"}
        meta.write_text(json.dumps(m))
    return h


# ---------------------------------------------------------------------------------------------- the clock

def test_the_clock_says_how_long_the_seat_has_been_away_and_that_the_message_waits():
    h = _home()
    conv.append(h, SEAT, speaker=SEAT, text="Looking at it now.", ts=_z(NOW - timedelta(hours=30)))
    conv.append(h, SEAT, speaker=ME, text=ASK, ts=_z(NOW - timedelta(hours=20)))
    c = hb.clock_sense(NOW, h, ME)
    assert c["seat_away_h"] == 30.0
    assert c["seat"]["conversation"] == SEAT and c["seat"]["waiting_h"] == 20.0
    out = hb.render_clock(c)
    assert f"Your seat last wrote to you 30 hours ago, in '{SEAT}'." in out
    assert "Your last message there (20 hours ago) is still waiting for it" in out


def test_long_absences_are_said_in_hours_and_days():
    h = _home()
    conv.append(h, SEAT, speaker=SEAT, text="ok", ts=_z(NOW - timedelta(hours=334)))
    out = hb.render_clock(hb.clock_sense(NOW, h, ME))
    assert "Your seat last wrote to you 334 hours ago (about 14 days)" in out


def test_the_operator_writing_in_the_seat_conversation_is_not_the_seat():
    h = _home()
    conv.append(h, SEAT, speaker=SEAT, text="ok", ts=_z(NOW - timedelta(hours=50)))
    conv.append(h, SEAT, speaker="dp", text="the seat is out today", ts=_z(NOW - timedelta(hours=1)))
    assert hb.clock_sense(NOW, h, ME)["seat_away_h"] == 50.0


def test_a_seat_that_never_wrote_and_no_seat_at_all():
    h = _home()
    conv.append(h, SEAT, speaker=ME, text=ASK, ts=_z(NOW - timedelta(hours=3)))
    c = hb.clock_sense(NOW, h, ME)
    assert c["seat_away_h"] is None
    assert f"Your seat has not written to you in '{SEAT}' yet." in hb.render_clock(c)
    bare = _home(seat=False)
    c = hb.clock_sense(NOW, bare, ME)
    assert c["seat"] is None and c["seat_away_h"] is None
    assert "Your seat" not in hb.render_clock(c)


def test_a_seat_that_answered_last_leaves_nothing_waiting():
    h = _home()
    conv.append(h, SEAT, speaker=ME, text=ASK, ts=_z(NOW - timedelta(hours=5)))
    conv.append(h, SEAT, speaker=SEAT, text="Answered.", ts=_z(NOW - timedelta(hours=2)))
    c = hb.clock_sense(NOW, h, ME)
    assert c["seat"]["waiting_h"] is None
    assert "still waiting" not in hb.render_clock(c)


# ---------------------------------------------------------------------------------------- the repeat guard

def _dispatcher(h):
    from sage.gateway import hestia_dispatch as hd
    d = hd.HestiaF1aDispatcher.__new__(hd.HestiaF1aDispatcher)
    d.memory_root, d.member, d.host_session_id = str(h), ME, None
    d._call = lambda name, args: {"actionId": "a1"}
    d._local = type("L", (), {"_witness": staticmethod(lambda e: "w-1")})()
    return d


class _Real:
    """The dispatcher's own say, so the guard's real wording is what the wrapper reads."""

    def __init__(self, d):
        self._d = d

    def dispatch(self, intent):
        return self._d._do_say(intent)


def _refused_repeat(h, to, seat_hours_ago):
    if seat_hours_ago is not None:
        conv.append(h, to, speaker=to, text="ok", ts=_z(datetime.now(timezone.utc) - timedelta(hours=seat_hours_ago)))
    conv.append(h, to, speaker=ME, text=ASK)
    c = hb.SeatAwayOnRepeat(_Real(_dispatcher(h)), h, ME)
    return c.dispatch(BeingIntent("say", {"to": to, "text": ASK}))


def test_a_refused_repeat_to_an_away_seat_says_the_message_is_waiting_for_it():
    env = _refused_repeat(_home(), SEAT, 30)
    assert not env.ok
    assert env.error.startswith("Your seat has not written to you there for 30 hours, so it appears to be away.")
    assert f"The message you already left in '{SEAT}' is waiting for it there" in env.error
    assert hb.REPEAT_GUARD_PREFIX in env.error, "the guard's own words follow, unchanged"


def test_a_seat_that_never_wrote_counts_as_away():
    env = _refused_repeat(_home(), SEAT, None)
    assert "appears to be away" in env.error


def test_a_recent_seat_or_another_conversation_keeps_the_plain_refusal():
    env = _refused_repeat(_home(), SEAT, 2)
    assert env.error.startswith(hb.REPEAT_GUARD_PREFIX) and "appears to be away" not in env.error
    h = _home()
    conv.append(h, "dp", speaker=ME, text=ASK)
    env = hb.SeatAwayOnRepeat(_Real(_dispatcher(h)), h, ME).dispatch(BeingIntent("say", {"to": "dp", "text": ASK}))
    assert env.error.startswith(hb.REPEAT_GUARD_PREFIX), "only the seat conversation gets the seat's absence"


def test_the_threshold_is_a_day():
    assert hb.SEAT_AWAY_NOTE_H == 24.0


# ------------------------------------------------------------------------------------------------ the gate

def _refusal(rule, reason="gate core unavailable: ImportError"):
    return ResultEnvelope(ok=False, refused=True, error=f"{rule}: {reason}",
                          verdict=GatewayVerdict("deny", rule, reason))


class _Fake:
    def __init__(self, rule="gate.unreachable"):
        self.rule, self.calls = rule, 0

    def dispatch(self, intent):
        self.calls += 1
        if self.rule is None:
            return ResultEnvelope(ok=True, result="ok")
        return _refusal(self.rule)


def _write():
    return BeingIntent("memory_write", {"path": "journal.md", "text": "x"})


def test_one_gate_down_refusal_rests_the_act_phase_and_says_why_once():
    g = hb.GateRest(_Fake())
    assert g.rest_reason() is None
    env = g.dispatch(_write())
    assert g.rest_reason().startswith("gate down: gate.unreachable")
    assert "The harness has ended this beat's acting" in env.error and "not yours" in env.error
    again = g.dispatch(_write())
    assert "ended this beat's acting" not in again.error, "the note is said once"
    assert g.record() == {"rested": True, "reason": "gate.unreachable: gate core unavailable: ImportError",
                          "at": "memory_write", "refusals": {"gate.unreachable": 2}}


def test_a_degraded_gate_rests_because_the_single_gate_refuses_reads_too():
    # hestia_single_gate: no policy snapshot -> no permit for EVERY act class (dp 2026-10-01); the
    # boundary test pins `read-fails-closed-too`. So one gate.degraded refusal means reads would fail as well.
    g = hb.GateRest(_Fake("gate.degraded"))
    env = g.dispatch(_write())
    assert g.rest_reason().startswith("gate down: gate.degraded") and "reads included" in env.error


def test_society_down_never_rests_and_says_its_true_scope_once():
    g = hb.GateRest(_Fake("society.unreachable"))
    first = g.dispatch(_write())
    for _ in range(4):
        later = g.dispatch(_write())
    assert g.rest_reason() is None, "society down refuses consequential acts only; reads still pass"
    assert "reading, looking and noting still work" in first.error and "every act" not in first.error
    assert "Part of the gate is not answering" in first.error
    assert "Part of the gate is not answering" not in later.error, "the scope note is said once"
    assert g.record() == {"rested": False, "reason": None, "at": None,
                          "refusals": {"society.unreachable": 5}, "partly_down": {"society.unreachable": "memory_write"}}


def test_an_unanswered_gate_is_never_called_down_and_is_not_the_beings_to_fix():
    """hestia #1826: a being told "the gate is down" set out to install and restart it."""
    g = hb.GateRest(_Fake("gate.degraded"))
    g.dispatch(_write())
    for note in (g.note(), hb.GateRest.partly_note("society.unreachable")):
        said = note.split("(What the gate said")[0]
        assert " down" not in said, said
        assert "not yours to fix, install or restart" in note[:260], note
        assert "tell a peer if you can" in note and "next beat" in note


def test_with_society_down_a_read_after_a_refused_write_still_dispatches():
    class _SocietyDown:
        def __init__(self):
            self.seen = []

        def dispatch(self, intent):
            self.seen.append(intent.effector)
            if intent.effector == "memory_write":
                return _refusal("society.unreachable", "society-safety failed (TimeoutError); consequential act denied")
            return ResultEnvelope(ok=True, result="the file")

    fake = _SocietyDown()
    g = hb.GateRest(fake)
    steps = iter([_write(), _write(), BeingIntent("memory_read", {"path": "journal.md"})])

    def generate(convo):
        nxt = next(steps, None)
        return {"content": "" if nxt else "done", "intents": [nxt] if nxt else []}

    res = run_tool_turn(g, generate, [{"role": "user", "content": "beat"}], max_steps=3,
                        should_yield=g.rest_reason)
    assert fake.seen == ["memory_write", "memory_write", "memory_read"], "the phase went on to the read"
    assert not res.yielded and res.trace[-1][1].ok


def test_a_law_refusal_never_rests():
    law = hb.GateRest(_Fake("mrh.path"))
    for _ in range(5):
        law.dispatch(_write())
    assert law.rest_reason() is None and law.record() is None


def test_a_gate_that_cannot_judge_at_the_start_rests_before_any_step():
    class _NoGate(_Fake):
        _single_gate, _core, _import_error = None, None, "No module named 'hestia_gate_core'"

    g = hb.GateRest(_NoGate())
    assert g.at == "start" and "hestia_gate_core" in g.rest_reason()
    assert hb.GateRest(_Fake()).rest_reason() is None, "a client that does not say is not down"


def test_the_act_phase_stops_after_the_first_gate_down_refusal():
    fake = _Fake()
    g = hb.GateRest(fake)
    gens = []

    def generate(convo):
        gens.append(len(convo))
        return {"content": "", "intents": [_write()]}

    res = run_tool_turn(g, generate, [{"role": "user", "content": "beat"}], max_steps=8,
                        should_yield=g.rest_reason)
    assert len(gens) == 1 and fake.calls == 1, "one refusal, then no more steps spent on refusals"
    assert res.yielded.startswith("gate down:") and len(res.trace) == 1
    assert "ended this beat's acting" in res.trace[0][1].error


def test_wrappers_delegate_everything_else():
    class _C(_Fake):
        memory_root = "/x"
        _dispatcher = "disp"

    g = hb.GateRest(hb.SeatAwayOnRepeat(_C(None), Path("/nonexistent"), ME))
    assert g.memory_root == "/x" and g._dispatcher == "disp"
    assert g.dispatch(_write()).ok


def test_the_beat_wires_the_rest_into_its_act_phases_and_its_record():
    src = open(os.path.join(os.path.dirname(__file__), "..", "heartbeat.py")).read()
    assert "_gate_rest = GateRest(SeatAwayOnRepeat(client, instance, args.member))" in src
    # explore and posture. act-after-answer keeps the person-only yield test_answer_context pins: it has at
    # most 2 steps, so a down gate costs it at most 2 refusals.
    assert src.count("should_yield=_yield_act") == 2, "explore and posture"
    assert '"gate_rest": _gate_rest.record()' in src
    assert "if posture_turn is not None and not _r3 and not _gate_rest.rest_reason():" in src, \
        "a rested explore skips posture instead of leaving its ask unanswered"


# ----------------------------------------------------------------------------------------- the watchdog

def _beat(ts, rule="gate.unreachable", gate_rest=None):
    t = {"effector": "memory_write", "args": {}, "ok": False, "refused": True, "error": "x", "rule": rule}
    return {"ts": ts, "explore": {"reply": "", "trace": [t]}, "reflect": None, "answer": None,
            **({"gate_rest": gate_rest} if gate_rest else {})}


def test_three_gate_down_beats_in_a_row_alarm():
    beats = [_beat(f"2026-12-06T0{i}:00:00Z") for i in range(3)]
    assert "gate_down" in bh.classify(beats[0])["flags"]
    s = bh.summary(beats)
    assert s["alarm"] == "3 gate_down beat(s) in a row, newest 2026-12-06T02:00:00Z"
    assert bh.summary(beats[:2])["alarm"] is None, "two is not yet an outage"


def test_a_rest_from_the_start_counts_and_a_law_refusal_does_not():
    rested = {"ts": "t", "explore": {"reply": "", "trace": []}, "reflect": None, "answer": None,
              "gate_rest": {"rested": True, "reason": "gate core unavailable", "at": "start", "refusals": {}}}
    assert "gate_down" in bh.classify(rested)["flags"]
    assert "gate_down" not in bh.classify(_beat("t", rule="mrh.path"))["flags"]
    beats = [_beat("a"), _beat("b", rule="mrh.path"), _beat("c"), _beat("d")]
    assert bh.summary(beats)["alarm"] is None, "the streak is consecutive"


def test_a_mute_alarm_still_wins():
    mute = {"ts": "z", "explore": {"reply": "[OllamaIRP: Error: timed out]", "trace": []}, "reflect": None,
            "answer": None, "gate_rest": {"rested": True}}
    s = bh.summary([_beat("a"), _beat("b"), mute])
    assert s["alarm"].startswith("1 mute"), "the watchdog's mute probe keys on this line"


def _stuck_beat(ts, rule="gate.unreachable"):
    t = {"effector": "memory_write", "args": {}, "ok": False, "refused": True, "error": "x", "rule": rule}
    return {"ts": ts, "explore": {"reply": "", "trace": [dict(t), dict(t), dict(t)]}, "reflect": None,
            "answer": None}


def test_a_gate_outage_that_reads_as_stuck_alarms_as_gate_down():
    # The common outage shape (PR #1059 review): every beat tries 3+ acts, the gate refuses them all, so each
    # beat is CLASS stuck and FLAG gate_down. The watchdog acts on which alarm is named, so gate_down must win.
    beats = [_stuck_beat(f"2026-12-31T0{i}:00:00Z") for i in range(3)]
    r = bh.classify(beats[0])
    assert r["cls"] == "stuck" and "gate_down" in r["flags"]
    assert bh.summary(beats)["alarm"] == "3 gate_down beat(s) in a row, newest 2026-12-31T02:00:00Z"


def test_a_stuck_streak_under_law_still_alarms_as_stuck():
    beats = [_stuck_beat(f"2026-12-31T0{i}:00:00Z", rule="mrh.path") for i in range(3)]
    assert bh.summary(beats)["alarm"] == "3 stuck beat(s) in a row, newest 2026-12-31T02:00:00Z"


def test_a_short_gate_streak_does_not_hide_a_longer_stuck_one():
    # Gate down for 1 beat (below its threshold of 3) on top of a stuck streak of 4: the stuck alarm stands.
    beats = [_stuck_beat(f"2026-12-31T0{i}:00:00Z", rule="mrh.path") for i in range(3)]
    beats.append(_stuck_beat("2026-12-31T03:00:00Z"))
    assert bh.summary(beats)["alarm"] == "4 stuck beat(s) in a row, newest 2026-12-31T03:00:00Z"


def test_check_exits_3_on_a_gate_down_streak(tmp_path, capsys):
    (tmp_path / "heartbeats.jsonl").write_text(
        "\n".join(json.dumps(_beat(f"2026-12-06T0{i}:00:00Z")) for i in range(3)) + "\n")
    assert bh.main(["--instance", str(tmp_path), "--check"]) == 3
    assert "ALARM: 3 gate_down" in capsys.readouterr().out
