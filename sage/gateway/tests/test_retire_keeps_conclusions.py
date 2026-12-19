"""retire_thread keeps a settled entry unless `settled` names it. MEASURED ON SPROUT-BEING, 11-17 22:33Z: a retire of
finished tasks about starting its seat took its five-day-old conclusion that no restart was needed, because one topic
word was the restart script's name; its reason agreed with that conclusion, and the receipt said "1 settled entry
moved" without naming it. (11-07, the same shape: 15 entries, two of them true.)"""
import json

import pytest

from sage.gateway import being_settled as st
from sage.gateway import being_threads as bt

TODO = """# todo
2026-11-17 20:09 UTC
- [ ] Execute start-widget-as-user.sh to launch the widget service
- [ ] Draw a chart of the test sensor readings
"""
WORDS = "start-widget-as-user, restart-widget-direct"
REASON = "the widget service is already running; the start tasks are obsolete"


def _home(tmp_path):
    (tmp_path / "todo.md").write_text(TODO)
    st.settle(tmp_path, {"question": "Should I run scratch/restart-widget-direct.py?",
                         "answer": "No: the widget service is already answering, nothing to restart."}, now=0)
    st.settle(tmp_path, {"question": "what colour is the test sky?", "answer": "grey"}, now=0)
    return tmp_path


def _ids(h):
    return [e["id"] for e in st.read(h)[0]]


def test_the_11_17_shape_retires_the_task_and_keeps_the_conclusion_and_names_it(tmp_path):
    h = _home(tmp_path)
    ok, msg, changed = bt.retire_thread(h, {"words": WORDS, "reason": REASON}, now=0)
    assert ok and changed, msg
    assert "1 open todo item(s) and 0 settled entries moved" in msg
    assert _ids(h) == ["s1", "s2"], "the conclusion stays"
    assert "Still settled, though your words name it: [s1] Should I run scratch/restart-widget-direct.py? -> No: " \
           "the widget service is already answering" in msg
    assert "reopen it" in msg and "settled='s1'" in msg
    assert "start-widget-as-user" not in (h / "todo.md").read_text()
    assert all(json.loads(l)["op"] != "retire_thread" for l in (h / st.SETTLED_LOG).read_text().splitlines())


def test_named_by_id_it_leaves_with_the_thread_and_the_receipt_says_which(tmp_path):
    h = _home(tmp_path)
    ok, msg, changed = bt.retire_thread(h, {"words": WORDS, "reason": REASON, "settled": "s1"}, now=0)
    assert ok and changed and "1 settled entry (s1) moved" in msg, msg
    assert _ids(h) == ["s2"] and "Still settled" not in msg


@pytest.mark.parametrize("settled", ["all", "1", "[s1]"])
def test_all_or_an_id_in_any_spelling_takes_it(tmp_path, settled):
    h = _home(tmp_path)
    assert bt.retire_thread(h, {"words": WORDS, "reason": REASON, "settled": settled}, now=0)[0]
    assert _ids(h) == ["s2"]


def test_an_id_the_words_do_not_name_is_refused_and_nothing_changes(tmp_path):
    h = _home(tmp_path)
    before = {p.name: p.read_bytes() for p in h.iterdir() if p.is_file()}
    ok, msg, changed = bt.retire_thread(h, {"words": WORDS, "reason": REASON, "settled": "s1, s2"}, now=0)
    assert not ok and not changed and "settled names s2, which your words do not name (they name s1)" in msg
    assert {p.name: p.read_bytes() for p in h.iterdir() if p.is_file()} == before


def test_the_preview_shows_which_conclusions_stay(tmp_path):
    h = _home(tmp_path)
    ok, msg, _ = bt.retire_thread(h, {"words": WORDS, "preview": "true"}, now=0)
    assert ok and "0 of 2 settled entries would be retired" in msg
    assert "- settled STAYS (not named in settled=): [s1] Should I run" in msg
    ok, msg, _ = bt.retire_thread(h, {"words": WORDS, "preview": "true", "settled": "s1"}, now=0)
    assert "1 of 2 settled entries would be retired" in msg and "- settled [s1]" in msg and "STAYS (not" not in msg


def test_words_that_name_only_a_conclusion_change_nothing_and_say_so(tmp_path):
    h = _home(tmp_path)
    ok, msg, changed = bt.retire_thread(h, {"words": "restart-widget-direct", "reason": REASON}, now=0)
    assert ok and not changed and "No open todo item names restart-widget-direct. Nothing was changed." in msg
    assert "[s1]" in msg and _ids(h) == ["s1", "s2"]


