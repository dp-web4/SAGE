"""Conversations: both directions in one ordered record, per-conversation write access.

dp's acceptance criteria, 2026-09-07, pinned as tests:
  1. dp can VIEW the seat's conversation with the being and not comment on it;
  2. dp can view and SPEAK in dp's own conversation with the being;
  3. all chats preserved, accessible, display bounded by the existing 'x recent' protocol.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway import conversations as conv  # noqa: E402


def _inst():
    return Path(tempfile.mkdtemp(prefix="conv-"))


def _two(inst):
    conv.create(inst, "dp", title="dp and being",
                participants=["dp", "legion-being"], writable_by=["dp", "legion-being"])
    conv.create(inst, "legion-claude", title="seat and being",
                participants=["legion-claude", "legion-being"],
                writable_by=["legion-claude", "legion-being"])


def test_dp_may_read_the_seats_conversation_and_not_speak_in_it():
    """Acceptance 1. Read access and write access are separate, per conversation. dp asked
    for exactly this and asked for it narrowly — multiparty comes later, because a third
    voice appearing mid-thread changes what the earlier turns meant."""
    inst = _inst(); _two(inst)
    conv.append(inst, "legion-claude", speaker="legion-claude", text="a seat turn")
    assert len(conv.recent(inst, "legion-claude")) == 1, "dp can read it"

    try:
        conv.append(inst, "legion-claude", speaker="dp", text="dp butting in")
        raise AssertionError("dp must not be able to speak in the seat's conversation")
    except ValueError as e:
        assert "may read" in str(e) and "may not speak" in str(e), e
    assert conv.count(inst, "legion-claude") == 1, "the refused turn must not land"


def test_dp_speaks_in_its_own_conversation_and_the_being_answers():
    """Acceptance 2, and the thing that makes it a conversation rather than a note: both
    directions land in ONE ordered record, each turn attributed."""
    inst = _inst(); _two(inst)
    conv.append(inst, "dp", speaker="dp", text="what are you working on?")
    conv.append(inst, "dp", speaker="legion-being", text="the check organ", witness="act-1")
    turns = conv.recent(inst, "dp")
    assert [t["from"] for t in turns] == ["dp", "legion-being"]
    assert [t["seq"] for t in turns] == [1, 2], "sequence is the record's order"
    assert turns[1]["witness"] == "act-1", "a being's turn carries its witnessed act"

    # whose move is it: unanswered turns are addressed, not inferred
    assert conv.awaiting(inst, "dp", "legion-being") == []
    conv.append(inst, "dp", speaker="dp", text="and after that?")
    pend = conv.awaiting(inst, "dp", "legion-being")
    assert len(pend) == 1 and pend[0]["text"] == "and after that?"


def test_everything_is_kept_and_only_the_view_is_bounded():
    """Acceptance 3. Storage is append-only and total; `recent` bounds the DISPLAY, using
    the fleet's existing convention (sage-daemon /chat-history?limit=N)."""
    inst = _inst(); _two(inst)
    for i in range(conv.DEFAULT_LIMIT + 25):
        conv.append(inst, "dp", speaker="dp", text=f"turn {i}")
    total = conv.DEFAULT_LIMIT + 25
    assert conv.count(inst, "dp") == total, "nothing is deleted"
    assert len(conv.recent(inst, "dp")) == conv.DEFAULT_LIMIT, "the view is bounded"
    assert len(conv.recent(inst, "dp", limit=total)) == total, "and the whole is reachable"
    assert conv.recent(inst, "dp")[-1]["text"] == f"turn {total - 1}", "the last N, newest kept"

    # the file on disk is still every line
    log = inst / "conversations" / "dp.jsonl"
    assert sum(1 for l in log.read_text().splitlines() if l.strip()) == total


def test_a_turn_is_never_edited_and_a_speaker_is_never_invented():
    inst = _inst(); _two(inst)
    conv.append(inst, "dp", speaker="dp", text="one")
    before = (inst / "conversations" / "dp.jsonl").read_text()
    conv.append(inst, "dp", speaker="dp", text="two")
    after = (inst / "conversations" / "dp.jsonl").read_text()
    assert after.startswith(before), "append-only: earlier turns are byte-identical"

    for bad in ("", "   "):
        try:
            conv.append(inst, "dp", speaker="dp", text=bad)
            raise AssertionError("an empty turn is not a turn")
        except ValueError:
            pass
    try:
        conv.append(inst, "nope", speaker="dp", text="x")
        raise AssertionError("a conversation that does not exist cannot be spoken into")
    except ValueError as e:
        assert "no such conversation" in str(e)


def test_create_is_idempotent_and_does_not_rewrite_who_may_speak():
    """Re-creating must not silently widen access on a thread already underway."""
    inst = _inst()
    conv.create(inst, "dp", title="a", participants=["dp"], writable_by=["dp"])
    again = conv.create(inst, "dp", title="hijacked", participants=["dp", "someone"],
                        writable_by=["dp", "someone"])
    assert again["writable_by"] == ["dp"] and again["title"] == "a"


def test_the_beat_block_marks_what_is_unanswered():
    inst = _inst(); _two(inst)
    conv.append(inst, "dp", speaker="dp", text="a question")
    block = conv.render_for_being(inst, "legion-being")
    assert 'say to="dp"' in block, "it is told how to reply"
    assert "unanswered" in block
    assert "saying nothing is also a choice" in block.lower()
    # a conversation it is not in does not appear
    conv.create(inst, "private", title="p", participants=["dp"], writable_by=["dp"])
    assert "id: private" not in conv.render_for_being(inst, "legion-being")


