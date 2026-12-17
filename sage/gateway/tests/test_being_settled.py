"""being_settled: the being's own conclusions, kept where every beat shows them. dp, 2026-10-27: "what
tools/affordances can we give it so it can learn conclusively and not perseverate?" """
import json
import os
import tempfile
from pathlib import Path

import pytest

from sage.gateway import being_settled as st
from sage.gateway.being_gate_client import BeingIntent, GatewayVerdict
from sage.gateway.hestia_dispatch import HestiaF1aDispatcher
from sage.gateway.tests.test_hestia_dispatch import FakeMcp

_ALLOW = GatewayVerdict("allow")


def _log(h):
    return [json.loads(l) for l in (h / st.SETTLED_LOG).read_text().splitlines()]


def _s(h, **a):
    return st.settle(h, a, now=0)


def test_settling_the_same_question_again_replaces_the_answer_and_keeps_the_old_one(tmp_path):
    ok, msg, changed = _s(tmp_path, question="Does the test widget turn?", answer="no, it is fixed")
    assert ok and changed and "s1" in msg
    ok, msg, changed = _s(tmp_path, question="does the test widget turn", answer="yes, after the update",
                          why="tried it again")
    assert ok and changed and "earlier answer is kept" in msg
    entries, _, err = st.read(tmp_path)
    assert err is None and [(e["id"], e["answer"]) for e in entries] == [("s1", "yes, after the update")]
    log = _log(tmp_path)
    assert [l["op"] for l in log] == ["settle", "replace"]
    assert log[1]["from"]["answer"] == "no, it is fixed" and log[1]["why"] == "tried it again"


def test_a_question_spelled_with_another_hyphen_is_the_same_question(tmp_path):
    # These spellings must reuse one settled entry.
    ok, msg, _ = _s(tmp_path, question="What prevents tool calls after context window fills?", answer="first")
    assert ok and "s1" in msg
    for spelled in ("what prevents tool calls after context-window fills", "What prevents tool calls after context‑window fills?"):
        ok, msg, _ = _s(tmp_path, question=spelled, answer=f"again: {spelled[-20:]}")
        assert ok, msg
    entries, _, err = st.read(tmp_path)
    assert err is None and [e["id"] for e in entries] == ["s1"], entries


def test_an_id_changes_or_reopens_one_and_a_reopened_one_is_no_longer_shown(tmp_path):
    _s(tmp_path, question="q one", answer="a one")
    _s(tmp_path, question="q two", answer="a two")
    ok, _, _ = _s(tmp_path, id="s1", question="q one", answer="a one, revised")
    assert ok and st.read(tmp_path)[0][-1]["answer"] == "a one, revised"
    ok, msg, changed = _s(tmp_path, id="2", reopen="true", why="no longer holds")
    assert ok and changed and "reopened s2" in msg
    shown = st.render(tmp_path)
    assert "a one, revised" in shown and "a two" not in shown
    assert _log(tmp_path)[-1]["op"] == "reopen" and _log(tmp_path)[-1]["from"]["answer"] == "a two"


def test_the_same_answer_again_changes_nothing(tmp_path):
    _s(tmp_path, question="q", answer="a")
    ok, msg, changed = _s(tmp_path, question="q", answer="a")
    assert ok and not changed and msg.startswith("unchanged")
    assert len(_log(tmp_path)) == 1


def test_no_arguments_lists_and_writes_nothing(tmp_path):
    ok, msg, changed = st.settle(tmp_path, {})
    assert ok and not changed and "not settled anything yet" in msg
    assert not (tmp_path / st.SETTLED_FILE).exists() and not (tmp_path / st.SETTLED_LOG).exists()


@pytest.mark.parametrize("args,says", [
    ({"question": "q"}, "give the answer"),
    ({"id": "s9", "answer": "a"}, "no settled entry"),
    ({"question": "q", "reopen": "true"}, "give its id"),
    ({"question": "x" * (st.QUESTION_MAX_CHARS + 1), "answer": "a"}, "at most"),
])
def test_a_refused_settle_says_why_and_changes_nothing(tmp_path, args, says):
    ok, msg, _ = st.settle(tmp_path, args)
    assert not ok and says in msg
    assert not (tmp_path / st.SETTLED_FILE).exists()


#: Thirty questions on distinct subjects, which read close to none of the others (the ≈ the beat marks).
DISTINCT = [f"Where does the {w} belong?" for w in (
    "anchor", "bucket", "candle", "dagger", "easel", "funnel", "goblet", "hammock", "igloo", "jigsaw", "kettledrum",
    "ladder", "mitten", "napkin", "oar", "pulley", "quilt", "rudder", "saddle", "trowel", "umbrella", "violin",
    "wagon", "xylophone", "yoke", "zither", "abacus", "bellows", "compass", "doorknob")]


def test_a_full_list_refuses_a_new_question_but_still_changes_an_old_one(tmp_path):
    for q in DISTINCT[:st.MAX_ENTRIES]:
        assert _s(tmp_path, question=q, answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="one more", answer="a")
    assert not ok and "the most this list holds" in msg and "reopen" in msg
    # NOT THE LONGEST HELD (sprout-being 11-18..19 reopened the three it named, in order, to make room): with no
    # question asked twice, no entry is named, and the way to see them all is
    assert "\u00ab" not in msg and "s1 " not in msg and "longest" not in msg, msg
    assert "Settle with no arguments to see every entry" in msg
    assert _s(tmp_path, question=DISTINCT[3], answer="b")[0]


def test_a_full_list_names_the_questions_settled_more_than_once_not_the_oldest(tmp_path):
    for q in DISTINCT[:st.MAX_ENTRIES - 3]:
        assert _s(tmp_path, question=q, answer="a")[0]
    for q in ("Is the test widget connected to this machine?", "Is the test widget connected here?",
              "Is the test widget connected and ready?"):
        assert _s(tmp_path, question=q, answer="yes")[0]
    ok, msg, _ = _s(tmp_path, question="What colour is the sky at dusk?", answer="b")
    assert not ok and "settled more than once" in msg, msg
    first = st.read(tmp_path)[0][-3]["id"]
    assert f"{first} \u00abIs the test widget connected to this machine?\u00bb \u2248 " in msg, msg
    assert "s1 " not in msg and "anchor" not in msg, "the oldest is not named for its age"
    assert len(st.read(tmp_path)[0]) == st.MAX_ENTRIES


def test_close_groups_join_through_a_shared_neighbour_and_stay_in_list_order():
    es = [{"id": "s1", "question": "x"}, {"id": "s2", "question": "y"}, {"id": "s3", "question": "z"},
          {"id": "s4", "question": "w"}]
    import unittest.mock as m
    with m.patch.object(st, "_neighbours", return_value={"s1": ["s3"], "s3": ["s1", "s4"], "s4": ["s3"]}):
        assert [[e["id"] for e in g] for g in st._close_groups(es)] == [["s1", "s3", "s4"]]


def test_a_full_list_names_the_entry_a_refused_question_reads_close_to(tmp_path):
    _s(tmp_path, question="Why can a regular user process not open the widget?", answer="a")
    for i in range(st.MAX_ENTRIES - 1):
        assert _s(tmp_path, question=f"filler {i} about lamps", answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="Why does a regular user process fail to open the widget?", answer="b")
    assert not ok and "the most this list holds" in msg and "reads close to s1" in msg and "id=s1" in msg
    ok, msg, _ = _s(tmp_path, question="What colour is the sky at dusk?", answer="b")
    assert not ok and "reads close to" not in msg
    assert len(st.read(tmp_path)[0]) == st.MAX_ENTRIES


def test_a_change_that_cannot_be_logged_is_undone(tmp_path):
    _s(tmp_path, question="q", answer="a")
    before = (tmp_path / st.SETTLED_FILE).read_bytes()
    (tmp_path / st.SETTLED_LOG).unlink()
    (tmp_path / st.SETTLED_LOG).mkdir()
    ok, msg, _ = _s(tmp_path, question="q", answer="b")
    assert not ok and "undone" in msg and (tmp_path / st.SETTLED_FILE).read_bytes() == before


def test_the_beat_shows_them_newest_first_within_its_budget(tmp_path):
    assert st.render(tmp_path) == ""
    for i in range(st.MAX_ENTRIES):
        _s(tmp_path, question=f"question number {i}", answer="an answer " + "x" * 200)
    shown = st.render(tmp_path)
    assert len(shown) <= st.RENDER_CHARS + 200
    assert shown.index("question number 29") < shown.index("question number 28")
    assert "settle with no arguments shows them whole" in shown
    from sage.gateway.heartbeat import own_state
    assert "question number 29" in own_state(tmp_path, "sprout-being", body_reading={})


def test_no_entry_leaves_the_beat_even_at_every_maximum(tmp_path):
    """cbp's probe on #574: at realistic lengths only ~7 entries fit, so the oldest, the one settled once and
    never revisited, dropped out of the beat. Every id stays, and the newest keeps its answer."""
    for i in range(st.MAX_ENTRIES):
        _s(tmp_path, question=f"q{i} " + "w" * (st.QUESTION_MAX_CHARS - 5),
           answer="a" * st.ANSWER_MAX_CHARS, evidence="e" * st.EVIDENCE_MAX_CHARS)
    entries, _, _ = st.read(tmp_path)
    shown = st.render(tmp_path)
    assert len(shown) <= st.RENDER_CHARS
    for e in entries:
        assert f"[{e['id']}] " in shown, e["id"]
    assert f"[{entries[-1]['id']}] q29 " in shown and "aaaa" in shown.split("\n")[1]


