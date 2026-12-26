# SPDX-License-Identifier: AGPL-3.0-or-later
"""journal_repetition: one measured line under the journal tail, opt-in per being."""
import json

from sage.gateway import journal_repetition as jr


def _journal(lines):
    return "\n".join(f"2026-12-{10 + i // 30:02d} {i % 24:02d}:00 UTC: {t}" for i, t in enumerate(lines)) + "\n"


def _words(n, start=0):
    """Unique letters-only words (bigrams of them never repeat across entries)."""
    import itertools
    letters = "bcdfghjklmnpqrstvwxz"
    pool = ("".join(p) for p in itertools.product(letters, repeat=4))
    return list(itertools.islice(pool, start, start + n))


_U = _words(400)
VARIED = [f"{_U[3 * i]} {_U[3 * i + 1]} {_U[3 * i + 2]}" for i in range(60)]
DOMINANT = [f"noted window pressure {_U[200 + 2 * i]} {_U[201 + 2 * i]}" for i in range(45)] + VARIED[:15]


def test_a_dominant_phrase_is_measured():
    m = jr.measure(_journal(DOMINANT))
    assert m["phrase"] == "noted window pressure" and m["count"] == 45 and m["window"] == 60
    assert m["since"] == "2026-12-10"


def test_a_varied_journal_stays_below_the_share():
    m = jr.measure(_journal(VARIED))
    assert m and m["count"] < jr.SHARE * m["window"]


def test_too_few_entries_is_no_measurement():
    assert jr.measure(_journal(["window pressure"] * (jr.MIN_ENTRIES - 1))) == {}


def test_undated_lines_are_not_entries():
    text = _journal(VARIED) + "\n".join(["window pressure noted"] * 200)
    m = jr.measure(text)
    assert "window pressure" != m["phrase"]


def test_timestamps_inside_the_text_are_not_a_phrase():
    lines = [f"at 12:00 UTC won {_U[300 + i]}" for i in range(60)]
    m = jr.measure(_journal(lines))
    assert "utc" not in m["phrase"]


def _home(tmp_path, lines, params=None):
    (tmp_path / "journal.md").write_text(_journal(lines))
    if params is not None:
        (tmp_path / "instance.json").write_text(json.dumps({"params": params}))
    return tmp_path


def test_the_note_counts_and_does_not_instruct(tmp_path):
    n = jr.note(_home(tmp_path, DOMINANT))
    assert '"noted window pressure" is in 45 of them (75%)' in n and "since 2026-12-10" in n
    assert "does not judge" in n and "should" not in n.lower()


def test_the_note_is_empty_below_the_share_and_on_failure(tmp_path):
    assert jr.note(_home(tmp_path, VARIED)) == ""
    assert jr.note(tmp_path / "no-such-home") == ""


def test_the_beat_shows_it_only_when_the_being_has_it_on(tmp_path):
    from sage.gateway import being_params
    assert being_params.PARAMS["journal_repetition_note"].default == "off"
    assert being_params.PARAMS["journal_repetition_note"].self_tunable
    off = _home(tmp_path, ["window pressure lesson"] * 30)
    assert being_params.value(off, "journal_repetition_note", "off") == "off"
    (tmp_path / "instance.json").write_text(json.dumps({"params": {"journal_repetition_note": "on"}}))
    assert being_params.value(tmp_path, "journal_repetition_note", "off") == "on"


def test_own_state_carries_the_line_only_when_on(tmp_path):
    from sage.gateway.heartbeat import own_state
    home = _home(tmp_path, DOMINANT)
    off = own_state(home, "some-being", mark_conversations=False, body_reading={})
    assert "## journal.md (tail)" in off and "_Measured over your last" not in off
    (tmp_path / "instance.json").write_text(json.dumps({"params": {"journal_repetition_note": "on"}}))
    on = own_state(home, "some-being", mark_conversations=False, body_reading={})
    tail = on[on.index("## journal.md (tail)"):]
    assert '"noted window pressure" is in 45 of them' in tail.split("\n## ")[0]


def test_the_phrase_does_not_depend_on_the_hash_seed():
    import os
    import subprocess
    import sys
    code = ("from sage.gateway.tests.test_journal_repetition import DOMINANT, _journal; "
            "from sage.gateway import journal_repetition as jr; print(jr.measure(_journal(DOMINANT))['phrase'])")
    seen = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                           env={**os.environ, "PYTHONHASHSEED": str(seed)}).stdout.strip() for seed in range(6)}
    assert seen == {"noted window pressure"}


def test_tied_but_unrelated_bigrams_are_not_joined():
    lines = [f"alpha beta {_U[i]} gamma delta" for i in range(30)] + VARIED[:30]
    assert jr.measure(_journal(lines))["phrase"] == "alpha beta"
