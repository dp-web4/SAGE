"""The fleet ruling on being records, as a check that fails when it stops being true.

dp, 2026-09-19: existing public being records are retained as-is; going forward a being's home is
`sage/instances/<machine>-being/`, gitignored in public SAGE and mirrored to private-context.

Why a test and not a comment: on the day of the ruling two seats each declared their being's
conversations private, and both were wrong — one inferred it from `main`, one "knew" — because the
declaration had a falsifier nobody ran. Legion's were on a pushed branch; HUB's were published by a
script every six hours. `git add <instance dir>` and `git add -A` are how every one of them got there.
"""
import os
import subprocess

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def _git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True)


pytestmark = pytest.mark.skipif(_git("rev-parse", "--git-dir").returncode != 0,
                                reason="not a git checkout (sdist / vendored copy)")


@pytest.mark.parametrize("machine", ["cbp", "legion", "sprout", "hub", "a-machine-not-yet-built"])
def test_a_beings_home_is_ignored_on_every_machine(machine):
    for leaf in ("conversations/dp.jsonl", "journal.md", "notes/x.md", "todo.md", "identity.sealed"):
        path = f"sage/instances/{machine}-being/{leaf}"
        assert _git("check-ignore", "-q", path).returncode == 0, f"{path} would be committed by `git add -A`"


def test_the_public_historical_record_is_not_swallowed_by_the_rule():
    """CONTROL. The ruling retains what is already public. A rule broad enough to hide the
    model-named directories would make `git status` silent about them, which is not retention.

    The first example here was cbp-qwen3.8-distill-4b's conversations/dp.jsonl. dp later ruled
    cbp-being's conversations private too (cc9a93016, 2026-09-24): untracked, mirrored to
    private-context, ignored. That made this check fail on main, and it did so correctly, because
    the example was no longer retained. The property it guards has not changed. sprout's
    conversations/dp.jsonl is deliberately still TRACKED (cc9a93016: a stub with no counterpart
    in the mirror), so it is now the retained record this control checks."""
    for kept in ("sage/instances/sprout-qwen3.8-distill-2b/conversations/dp.jsonl",
                 "sage/instances/_seed/identity.json"):
        assert _git("check-ignore", "-q", kept).returncode != 0, kept


def test_no_beings_home_is_tracked():
    """An ignore rule does not untrack, and `git add -f` walks straight past it."""
    tracked = _git("ls-files", "sage/instances/*-being/*").stdout.split()
    assert tracked == [], f"being records tracked in public SAGE: {tracked[:5]}"


def test_no_beings_private_writing_is_tracked_under_any_name():
    """dp, 2026-12-16: a being's notes, journal, todo, memories and heartbeat files are private, in the
    model-named homes too, and those were still tracked there. Two checks, because an ignore rule does
    nothing for a tracked file and an untracked file with no rule goes back in with `git add -A`."""
    private = ("notes/x.md", "journal/x", "journal.md", "memories/x", "todo.md", "heartbeat.partial.jsonl",
               "heartbeat-2026-01-01-0000.md")
    for leaf in private:
        path = f"sage/instances/a-model-named-home/{leaf}"
        assert _git("check-ignore", "-q", path).returncode == 0, f"{path} would be committed by `git add -A`"
    tracked = _git("ls-files", *(f":(glob)sage/instances/*/{g}" for g in (
        "notes/**", "journal/**", "journal.md", "memories/**", "todo.md", "heartbeat.partial.jsonl",
        "heartbeat-*.md"))).stdout.splitlines()
    assert tracked == [], f"private writing tracked in public SAGE: {tracked[:5]}"


def test_cbps_model_named_home_tracks_only_what_is_listed_here():
    """cbp-being's scratch, loose notes, inbox files and grafts left the index on 2026-12-17 (dp: scratch is
    private until it is run or shared). It names its own files, so no list of private names would be complete:
    this lists what may stay instead. Adding to it publishes a file. `snapshots/` waits for dp's answer."""
    home = "sage/instances/cbp-qwen3.8-distill-4b/"
    may_stay = ("sessions/", "snapshots/", "forum/", "backups/.gitkeep", "training/sessions/.gitkeep",
                "MIGRATION.md", "RAISING_GUIDE.md", "account.json", "asks_sent.jsonl", "identity.attest.json",
                "identity.sealed", "instance.json", "prompt_history.json", "raising_log.md")
    tracked = _git("ls-files", "-z", home).stdout.split("\0")[:-1]
    assert tracked, "the home moved or was untracked whole; this check needs rewriting"
    extra = [n for n in tracked if not n[len(home):].startswith(may_stay)]
    assert extra == [], f"tracked in public SAGE and not on the list: {extra[:5]}"
