"""reflect is told what each landed settle did, and a failed settle names its entry (#54691).

cbp-being, 2026-12-14 14:43Z: `settle id=s1128 reopen` landed, a new s1198 landed, then `settle id=s1196`
carrying s1198's question failed. The receipts summary named no settle, and the failed line had no id, so
the only settle reflect saw was "settle: s1198 already holds that question ... Nothing was changed". It
journaled the landed reopen as REFUSED and put it back in its todo."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from sage.gateway.being_gate_client import BeingIntent, ResultEnvelope  # noqa: E402
from sage.gateway.heartbeat import failed_this_beat, receipts_this_beat, reflect_prompt  # noqa: E402

KW = dict(date="D", say_line="", say_first="")
Q = "What is the difference between BCEWithLogitsLoss and BCELoss in PyTorch?"
REFUSAL = "s1198 already holds that question; settle s1198 (or the question alone) to change its answer. Nothing was changed."

BEAT = [
    (BeingIntent("settle", {"id": "s1128", "reopen": "true"}),
     ResultEnvelope(ok=True, result=f"reopened s1128 ({Q!r}); it is no longer shown as settled. The earlier answer "
                                    "is kept in settled_log.jsonl.")),
    (BeingIntent("settle", {"question": Q, "answer": "a"}),
     ResultEnvelope(ok=True, result=f"settled s1198: «{Q}» -> 'a'. It is shown to you at the start of every beat.")),
    (BeingIntent("settle", {"id": "s1196", "question": Q, "answer": "a"}),
     ResultEnvelope(ok=False, error=REFUSAL)),
]


def test_the_14_43_beat_names_the_reopen_and_the_new_entry_as_landed():
    r = receipts_this_beat(SimpleNamespace(trace=BEAT), None)
    assert r == ["settle reopen s1128 landed: s1128 is no longer shown as settled",
                 "settle landed as a new entry, s1198"], r


def test_the_failed_settle_is_named_by_the_entry_it_was_given():
    f = failed_this_beat(SimpleNamespace(trace=BEAT), None)
    assert f == [f"settle s1196: {REFUSAL}"], f
    p = reflect_prompt(refused=True, failed=f, receipts=receipts_this_beat(SimpleNamespace(trace=BEAT), None), **KW)
    assert "settle s1196: s1198 already holds" in p
    assert "settle reopen s1128 landed" in p


def test_a_replace_and_an_unchanged_settle():
    t = [(BeingIntent("settle", {"id": "s7", "question": "q", "answer": "b"}),
          ResultEnvelope(ok=True, result="s7 now reads: «q» -> 'b'. The earlier answer is kept.")),
         (BeingIntent("settle", {"id": "s8", "question": "q", "answer": "b"}),
          ResultEnvelope(ok=True, result="unchanged: s8 already says exactly that; nothing changed."))]
    assert receipts_this_beat(SimpleNamespace(trace=t), None) == ["settle s7 landed: s7's answer was replaced"]


def test_the_last_landed_settle_on_an_id_is_its_state():
    t = [(BeingIntent("settle", {"id": "s7", "question": "q", "answer": "b"}),
          ResultEnvelope(ok=True, result="s7 now reads: «q» -> 'b'.")),
         (BeingIntent("settle", {"id": "s7", "reopen": "true"}),
          ResultEnvelope(ok=True, result="reopened s7 ('q'); it is no longer shown as settled."))]
    assert receipts_this_beat(SimpleNamespace(trace=t), None) == [
        "settle reopen s7 landed: s7 is no longer shown as settled"]


# #54695, cbp-being 2026-12-14 14:46Z: explore's one memory_edit on todo.md failed on the todo window's
# '(since ...)' ending; the seat then asked for an edit with old "- settle s1128 (reopen", and reflect said it
# had tried that edit. The failed line now names its own old, and the cause the 160-char cut dropped.
SINCE_ERR = ("that text is not in 'todo.md', so nothing was changed. The file is as it was. Read it first and copy "
             "the line exactly, including its indentation — what you remember writing and what is on disk can "
             "differ. Your first line ends in '(since 2026-12-14 14:39 UTC)'. Your todo window adds that when it "
             "shows an item; it is not in the file.")
EDIT_BEAT = [
    (BeingIntent("memory_edit", {"path": "todo.md",
                                 "old": "- [ ] Fix run tool so it can find files in scratch/ directory (currently "
                                        "refuses non-absolute paths) (since 2026-12-14 14:39 UTC)\n- [ ] x",
                                 "new": "- [ ] x"}),
     ResultEnvelope(ok=False, error=SINCE_ERR)),
]


def test_a_failed_edit_names_the_old_it_was_given_and_the_since_cause():
    f = failed_this_beat(SimpleNamespace(trace=EDIT_BEAT), None)
    assert len(f) == 1, f
    assert f[0].startswith("memory_edit todo.md (old began '- [ ] Fix run tool so it can find files in scratch/ "
                           "director...'; its lines carried the '(since ...)' ending"), f[0]
    assert "s1128" not in f[0]


def test_a_failed_line_range_edit_names_its_lines_and_other_verbs_are_unchanged():
    beat = [(BeingIntent("memory_edit", {"path": "a.py", "start_line": "4", "end_line": "6", "new": "x"}),
             ResultEnvelope(ok=False, error="line 6 is past the end of a.py")),
            (BeingIntent("memory_write", {"path": "b.md", "content": "x"}),
             ResultEnvelope(ok=False, error="read-only"))]
    f = failed_this_beat(SimpleNamespace(trace=beat), None)
    assert f == ["memory_edit a.py (lines 4-6): line 6 is past the end of a.py", "memory_write b.md: read-only"], f
