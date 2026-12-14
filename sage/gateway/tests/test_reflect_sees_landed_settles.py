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
