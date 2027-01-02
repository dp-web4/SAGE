#!/usr/bin/env python3
"""daemon_verdict / upstream_newest: the four states the first cut collapsed into two.

Each case below is a review finding from another seat, kept as the fixture that would have
caught it:

  HUB, 2026-09-18     no sage-daemon has ever existed on HUB; the check said one was DOWN,
                      on every run, with no way for HUB to clear it.
  Sprout, 2026-09-18  `newest` was read from the HEAD of whatever checkout ran the script,
                      never fetched -- a seat one sage-rs commit behind got `ok` about a
                      stale binary. The check failed OPEN in the direction it exists to close.

Also: the #1044 entry-point status-date check, with a negative control per file.

Run: python3 sage/tools/test_fleet_fact_check.py   (or pytest; plain asserts, both fail alike)
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fleet_fact_check as F  # noqa: E402

BUILD = "0.1.0+abc1234de@2026-09-19T20:47Z"
UP = dict(reachable=True, why_unreachable="", port=8760, presence=[], build=BUILD,
          newest="abc1234", ref="origin/main", caveat="", built_resolvable=True,
          is_current=True, behind="0")
DOWN = dict(UP, reachable=False, why_unreachable="URLError", build="", newest="", ref="")


def test_no_daemon_on_this_seat_is_ok_and_says_what_it_looked_for():
    status, detail = F.daemon_verdict(**DOWN)
    assert status == F.OK, (status, detail)
    assert "runs no sage-rs daemon" in detail and "absence was looked for" in detail


def test_a_daemon_that_should_be_up_and_is_not_is_a_divergence_naming_the_evidence():
    status, detail = F.daemon_verdict(**dict(DOWN, presence=["unit /x/com.web4.sage-daemon.plist"]))
    assert status == F.DIVERGE, (status, detail)
    assert "DOWN" in detail and "com.web4.sage-daemon.plist" in detail


def test_current_and_comparable_is_ok():
    assert F.daemon_verdict(**UP)[0] == F.OK


def test_stale_is_a_divergence_with_the_count():
    status, detail = F.daemon_verdict(**dict(UP, is_current=False, behind="14"))
    assert status == F.DIVERGE and "14 sage-rs commit(s) behind" in detail


def test_current_against_a_ref_i_could_not_refresh_is_never_ok():
    # Sprout's case. "Current against what I can see" + "I could not see" != ok.
    status, detail = F.daemon_verdict(**dict(UP, caveat="origin/main is last fetched 90h ago"))
    assert status == F.UNDETERMINED, (status, detail)
    assert "90h" in detail and "cannot say" in detail


def test_stale_against_a_stale_ref_is_still_stale():
    # The caveat must not soften a finding that is already decided.
    status, detail = F.daemon_verdict(**dict(UP, is_current=False, behind="2", caveat="could not fetch"))
    assert status == F.DIVERGE and "could not fetch" in detail


def test_dirty_build_no_sha_and_unresolvable_commit():
    assert F.daemon_verdict(**dict(UP, build=BUILD.replace("@", "-dirty@")))[0] == F.DIVERGE
    assert F.daemon_verdict(**dict(UP, build="0.1.0"))[0] == F.UNDETERMINED
    assert F.daemon_verdict(**dict(UP, built_resolvable=False, is_current=False))[0] == F.UNDETERMINED
    assert F.daemon_verdict(**dict(UP, newest="", caveat="no origin/main"))[0] == F.UNDETERMINED


def _pair(fleet_rows, legacy_rows):
    """(statuses, details) from check_manifest_pair over hand-built manifests."""
    rep = F.Report()
    F.check_manifest_pair(rep, {"machines": fleet_rows}, {"machines": legacy_rows})
    return [(st, chk) for st, chk, _d in rep.rows], " | ".join(d for _s, _c, d in rep.rows)


def test_a_legacy_row_older_than_the_observation_is_not_a_conflict():
    """The five rows every seat could never clear. Sprout reported them twice; HUB made the same
    complaint about the daemon check. A row that is merely OLD is one seat that has not run the
    updater -- worth one line, not one finding per machine."""
    fleet = {m: {"model_default": "new:1", "model_observed": {"on": "2026-09-24"}}
             for m in ("a", "b", "c", "d", "e")}
    legacy = {m: {"model": "old:0", "updated_at": "2026-03-08T00:00:00"} for m in fleet}
    sts, detail = _pair(fleet, legacy)
    assert sts == [(F.OK, "legacy manifest rows predate their observation")], sts
    assert "5 row(s)" in detail, detail
    assert "rather than a conflict" in detail

def test_a_legacy_row_newer_than_the_observation_and_disagreeing_is_a_real_finding():
    """The case where the legacy file might know something fleet.json does not."""
    fleet = {"a": {"model_default": "new:1", "model_observed": {"on": "2026-09-01"}}}
    legacy = {"a": {"model": "other:2", "updated_at": "2026-09-20T00:00:00"}}
    sts, detail = _pair(fleet, legacy)
    assert sts == [(F.DIVERGE, "legacy manifest is NEWER and disagrees")], sts
    assert "reconcile deliberately" in detail

def test_agreement_produces_no_finding_at_all():
    sts, _ = _pair({"a": {"model_default": "same:1"}}, {"a": {"model": "same:1"}})
    assert sts == [], sts

def test_absent_on_one_side_is_expected_not_a_gap():
    sts, detail = _pair({"a": {"model_default": "x:1"}}, {"b": {"model": "y:1"}})
    assert sts == [(F.OK, "legacy manifest rows absent on one side")], sts
    assert "per-seat and optional" in detail

def test_with_no_dates_a_disagreement_reads_as_old_not_as_conflict():
    """The quieter and likelier reading: an undated legacy row is an unrefreshed one. Pinned so a
    later change cannot silently turn every undated row back into a permanent finding."""
    sts, _ = _pair({"a": {"model_default": "new:1"}}, {"a": {"model": "old:0"}})
    assert sts == [(F.OK, "legacy manifest rows predate their observation")], sts


def _repo_pair(tmp: Path):
    """An origin with two sage-rs commits and a clone that has only fetched the first."""
    def g(cwd, *a):
        return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *a],
                              capture_output=True, text=True, check=True).stdout.strip()
    origin, clone = tmp / "origin", tmp / "clone"
    (origin / "sage-rs").mkdir(parents=True)
    g(origin, "init", "-q", "-b", "main")
    (origin / "sage-rs" / "a").write_text("1"); g(origin, "add", "-A"); g(origin, "commit", "-qm", "one")
    g(tmp, "clone", "-q", str(origin), str(clone))
    (origin / "sage-rs" / "a").write_text("2"); g(origin, "add", "-A"); g(origin, "commit", "-qm", "two")
    return origin, clone, g(origin, "log", "-1", "--format=%h")


def test_upstream_newest_sees_a_commit_the_checkout_has_not_pulled():
    with tempfile.TemporaryDirectory() as d:
        origin, clone, second = _repo_pair(Path(d))
        def git(*a, timeout=20):
            return subprocess.run(["git", "-C", str(clone), *a], capture_output=True, text=True, timeout=timeout)
        old_repo, F.REPO = F.REPO, clone
        try:
            local_head = git("log", "-1", "--format=%h", "--", "sage-rs/").stdout.strip()
            assert local_head != second                      # the checkout IS behind: the old basis
            newest, ref, caveat = F.upstream_newest(git, fetch=True)
            assert (newest, ref, caveat) == (second, "origin/main", ""), (newest, ref, caveat)

            # No fetch, and the last one is old: the answer comes back WITH a caveat.
            fh = clone / ".git" / "FETCH_HEAD"
            old = time.time() - 90 * 3600
            os.utime(fh, (old, old))
            _, _, caveat = F.upstream_newest(git, fetch=False)
            assert "90h" in caveat, caveat
            # ...but a recent fetch by anyone is as good as ours.
            os.utime(fh, None)
            assert F.upstream_newest(git, fetch=False)[2] == ""

            # Fetch asked for and impossible: say so.
            git("remote", "set-url", "origin", str(Path(d) / "gone"))
            os.utime(fh, (old, old))
            _, _, caveat = F.upstream_newest(git, fetch=True)
            assert "could not fetch" in caveat, caveat
        finally:
            F.REPO = old_repo


def test_presence_finds_a_binary_and_nothing_in_an_empty_home():
    with tempfile.TemporaryDirectory() as d:
        repo, home = Path(d) / "repo", Path(d) / "home"
        home.mkdir()
        ev = [e for e in F.daemon_presence(repo, home) if not e.startswith(("process", "unit /etc", "unit /Library"))]
        assert ev == [], ev
        b = home / ".sage-deploy" / "bin"; b.mkdir(parents=True); (b / "sage-daemon").write_text("")
        assert any(e.startswith("binary") for e in F.daemon_presence(repo, home))


# ── entry-point status date (SAGE #1044) ─────────────────────────────────────
# The negative controls are the point. Today all five files agree, so a green run
# on main proves nothing by itself. Each test below builds a copy of the REAL five
# files and breaks one thing, and the check must notice. A pattern that matched
# nothing, or matched the wrong line, would let one of these pass.

import datetime as _dt  # noqa: E402
import re as _re  # noqa: E402
import atexit as _atexit  # noqa: E402
import shutil as _shutil  # noqa: E402


def _real_copy(tmp: Path | None = None) -> Path:
    if tmp is None:
        tmp = Path(tempfile.mkdtemp(prefix="sage-entry-"))
        _atexit.register(_shutil.rmtree, tmp, True)
    for rel, _ in F.ENTRY_POINTS:
        dst = tmp / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text((F.REPO / rel).read_text(encoding="utf-8"), encoding="utf-8")
    return tmp


def _shift_one_day_back(root: Path, rel: str) -> str:
    """Rewrite only the status-date marker in `rel`, one day earlier, keeping its format."""
    pat = dict(F.ENTRY_POINTS)[rel]
    p = root / rel
    text = p.read_text(encoding="utf-8")
    m = _re.search(pat, text, _re.M)
    assert m, f"fixture: marker not found in {rel}"
    old = m.group(1)
    d = F.parse_status_date(old) - _dt.timedelta(days=1)
    new = d.isoformat() if _re.fullmatch(r"\d{4}-\d{2}-\d{2}", old) else f"{d:%B} {d.day}, {d.year}"
    p.write_text(text[:m.start(1)] + new + text[m.end(1):], encoding="utf-8")
    return d.isoformat()


def _run(root: Path) -> list[tuple[str, str, str]]:
    rep = F.Report()
    F.check_entry_point_dates(rep, root)
    return rep.rows


def test_the_real_entry_points_parse_and_agree():
    rows = _run(_real_copy())
    assert [s for s, _, _ in rows] == [F.OK], rows


def test_one_entry_point_a_day_stale_is_a_divergence_naming_it():
    # Each of the five mutated out in turn (a guard masked by its sibling is dead).
    for rel, _ in F.ENTRY_POINTS:
        root = _real_copy()
        stale = _shift_one_day_back(root, rel)
        rows = _run(root)
        assert [s for s, _, _ in rows] == [F.DIVERGE], (rel, rows)
        assert f"{rel} says {stale}" in rows[0][2], (rel, rows)


def test_a_marker_that_moved_is_undetermined_never_ok():
    for rel, pat in F.ENTRY_POINTS:
        root = _real_copy()
        p = root / rel
        text = p.read_text(encoding="utf-8")
        m = _re.search(pat, text, _re.M)
        p.write_text(text[:m.start()] + "reworded status line" + text[m.end():], encoding="utf-8")
        rows = _run(root)
        assert F.OK not in [s for s, _, _ in rows], (rel, rows)
        assert any(s == F.UNDETERMINED and rel in d and "matched 0 times" in d for s, _, d in rows), (rel, rows)


def test_a_marker_matching_twice_is_undetermined():
    root = _real_copy()
    p = root / "repo-index.yaml"
    p.write_text(p.read_text(encoding="utf-8") + '\n  last_updated: "2026-01-01"\n', encoding="utf-8")
    rows = _run(root)
    assert any(s == F.UNDETERMINED and "matched 2 times" in d for s, _, d in rows), rows


def test_a_missing_file_is_undetermined():
    root = _real_copy()
    (root / "llms.txt").unlink()
    rows = _run(root)
    assert F.OK not in [s for s, _, _ in rows], rows
    assert any(s == F.UNDETERMINED and "llms.txt: unreadable" in d for s, _, d in rows), rows


def test_both_date_formats_parse_and_nothing_else_does():
    assert F.parse_status_date("2026-12-27") == _dt.date(2026, 12, 27)
    assert F.parse_status_date("December 27, 2026") == _dt.date(2026, 12, 27)
    assert F.parse_status_date("December 7, 2026") == _dt.date(2026, 12, 7)
    for bad in ("12-27", "Dec 27, 2026", "2026-13-01", "27 December 2026", ""):
        assert F.parse_status_date(bad) is None, bad


def test_the_cli_gate_exits_0_on_main_and_3_when_one_file_is_stale():
    # The CI step runs the CLI against the checkout; prove it is wired to the check.
    tool = Path(F.__file__)
    r = subprocess.run([sys.executable, str(tool), "--entry-points"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    root = _real_copy()
    (root / "sage" / "tools").mkdir(parents=True, exist_ok=True)
    (root / "sage" / "tools" / "fleet_fact_check.py").write_text(tool.read_text(encoding="utf-8"), encoding="utf-8")
    _shift_one_day_back(root, "README.md")
    r = subprocess.run([sys.executable, str(root / "sage" / "tools" / "fleet_fact_check.py"), "--entry-points"],
                       capture_output=True, text=True)
    assert r.returncode == 3, r.stdout + r.stderr
    assert "README.md says" in r.stdout


def test_other_dates_in_a_file_are_not_read_as_the_status_date():
    # README already carries other dated facts (the 2026-09-08 census, the 10-28 delta).
    # A pattern loosened to "the first date" agrees today only by luck; this adds the next
    # dated line someone will write and requires the status line to stay the one compared.
    root = _real_copy()
    for rel, extra in (("README.md", "\n**March 3, 2026** · an older dated note\n"),
                       ("llms.txt", "\n- [Archive](x): March 3, 2026 snapshot\n"),
                       ("AGENTS.md", "\n**Archived framing:** 2026-03-03\n"),
                       ("sage/docs/LATEST_STATUS.md", "\n## SAGE public status · 2026-03-03 (archived)\n"),
                       ("repo-index.yaml", '\n  archived_at: "2026-03-03"\n')):
        p = root / rel
        p.write_text(p.read_text(encoding="utf-8") + extra, encoding="utf-8")
    assert [s for s, _, _ in _run(root)] == [F.OK], _run(root)


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                fails += 1
                print(f"FAIL {name}: {type(e).__name__}: {e}")
    print(f"{'FAILED' if fails else 'ok'}: {fails} failure(s)")
    sys.exit(1 if fails else 0)