# legion-claude's review of d3546fb (#784): a crash, an unbound selection, and a next-call line that dropped it.
BROAD_TODO = """# todo
2026-11-17 20:09 UTC
- [ ] widget: draw the first chart
- [ ] widget: draw the second chart
- [ ] widget: draw the third chart
"""


def _broad_home(tmp_path):
    (tmp_path / "todo.md").write_text(BROAD_TODO)
    for n in ("one", "two", "three"):
        st.settle(tmp_path, {"question": f"widget chart {n}?", "answer": "drawn"}, now=0)
    return tmp_path


def _call(msg):
    """The preview's "Next call, exactly" line, as the keyword arguments a being copying it would pass."""
    import ast
    line = next(l for l in msg.splitlines() if l.startswith("Next call, exactly: "))
    call = ast.parse(line.split("Next call, exactly: ", 1)[1], mode="eval").body
    return {k.arg: ast.literal_eval(k.value) for k in call.keywords}


@pytest.mark.parametrize("preview", [True, False])
def test_a_todo_that_is_not_utf8_gets_the_readable_refusal_not_a_crash(tmp_path, preview):
    h = _broad_home(tmp_path)
    (h / "todo.md").write_bytes(b"\xff")
    args = {"words": "widget", "reason": "done", **({"preview": "true"} if preview else {})}
    ok, msg, changed = bt.retire_thread(h, args, now=0)
    assert not ok and not changed and "repair its encoding" in msg, msg


def test_a_confirmation_from_a_preview_without_settled_does_not_take_settled_entries(tmp_path):
    h = _broad_home(tmp_path)
    ok, msg, _ = bt.retire_thread(h, {"words": "widget", "reason": "done", "preview": "true"}, now=0)
    assert ok and "settled STAYS (not named in settled=): [s1]" in msg
    tok = _call(msg)["confirmation"]
    before = {p.name: p.read_bytes() for p in h.iterdir() if p.is_file()}
    ok, msg, changed = bt.retire_thread(h, {"words": "widget", "reason": "done", "settled": "all",
                                            "confirmation": tok}, now=0)
    assert not ok and not changed and "settled differs from the preview's" in msg, msg
    assert {p.name: p.read_bytes() for p in h.iterdir() if p.is_file()} == before


@pytest.mark.parametrize("settled, gone", [("all", ["s1", "s2", "s3"]), ("s3, s1", ["s1", "s3"])])
def test_the_next_call_line_carries_settled_and_copied_exactly_does_what_was_previewed(tmp_path, settled, gone):
    h = _broad_home(tmp_path)
    ok, msg, _ = bt.retire_thread(h, {"words": "widget", "reason": "done", "preview": "true",
                                      "settled": settled}, now=0)
    call = _call(msg)
    assert call["settled"] in ("all", "s1, s3")
    ok, msg, changed = bt.retire_thread(h, call, now=0)
    assert ok and changed and f"({', '.join(gone)}) moved" in msg, msg
    assert [i for i in ("s1", "s2", "s3") if i not in _ids(h)] == gone


def test_the_missing_refusal_asks_for_the_same_settled(tmp_path):
    h = _broad_home(tmp_path)
    ok, msg, _ = bt.retire_thread(h, {"words": "widget", "reason": "done", "settled": "all"}, now=0)
    assert not ok and "a preview with the same words, reason and settled returns" in msg, msg


@pytest.mark.parametrize("settled", ["none", "no", "false", "", ["s1"], ("s1",), ["'s1'"]])
def test_settled_spellings(tmp_path, settled):
    h = _home(tmp_path)
    ok, msg, _ = bt.retire_thread(h, {"words": WORDS, "reason": REASON, "settled": settled}, now=0)
    assert ok, msg
    assert _ids(h) == (["s2"] if settled and str(settled).lower() not in ("none", "no", "false") else ["s1", "s2"])


def test_the_preview_refuses_an_id_the_words_do_not_name_as_the_retire_would(tmp_path):
    h = _home(tmp_path)
    ok, msg, _ = bt.retire_thread(h, {"words": WORDS, "preview": "true", "settled": "s9"}, now=0)
    assert not ok and "settled names s9, which is not on your settled list now. Leave it out" in msg, msg
    ok, msg, _ = bt.retire_thread(h, {"words": WORDS, "preview": "true", "settled": "s2"}, now=0)
    assert not ok and "settled names s2, which your words do not name (they name s1)" in msg, msg