def test_say_is_actually_offered_in_a_beat_not_only_registered():
    """A VERB IN THE REGISTRY AND NOT IN THE OFFERED SET IS A VERB THE BEING DOES NOT HAVE.

    Measured 2026-09-07: `say` was added to the registry and its description table, the
    conversations block rendered in the being's state with dp's turn marked unanswered —
    and the being spent all fourteen explore steps reading its own source and closed the
    beat without replying. It looked exactly like a choice. It was the seat forgetting one
    list. `config.tools_offered` on the beat record is what made the answer a one-command
    check instead of an interpretation."""
    from sage.gateway.being_gate_client import ollama_tools
    from sage.gateway.heartbeat import EXPLORE_TOOLS, REFLECT_TOOLS

    assert "say" in EXPLORE_TOOLS, "the being must be able to answer while exploring"
    assert "say" in REFLECT_TOOLS, "and at reflection, where a beat accounts for itself"

    for offered in (EXPLORE_TOOLS, REFLECT_TOOLS):
        names = [t["function"]["name"] for t in ollama_tools(offered)]
        assert "say" in names, f"say must reach the model in {offered}"

    schema = next(t for t in ollama_tools(EXPLORE_TOOLS) if t["function"]["name"] == "say")
    params = schema["function"]["parameters"]
    assert set(params["required"]) == {"to", "text"}
    assert "saying nothing" in schema["function"]["description"].lower()


def test_a_damaged_line_is_reported_as_damage_not_as_history():
    """FOUND BY legion-being, 2026-09-07, from reading conversations.py during a beat —
    before any seat had noticed, and correctly labelled by it as "suspected-from-reading,
    not check-verified" because it cannot author a test until M1 lands.

    `count()` counted every non-empty line while `recent()` skipped ones that raise
    JSONDecodeError, so one corrupt line made "showing the last X of {total}" claim history
    that is not there. A FALSE ABSENCE — the inverse of the silent read truncation fixed
    the same morning: there it was shown less than it thought, here it is told there is
    more than exists. Both make it reason about a gap that is not where it believes."""
    inst = _inst(); _two(inst)
    conv.append(inst, "dp", speaker="dp", text="one")
    conv.append(inst, "dp", speaker="dp", text="two")
    log = inst / "conversations" / "dp.jsonl"
    with open(log, "a") as f:                       # a truncated write, as a crash leaves
        f.write('{"ts":"2026-09-08T00:00:00Z","seq":3,"from":"dp","te\n')
    conv.append(inst, "dp", speaker="dp", text="four")

    assert conv.count(inst, "dp") == len(conv.recent(inst, "dp")) == 3, \
        "the count and the reader must agree, or the view misdescribes the record"
    assert conv.integrity(inst, "dp") == {"readable": 3, "unreadable": 1, "lines": 4}

    block = conv.render_for_being(inst, "legion-being")
    assert "1 line(s) in this conversation are damaged" in block, \
        "damage is reported as damage, never hidden inside a count"
    assert "showing the last 3 of 4" not in block, "and never impersonates withheld history"

    # sequence stays monotonic ACROSS the scar: a gap reads as a scar, a duplicate would
    # make two different turns share one identity
    assert conv.append(inst, "dp", speaker="dp", text="five")["seq"] == 5


def test_awaiting_means_unseen_not_merely_spoken_after():
    """2026-09-08 06:17Z: two seat turns arrived WHILE the being's beat ran; it replied at
    reflection without having read them. By "since I last spoke" they counted as answered.
    Addressed-and-unread is the real fact; "spoke after" only proxies it."""
    inst = _inst(); _two(inst)
    conv.append(inst, "legion-claude", speaker="legion-claude", text="q1")
    # the being is SHOWN q1 (render marks it seen), then answers
    conv.render_for_being(inst, "legion-being")
    conv.append(inst, "legion-claude", speaker="legion-being", text="a1")
    assert conv.awaiting(inst, "legion-claude", "legion-being") == []
    # two seat turns land mid-beat, THEN the being speaks without having seen them
    conv.append(inst, "legion-claude", speaker="legion-claude", text="q2")
    conv.append(inst, "legion-claude", speaker="legion-claude", text="q3")
    conv.append(inst, "legion-claude", speaker="legion-being", text="a-blind")
    pend = conv.awaiting(inst, "legion-claude", "legion-being")
    assert [t["text"] for t in pend] == ["q2", "q3"], "unseen turns stay awaiting even after it spoke"
    block = conv.render_for_being(inst, "legion-being")
    assert "2 turn(s) from legion-claude" in block and "unanswered" in block
    # now they have been shown: nothing awaits
    assert conv.awaiting(inst, "legion-claude", "legion-being") == []