def test_it_is_registered_offered_and_judged_as_a_write_of_exactly_what_it_touches(tmp_path):
    from sage.gateway import being_gate_client as g
    from sage.gateway import toolset
    assert "settle" in g._REGISTRY and "settle" in g._CONSEQUENTIAL
    assert "settle" in [t["function"]["name"] for t in toolset.specs()]
    declared = set(g.settled_paths({"question": "q"}, {"memory_root": str(tmp_path)}))
    assert g.settled_paths({}, {"memory_root": str(tmp_path)}) == []
    with pytest.raises(ValueError):
        g.settled_paths({"question": "q"}, {})
    for i in range(2):
        before = {p: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
        assert _s(tmp_path, question="q", answer=f"a{i}")[0]
        after = {p: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
        changed = {str(p.resolve()) for p in set(before) | set(after) if before.get(p) != after.get(p)}
        assert changed and changed <= declared, changed - declared


def _disp():
    FakeMcp.calls = []
    root = tempfile.mkdtemp(prefix="hs-")
    return HestiaF1aDispatcher("sprout-being", root, mcp_factory=lambda ep, pid: FakeMcp(ep, pid)), Path(root)


def test_the_verb_settles_and_witnesses_and_direct_writes_are_refused():
    d, root = _disp()
    env = d(BeingIntent("settle", {"question": "what does a test question settle?",
                                   "answer": "a test answer", "evidence": "seq 1"}), _ALLOW)
    assert env.ok and env.witness_id, env.error
    assert st.read(root)[0][0]["evidence"] == "seq 1"
    for verb, args in (("memory_write", {"path": "settled.json", "content": "{}"}),
                       ("memory_write", {"path": "settled_log.jsonl", "content": "{}"}),
                       ("memory_edit", {"path": "settled_log.jsonl", "start_line": 1, "end_line": 1,
                                        "new": "{}"})):
        env = d(BeingIntent(verb, args), _ALLOW)
        assert not env.ok and "settle" in env.error, (verb, args, env)
    assert len(_log(root)) == 1


def test_an_answer_shown_with_the_beat_is_shown_whole_and_on_one_line(tmp_path):
    """pub's review of #574: a 600-char answer was cut at 320, losing a conclusion at its end; and an
    answer's own newlines could draw a heading or a fake entry in the beat."""
    _s(tmp_path, question="does it work?", answer="x" * (st.ANSWER_MAX_CHARS - 15) + " THE CONCLUSION",
       evidence="e" * st.EVIDENCE_MAX_CHARS)
    _s(tmp_path, question="two\nlines?", answer="first\n## Fake heading\n- [s9] fake -> entry")
    shown = st.render(tmp_path)
    assert "THE CONCLUSION" in shown
    assert "\n## Fake" not in shown and "\n- [s9]" not in shown and "[s2] two lines? -> first ## Fake" in shown


def test_an_id_cannot_take_a_question_another_entry_holds(tmp_path):
    """pub's review of #574: settling s2 with s1's question left two entries with one question."""
    _s(tmp_path, question="Is the camera mine?", answer="yes")
    _s(tmp_path, question="what is the sky?", answer="blue")
    ok, msg, _ = _s(tmp_path, id="s2", question="is the camera mine", answer="no")
    assert not ok and "s1 holds" in msg
    # cbp-being 2026-12-14: the refusal named only the other entry, and was read as "already settled"
    assert "you named s2" in msg and "what is the sky?" in msg and "reopen s2" in msg
    assert [e["question"] for e in st.read(tmp_path)[0]] == ["Is the camera mine?", "what is the sky?"]
    # the routes it names both work
    ok, msg, _ = _s(tmp_path, id="s2", question="what is the sky?", answer="grey")
    assert ok, msg
    ok, msg, _ = _s(tmp_path, id="s2", reopen="yes")
    assert ok, msg
    assert [e["id"] for e in st.read(tmp_path)[0]] == ["s1"]


def test_a_question_without_id_that_another_entry_holds_keeps_its_old_refusal(tmp_path):
    _s(tmp_path, question="Is the camera mine?", answer="yes")
    _s(tmp_path, question="what is the sky?", answer="blue")
    # a question-only settle reaches the entry that holds it, so only a collision with a named id is refused
    ok, msg, _ = _s(tmp_path, question="what is the sky?", answer="grey")
    assert ok, msg


def test_a_case_variant_of_a_verb_owned_file_is_refused_too():
    # macOS opens Settled.json as settled.json: an exact-case guard would let memory_write past the log there
    d, root = _disp()
    for name in ("Settled.json", "SETTLED_LOG.jsonl", "Self.json", "SELF_LOG.jsonl", "Tuned.json"):
        env = d(BeingIntent("memory_write", {"path": name, "content": "{}"}), _ALLOW)
        assert not env.ok and "changed only with" in env.error, (name, env)


def test_a_new_question_close_to_one_already_settled_is_kept_and_named(tmp_path):
    # sprout-being 10-28: "Do I need to install libv4l to use v4l2-ctl?" (s6), later "Does v4l2-ctl need libv4l
    # installed on the seat?" (s9): one conclusion settled twice, both shown every beat
    _s(tmp_path, question="Do I need to install the test gizmo driver to use gizmoctl?", answer="no")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    ok, msg, changed = _s(tmp_path, question="Does gizmoctl need the test gizmo driver installed?", answer="no, it is there")
    assert ok and changed and "s3" in msg
    assert "reads close to s1" in msg and "settle id=s1" in msg and "reopen s3" in msg
    assert len(st.read(tmp_path)[0]) == 3, "named, never merged: the being decides whether they are one"
    ok, msg, _ = _s(tmp_path, question="how loud is the test fan?", answer="quiet")
    assert ok and "reads close" not in msg


def test_two_questions_about_one_device_are_not_named_close(tmp_path):
    # cbp's and mcnugget's reviews of #584: a shared device or file name scored 1.0, so on a camera being
    # nearly every new settle would have been told to keep one
    _s(tmp_path, question="what resolutions does /dev/video0 support?", answer="640x480")
    ok, msg, _ = _s(tmp_path, question="is /dev/video0 owned by the video group?", answer="yes")
    assert ok and "reads close" not in msg
    _s(tmp_path, question="why did capture_frame.py stop at line 16?", answer="no scratch dir")
    ok, msg, _ = _s(tmp_path, question="where does capture_frame.py write its jpg?", answer="scratch/")
    assert ok and "reads close" not in msg


def test_the_named_way_to_keep_one_works_in_its_order_even_with_the_newer_wording(tmp_path):
    # cbp's review of #584: settling s1 first with s3's wording as question was refused as a duplicate of s3
    _s(tmp_path, question="Do I need to install the test gizmo driver to use gizmoctl?", answer="no")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    newer = "Does gizmoctl need the test gizmo driver installed?"
    ok, msg, _ = _s(tmp_path, question=newer, answer="no, it is there")
    assert "reopen s3, then settle id=s1" in msg
    ok, _, changed = _s(tmp_path, id="s3", reopen="true")
    assert ok and changed
    ok, msg, changed = _s(tmp_path, id="s1", question=newer, answer="no, it is there")
    assert ok and changed, msg
    assert sorted(e["id"] for e in st.read(tmp_path)[0]) == ["s1", "s2"]


def test_an_id_for_a_new_question_is_refused_with_the_way_forward(tmp_path):
    # sprout-being 10-29: a new question settled with an id it chose ("cbp-…", then "s20"), told only "no such entry"
    _s(tmp_path, question="q one", answer="a")
    for chosen in ("my-own-id", "s2"):
        ok, msg, _ = _s(tmp_path, id=chosen, question="a new question", answer="an answer")
        assert not ok and "no settled entry" in msg and "without id" in msg, msg
    ok, msg, _ = _s(tmp_path, id="s9", answer="a")             # no question: changing, not creating, so no hint
    assert not ok and "without id" not in msg
    assert _s(tmp_path, question="a new question", answer="an answer")[0]


ESCALATE = "When should I escalate a scope request?"


def test_an_id_only_change_is_refused_and_shown_the_question_it_would_answer(tmp_path):
    # cbp-being 10-28..30: s10 kept ESCALATE while id-only settles replaced its answer five times with conclusions
    # about other things (a daemon status, a unit-file fix). Every beat then showed the question with a wrong answer.
    _s(tmp_path, question=ESCALATE, answer="only when a request is refused")
    ok, msg, changed = _s(tmp_path, id="s1", answer="The daemon is running but egress-locked; wait, then restart it.")
    assert not ok and not changed
    assert ESCALATE in msg and "id=s1 with that question" in msg and "without id" in msg, msg
    assert st.read(tmp_path)[0][0]["answer"] == "only when a request is refused"
    assert len(_log(tmp_path)) == 1


def test_an_id_with_its_own_question_still_changes_the_answer(tmp_path):
    _s(tmp_path, question=ESCALATE, answer="only when a request is refused")
    ok, msg, changed = _s(tmp_path, id="s1", question=ESCALATE, answer="when refused, after the appeal")
    assert ok and changed, msg
    assert st.read(tmp_path)[0][0]["answer"] == "when refused, after the appeal"


def test_an_id_with_a_different_question_is_refused_with_the_way_to_settle_it_new(tmp_path):
    _s(tmp_path, question=ESCALATE, answer="only when a request is refused")
    ok, msg, _ = _s(tmp_path, id="s1", question="Is the egress lock held by the daemon?", answer="no")
    assert not ok and "reads as a different question" in msg and "without id" in msg, msg
    assert st.read(tmp_path)[0][0]["question"] == ESCALATE


def test_reopen_by_id_alone_still_works(tmp_path):
    _s(tmp_path, question=ESCALATE, answer="a")
    ok, msg, changed = _s(tmp_path, id="s1", reopen="true")
    assert ok and changed and "reopened s1" in msg


def test_a_full_list_names_what_to_reopen_and_never_advises_folding(tmp_path):
    for i in range(st.MAX_ENTRIES):
        assert _s(tmp_path, question=f"question {i} about lamps", answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="What colour is the sky at dusk?", answer="b")
    assert not ok and "fold" not in msg and "settling that id with a new answer" not in msg
    assert "reopen" in msg and "different question" in msg, msg


def test_a_hyphenated_name_and_its_spaced_spelling_read_close_and_the_receipt_quotes_the_earlier_answer(tmp_path):
    # sprout-being 11-07: s100 and s101 asked one question, the seat's name spaced in one and hyphenated in the
    # other, with opposite answers 2.5 h apart; the hyphenated name was one word, so they scored 0.0 and the
    # receipt for s101 named nothing.
    _s(tmp_path, question="Is the test gizmo running? How do I check if it's alive?",
       answer="it is not a long-running service; each message wakes a fresh one")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    ok, msg, _ = _s(tmp_path, question="Is test-gizmo running?", answer="no, the probe finds nothing")
    assert ok and "reads close to s1" in msg
    assert "s1 (settled 1970-01-01) says 'it is not a long-running service" in msg, msg
    assert "reopen s3, then settle id=s1" in msg
    assert len(st.read(tmp_path)[0]) == 3, "named, never merged"


def test_a_word_and_its_plain_ending_read_close(tmp_path):
    _s(tmp_path, question="How to restart the gizmo daemon without sudo?", answer="there is no way")
    ok, msg, _ = _s(tmp_path, question="Can the gizmo daemon be restarted without sudo privileges?", answer="yes")
    assert ok and "reads close to s1" in msg


def test_the_two_parts_of_one_name_are_one_shared_word(tmp_path):
    # in sprout's settled log, a hyphenated seat name split into two shared words linked a question about one
    # script's run to a question about restarting the seat
    _s(tmp_path, question="How can gizmo-daemon be restarted?", answer="it cannot")
    ok, msg, _ = _s(tmp_path, question="Did gizmo-daemon read the lamp file?", answer="yes")
    assert ok and "reads close" not in msg, msg


def test_every_beat_marks_entries_that_read_close_and_leaves_the_rest_unmarked(tmp_path):
    _s(tmp_path, question="Is the test gizmo running? How do I check if it's alive?", answer="yes, it wakes per message")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    _s(tmp_path, question="Is test-gizmo running?", answer="no")
    shown = st.render(tmp_path)
    assert "[s3 ≈s1] Is test-gizmo running?" in shown, shown
    assert "[s1 ≈s3] Is the test gizmo running?" in shown
    assert "[s2] what colour" in shown
    assert "≈ after an id" in shown, "the block says once what the mark means"
    assert "[s3 ≈s1]" in st.listing(tmp_path)
    # nothing reads close: no mark, no explanation
    other = tmp_path / "other"
    other.mkdir()
    _s(other, question="what colour is the test sky?", answer="blue")
    _s(other, question="how loud is the test fan?", answer="quiet")
    assert "≈" not in st.render(other)


def test_the_mark_names_the_oldest_then_the_newest_and_counts_the_rest(tmp_path):
    # among other subjects, as on sprout (10 of 23 entries on its seat): rarity weighting fades a subject that
    # is the whole list
    for q in ("what colour is the test sky?", "how loud is the test fan?", "where is the lamp file kept?",
              "what does listening mean here?", "which port does the hub use?"):
        _s(tmp_path, question=q, answer="x")
    for w in ("now", "without sudo", "when it dies", "from a script", "after the guard"):
        _s(tmp_path, question=f"how to restart the gizmo daemon {w}?", answer="no")
    shown = st.render(tmp_path)
    # the oldest first, then the newest (cbp's review of #661)
    assert "[s6 ≈s7,s10,s9+1]" in shown, shown


def test_plurals_meet_and_running_stays_apart_from_run(tmp_path):
    # pub's review of #661: services->servic and process->proces kept the seat's own words apart
    _s(tmp_path, question="Is the gizmo service up?", answer="yes")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    ok, msg, _ = _s(tmp_path, question="Which gizmo services are up here?", answer="one")
    assert ok and "reads close to s1" in msg, msg
    # running stays apart from run: on the seat, "is it running" and "did the script run" are two questions
    stems = {w: st._stem(w) for w in ("running", "run", "runs", "service", "services", "process", "processes",
                                      "escalate", "escalated", "restore", "restored", "tries")}
    assert stems["running"] != stems["run"] == stems["runs"]
    for a, b in (("service", "services"), ("process", "processes"), ("escalate", "escalated"), ("restore", "restored")):
        assert stems[a] == stems[b], (a, b, stems)
    assert stems["tries"] == "try"


def test_the_id_guard_is_mains_predicate_and_never_admits_a_question_on_the_same_subject_only(tmp_path):
    # cbp's and legion's reviews of #661: the guard decides whether an answer goes under an existing question
    _s(tmp_path, question="When should I escalate a gizmo ticket?", answer="when it is still open")
    ok, msg, _ = _s(tmp_path, id="s1", question="Which gizmo tickets were escalated last week?", answer="two")
    assert not ok and "reads as a different question" in msg, msg
    _s(tmp_path, question="Is gizmo-seat running?", answer="yes, it wakes per message")
    ok, msg, _ = _s(tmp_path, id="s2", question="How can gizmo seat be restarted?", answer="run the script")
    assert not ok and "reads as a different question" in msg, msg
    ok, msg, _ = _s(tmp_path, id="s2", question="gizmo-seat running?", answer="yes")
    assert ok, msg
    # saying MORE narrows the question (pub's re-review of #661): refused
    ok, msg, _ = _s(tmp_path, id="s2", question="Is gizmo-seat running on legion?", answer="no")
    assert not ok and "reads as a different question" in msg, msg


def test_the_id_guard_refuses_a_question_on_the_same_words_that_asks_something_else(tmp_path):
    # a hub-fired sprout session's table on #661: on main, "When does a gizmo ticket expire?" was ADMITTED as
    # cbp-being's s10 (only the plural was refused, for want of stemming); both spellings are pinned here
    _s(tmp_path, question="When should I escalate a gizmo ticket?", answer="when it is still open")
    for other in ("When does a gizmo ticket expire?", "When do gizmo tickets expire?",
                  "When should a gizmo ticket expire?", "Which gizmo tickets were escalated last week?"):
        ok, msg, _ = _s(tmp_path, id="s1", question=other, answer="x")
        assert not ok and "reads as a different question" in msg, (other, msg)
    ok, msg, _ = _s(tmp_path, id="s1", question="When should gizmo tickets be escalated?", answer="while open")
    assert ok, msg
    # how vs whether
    _s(tmp_path, question="Does the gizmo daemon need to be restarted?", answer="no")
    ok, msg, _ = _s(tmp_path, id="s2", question="How to restart the gizmo daemon?", answer="run the script")
    assert not ok and "reads as a different question" in msg, msg
    assert [e["answer"] for e in st.read(tmp_path)[0]] == ["while open", "no"], "no answer moved"


def test_an_id_copied_from_the_block_with_its_mark_names_the_entry(tmp_path):
    _s(tmp_path, question="Is the test gizmo running? How do I check if it's alive?", answer="yes")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    _s(tmp_path, question="Is test-gizmo running?", answer="no")
    ok, msg, _ = _s(tmp_path, id="[s3 \u2248s1]", reopen="true")
    assert ok and "reopened s3" in msg, msg


def test_the_marks_are_mutual_when_one_spelling_is_hyphenated(tmp_path):
    # cbp's review of #661: counted from the query side only, the spaced question marked the hyphenated one
    # and not back
    for q in ("How can gizmo-daemon be restarted?", "Did the gizmo daemon read the lamp file?",
              "what colour is the test sky?", "how loud is the test fan?"):
        _s(tmp_path, question=q, answer="x")
    assert st._neighbours(st.read(tmp_path)[0]) == {}
    other = tmp_path / "o"
    other.mkdir()
    for q in ("Did the gizmo daemon read the lamp file?", "How can gizmo-daemon be restarted?",
              "what colour is the test sky?", "how loud is the test fan?"):
        _s(other, question=q, answer="x")
    assert st._neighbours(st.read(other)[0]) == {}


def test_following_the_receipt_keeps_the_answer_that_holds(tmp_path):
    # legion's review of #661: "settle id=s1 with your newest answer", followed literally, put the false answer
    # in place of the true one
    _s(tmp_path, question="Is the test gizmo running? How do I check if it's alive?", answer="it wakes per message")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    _s(tmp_path, question="where does the lamp file live?", answer="notes/")
    ok, msg, _ = _s(tmp_path, question="Is test-gizmo running?", answer="no, the probe finds nothing")
    assert "with the answer that holds" in msg and "newest answer" not in msg, msg
    assert "Your earlier answer:" in msg


def test_a_short_line_keeps_its_question_readable_and_the_block_stays_in_budget(tmp_path):
    # legion's review of #661: at every field cap with 3-digit ids and all linked, the block passed RENDER_CHARS
    # and a short line showed 8 chars of its question
    (tmp_path / st.SETTLED_FILE).write_text(json.dumps({"next": 131, "entries": [
        {"id": f"s{101 + i}", "question": (f"Can the gizmo daemon be restarted, case {i}? " + "w" * 200)[:st.QUESTION_MAX_CHARS],
         "answer": "a" * st.ANSWER_MAX_CHARS, "evidence": "e" * st.EVIDENCE_MAX_CHARS, "at": "2026-11-09T00:00:00Z"}
        for i in range(st.MAX_ENTRIES)]}))
    assert st._neighbours(st.read(tmp_path)[0]), "the fixture links"
    shown = st.render(tmp_path)
    assert len(shown) <= st.RENDER_CHARS, len(shown)
    for ln in [ln for ln in shown.splitlines() if ln.startswith("- [s")][1:]:   # the newest is whole
        q = ln.split("] ", 1)[1].rsplit(" (settled", 1)[0].split(" -> ", 1)[0]
        assert len(q) >= min(st.SHORT_QUESTION_FLOOR, 20) or q.endswith("…") and len(q) >= 8, ln


def test_a_short_line_keeps_the_head_of_its_answer(tmp_path):
    # sprout-being 11-16..17: its question on restarting its seat stayed in view after 01:41Z and the answer
    # did not; the next three acts started the seat
    _s(tmp_path, question="Does the test gizmo need to be restarted?", answer="No - it is already answering here.")
    for i in range(st.MAX_ENTRIES - 1):
        _s(tmp_path, question=f"question number {i} " + "w" * 80, answer=f"answer {i} " + "x" * 300)
    shown = st.render(tmp_path)
    assert len(shown) <= st.RENDER_CHARS, len(shown)
    line = next(ln for ln in shown.splitlines() if "test gizmo" in ln)
    assert " -> No - it is already answ" in line, line
    shorts = [ln for ln in shown.splitlines() if ln.startswith("- [s")][1:]
    assert len(shorts) == st.MAX_ENTRIES - 1 and all(" -> answer " in ln or "gizmo" in ln for ln in shorts)
    # with no room for both, the question keeps its floor and the answer is left off
    e = {"id": "s1", "question": "q" * 100, "answer": "a" * 100, "at": "2026-11-17T00:00:00Z"}
    assert " -> " not in st._short(e, 60) and " -> " in st._short(e, 90)



def test_the_full_list_refusal_quotes_the_close_answer_and_asks_for_the_one_that_holds(tmp_path):
    # legion on #661: at the cap the refusal still said "your newest answer"; following it on the s100/s101
    # shape replaced the true answer with the false one
    _s(tmp_path, question="Is the test gizmo running? How do I check if it's alive?", answer="it wakes per message")
    for i in range(st.MAX_ENTRIES - 1):
        assert _s(tmp_path, question=f"filler {i} about lamps", answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="Is test-gizmo running?", answer="no, the probe finds nothing")
    assert not ok and "reads close to s1" in msg, msg
    assert "'it wakes per message'" in msg and "the answer that holds" in msg and "newest" not in msg, msg


def test_a_true_rewording_refused_by_the_guard_has_a_route_that_works(tmp_path):
    # cbp's re-review of #661: receipt -> reopen -> id= with its own wording -> refused -> settle new -> receipt,
    # and nothing on the way said that the exact question is what goes through
    held = "Is the test gizmo running? How do I check if it's alive?"
    _s(tmp_path, question=held, answer="it wakes per message")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    _s(tmp_path, question="where does the lamp file live?", answer="notes/")
    ours = "Is test-gizmo running on the lamp host today?"
    ok, msg, _ = _s(tmp_path, question=ours, answer="it wakes per message, on the lamp host too")
    assert ok and f"settle id=s1, question \u00ab{held}\u00bb word for word" in msg, msg
    assert _s(tmp_path, id="s4", reopen="true")[0]
    ok, msg, _ = _s(tmp_path, id="s1", question=ours, answer="it wakes per message, on the lamp host too")
    assert not ok and "If it IS the same question, settle id=s1 with its question exactly as above" in msg, msg
    assert f"\u00ab{held}\u00bb" in msg, msg
    ok, msg, _ = _s(tmp_path, id="s1", question=held, answer="it wakes per message, on the lamp host too")
    assert ok, msg
    kept = {e["id"]: e for e in st.read(tmp_path)[0]}
    assert kept["s1"]["question"] == held and kept["s1"]["answer"].endswith("lamp host too") and "s4" not in kept


def test_a_question_at_its_longest_is_quoted_whole_where_it_is_to_be_copied(tmp_path):
    # the question holds 200 characters; quotes cut at 120 and 160 could not be copied back word for word
    held = ("Is the test gizmo running? " + "How do I check that the gizmo daemon is alive on this host? " * 4)[:st.QUESTION_MAX_CHARS]
    _s(tmp_path, question=held, answer="it wakes per message")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    _s(tmp_path, question="where does the lamp file live?", answer="notes/")
    ok, msg, _ = _s(tmp_path, id="s1", answer="still")
    assert not ok and f"\u00ab{held}\u00bb" in msg, msg
    ok, msg, _ = _s(tmp_path, id="s1", question="Why is the sky lamp blue?", answer="still")
    assert not ok and f"\u00ab{held}\u00bb" in msg, msg
    ok, msg, _ = _s(tmp_path, question="Is the test gizmo daemon alive on this host?", answer="yes")
    assert ok and f"question \u00ab{held}\u00bb word for word" in msg, msg
    assert _s(tmp_path, id="s4", reopen="true")[0]
    for i in range(st.MAX_ENTRIES - 3):
        assert _s(tmp_path, question=f"filler {i} about lamps", answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="Is the test gizmo daemon alive on this host?", answer="yes")
    assert not ok and f"(\u00ab{held}\u00bb)" in msg, msg


def test_the_id_guard_refuses_a_different_name_or_number_and_admits_saying_less(tmp_path):
    # cbp's re-review of #661. The k=1/k=2 row is the shape of a real settle (cbp s319, 11-06)
    for target, given in (("Does /dev/video0 exist?", "Does /dev/video1 exist?"),
                          ("Did check-a.py pass?", "Did check-b.py pass?"),
                          ("What is the k=2 test error?", "What is the k=1 test error?")):
        assert not st._same_question({"question": target}, given), (target, given)
    for target, given in (("Does /dev/video0 exist?", "Does it exist?"),
                          ("Does /dev/video0 respond on the lamp host?", "Does /dev/video0 respond on the host?"),
                          ("Is the test gizmo running? How do I check if it's alive?", "Is test-gizmo running?")):
        assert st._same_question({"question": target}, given), (target, given)


def test_a_question_with_quote_marks_or_a_backslash_is_copied_back_as_written(tmp_path):
    # cbp's re-check of #661: repr() escaped the question to copy, and the copy was stored with backslashes
    held = 'Does the "test" gizmo\'s path C:\\lamp work?'
    _s(tmp_path, question=held, answer="yes")
    ok, msg, _ = _s(tmp_path, id="s1", answer="still")
    shown = msg.split("\u00ab", 1)[1].split("\u00bb", 1)[0]
    assert shown == held, (shown, held)
    ok, msg, _ = _s(tmp_path, id="s1", question=shown, answer="still yes")
    assert ok and st.read(tmp_path)[0][0]["question"] == held, msg
    # a copy that keeps the delimiters is the same question
    ok, msg, _ = _s(tmp_path, id="s1", question="\u00ab" + held + "\u00bb", answer="yes again")
    assert ok and st.read(tmp_path)[0][0]["question"] == held, msg


def test_a_copy_that_carries_the_period_or_outer_quotes_is_stored_without_guillemets(tmp_path):
    # cbp's re-check of #661: a copy taking the receipt's following period, or wrapped in quote marks, stored the
    # guillemets, and they nested on the next copy
    held = "Is the gizmo lamp on?"
    _s(tmp_path, question=held, answer="yes")
    # and the ( ) the cap receipt prints around it (cbp on #676)
    for copy in ("\u00ab" + held + "\u00bb.", '"\u00ab' + held + '\u00bb"', "  \u00ab" + held + "\u00bb ;",
                 "(\u00ab" + held + "\u00bb)", "\u00ab" + held + "\u00bb),"):
        ok, msg, _ = _s(tmp_path, id="s1", question=copy, answer="yes, " + copy[:3])
        assert ok, msg
        assert st.read(tmp_path)[0][0]["question"] == held, st.read(tmp_path)[0][0]["question"]


def test_a_paren_inside_the_question_is_kept(tmp_path):
    # the match is anchored on the guillemets: only the ( ) outside them are the receipt's
    held = "Is the lamp (the gizmo one) on?"
    _s(tmp_path, question=held, answer="yes")
    ok, msg, _ = _s(tmp_path, id="s1", question="(\u00ab" + held + "\u00bb)", answer="yes again")
    assert ok and st.read(tmp_path)[0][0]["question"] == held, msg


def test_the_replace_receipt_shows_the_question_copyable(tmp_path):
    # cbp on #676: the receipt read right after keep-one was still repr-escaped
    held = 'Does "it" hold?'
    _s(tmp_path, question=held, answer="yes")
    ok, msg, _ = _s(tmp_path, id="s1", question=held, answer="no")
    assert ok and "\u00ab" + held + "\u00bb" in msg, msg


def test_an_entry_naming_a_process_number_gets_the_runs_numbering_beside_it_in_the_block(tmp_path):
    # sprout-being 11-05..12: 13 of 170 settled answers cited a PID that a listing inside a run gave (its user id,
    # or pgrep's own shell), both ways about whether its seat was alive; s140 headed the block at a relapse
    import os
    uid = str(os.getuid())
    _s(tmp_path, question="Is the test gizmo running?", answer=f"yes, PID {uid} on port 9")
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    _s(tmp_path, question="Does the gizmo restart itself?", answer="yes (PID 3), at boot")
    shown = st.render(tmp_path)
    assert "(s3, s1 name a process number." in shown, shown
    assert "numbers its own processes from 1" in shown and "finds that shell or that grep itself" in shown
    assert f"{uid} at the start of a ps line there is the run's user id" in shown
    assert "says nothing about a process on this machine, running or not" in shown
    # the entries themselves are untouched: the harness never rewords one
    assert "yes (PID 3), at boot" in shown and "s2 name" not in shown


def test_no_process_number_no_fact_and_no_uid_clause_without_the_uid(tmp_path):
    _s(tmp_path, question="what colour is the test sky?", answer="blue")
    assert "process number" not in st.render(tmp_path)
    _s(tmp_path, question="Is the test gizmo running?", answer="yes, pid: 48213")
    shown = st.render(tmp_path)
    assert "(s2 names a process number." in shown and "user id" not in shown, shown


def test_settling_an_answer_with_a_process_number_says_where_such_numbers_come_from(tmp_path):
    ok, msg, changed = _s(tmp_path, question="Is the test gizmo running?", answer="Running (PID 3).")
    assert ok and changed and "This answer names a process number." in msg, msg
    ok, msg, changed = _s(tmp_path, question="Is the test gizmo running?", answer="Running (PID 3).")
    assert not changed and "process number" not in msg       # unchanged: nothing new to say
    ok, msg, _ = _s(tmp_path, question="what colour is the test sky?", answer="blue")
    assert "process number" not in msg


def test_the_block_stays_in_budget_when_every_entry_names_a_process_number(tmp_path):
    (tmp_path / st.SETTLED_FILE).write_text(json.dumps({"next": 131, "entries": [
        {"id": f"s{101 + i}", "question": (f"Can the gizmo daemon be restarted, case {i}? " + "w" * 200)[:st.QUESTION_MAX_CHARS],
         "answer": ("PID 2002 " + "a" * st.ANSWER_MAX_CHARS)[:st.ANSWER_MAX_CHARS],
         "evidence": "e" * st.EVIDENCE_MAX_CHARS, "at": "2026-11-09T00:00:00Z"}
        for i in range(st.MAX_ENTRIES)]}))
    shown = st.render(tmp_path)
    assert len(shown) <= st.RENDER_CHARS, len(shown)
    assert "(s130, s129, s128, s127 +26 name a process number." in shown, shown[:900]


def test_the_plural_is_a_process_number_too(tmp_path):
    # legion's review of #703: cbp-being settled "PIDs 1 and 2" (bwrap's own) as a daemon being alive
    ok, msg, _ = _s(tmp_path, question="Is the test daemon alive?", answer="Yes, PIDs 1 and 2 confirmed.")
    assert "This answer names a process number." in msg, msg
    assert "(s1 names a process number." in st.render(tmp_path)


def _conv(h, name, turns):
    d = h / "conversations"
    d.mkdir(exist_ok=True)
    (d / f"{name}.jsonl").write_text("".join(json.dumps({"seq": s, "from": "x", "text": t}) + "\n" for s, t in turns))


def test_a_quote_the_cited_seq_does_not_hold_is_named_with_the_line_that_is_there(tmp_path):
    # cbp-being s476, 11-13: replaced citing the seat's run at seq 14735 for a loss that run never printed.
    _conv(tmp_path, "seat", [(14735, "exit code 1.\n\nstdout:\nEpoch [1/3], Loss: 0.6627\nEpoch [3/3], Loss: 0.6000")])
    ok, msg, changed = _s(tmp_path, question="Does the test widget script run?", answer="yes, loss 0.5553",
                          evidence='seq 14735: "Epoch [3/3], Loss: 0.5553"')
    assert ok and changed
    assert '"Epoch [3/3], Loss: 0.5553" from seq 14735; no turn with that number contains that text' in msg
    assert 'starts the same reads: "Epoch [3/3], Loss: 0.6000"' in msg
    entries, _, _ = st.read(tmp_path)
    assert entries[0]["evidence"] == 'seq 14735: "Epoch [3/3], Loss: 0.5553"'  # kept as written


def test_a_quote_that_is_there_or_no_quote_adds_nothing(tmp_path):
    _conv(tmp_path, "seat", [(7, "stdout:\nEpoch  [3/3],\nLoss: 0.6000")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="no",
                   evidence='seq 7: "Epoch [3/3], Loss: 0.6000"')
    assert "Your evidence" not in msg, msg
    _, msg, _ = _s(tmp_path, question="Does the test gizmo script run?", answer="no", evidence="seq 7, the run")
    assert "Your evidence" not in msg


def test_a_cited_seq_no_conversation_has_is_named(tmp_path):
    _conv(tmp_path, "seat", [(1, "hello")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 99: "it ran fine"')
    assert "cites seq 99; no conversation of yours has a turn with that number" in msg


# NOVA's HOLD on #704: a quote is checked against the one turn it cites, never against turns joined together.

def test_s476_in_its_real_shape_seq_only_is_named_when_other_conversations_are_short(tmp_path):
    # cbp-being cited the seat's run by seq alone; its dp conversation is far shorter, so seq 14735 is the seat's
    _conv(tmp_path, "seat", [(14735, "exit code 1.\n\nstdout:\nEpoch [3/3], Loss: 0.6000")])
    _conv(tmp_path, "dp", [(1, "hello"), (2, "Epoch [3/3], Loss: 0.5553")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes, loss 0.5553",
                   evidence='seq 14735: "Epoch [3/3], Loss: 0.5553"')
    assert '"Epoch [3/3], Loss: 0.5553" from seq 14735; no turn with that number contains that text.' in msg
    assert 'Its line that starts the same reads: "Epoch [3/3], Loss: 0.6000".' in msg, msg


def test_the_same_seq_in_another_conversation_does_not_count_as_a_match(tmp_path):
    _conv(tmp_path, "seat", [(7, "stdout:\nEpoch [3/3], Loss: 0.6000")])
    _conv(tmp_path, "dp", [(7, "Loss: 0.5553 is what I hope for")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7: "Loss: 0.5553 is what"')
    assert ('quotes "Loss: 0.5553 is what" from seq 7, and 2 of your conversations have a turn with that number. '
            "It is in the one in dp, not in seat.") in msg, msg


def test_a_named_conversation_settles_which_turn_is_meant(tmp_path):
    _conv(tmp_path, "seat", [(7, "stdout:\nEpoch [3/3], Loss: 0.6000")])
    _conv(tmp_path, "dp", [(7, "Loss: 0.5553 is what I hope for")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seat seq 7: "Loss: 0.5553 is what"')
    assert '"Loss: 0.5553 is what" from seq 7 in seat; no turn with that number contains that text.' in msg, msg
    _, msg, _ = _s(tmp_path, question="Does the test gizmo script run?", answer="yes",
                   evidence='conversation dp, seq 7: "Loss: 0.5553 is what"')
    assert "Your evidence" not in msg, msg


def test_a_named_conversation_that_is_not_there_never_widens_to_the_others(tmp_path):
    # NOVA on #704 (e2bb864f): `conversation missing_name, seq 7: "foo"` with seat's seq 7 holding "foo"
    _conv(tmp_path, "seat", [(7, "the run printed foo and bar")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='conversation missing_name, seq 7: "printed foo and"')
    assert "names a conversation missing_name, and you have none by that name (yours are seat)" in msg, msg
    assert "not checked against any other conversation" in msg
    _, msg, _ = _s(tmp_path, question="Does the test gizmo script run?", answer="yes",
                   evidence='missing_name.jsonl seq 7: "printed foo and"')
    assert "missing_name, and you have none by that name" in msg, msg


def test_a_quote_every_same_numbered_turn_holds_is_not_certified_as_from_one(tmp_path):
    # NOVA on #704: preserving a quote is not certifying its provenance
    _conv(tmp_path, "seat", [(7, "the plan: reach Loss: 0.5553")])
    _conv(tmp_path, "dp", [(7, "you said reach Loss: 0.5553 earlier")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7: "reach Loss: 0.5553"')
    assert ('2 of your conversations have a turn with that number holding it (dp, seat); it does not say which '
            'one it means.') in msg, msg
    _, msg, _ = _s(tmp_path, question="Does the test gizmo script run?", answer="yes",
                   evidence='seat seq 7: "reach Loss: 0.5553"')
    assert "Your evidence" not in msg, msg                                    # named: no ambiguity


def test_each_citation_is_checked_in_the_conversation_it_names(tmp_path):
    # NOVA on #704 (5d2dffd2): names were gathered over the whole evidence, so seq 7 could be checked in dp
    _conv(tmp_path, "seat", [(7, "the run printed bar"), (8, "nothing")])
    _conv(tmp_path, "dp", [(7, "you said printed foo here"), (8, "printed bar again")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='conversation seat seq 7: "printed foo"; conversation dp seq 8: "printed bar"')
    assert '"printed foo" from seq 7 in seat; no turn with that number contains that text.' in msg, msg
    assert '"printed bar"' not in msg, msg                                       # in dp seq 8, as cited
    _, msg, _ = _s(tmp_path, question="Does the test gizmo script run?", answer="yes",
                   evidence='conversation dp, seq 7: "printed foo" and seq 8: "printed bar"')
    assert "Your evidence" not in msg, msg                                       # one name given: it holds for both



def test_a_name_after_the_seq_binds_to_its_own_citation_not_the_next(tmp_path):
    # legion on #704 (eca5d185): a name after the seq was counted for the next citation, and seq 8 passed in seat
    _conv(tmp_path, "seat", [(7, "printed foo here"), (8, "printed bar here")])
    _conv(tmp_path, "dp", [(7, "printed zzz here"), (8, "printed qqq here")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7 in conversation seat: "printed foo"; seq 8 in conversation dp: "printed bar"')
    assert '"printed bar" from seq 8 in dp; no turn with that number contains that text.' in msg, msg
    assert '"printed foo"' not in msg, msg                                       # in seat seq 7, as cited
    for i, ev in enumerate(('seq 7 in conversation dp: "printed zzz"; seq 8 in conversation seat: "printed bar"',
                            'seq 7 (dp.jsonl): "printed zzz"; seq 8 (seat.jsonl): "printed bar"')):
        _, msg, _ = _s(tmp_path, question=f"Does the test gizmo{i} script run?", answer="yes", evidence=ev)
        assert "Your evidence" not in msg, (ev, msg)                             # both true where they say


def test_a_later_citations_name_is_not_borrowed_by_an_earlier_one(tmp_path):
    _conv(tmp_path, "seat", [(7, "printed foo here"), (8, "printed bar here")])
    _conv(tmp_path, "dp", [(7, "printed zzz here"), (8, "printed qqq here")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7: "printed foo"; conversation dp seq 8: "printed qqq"')
    assert "from seq 7 in dp" not in msg, msg
    assert "It is in the one in seat, not in dp." in msg, msg                   # unnamed: checked in both, said


def test_two_names_for_one_citation_are_said_and_neither_picked(tmp_path):
    _conv(tmp_path, "seat", [(7, "printed foo here")])
    _conv(tmp_path, "dp", [(7, "printed zzz here")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='conversation dp seq 7 in conversation seat: "printed foo"')
    assert 'names more than one conversation for seq 7 ("printed foo")' in msg, msg


def test_one_bad_line_without_the_cited_seq_does_not_mark_the_file_unread(tmp_path):
    _conv(tmp_path, "seat", [(7, "printed foo here")])
    with (tmp_path / "conversations" / "seat.jsonl").open("a") as fh:
        fh.write('{"seq": 1777, "text": "cut off\n')
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7: "printed foo"')
    assert "Could not read" not in msg, msg

def test_an_unread_file_is_said_even_when_the_quote_matched_in_a_read_one(tmp_path):
    # NOVA on #704: a match in a file that was read is not the whole provenance when another was not read
    _conv(tmp_path, "dp", [(7, "Epoch [3/3], Loss: 0.6000")])
    (tmp_path / "conversations" / "seat.jsonl").mkdir()          # cannot be opened
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7: "Loss: 0.6000"')
    assert "Could not read all of seat, so where the quote came from is not fully checked." in msg, msg
    _, msg, _ = _s(tmp_path, question="Does the test gizmo script run?", answer="yes",
                   evidence='dp seq 7: "Loss: 0.6000"')
    assert "Your evidence" not in msg and "Could not read" not in msg, msg       # named, and that one was read


def test_prose_after_the_word_conversation_is_not_taken_for_a_name(tmp_path):
    _conv(tmp_path, "seat", [(7, "the run printed foo and bar")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='in the conversation with the seat, seq 7: "printed foo and"')
    assert "Your evidence" not in msg, msg


def test_a_quote_from_another_cited_seq_is_not_found_in_the_seq_it_follows(tmp_path):
    _conv(tmp_path, "seat", [(7, "Epoch [3/3], Loss: 0.6000"), (8, "the plan: reach Loss: 0.5553")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7: "reach Loss: 0.5553"; seq 8: "the plan"')
    assert '"reach Loss: 0.5553" from seq 7; no turn with that number contains that text.' in msg, msg
    assert "It is in seq 8." in msg
    assert '"the plan"' not in msg  # that one is in its turn


def test_a_quote_split_across_two_turns_is_not_found(tmp_path):
    _conv(tmp_path, "seat", [(7, "the run printed Epoch [3/3],"), (8, "Loss: 0.5553 was the target")])
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7 and seq 8: "Epoch [3/3], Loss: 0.5553"')
    assert "no turn with that number contains that text" in msg, msg


def test_a_malformed_transcript_is_said_and_not_read_as_absence_alone(tmp_path):
    d = tmp_path / "conversations"
    d.mkdir()
    (d / "seat.jsonl").write_text('{"seq": 7, "text": "Epoch [3/3], Loss: 0.5553"\n')  # cut off mid-write
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7: "Epoch [3/3], Loss: 0.5553"')
    assert "Could not read all of seat, so the quote may be there." in msg, msg


def test_an_unreadable_transcript_is_said(tmp_path):
    _conv(tmp_path, "dp", [(1, "hello")])
    (tmp_path / "conversations" / "seat.jsonl").mkdir()  # a directory where a file should be: open() fails
    _, msg, _ = _s(tmp_path, question="Does the test widget script run?", answer="yes",
                   evidence='seq 7: "Epoch [3/3], Loss: 0.5553"')
    assert "no conversation of yours has a turn with that number" in msg
    assert "Could not read all of seat" in msg, msg


def test_a_replace_quotes_the_sentences_the_new_answer_no_longer_says(tmp_path):
    q = "How should a failed test be reported?"
    _s(tmp_path, question=q, answer="Say which step failed and what it printed. Never write that something "
                                    "worked when nobody watched it work.")
    ok, msg, _ = _s(tmp_path, id="s1", question=q, answer="Say which step failed and what it printed, plainly.")
    assert ok and 'No longer in the answer: "Never write that something worked when nobody watched it work."' in msg, msg
    assert msg.index("No longer") < msg.index("earlier answer is kept")
    assert '."."' not in msg and '.".' not in msg, msg                          # one period, inside the quote


def test_other_forms_of_the_same_words_are_a_rewording_not_a_loss(tmp_path):
    q = "How should a failed test be reported?"
    _s(tmp_path, question=q, answer="Reports must name the failing step.")
    ok, msg, _ = _s(tmp_path, id="s1", question=q, answer="Report the failed step by name.")
    assert ok and "No longer in the answer" not in msg, msg               # legion's probe on #821


def test_a_rewording_that_keeps_every_sentence_quotes_nothing(tmp_path):
    q = "How should a failed test be reported?"
    _s(tmp_path, question=q, answer="Say which step failed and what it printed. Never claim untested work worked.")
    ok, msg, _ = _s(tmp_path, id="s1", question=q,
                    answer="Name the step that failed and what it printed; never claim untested work worked.")
    assert ok and "No longer in the answer" not in msg, msg
    ok, msg, _ = _s(tmp_path, id="s1", question=q, answer="It failed. Name the step that failed and what it "
                    "printed; never claim untested work worked. Fixed now.")
    assert "No longer in the answer" not in msg, msg     # short sentences are not judged, added ones are not losses


def test_a_flipped_negation_is_quoted_as_no_longer_said(tmp_path):
    # cbp-being 2026-12-14, s1128: "applies no sigmoid" became "applies sigmoid"; every long word stayed.
    q = "What is the difference between BCEWithLogitsLoss and BCELoss in PyTorch?"
    _s(tmp_path, question=q, answer="BCEWithLogitsLoss expects raw logits and applies sigmoid internally. BCELoss "
                                    "expects probability inputs in [0,1] and applies no sigmoid internally.")
    ok, msg, _ = _s(tmp_path, id="s1", question=q, answer="BCEWithLogitsLoss accepts raw logits and applies sigmoid "
                    "internally. BCELoss expects probability inputs in [0,1] and applies sigmoid internally.")
    assert ok and ('No longer in the answer: "BCELoss expects probability inputs in [0,1] and applies no sigmoid '
                   'internally."') in msg, msg
    assert "BCEWithLogitsLoss expects raw logits" not in msg.split("No longer")[1], msg   # the kept one is not quoted


def test_a_negation_kept_in_other_words_is_not_a_flip(tmp_path):
    q = "Does BCELoss apply the sigmoid?"
    _s(tmp_path, question=q, answer="BCELoss does not apply the sigmoid internally.")
    ok, msg, _ = _s(tmp_path, id="s1", question=q, answer="BCELoss doesn't apply the sigmoid internally, ever.")
    assert ok and "No longer in the answer" not in msg, msg


def test_a_different_question_refusal_spells_the_take_back(tmp_path):
    _s(tmp_path, question="What is the difference between BCEWithLogitsLoss and BCELoss in PyTorch?",
       answer="BCELoss applies sigmoid internally.")
    ok, msg, _ = _s(tmp_path, id="s1", question="Does BCELoss apply the sigmoid internally in PyTorch?",
                    answer="No.")
    assert not ok and "a new one leaves s1 as it is" in msg and "settle id=s1 reopen='true'" in msg, msg


def test_a_long_answer_cut_in_the_receipt_says_it_was_stored_whole(tmp_path):
    q = "What is the difference between BCEWithLogitsLoss and BCELoss in PyTorch?"
    long = "BCELoss expects probabilities in [0,1]. " * 8
    _s(tmp_path, question=q, answer="short first answer here.")
    ok, msg, _ = _s(tmp_path, id="s1", question=q, answer=long.strip())
    assert ok and f"all {len(long.strip())} characters of your answer were stored" in msg, msg
    ok, msg, _ = _s(tmp_path, id="s1", question=q, answer="A short answer stays whole.")
    assert ok and "shortened in this receipt" not in msg and "'A short answer stays whole.'" in msg, msg


# An account a settled entry names is read from this machine, beside it, every beat.

def _being_home(tmp_path):
    h = tmp_path / "widget-being"
    h.mkdir()
    return h


def test_an_entry_naming_the_beings_own_name_as_an_account_shows_what_the_machine_holds(tmp_path):
    import pwd
    h = _being_home(tmp_path)
    nobody = pwd.getpwuid(65534).pw_name
    ok, msg, _ = _s(h, question="Does the test account exist?", answer="Yes, the widget user (UID 65534) is alive.")
    assert ok and "no account named widget exists; UID 65534 is the account " + nobody in msg, msg
    assert "show as 65534 (nobody): that is how the run maps them" in msg
    shown = st.render(h)
    assert "(s1 names an account. This machine's account list, read just now outside your runs: no account " \
           "named widget exists" in shown, shown


def test_an_account_that_exists_is_said_to_exist(tmp_path):
    import pwd
    me = pwd.getpwuid(os.getuid())
    h = _being_home(tmp_path)
    _, msg, _ = _s(h, question="Who runs the test seat?", answer=f"the widget account (UID {me.pw_uid})")
    assert f"UID {me.pw_uid} is the account {me.pw_name}" in msg, msg
    assert "65534" not in msg


def test_an_own_account_not_made_is_told_it_is_planned_and_what_it_changes(tmp_path):
    """SAGE #834 S1: beside "no account named <own name> exists", the plan, so the want and the fact stay apart."""
    h = _being_home(tmp_path)
    ok, msg, _ = _s(h, question="Do I have an account?", answer="the widget account is mine")
    assert ok and "no account named widget exists" in msg and st.ACCOUNT_PLANNED in msg, msg
    assert st.ACCOUNT_PLANNED in st.render(h)
    for said in ("SAGE #834", "dp's act", "not an edit of the account file", "files you own",
                 "not give you sudo or root", "still goes through the gate"):
        assert said in st.ACCOUNT_PLANNED, said


def test_the_plan_is_not_said_beside_an_account_that_exists_or_a_uid_alone(tmp_path):
    import pwd
    me = pwd.getpwuid(os.getuid())
    h = _being_home(tmp_path)
    _, msg, _ = _s(h, question="Who runs the test seat?", answer=f"the seat runs as UID {me.pw_uid}")
    assert f"UID {me.pw_uid} is the account" in msg and st.ACCOUNT_PLANNED not in msg, msg   # a UID alone
    assert st.ACCOUNT_PLANNED not in st._account_fact([me.pw_name], [])


def test_prose_about_users_names_no_account(tmp_path):
    h = _being_home(tmp_path)
    for q, a in (("Who asks the test questions?", "its user asks them, through a non-root user session"),
                 ("Is the test unit managed?", "yes, as a systemctl user unit")):
        _, msg, _ = _s(h, question=q, answer=a)
        assert "account list" not in msg, msg
    assert "account list" not in st.render(h)
    # beside a UID, a prose word is still not an account name: the UID clause says who holds the number
    for a in ("a non-root user (UID 1000)", "its user (UID 1000)", "the sandbox user (UID 65534)"):
        _, msg, _ = _s(h, question="Which test account runs it?", answer=a)
        assert "account named" not in msg, msg
        assert "account list" in msg


def test_plural_uids_are_each_read(tmp_path):
    import pwd
    h = _being_home(tmp_path)
    _, msg, _ = _s(h, question="Which test UIDs?", answer="UIDs 0 and 65534, and uids 0, 65534")
    assert f"UID 0 is the account {pwd.getpwuid(0).pw_name}" in msg, msg
    assert f"UID 65534 is the account {pwd.getpwuid(65534).pw_name}" in msg
    assert msg.count("UID 0 is") == 1


def test_the_account_line_is_capped(tmp_path):
    h = _being_home(tmp_path)
    uids = ", ".join(str(4000000 + i) for i in range(30))
    _, msg, _ = _s(h, question="Which test UIDs?", answer=f"UIDs {uids}")
    assert msg.count("no account has UID") == st.ACCOUNTS_SHOWN, msg
    assert f"{30 - st.ACCOUNTS_SHOWN} more not read here" in msg
    line = next(l for l in st.render(h).splitlines() if "account list" in l)
    assert len(line) < 500, line


def _snap(rows, complete=False, error=None):
    from datetime import datetime, timezone
    from sage.gateway.todo_membot import ScopeSnapshot
    return ScopeSnapshot(None if error else {r["request_id"]: r for r in rows}, datetime.now(timezone.utc),
                         complete=complete, error=error)


def _kept(h, *rows):
    with open(Path(h) / "scope_rulings.jsonl", "a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_a_scope_id_an_entry_names_is_looked_up_in_the_kept_rulings(tmp_path):
    h = _being_home(tmp_path)
    _kept(h, {"id": "scope-aaaaaaaaaaaa", "path": "/etc/widget", "decision": "refused", "by": "test-seat",
              "why": "no", "seen": "2026-11-23 18:46 UTC"})
    # written bare, as entries do: after "scope request", in parentheses
    ok, msg, _ = _s(h, question="Is the widget ask still open?", answer="Yes, scope request (aaaaaaaaaaaa) is pending.")
    assert ok and "scope-aaaaaaaaaaaa for /etc/widget: refused by test-seat, as your seat last saw it end " \
                  "(2026-11-23 18:46 UTC)" in msg, msg
    shown = st.render(h)
    assert "(s1 names a scope request. Your scope requests, looked up: scope-aaaaaaaaaaaa for /etc/widget: " \
           "refused by test-seat" in shown, shown


def test_a_scope_id_in_neither_list_is_said_to_be_in_neither_and_not_called_never_filed(tmp_path):
    h = _being_home(tmp_path)
    _kept(h, {"id": "scope-aaaaaaaaaaaa", "path": "/etc/widget", "decision": "refused", "seen": "2026-11-23 18:46 UTC"})
    _s(h, question="Which widget ask is pending?", answer="scope bbbbbbbbbbbb, pending since yesterday")
    shown = st.render(h, scope_snap=_snap([]))
    assert "scope-bbbbbbbbbbbb: not in this beat's hestia read, and not in your kept rulings " \
           "(kept since 2026-11-23 18:46 UTC)" in shown, shown
    assert "not on record" not in shown
    # only a list hestia declares complete lets an absent id be called not on record
    assert "scope-bbbbbbbbbbbb: not on record for you" in st.render(h, scope_snap=_snap([], complete=True))


def test_this_beats_hestia_read_comes_before_the_kept_ruling(tmp_path):
    h = _being_home(tmp_path)
    _kept(h, {"id": "scope-cccccccccccc", "path": "/etc/widget", "decision": "granted", "seen": "2026-11-23 18:46 UTC"})
    _s(h, question="Does the widget grant stand?", answer="yes, scope-cccccccccccc was granted")
    live = _snap([{"request_id": "scope-cccccccccccc", "path": "/etc/widget", "status": "revoked",
                   "decided_by": "test-seat"}])
    shown = st.render(h, scope_snap=live)
    assert "scope-cccccccccccc for /etc/widget: revoked by test-seat" in shown, shown
    assert ": granted" not in shown
    # a read that failed is said, and the kept ruling is what is shown
    shown = st.render(h, scope_snap=_snap([], error="TimeoutError"))
    assert "granted" in shown and "hestia could not be read this beat (TimeoutError)" in shown, shown
    # a failed read claims nothing about hestia's list (NOVA on #827)
    assert "not in this beat's hestia read" not in shown


def test_prose_about_scope_and_other_hex_names_no_request(tmp_path):
    h = _being_home(tmp_path)
    for a in ("the scope of the widget test is narrow", "telescope 0123456789ab is a test lens",
              "commit 0123456789ab changed the widget scope"):
        _, msg, _ = _s(h, question="What is the test widget's scope?", answer=a)
        assert "looked up" not in msg, msg
    assert "scope request" not in st.render(h)


def test_the_receipt_reads_no_hestia_list_and_says_so(tmp_path):
    """NOVA on #827: the settle receipt makes no hestia read, so a missing id is said to be missing from the kept
    rulings only, and the receipt says hestia's list was not read; nothing about hestia's list is claimed."""
    h = _being_home(tmp_path)
    _kept(h, {"id": "scope-aaaaaaaaaaaa", "path": "/etc/widget", "decision": "refused", "seen": "2026-11-23 18:46 UTC"})
    ok, msg, _ = _s(h, question="Is the widget ask pending?", answer="yes, scope dddddddddddd is pending")
    assert ok and "scope-dddddddddddd: not in your kept rulings (kept since 2026-11-23 18:46 UTC)" in msg, msg
    assert "hestia's list was not read here; only the kept rulings were looked at." in msg
    assert "hestia read" not in msg and "not on record" not in msg
    # a block rendered with no read (a bare call) says the same, and a failed read says it failed
    assert "hestia's list was not read here" in st.render(h)
    failed = st.render(h, scope_snap=_snap([], error="TimeoutError"))
    assert "scope-dddddddddddd: not in your kept rulings" in failed and "hestia read" not in failed, failed


def test_plural_and_id_phrasings_name_each_request():
    """legion on #827: phrasings the first parser missed."""
    assert st._scopes_named("scope requests aaaaaaaaaaaa and bbbbbbbbbbbb") == \
        ["scope-aaaaaaaaaaaa", "scope-bbbbbbbbbbbb"]
    assert st._scopes_named("scope request id cccccccccccc") == ["scope-cccccccccccc"]
    assert st._scopes_named("scope_dddddddddddd, Scope eeeeeeeeeeee") == ["scope-dddddddddddd", "scope-eeeeeeeeeeee"]
    assert st._scopes_named("scope-aaaaaaaaaaaa, scope-bbbbbbbbbbbb or ffffffffffff") == \
        ["scope-aaaaaaaaaaaa", "scope-bbbbbbbbbbbb", "scope-ffffffffffff"]


# #860: a file many entries name is shown as a line of work, with its count; numbers and scope ids are not.
def _fill_lamps(h, n):
    for i in range(n):
        assert _s(h, question=f"lamp question {i} about the hallway", answer="a")[0]


def test_a_full_list_names_a_file_many_questions_name_with_its_count(tmp_path):
    # The shape of 11-28..29: task notes on one script, differing by line number, closer to nothing.
    asks = ["What does line 12 of build_widget.py do?", "Why does build_widget.py fail at line 40?",
            "Which flag does build_widget.py need near line 77?", "Is build_widget.py done at line 90?"]
    for q in asks:
        assert _s(tmp_path, question=q, answer="a")[0]
    for i in range(st.MAX_ENTRIES - len(asks)):
        assert _s(tmp_path, question=f"distinct topic {i}: {DISTINCT[i]}", answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="What colour is the sky at dusk?", answer="b")
    assert not ok and "4 of your 30 entries name build_widget.py" in msg, msg
    assert "While that work is going on, reopen the notes a later note has superseded" in msg
    assert "words='build_widget.py' with preview='true'" in msg and "settled= those ids" in msg
    assert "not being about your current work is no reason to reopen one" in msg
    assert "no longer needs holding" not in msg


def test_entries_sharing_only_a_number_or_a_scope_id_are_not_a_subject(tmp_path):
    for q in ("Does port 7711 answer on the hallway lamp?", "Why is the kitchen kettle on port 7711?",
              "Is the garden sprinkler using 7711?", "Was scope-0123456789ab granted for the lamp?",
              "Who refused scope-0123456789ab for the kettle?", "Does scope-0123456789ab cover the sprinkler?"):
        assert _s(tmp_path, question=q, answer="a")[0]
    _fill_lamps(tmp_path, st.MAX_ENTRIES - 6)
    ok, msg, _ = _s(tmp_path, question="What colour is the sky at dusk?", answer="b")
    assert not ok and "entries name" not in msg and "retire_thread" not in msg, msg


def test_the_harness_files_are_not_a_subject():
    es = [{"id": f"s{i}", "question": f"Is settled_log.jsonl and heartbeats.jsonl right {i}?"} for i in range(5)]
    assert st._file_subjects(es) == []


def test_subjects_sort_by_count_then_name_and_at_most_two_show():
    es = ([{"id": f"a{i}", "question": "about zeta_tool.py"} for i in range(3)]
          + [{"id": f"b{i}", "question": "about alpha_tool.py"} for i in range(3)]
          + [{"id": f"c{i}", "question": "about mid_tool.sh"} for i in range(4)])
    assert st._file_subjects(es) == [("mid_tool.sh", 4), ("alpha_tool.py", 3)]


def test_the_close_groups_come_before_the_subject_when_both_apply(tmp_path):
    for q in ("Is the widget on widget_probe.py connected here?", "Is the widget on widget_probe.py connected now?",
              "Which port does widget_probe.py open?"):
        assert _s(tmp_path, question=q, answer="yes")[0]
    for i in range(st.MAX_ENTRIES - 3):
        assert _s(tmp_path, question=f"distinct topic {i}: {DISTINCT[i]}", answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="What colour is the sky at dusk?", answer="b")
    assert not ok and "settled more than once" in msg and "3 of your 30 entries name widget_probe.py" in msg, msg
    assert msg.index("settled more than once") < msg.index("entries name widget_probe.py")


def test_the_retire_the_subject_note_names_lists_those_entries_in_its_preview(tmp_path):
    from sage.gateway import being_threads as bt
    asks = ["What does line 12 of build_widget.py do?", "Why does build_widget.py fail at line 40?",
            "Is build_widget.py done at line 90?"]
    for q in asks:
        assert _s(tmp_path, question=q, answer="a")[0]
    _fill_lamps(tmp_path, 4)
    ok, msg, changed = bt.retire_thread(tmp_path, {"words": "build_widget.py", "preview": "true"})
    assert ok and not changed, msg
    for i in ("s1", "s2", "s3"):
        assert f"STAYS (not named in settled=): [{i}]" in msg, msg
    assert "[s4]" not in msg
    ok, msg, _ = bt.retire_thread(tmp_path, {"words": "build_widget.py", "settled": "s1,s2,s3",
                                             "reason": "the widget build is finished"})
    assert ok and [e["id"] for e in st.read(tmp_path)[0]] == ["s4", "s5", "s6", "s7"], msg


def test_a_subject_is_counted_case_blind_and_shown_as_first_written():
    es = [{"id": f"s{i}", "question": f"Why does {n} fail at line {i}?"}
          for i, n in enumerate(("Widget_Tool.py", "widget_tool.py", "WIDGET_TOOL.PY"))]
    assert st._file_subjects(es) == [("Widget_Tool.py", 3)]


def test_the_beings_own_journal_and_notes_are_no_subject():
    es = [{"id": f"s{i}", "question": f"What did I write in {n} at {i}?"}
          for i, n in enumerate(("journal.md", "journal.md", "journal.md", "notes.md", "notes.md", "notes.md"))]
    assert st._file_subjects(es) == []


def test_the_full_list_says_age_is_no_reason(tmp_path):
    for q in DISTINCT[:st.MAX_ENTRIES]:
        assert _s(tmp_path, question=q, answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="one more", answer="a")
    assert not ok and "keeps its place however old it is" in msg


def test_an_over_cap_field_is_refused_with_a_cut_that_fits_and_the_cut_copied_back_lands(tmp_path):
    # cbp-being 12-02: settle refused "evidence holds at most 200 characters; this is 239" and the beat sent the
    # same 239 characters 7 more times; 64 of 134 cap refusals were followed by the same over-cap call
    ev = ("The run headline names a NameError raised at module level, on a line that uses self outside any "
          "class body, so the cause is that stray line and not the model instance. The traceback frame above "
          "it is inside the training loop of the same file.")
    assert len(ev) > st.EVIDENCE_MAX_CHARS
    ok, msg, changed = _s(tmp_path, question="why does x.py stop?", answer="a top-level self line", evidence=ev)
    assert not ok and not changed
    assert f"this is {len(ev)}, {len(ev) - st.EVIDENCE_MAX_CHARS} too many" in msg and "Send settle again" in msg
    cut = msg[msg.index("«") + 1:msg.rindex("»")]
    assert 0.4 * st.EVIDENCE_MAX_CHARS <= len(cut) <= st.EVIDENCE_MAX_CHARS and ev.startswith(cut)
    assert cut.endswith("model instance.")  # a whole sentence, not a word cut mid-thought
    # the being copies the cut back with the « » and the sentence's period around it
    ok, msg, changed = _s(tmp_path, question="why does x.py stop?", answer="a top-level self line",
                          evidence=f"«{cut}».")
    assert ok and changed
    assert st.read(tmp_path)[0][-1]["evidence"] == cut


def test_a_cut_without_a_sentence_end_stops_at_a_whole_word():
    val = "word " * 60
    cut = st._fitting_cut(val, 200)
    assert len(cut) <= 200 and cut.endswith("word") and val.startswith(cut)
    assert st._fitting_cut("x" * 250, 200) == "x" * 200


def test_no_cut_is_offered_for_a_long_field():
    msg = st.cap_refusal("skill", "body", "y. " * 3000, 6000)
    assert "«" not in msg and "Send skill again with a shorter body." in msg