def test_an_entry_held_for_lack_of_settled_is_not_also_called_spared_by_a_harness_word(tmp_path):
    h = _home(tmp_path)   # s1's question says "run", and its topic word names it too
    ok, msg, _ = bt.retire_thread(h, {"words": WORDS + ", run", "reason": REASON}, now=0)
    assert ok and "Still settled, though your words name it: [s1]" in msg, msg
    assert "settled s1" not in msg


@pytest.mark.parametrize("preview", [{}, {"preview": "true"}])
def test_an_id_an_earlier_retire_took_is_said_to_have_left_and_where(tmp_path, preview):
    """cbp-being 2026-12-17: the same retire again, after it landed, was refused as a word mismatch."""
    h = _home(tmp_path)
    assert bt.retire_thread(h, {"words": WORDS, "reason": REASON, "settled": "s1"}, now=0)[0]
    arch = bt.archive_name({"words": WORDS, "reason": REASON})
    before = {p.name: p.read_bytes() for p in h.iterdir() if p.is_file()}
    ok, msg, changed = bt.retire_thread(h, {"words": WORDS, "reason": "again", "settled": "s1", **preview}, now=60)
    assert not ok and not changed
    assert f"your retire_thread at 1970-01-01 00:00 UTC moved s1 to {arch}" in msg, msg
    assert "Leave it out of settled" in msg and "your words do not name" not in msg
    assert {p.name: p.read_bytes() for p in h.iterdir() if p.is_file()} == before
    ok, msg, _ = bt.retire_thread(h, {"words": WORDS, "reason": "again"}, now=60)
    assert ok, "what the refusal says to do works: " + msg


def test_a_reopened_id_and_a_word_mismatch_are_each_said(tmp_path):
    h = _home(tmp_path)
    ok, msg = st.settle(h, {"id": "s1", "reopen": "true"}, now=0)[:2]
    assert ok and _ids(h) == ["s2"], msg
    ok, msg, _ = bt.retire_thread(h, {"words": WORDS, "reason": REASON, "settled": "s1, s2"}, now=0)
    assert not ok and "s1 was reopened at 1970-01-01 00:00 UTC" in msg, msg
    assert "settled names s2, which your words do not name (they name no settled entry)" in msg


def test_the_refusal_stands_when_the_log_is_missing_or_broken(tmp_path):
    h = _home(tmp_path)
    for text in (None, "not json\n[1]\n{}\n"):
        log = h / st.SETTLED_LOG
        log.unlink(missing_ok=True)
        if text is not None:
            log.write_text(text)
        ok, msg, _ = bt.retire_thread(h, {"words": WORDS, "reason": REASON, "settled": "s7, s8"}, now=0)
        assert not ok and "settled names s7, s8, which are not on your settled list now. Leave them out" in msg, msg


def test_a_json_valid_record_of_the_wrong_shape_is_refused_not_raised(tmp_path):
    """NOVA on #1015 (fb147655): `ids: 7` raised TypeError, `to: '{bad}'` raised KeyError; base refused both."""
    h = _home(tmp_path)
    log = h / st.SETTLED_LOG
    for rec, said in (({"op": "retire_thread", "ids": 7, "to": "x.md", "at": "2026-12-17T16:25"}, None),
                      ({"op": "retire_thread", "ids": ["s7"], "to": 5}, None),
                      ({"op": "reopen", "id": ["s7"], "at": 3}, None),
                      ({"op": "retire_thread", "ids": ["s7", 8], "to": "{bad}", "at": "2026-12-17T16:25"},
                       "your retire_thread at 2026-12-17 16:25 UTC moved s7 to {bad}")):
        log.write_text(json.dumps(rec) + "\n")
        before = {p.name: p.read_bytes() for p in h.iterdir() if p.is_file()}
        ok, msg, changed = bt.retire_thread(h, {"words": WORDS, "reason": REASON, "settled": "s7"}, now=0)
        assert not ok and not changed, msg
        assert "settled names s7, which is not on your settled list now" in msg, msg
        assert (said in msg) if said else ("moved" not in msg and "reopened" not in msg), msg
        assert {p.name: p.read_bytes() for p in h.iterdir() if p.is_file()} == before
