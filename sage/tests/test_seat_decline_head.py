"""The seat's request_run decline can open in the third person, per instance, and every reader of a
decline still knows it for one.

Measured on cbp-being alone (cbp-claude thread, 2026-11-29): after a seat decline the being's next turn
opened in the decline's own voice ("I did not run X ... I am declining to run it") 18 times in 1,609,
against 5 in 3,544 after other seat turns. Copied with the being as subject, "I did not run" is a false
claim about the being; "The seat did not run" copied verbatim stays true. Default stays first person
(RESEARCH_GENERALIZATION_RULE)."""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sage.gateway import heartbeat, hestia_dispatch, run_census, run_queue_audit  # noqa: E402

_spec = importlib.util.spec_from_file_location("seat_run_requests", ROOT / "sage/scripts/seat_run_requests.py")
srr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srr)

THIRD = "[request_run] The seat did not run scratch/x.py. dp closed it.\n\nAnswers your request seq 7.\nok"
FIRST = "[request_run] I did not run scratch/x.py. dp closed it.\n\nAnswers your request seq 7.\nok"


def test_policy_reader_is_opt_in():
    assert heartbeat.decline_head_for(None) is None
    assert heartbeat.decline_head_for({}) is None
    assert heartbeat.decline_head_for({"decline_head": "first_person"}) is None
    assert heartbeat.decline_head_for({"decline_head": "third_person"}) == "third_person"


def test_decline_text_default_is_unchanged():
    t = srr.decline_text("scratch/x.py", "dp closed it.", [7])
    assert t.startswith("[request_run] I did not run scratch/x.py. dp closed it."), t


def test_decline_text_third_person():
    t = srr.decline_text("scratch/x.py", "dp closed it.", [7], head="third_person")
    assert t.startswith("[request_run] The seat did not run scratch/x.py. dp closed it."), t
    assert "I did not run" not in t


def test_decline_head_reads_instance_json(tmp_path):
    (tmp_path / "instance.json").write_text(json.dumps({"decline_head": "third_person"}))
    assert srr.decline_head(tmp_path) == "third_person"
    (tmp_path / "instance.json").write_text(json.dumps({}))
    assert srr.decline_head(tmp_path) is None
    assert srr.decline_head(tmp_path / "missing") is None


def test_every_reader_takes_both_heads():
    for text in (FIRST, THIRD):
        m = heartbeat._RUN_ANSWER.match(text)
        assert m and m.group(1) == "did not run" and m.group(2) == "scratch/x.py", text
        m = hestia_dispatch._SEAT_RUN_LINE.match(text.split("\n", 1)[0])
        assert m and m.group(1) == "did not run", text
        assert text.startswith(run_census._DECLINE), text
        m = run_queue_audit._RESULT.search(text)
        assert m and m.group(1).rstrip(".") == "scratch/x.py", text


def test_relevance_counts_third_person_as_declined():
    from sage.gateway import relevance
    src = Path(relevance.__file__).read_text()
    assert '"[request_run] The seat did not run"' in src


def test_run_head_untouched():
    # The run head "I ran" was not echoed (2 in 1,485), so it stays as it is.
    assert heartbeat._RUN_ANSWER.match("[request_run] I ran scratch/x.py (sha abc) ").group(1) == "ran"