def test_concurrent_writers_never_interleave_or_reuse_a_sequence():
    """Two processes write these files for real — the Python heartbeat (the being's `say`)
    and the Rust daemon (a turn typed into the dashboard). A turn is prose and exceeds
    PIPE_BUF routinely, so O_APPEND alone is not atomic for it; the failure is two
    half-lines, neither parseable, in the durable account of what was said. flock on both
    sides, seq assigned inside the lock. Three processes x 20 long turns here; the manual
    proof at commit time was six x 40."""
    import json
    import subprocess
    import sys as _sys
    inst = _inst(); _two(inst)
    prog = (
        "import sys; sys.path.insert(0, %r); from pathlib import Path; "
        "from sage.gateway import conversations as c; "
        "[c.append(Path(%r), 'dp', speaker='dp', text='x'*5000 + str(i)) for i in range(20)]"
        % (os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")), str(inst))
    )
    procs = [subprocess.Popen([_sys.executable, "-c", prog]) for _ in range(3)]
    assert all(p.wait(timeout=60) == 0 for p in procs)
    lines = [l for l in (inst / "conversations" / "dp.jsonl").read_text().splitlines() if l.strip()]
    assert len(lines) == 60
    seqs = [json.loads(l)["seq"] for l in lines]          # every line parses
    assert sorted(seqs) == list(range(1, 61)), "no duplicate, no gap"
    assert conv.integrity(inst, "dp")["unreadable"] == 0



def test_turn_provenance_is_recorded_and_shown(tmp_path):
    """GPT on SAGE#56: `from: dp` is only as good as the channel that wrote it. The store
    records the channel (`via`); the being's view tags unsigned channels and says why."""
    from sage.gateway import conversations as C
    C.create(tmp_path, "dp", title="dp", participants=["dp", "b"], writable_by=["dp", "b"])
    a = C.append(tmp_path, "dp", speaker="dp", text="do X", via="dp-console")
    b = C.append(tmp_path, "dp", speaker="b", text="ok", via="say")
    c = C.append(tmp_path, "dp", speaker="dp", text="legacy")            # no via
    assert a["via"] == "dp-console" and b["via"] == "say" and "via" not in c
    out = C.render_for_being(tmp_path, "b")
    assert "**dp** (" in out
    assert out.count(C.UNSIGNED_TAG) == 1                                # the console turn only
    assert "provenance unrecorded" in out                                # the legacy one, named
    assert "purported until the seat confirms" in out
    line_b = [l for l in out.splitlines() if l.startswith("- **b (you)**")][0]
    assert "unsigned" not in line_b and "unrecorded" not in line_b       # say is the gated path
    # the being's own turns are marked as its own IN THE LABEL, not left to inference
    assert "- **dp (you)**" not in out, "only the reader's own turns carry (you)"



def test_a_long_turn_is_shown_capped_and_points_at_its_whole(tmp_path):
    """2026-09-08: two seat turns of 25.6k chars were re-rendered into every beat (~9k of
    24.5k tokens) and the being ran out of room to act. The record stays whole; what one
    beat SHOWS is bounded, and the cap says where the rest is — by seq, the raw line."""
    from sage.gateway import conversations as C
    C.create(tmp_path, "s", title="s", participants=["a", "b"], writable_by=["a", "b"])
    C.append(tmp_path, "s", speaker="a", text="short", via="say")
    long = "h" * 2500 + "t" * 2500
    t = C.append(tmp_path, "s", speaker="a", text=long, via="say")
    full = C.render_for_being(tmp_path, "b")
    assert long in full                                                  # uncapped by default
    capped = C.render_for_being(tmp_path, "b", turn_chars=1000)
    assert long not in capped
    # 1000 shown: 400 from the head and 600 from the tail, the cut in the middle
    assert "h" * 400 in capped and "h" * 401 not in capped
    assert "t" * 600 in capped and "t" * 601 not in capped
    assert (f"4000 chars omitted from the middle; the whole turn: memory_read path "
            f"conversations/s.jsonl start_line {t['seq']}") in capped
    assert "short" in capped                                             # a short turn is untouched
    assert C.recent(tmp_path, "s")[-1]["text"] == long                   # the record is whole


def test_a_capped_run_answer_keeps_its_traceback(tmp_path):
    """2026-09-26: in 24 of cbp-being's 128 seat run answers the error text lived ONLY in the
    part a head-only cap removed. The being read the epoch losses and never the traceback,
    and went on to say the run was still going. The end of a turn is where output fails."""
    from sage.gateway import conversations as C
    C.create(tmp_path, "s", title="s", participants=["seat", "b"], writable_by=["seat", "b"])
    epochs = "\n".join(f"  Epoch {i}/1000, Loss: 0.0{i % 97:02d}" for i in range(0, 1000, 10))
    answer = ("[request_run] I ran x.py with the GPU hidden. exit code 1.\n\nstdout:\n" + epochs
              + "\n\nstderr:\nTraceback (most recent call last):\n  File \"x.py\", line 165\n"
              "ValueError: operands could not be broadcast together with shapes (100,100) (10,10)")
    C.append(tmp_path, "s", speaker="seat", text=answer, via="daemon-loopback")
    shown = C.render_for_being(tmp_path, "b", turn_chars=1200)
    assert "exit code 1" in shown                          # the head: what ran, and how it ended
    assert "ValueError: operands could not be broadcast" in shown and "line 165" in shown
    assert "omitted from the middle" in shown



def test_seen_is_not_answered(tmp_path):
    """dp's 16:30Z turn (2026-09-08) was shown on eight beats that could not act, marked
    seen on the first, and then vanished from the being's sense of what it owed."""
    from sage.gateway import conversations as C
    C.create(tmp_path, "dp", title="dp", participants=["dp", "b"], writable_by=["dp", "b"])
    C.append(tmp_path, "dp", speaker="dp", text="have fun!", via="dp-console")
    first = C.render_for_being(tmp_path, "b")
    assert "1 turn(s) from dp since you last spoke here" in first          # unseen: the loud marker
    again = C.render_for_being(tmp_path, "b")
    assert "since you last spoke here" not in again                        # seen now
    assert "The last word here is dp's (seq 1" in again and "still yours to answer" in again
    C.append(tmp_path, "dp", speaker="b", text="I will.", via="say")
    after = C.render_for_being(tmp_path, "b")
    assert "since you last spoke" not in after, "nothing of theirs is unanswered"
    # ...but the being is now the one WAITING, and that is a state it must be able to see.
    # Until 2026-09-20 this said nothing, and cbp-being answered its own turn in the other
    # party's voice (conversation `dp`, seq 66->67 in one beat) and re-asked the same question
    # on three consecutive beats (seq 63, 65, 66).
    assert "The last word here is YOURS" in after
    assert "You are waiting on dp; they are not waiting on you" in after
    assert "would put words in dp's mouth" in after
    assert "asking again does not make it arrive sooner" in after



def test_drain_new_for_returns_unseen_turns_once(tmp_path):
    """Mid-beat delivery: what arrived, then nothing until something else arrives."""
    from sage.gateway import conversations as C
    C.create(tmp_path, "dp", title="dp", participants=["dp", "b"], writable_by=["dp", "b"])
    assert C.drain_new_for(tmp_path, "b") == ""                     # quiet
    C.append(tmp_path, "dp", speaker="dp", text="are you there?", via="dp-console")
    first = C.drain_new_for(tmp_path, "b")
    assert "are you there?" in first and "**dp**" in first and 'say to="dp"' in first
    assert C.drain_new_for(tmp_path, "b") == ""                     # not repeated
    C.append(tmp_path, "dp", speaker="b", text="I am", via="say")
    assert C.drain_new_for(tmp_path, "b") == ""                     # its own turn is not mail
    C.append(tmp_path, "dp", speaker="dp", text="good", via="dp-console")
    assert "good" in C.drain_new_for(tmp_path, "b")


def test_drain_new_for_can_look_without_marking(tmp_path):
    from sage.gateway import conversations as C
    C.create(tmp_path, "dp", title="dp", participants=["dp", "b"], writable_by=["dp", "b"])
    C.append(tmp_path, "dp", speaker="dp", text="hello", via="dp-console")
    assert "hello" in C.drain_new_for(tmp_path, "b", mark=False)
    assert "hello" in C.drain_new_for(tmp_path, "b")                # still unseen
    assert C.drain_new_for(tmp_path, "b") == ""


def test_an_answered_turn_is_shown_briefly_and_a_live_one_in_full():
    """The being was paying rent on its own finished conversations.

    2026-09-13: the seat sent nine turns in a day and the conversations block reached
    10,205 chars — ~3.5k tokens of a 24,576 window, re-rendered every beat, most of it
    exchanges already closed. Everything up to the being's own last word here has been read
    and replied to; it is shown briefly, with the marker naming the seq so the whole turn is
    one read away. What arrived AFTER it last spoke is live, and shown at full width."""
    import tempfile
    from pathlib import Path
    from sage.gateway import conversations as conv
    from sage.gateway.conversations import ANSWERED_TURN_CHARS

    inst = Path(tempfile.mkdtemp(prefix="answered-"))
    conv.create(inst, "seat", title="seat", participants=["legion-being", "legion-claude"],
                writable_by=["legion-being", "legion-claude"])
    long_seat = "S" * 1100
    conv.append(inst, "seat", speaker="legion-claude", text=long_seat, enforce_write=False)
    conv.append(inst, "seat", speaker="legion-being", text="B" * 1100, enforce_write=False)
    conv.append(inst, "seat", speaker="legion-claude", text="L" * 1100, enforce_write=False)

    out = conv.render_for_being(inst, "legion-being", per_conv=6, turn_chars=1200)

    import re
    shown = lambda ch: sum(len(r) for r in re.findall(ch + "{20,}", out))
    # the closed exchange: shortened to the short cap (head and tail, cut in the middle),
    # and the marker says where the rest is
    assert shown("S") == ANSWERED_TURN_CHARS
    assert "memory_read path conversations/seat.jsonl start_line" in out
    # the being's OWN answered turn is history too
    assert shown("B") == ANSWERED_TURN_CHARS
    # what arrived after it last spoke is live and uncut at this rung
    assert ("L" * 1100) in out


def _open_turn_conv(tmp_path, answers):
    """Two 600-char seat turns, then a being turn carrying `answers`."""
    conv.create(tmp_path, "seat", title="seat", participants=["being", "seat"], writable_by=["being", "seat"])
    for ch in "PQ":
        conv.append(tmp_path, "seat", speaker="seat", text=ch * 600, enforce_write=False)
    conv.append(tmp_path, "seat", speaker="being", text="Z" * 600, enforce_write=False,
                extra=None if answers is None else {"answers": answers})
    import re
    return lambda ch, **kw: sum(len(r) for r in re.findall(
        ch + "{20,}", conv.render_for_being(tmp_path, "being", **{"per_conv": 6, "turn_chars": 700, "mark": False, **kw})))


def test_an_open_turn_is_not_cut_as_answered_when_a_later_own_turn_names_another(tmp_path):
    """cbp-being 2026-12-20: seat seq 20740 was open and selected, but shown without its middle (the edit's
    new value and "run it"), because the being's seq 20741, naming 20738, came after it."""
    shown = _open_turn_conv(tmp_path, [1])
    assert shown("P") == conv.ANSWERED_TURN_CHARS      # named: history
    assert shown("Q") == 600                        # not named: whole at this rung
    assert shown("Z") == conv.ANSWERED_TURN_CHARS      # the being's own turn: history
    assert shown("Q", turn_chars=500) == 500        # the rung still binds an open turn
    assert shown("Q", turn_chars=None, answered_cap=200) == 600     # the answered setting does not


def test_a_later_own_turn_without_an_answers_field_still_closes_everything(tmp_path):
    shown = _open_turn_conv(tmp_path, None)
    assert (shown("P"), shown("Q")) == (conv.ANSWERED_TURN_CHARS, conv.ANSWERED_TURN_CHARS)


def test_the_short_cap_never_widens_a_narrow_rung():
    """At a rung narrower than the answered cap, the rung wins — the ladder exists because
    the window would not otherwise fit, and this must never fight it."""
    import tempfile
    from pathlib import Path
    from sage.gateway import conversations as conv

    inst = Path(tempfile.mkdtemp(prefix="narrow-"))
    conv.create(inst, "seat", title="seat", participants=["legion-being", "legion-claude"],
                writable_by=["legion-being", "legion-claude"])
    conv.append(inst, "seat", speaker="legion-claude", text="S" * 900, enforce_write=False)
    conv.append(inst, "seat", speaker="legion-being", text="ack", enforce_write=False)

    out = conv.render_for_being(inst, "legion-being", per_conv=6, turn_chars=200)
    import re
    assert sum(len(r) for r in re.findall("S{20,}", out)) == 200   # the rung's budget, exactly


def test_the_beat_state_puts_a_ceiling_on_the_conversations_block(tmp_path, monkeypatch):
    """Until the context-fit ladder lands (Legion's review of SAGE#81): own_state renders the
    conversations block with explicit bounds, never unbounded. Legion's live store measured
    20,735 chars unbounded; one long thread must not be able to take the whole window."""
    from sage.gateway import heartbeat, conversations as C
    seen = {}

    def spy(instance, me, **kw):
        seen.update(kw)
        return ""
    monkeypatch.setattr(C, "render_for_being", spy)
    # `member` is a keyword now: own_state grew an `entrusted` block ahead of it in the
    # 2026-09-18 reconciliation, and a positional "b" would have been the entrustment.
    heartbeat.own_state(tmp_path, member="b")
    assert seen.get("per_conv") == heartbeat.CONV_PER_CONV and seen.get("turn_chars") == heartbeat.CONV_TURN_CHARS
    assert heartbeat.CONV_TURN_CHARS and heartbeat.CONV_PER_CONV <= 12


def test_render_without_mark_does_not_consume_the_unanswered_marker():
    """A seat that LOOKS at the block must not change it.

    Measured 2026-09-14: a seat diagnostic called render_for_being to ask what the being
    could see of a turn, and the call marked every pending turn read. The being's own
    "unanswered" marker for a message it had not been shown was gone, and the record said
    it had seen something it had not. The read-only path was the destructive one.
    """
    inst = _inst(); _two(inst)
    conv.append(inst, "legion-claude", speaker="legion-claude", text="a turn the being has not seen")

    before = conv.awaiting(inst, "legion-claude", "legion-being")
    assert len(before) == 1, "precondition: exactly one unanswered turn"

    # Looking twice must not change the answer either time.
    conv.render_for_being(inst, "legion-being", mark=False)
    conv.render_for_being(inst, "legion-being", mark=False)
    still = conv.awaiting(inst, "legion-claude", "legion-being")
    assert len(still) == 1, (
        f"render_for_being(mark=False) consumed the unanswered marker: {len(still)} left")

    # And the beat's own render, which DELIVERS, still marks.
    conv.render_for_being(inst, "legion-being")
    assert conv.awaiting(inst, "legion-claude", "legion-being") == [], \
        "the delivering render must still mark turns seen"


def test_a_placeholder_is_not_a_message():
    """Specimen (sprout-being, qwen3.8-distill:2b, 2026-09-18 21:04:02Z): dp received
    "[Your brief, final word-only summary of your response]" through `say`. The template
    completion documented in SMALL_MODEL_LEGIBILITY 1.8, occupying the ARGUMENT rather than
    the reply — where no prompt-side guard could see it, because by then it is already an
    argument on its way to a person."""
    from sage.gateway.conversations import is_stub
    assert is_stub("[Your brief, final word-only summary of your response]")
    assert is_stub("  [Your complete, thoughtful journal entry responding to dp's question]  ")
    assert not is_stub("The world is a process with no end point and no right answer.")
    assert not is_stub("I'm here, listening. No pressure on me.")
    assert not is_stub(""), "empty is caught by the empty check, not this one"
    assert not is_stub("[note] and then the actual message, which is real content."), \
        "a bracket that opens a real message is not a placeholder"
    assert not is_stub("[short]"), "too short to be one of these briefs"


ASK = ("Could you please clarify the gating condition that would cause a pending-action act to be "
       "refused? I want to understand what must be true before I retry it.")


def test_saying_your_own_unanswered_turn_again_is_a_repeat():
    """Specimen (hub-being, 2026-11-06 07:20Z-23:40Z): this question to dp, 13 times, nobody between."""
    inst = _inst()
    _two(inst)
    first = conv.append(inst, "dp", speaker="legion-being", text=ASK)
    conv.append(inst, "dp", speaker="legion-being", text="Something else entirely, said in between the two asks.")
    assert conv.repeat_of_own(inst, "dp", "legion-being", ASK)["seq"] == first["seq"], \
        "the whole unanswered run counts, not only the last turn"
    assert conv.repeat_of_own(inst, "dp", "legion-being", "  " + ASK.upper() + " Thanks. ") is not None


def test_asking_again_after_someone_answered_is_let_through():
    inst = _inst()
    _two(inst)
    conv.append(inst, "dp", speaker="legion-being", text=ASK)
    conv.append(inst, "dp", speaker="dp", text="There is no such rule; nothing was refused.")
    assert conv.repeat_of_own(inst, "dp", "legion-being", ASK) is None
    assert conv.repeat_of_own(inst, "legion-claude", "legion-being", ASK) is None, "per conversation"


def test_a_short_or_new_turn_is_never_a_repeat():
    inst = _inst()
    _two(inst)
    conv.append(inst, "dp", speaker="legion-being", text="Yes, understood.")
    conv.append(inst, "dp", speaker="legion-being", text=ASK)
    assert conv.repeat_of_own(inst, "dp", "legion-being", "Yes, understood.") is None, "below the gram floor"
    assert conv.repeat_of_own(inst, "dp", "legion-being",
                              "While I wait I read the trace: no act of mine came back refused, "
                              "so I am closing the todo item and will not ask again.") is None


def test_a_reverted_log_never_renumbers_and_the_scar_is_recorded_once():
    """2026-09-18: a `git rebase` across the live tree reverted dp's channel to a committed
    1-turn snapshot; the next `say` took seq 2 and thirteen turns read as a fresh start.

    GPT's review of SAGE#126 found the first repair wrong three ways; this pins two of them.
    (1) seq came from the LINE COUNT, which after one gap is behind the high-water forever, so
    every later append re-detected a truncation and rewrote the scar — and the old test passed
    because it never asserted the scar stayed put. (3) the witness lived in the tracked meta,
    the same rollback domain as the log."""
    import json, os, tempfile
    from pathlib import Path
    from sage.gateway import conversations as c
    inst = Path(tempfile.mkdtemp(prefix="highwater-"))
    c.create(inst, "dp", title="t", participants=["dp", "b"], writable_by=["dp", "b"])
    for i in range(5):
        c.append(inst, "dp", speaker="dp", text=f"turn {i+1}")
    wp = c.witness_path(inst, "dp")
    assert json.loads(wp.read_text())["high_water_seq"] == 5
    assert not str(wp).startswith(str(inst.resolve())), "the witness is OUTSIDE the tree Git rewrites"

    log = inst / "conversations" / "dp.jsonl"
    meta = inst / "conversations" / "dp.meta.json"
    old_meta = meta.read_text()
    log.write_text(log.read_text().splitlines()[0] + "\n")     # roll back EVERY tracked artifact
    meta.write_text(old_meta)

    assert c.append(inst, "dp", speaker="b", text="after the rollback")["seq"] == 6
    w = json.loads(wp.read_text())
    assert len(w["truncations"]) == 1 and w["truncations"][0]["high_water"] == 5
    scar = json.dumps(w["truncations"])
    # the convergence GPT's finding 1 is about: the log is now [1, 6]; line count says 3
    assert c.append(inst, "dp", speaker="b", text="next")["seq"] == 7
    assert c.append(inst, "dp", speaker="dp", text="and next")["seq"] == 8
    w = json.loads(wp.read_text())
    assert json.dumps(w["truncations"]) == scar, "ONE event, recorded once, never rewritten"
    assert w["high_water_seq"] == 8
    assert "high_water_seq" not in json.loads(meta.read_text()), "nothing of this lives in the tracked meta"


def test_an_untouched_log_records_no_wound_and_a_fresh_clone_falls_back_to_the_log():
    import json, tempfile
    from pathlib import Path
    from sage.gateway import conversations as c
    inst = Path(tempfile.mkdtemp(prefix="intact-"))
    c.create(inst, "dp", title="t", participants=["dp"], writable_by=["dp"])
    for i in range(3):
        c.append(inst, "dp", speaker="dp", text=f"t{i}")
    wp = c.witness_path(inst, "dp")
    assert "truncations" not in json.loads(wp.read_text())
    wp.unlink()                                                # a machine with no witness yet
    assert c.append(inst, "dp", speaker="dp", text="t3")["seq"] == 4


def test_a_damaged_line_still_occupies_its_position():
    import tempfile
    from pathlib import Path
    from sage.gateway import conversations as c
    inst = Path(tempfile.mkdtemp(prefix="damaged-"))
    c.create(inst, "dp", title="t", participants=["dp"], writable_by=["dp"])
    c.append(inst, "dp", speaker="dp", text="one")
    with open(inst / "conversations" / "dp.jsonl", "a") as f:
        f.write("{not json\n")
    c.witness_path(inst, "dp").unlink()
    assert c.append(inst, "dp", speaker="dp", text="three")["seq"] == 3, "no number is reused"


def test_a_turn_marked_seen_but_never_answered_is_still_unanswered():
    """2026-09-19: dp's 03:51Z turn was shown in a beat whose explore turn acted, so it was
    marked seen. The being never replied, and the reflect ask — which quoted only UNSEEN turns
    — went quiet with dp's words still the last in the channel."""
    import tempfile
    from pathlib import Path
    from sage.gateway import conversations as c
    inst = Path(tempfile.mkdtemp(prefix="unanswered-"))
    c.create(inst, "dp", title="t", participants=["dp", "b"], writable_by=["dp", "b"])
    c.append(inst, "dp", speaker="b", text="earlier, from the being")
    c.append(inst, "dp", speaker="dp", text="sharing can be curious")
    c.mark_seen(inst, "b", "dp", 2)
    assert c.awaiting(inst, "dp", "b") == [], "seen, so not awaiting"
    tail = c.unanswered(inst, "dp", "b")
    assert [t["text"] for t in tail] == ["sharing can be curious"], "but still unanswered"
    c.append(inst, "dp", speaker="b", text="a reply")
    assert c.unanswered(inst, "dp", "b") == [], "answering closes it"


def test_an_old_unanswered_turn_is_a_choice_not_a_debt():
    import json, tempfile
    from pathlib import Path
    from sage.gateway import conversations as c
    inst = Path(tempfile.mkdtemp(prefix="oldturn-"))
    c.create(inst, "dp", title="t", participants=["dp", "b"], writable_by=["dp", "b"])
    log = inst / "conversations" / "dp.jsonl"
    log.write_text(json.dumps({"ts": "2026-01-01T00:00:00Z", "seq": 1, "from": "dp", "text": "long ago"}) + "\n")
    assert c.unanswered(inst, "dp", "b") == [], "silence that has lasted is an answer; do not nag"


def test_an_outage_does_not_age_a_waiting_turn_out_of_the_window():
    """11-09: dp's 11-08 20:50Z turn was selected for an answer in 163 mute beats (the model never
    answered), then at 27 h old the first live beat found it past max_age_h and marked it seen with no
    reply. Dead time is not choosing time."""
    import json, tempfile
    from datetime import datetime, timezone, timedelta
    from pathlib import Path
    from sage.gateway import conversations as c
    inst = Path(tempfile.mkdtemp(prefix="deadtime-"))
    c.create(inst, "dp", title="t", participants=["dp", "b"], writable_by=["dp", "b"])
    ts = (datetime.now(timezone.utc) - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (inst / "conversations" / "dp.jsonl").write_text(
        json.dumps({"ts": ts, "seq": 1, "from": "dp", "text": "how are you doing?"}) + "\n")
    assert c.unanswered(inst, "dp", "b") == [], "30 h on the clock: past the window"
    seen = []
    def dead(t):
        seen.append(t)
        return 20 * 3600.0                      # 20 h of it was mute beats
    assert [t["text"] for t in c.unanswered(inst, "dp", "b", dead_s_of=dead)] == ["how are you doing?"]
    assert seen == [ts], "the dead time is asked for since the turn itself"
    assert c.unanswered(inst, "dp", "b", dead_s_of=lambda t: 3600.0) == [], "1 h dead: still past"


def _answers_conv(prefix):
    import tempfile
    from pathlib import Path
    from sage.gateway import conversations as c
    inst = Path(tempfile.mkdtemp(prefix=prefix))
    c.create(inst, "dp", title="t", participants=["dp", "b"], writable_by=["dp", "b"])
    return inst, c


def test_an_unrelated_status_update_leaves_a_waiting_question_open():
    """NOVA's hold on #675: once the window counts live time, an old question stays open longer, and a
    later turn about something else must not be what closes it. A turn with answers=[] answers nothing."""
    inst, c = _answers_conv("status-")
    c.append(inst, "dp", speaker="dp", text="what did the 18:34 click change?")
    c.append(inst, "dp", speaker="b", text="status: still reading su15.py", extra={"answers": []})
    assert [t["seq"] for t in c.unanswered(inst, "dp", "b")] == [1], "the question is still open"
    assert [t["seq"] for t in c.unanswered(inst, "dp", "b", dead_s_of=lambda ts: 0.0)] == [1], \
        "and with the live-time window too"
    c.append(inst, "dp", speaker="b", text="the click set the latch", extra={"answers": [1]})
    assert c.unanswered(inst, "dp", "b") == [], "naming it closes it"


def test_a_turn_closes_only_the_seqs_it_names():
    inst, c = _answers_conv("named-")
    c.append(inst, "dp", speaker="dp", text="first question?")          # 1
    c.append(inst, "dp", speaker="dp", text="second question?")         # 2
    c.append(inst, "dp", speaker="b", text="on the second: yes", extra={"answers": [2]})
    assert [t["seq"] for t in c.unanswered(inst, "dp", "b")] == [1]
    c.append(inst, "dp", speaker="dp", text="third?")                   # 4
    assert [t["seq"] for t in c.unanswered(inst, "dp", "b")] == [1, 4], "oldest first, newest still counts"


def test_a_turn_without_the_field_still_closes_everything_before_it():
    """Every turn written before `answers` existed, and the seat's own appends, keep the old reading."""
    inst, c = _answers_conv("legacy-")
    c.append(inst, "dp", speaker="dp", text="first question?")
    c.append(inst, "dp", speaker="dp", text="second question?")
    c.append(inst, "dp", speaker="b", text="a reply")
    assert c.unanswered(inst, "dp", "b") == []


def test_the_render_does_not_call_an_open_question_settled_after_a_status_update():
    """'The last word here is YOURS ... nothing here is owed by you' would be false when the being's
    last turn named no answer to a question still open."""
    inst, c = _answers_conv("render-open-")
    c.append(inst, "dp", speaker="dp", text="what did the click change?")
    c.append(inst, "dp", speaker="b", text="status: reading", extra={"answers": []})
    text = c.render_for_being(inst, "b")
    assert "Nothing here is owed by you" not in text
    assert "no turn of yours named seq 1 (dp) as answered" in text
    assert "(seq 1, " in text and "(seq 2, " in text, "turn headers carry the seq answers takes"
    c.append(inst, "dp", speaker="b", text="it set the latch", extra={"answers": [1]})
    assert "Nothing here is owed by you" in c.render_for_being(inst, "b")


def test_non_object_and_malformed_turns_do_not_crash_readers_or_drop_valid_turns():
    """SAGE #652: Conversation readers must handle non-object JSON values (arrays, scalars),
    malformed JSON, and records missing required fields without crashing (AttributeError on .get)
    while preserving valid neighboring turns."""
    import tempfile
    from pathlib import Path
    from sage.gateway import conversations as c

    inst = Path(tempfile.mkdtemp(prefix="non-object-turns-"))
    c.create(inst, "dp", title="dp", participants=["dp", "b"], writable_by=["dp", "b"])

    # 1. Start with a valid turn from b
    c.append(inst, "dp", speaker="b", text="initial from being")

    log = inst / "conversations" / "dp.jsonl"

    # 2. Inject malformed JSON and missing required fields between valid turns
    with open(log, "a", encoding="utf-8") as f:
        f.write("{not json\n")
        f.write('{"unrelated": 123}\n')
        f.write("{}\n")

    # 3. Add a valid pending question from dp
    c.append(inst, "dp", speaker="dp", text="valid pending question after invalid records")

    # 4. Inject JSON array and scalar at EOF
    with open(log, "a", encoding="utf-8") as f:
        f.write("[1, 2]\n")
        f.write("42\n")
        f.write('"just a string"\n')

    # Integrity check: 2 valid readable turns, 6 unreadable lines
    integ = c.integrity(inst, "dp")
    assert integ["readable"] == 2
    assert integ["unreadable"] == 6
    assert c.count(inst, "dp") == 2

    # recent only returns valid turns
    rec = c.recent(inst, "dp", limit=10)
    assert len(rec) == 2
    assert [t["text"] for t in rec] == ["initial from being", "valid pending question after invalid records"]

    # listing should NOT crash on non-object EOF and must report the last valid turn
    lst = c.listing(inst)
    assert len(lst) == 1
    assert lst[0]["count"] == 2
    assert lst[0]["last"]["text"] == "valid pending question after invalid records"

    # awaiting should correctly see the pending turn from dp waiting on b
    pend = c.awaiting(inst, "dp", "b")
    assert [t["text"] for t in pend] == ["valid pending question after invalid records"]

    # unanswered should correctly report the unanswered tail
    tail = c.unanswered(inst, "dp", "b")
    assert [t["text"] for t in tail] == ["valid pending question after invalid records"]

    # latest_seqs should report the last valid turn's seq
    latest = c.latest_seqs(inst, "b")
    assert latest.get("dp") == rec[-1]["seq"]


def test_is_turn_holds_every_field_to_the_schema_the_writers_produce():
    """SAGE #654 review: `seq` is a positive int (not bool, float, NaN, infinity, zero or
    negative), `ts` is the writers' `%Y-%m-%dT%H:%M:%SZ` string, `from` a nonempty string,
    `text` a string."""
    from sage.gateway import conversations as c

    good = {"ts": "2026-11-08T03:43:48Z", "seq": 3, "from": "dp", "text": "hi"}
    assert c.is_turn(good)
    assert c.is_turn({**good, "text": "", "via": "say", "witness": "act-1"})

    bad = [
        {"seq": True}, {"seq": False}, {"seq": 3.0}, {"seq": 3.5}, {"seq": float("nan")},
        {"seq": float("inf")}, {"seq": 0}, {"seq": -4}, {"seq": "3"}, {"seq": None},
        {"ts": ""}, {"ts": "x"}, {"ts": "2026-11-08 03:43:48"}, {"ts": 1762573428},
        {"from": ""}, {"from": 7}, {"from": None},
        {"text": None}, {"text": 5}, {"text": ["hi"]},
    ]
    for override in bad:
        assert not c.is_turn({**good, **override}), override
    for key in ("ts", "seq", "from", "text"):
        assert not c.is_turn({k: v for k, v in good.items() if k != key}), key


def test_malformed_seq_values_do_not_move_next_seq_or_crash_readers():
    """SAGE #654 review: `next_seq` used `int(...)` on any dict `seq`, so `True`, `3.5`,
    `"99"` or a huge float could raise or jump the numbering. Only a valid seq moves it."""
    import tempfile
    from pathlib import Path
    from sage.gateway import conversations as c

    inst = Path(tempfile.mkdtemp(prefix="bad-seq-"))
    c.create(inst, "dp", title="dp", participants=["dp", "b"], writable_by=["dp", "b"])
    c.append(inst, "dp", speaker="b", text="one")
    log = inst / "conversations" / "dp.jsonl"
    ts = "2026-11-08T03:00:00Z"
    with open(log, "a", encoding="utf-8") as f:
        for seq in ("true", "3.5", "NaN", "Infinity", "-Infinity", "-7", '"99"', "1e30", "0"):
            f.write(f'{{"ts": "{ts}", "seq": {seq}, "from": "dp", "text": "bad seq"}}\n')
    c.witness_path(inst, "dp").unlink()

    # Nine damaged lines still occupy positions 2..10, so the next turn is 11, not 100
    # or 1e30 + 1, and nothing raised on the way.
    assert c.append(inst, "dp", speaker="dp", text="next")["seq"] == 11
    rec = c.recent(inst, "dp", limit=50)
    assert [t["text"] for t in rec] == ["one", "next"]
    integ = c.integrity(inst, "dp")
    assert (integ["readable"], integ["unreadable"]) == (2, 9)
    assert c.latest_seqs(inst, "b") == {"dp": 11}
    assert [t["text"] for t in c.awaiting(inst, "dp", "b")] == ["next"]


def test_listing_skips_unreadable_metadata_and_says_so(caplog):
    """SAGE #654 review: an unreadable `.meta.json` must not look like an empty inbox
    silently. It is skipped (the other conversations still list) and a warning names it."""
    import logging
    import tempfile
    from pathlib import Path
    from sage.gateway import conversations as c

    inst = Path(tempfile.mkdtemp(prefix="bad-meta-"))
    c.create(inst, "dp", title="dp", participants=["dp", "b"], writable_by=["dp", "b"])
    c.append(inst, "dp", speaker="dp", text="still listed")
    d = inst / "conversations"
    (d / "broken.meta.json").write_text("{not json", encoding="utf-8")
    (d / "array.meta.json").write_text("[1, 2]", encoding="utf-8")
    (d / "noid.meta.json").write_text('{"id": 5}', encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="sage.gateway.conversations"):
        lst = c.listing(inst)

    assert [m["id"] for m in lst] == ["dp"]
    warned = " ".join(r.getMessage() for r in caplog.records)
    for name in ("broken.meta.json", "array.meta.json", "noid.meta.json"):
        assert name in warned, name
