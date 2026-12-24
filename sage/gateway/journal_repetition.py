# SPDX-License-Identifier: AGPL-3.0-or-later
"""One measured line beside the journal tail: how often a single phrase recurs in the being's recent entries.

WHY. The beat shows the being the tail of its own journal, so a theme it writes down is read back the next beat,
written again, and read again. Measured on one being, 2026-12-24: a single two-word phrase was in 43 of its last 60
entries (72%), and for about a day its beats re-recorded the same lesson and rested, with no other act. Nothing in
the prompt said so: the tail shows only the last few entries, each of which looks like a reasonable thing to write.

WHAT. A count, not a judgment and not an instruction. The line says which phrase, in how many of the last
WINDOW entries, and the date the window starts. Whether the repetition is useful is the being's to decide. This is the
same move as the measured service line beside a stale journal claim (heartbeat.measure_service): evidence placed
where the next decision is made.

HOW. Entries are lines beginning with a date (the shape the beat asks for: "YYYY-MM-DD HH:MM UTC: ..."). Each
entry is reduced to its content words; the most widespread bigram across the window, extended to the longest phrase
found in just as many entries, is reported when it is in at least SHARE of them and the window has at least MIN_ENTRIES entries. Fail-open: any error returns "".

OPT-IN (being_params `journal_repetition_note`, default "off"). Run over nine journals on one machine, 2026-12-24,
the line would have fired on seven, and the phrase was usually the being's current project. A word count cannot
tell sustained work from a loop, so the line is offered only where the operator (or the being) turns it on.
"""
import collections
import re
from pathlib import Path

WINDOW = 60          # recent entries measured
MIN_ENTRIES = 20     # below this, a share is not meaningful
SHARE = 0.40         # report only when one phrase is in at least this share of the window
READ_CHARS = 60000   # read this much from the end of journal.md (enough for WINDOW entries of normal length)

# The lazy `[^:\n]*?:` stops at the first colon, which is the one inside "HH:MM", so group 2 begins "MM UTC: ...".
# That is harmless: words under three letters and digits are dropped, and "utc" is a stopword.
_ENTRY = re.compile(r"^(?:#+\s*|\*\*|-\s*)?(\d{4}-\d{2}-\d{2})[^:\n]*?:\s*(.*)$")
_STOP = set(
    "the a an and or of to in on for is was i my me it this that with as by at be have has had from are not no do "
    "did done one what next time beat noticed want will can would should could been were their its our your you we "
    "they there here then than also just into about utc".split())   # utc: the entries' own timestamps


MAX_WORDS = 6        # longest phrase the line will report


def _words(text: str) -> list:
    return [w for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in _STOP]


def _grams(words: list, n: int) -> list:
    """The entry's distinct n-grams, in order of first appearance."""
    return list(dict.fromkeys(tuple(words[i:i + n]) for i in range(len(words) - n + 1)))


def _phrase(entries: list) -> tuple:
    """(words, count): the most widespread bigram, extended while a longer phrase containing it is in just as many
    entries, so a repeated three-word phrase is reported whole rather than as one of its two tied halves. Ties break
    by first appearance in the window, so the result never depends on hash order (PYTHONHASHSEED)."""
    counts, first = collections.Counter(), {}
    for words in entries:
        for g in _grams(words, 2):
            counts[g] += 1
            first.setdefault(g, len(first))
    if not counts:
        return (), 0
    best = max(counts, key=lambda g: (counts[g], -first[g]))
    n = counts[best]
    while len(best) < MAX_WORDS:
        longer, order = collections.Counter(), {}
        for words in entries:
            for g in _grams(words, len(best) + 1):
                if g[1:] == best or g[:-1] == best:
                    longer[g] += 1
                    order.setdefault(g, len(order))
        grown = [g for g in longer if longer[g] == n]
        if not grown:
            break
        best = min(grown, key=order.get)
    return best, n


def measure(text: str, window: int = WINDOW) -> dict:
    """{phrase, count, window, since} for the most widespread phrase in the last `window` dated entries of
    `text`, or {} when there are too few entries. `since` is the date of the window's first entry: a claim about
    the window only, because `text` may be only the end of the journal."""
    entries = []
    for line in (text or "").splitlines():
        m = _ENTRY.match(line.strip())
        if m:
            entries.append((m.group(1), _words(m.group(2))))
    recent = entries[-window:]
    if len(recent) < MIN_ENTRIES:
        return {}
    phrase, n = _phrase([w for _, w in recent])
    if not phrase:
        return {}
    return {"phrase": " ".join(phrase), "count": n, "window": len(recent), "since": recent[0][0]}


def note(instance: Path) -> str:
    """The line the beat places beside `## journal.md (tail)`, or "" (nothing notable, or any failure)."""
    try:
        from sage.gateway.being_join import _read
        m = measure(_read(Path(instance) / "journal.md", READ_CHARS))
        if not m or m["count"] < SHARE * m["window"]:
            return ""
        return (f"_Measured over your last {m['window']} journal entries (since {m['since']}): the phrase "
                f"\"{m['phrase']}\" is in {m['count']} of them ({round(100 * m['count'] / m['window'])}%). "
                f"This counts words; it does not judge whether the repetition is useful._")
    except Exception:
        return ""
