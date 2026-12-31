"""At the settled cap, the refusal leads with one ready target and the exact call(s) that replace it.

Fleet vitality diagnostic, 2026-12-30 (cause 4): 2,245 new conclusions refused at MAX_ENTRIES = 30 in
December; legion-being at the cap in 74% of its beats, coping by 847 replace ops. The cap is unchanged.
"""
from sage.gateway import being_settled as st

DISTINCT = [f"Where does the {w} belong?" for w in (
    "anchor", "bucket", "candle", "dagger", "easel", "funnel", "goblet", "hammock", "igloo", "jigsaw", "kettledrum",
    "ladder", "mitten", "napkin", "oar", "pulley", "quilt", "rudder", "saddle", "trowel", "umbrella", "violin",
    "wagon", "xylophone", "yoke", "zither", "abacus", "bellows", "compass", "doorknob")]


def _s(h, **a):
    return st.settle(h, a, now=0)


def test_the_cap_is_unchanged():
    assert st.MAX_ENTRIES == 30


def test_a_full_list_names_a_restated_entry_as_the_ready_target_with_both_calls(tmp_path):
    for q in DISTINCT[:st.MAX_ENTRIES - 2]:
        assert _s(tmp_path, question=q, answer="a")[0]
    for q in ("Is the test widget connected to this machine?", "Is the test widget connected here?"):
        assert _s(tmp_path, question=q, answer="yes")[0]
    ok, msg, _ = _s(tmp_path, question="What colour is the sky at dusk?", answer="orange")
    assert not ok and "the most this list holds" in msg, msg
    first, second = [e["id"] for e in st.read(tmp_path)[0][-2:]]
    assert f"Ready target: {first} " in msg and f"reads like {second}" in msg, msg
    assert (f"settle id={first} reopen='true', then settle question=\u00abWhat colour is the sky at dusk?\u00bb"
            in msg), msg
    # it leads: right after the refusal's first sentence
    assert msg.index("Ready target") < msg.index("To make room"), msg
    assert len(st.read(tmp_path)[0]) == st.MAX_ENTRIES
    # the named call works as written
    assert st.settle(tmp_path, {"id": first, "reopen": "true"}, now=0)[0]
    assert _s(tmp_path, question="What colour is the sky at dusk?", answer="orange")[0]


def test_a_close_entry_is_preferred_over_a_restated_one_and_the_oldest(tmp_path):
    _s(tmp_path, question="Why can a regular user process not open the widget?", answer="no udev rule")
    for q in DISTINCT[:st.MAX_ENTRIES - 3]:
        assert _s(tmp_path, question=q, answer="a")[0]
    for q in ("Is the test lamp connected to this machine?", "Is the test lamp connected here?"):
        assert _s(tmp_path, question=q, answer="yes")[0]
    ok, msg, _ = _s(tmp_path, question="Why does a regular user process fail to open the widget?", answer="b")
    assert not ok and "Ready target: this reads close to s1 " in msg, msg
    assert ("one call replaces its answer: settle id=s1 question=\u00abWhy can a regular user process not open "
            "the widget?\u00bb" in msg), msg
    assert "the answer that holds" in msg and "your newest" not in msg
    assert msg.count("Ready target") == 1


def test_with_nothing_close_the_entry_sharing_most_words_is_named_to_check(tmp_path):
    for q in DISTINCT[:st.MAX_ENTRIES - 1]:
        assert _s(tmp_path, question=q, answer="a")[0]
    assert _s(tmp_path, question="What firmware version is on the hallway lamp controller board?", answer="v2")[0]
    # shares "hallway lamp" and nothing else: under CLOSE_AT, so it is named to check, not as the same question
    ok, msg, _ = _s(tmp_path, question="Does the hallway lamp flicker when the kitchen heater cycles at night?",
                    answer="b")
    assert not ok and "Nearest entry, to check: s30 " in msg and "'v2'" in msg, msg
    # named with its answer, but no ready call: it is not the same question (nomad-claude on #1058)
    assert "id=s30" not in msg and "settle id=" not in msg, msg


def test_the_oldest_is_never_named_for_its_age(tmp_path):
    # sprout-being 11-18..19 reopened the oldest entries it was shown, in order, one of them still true
    for q in DISTINCT[:st.MAX_ENTRIES]:
        assert _s(tmp_path, question=q, answer="a")[0]
    ok, msg, _ = _s(tmp_path, question="What colour is the sky at dusk?", answer="b")
    assert not ok and "Ready target" not in msg and "Nearest entry" not in msg and "s1 " not in msg, msg
