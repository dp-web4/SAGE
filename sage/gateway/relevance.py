"""What in the being's own record is ABOUT the same thing as what it is doing now. Mechanical, no model.

Two keys, in order:
- **The same named thing.** A device node or a scope request id named in both texts. These are exact, and
  they are what a goal circles: measured on Sprout 2026-10-14..27, 1,192 journal lines and most request_runs
  named /dev/video0.
- **Otherwise, the same words.** Term overlap weighted by how rare each term is in the collection searched
  (idf), divided by the smaller text's total weight, so a short request is not drowned by a long one. Tuned
  on Sprout's 1,010 request_runs: at 0.3 a camera-device request matched 10-14 earlier ones, all about the
  device; at 0.2, 43-74, with unrelated ones mixed in.

Terms come from home_recall, so `recall` and this agree on what a word is. Read-only, hermetic.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable, List, Sequence, Set, Tuple

from sage.gateway.home_recall import _terms

#: A file named by its basename with a known extension, at least 8 characters with it, so `hestia_gate_core.py`
#: under five different roots is one subject (cbp's review of #574: each re-ask spelled the root differently).
#: The extension list keeps method calls (`path.join`, `self.run`) out.
_FILE_EXTS = "py|rs|sh|c|cc|cpp|h|js|ts|json|jsonl|toml|yaml|yml|md|txt|log|csv|jpg|jpeg|png"
_IDS = re.compile(r"scope-[0-9a-f]{12}|/dev/[A-Za-z]+\d*"
                  rf"|(?<![\w.-])(?=[\w.-]{{8,}}\b)[A-Za-z0-9_-][\w.-]*\.(?:{_FILE_EXTS})\b", re.I)
#: The word-overlap bar (see the module docstring for how it was set).
WORD_THRESHOLD = 0.3
#: Shared words needed, when the shorter text has more than one: a single common word (`check`) made "check
#: the sky colour" the same subject as "check disk usage of home" (pub's review of #574).
WORD_MIN_SHARED = 2


#: Not named things: plumbing nearly every script mentions (`2>/dev/null`). Counting them made any two
#: scripts "the same subject" at full score (legion's review of #574).
PSEUDO_DEVICES = frozenset(f"/dev/{n}" for n in (
    "null", "zero", "full", "random", "urandom", "stdin", "stdout", "stderr", "tty", "shm", "fd", "pts", "ptmx"))


def ids(text: str) -> Set[str]:
    """Exact named things in a text: device nodes, scope request ids and file basenames, lowercased."""
    return {m.group(0).lower() for m in _IDS.finditer(text or "")} - PSEUDO_DEVICES


class Ranker:
    """Scores a query against a fixed collection of texts."""

    def __init__(self, texts: Sequence[str]):
        self.texts = list(texts)
        self.terms = [set(_terms(t)) for t in self.texts]
        self.ids = [ids(t) for t in self.texts]
        df = Counter(t for d in self.terms for t in d)
        n = len(self.terms)
        self._idf = {t: math.log((n + 1) / (c + 0.5)) for t, c in df.items()}
        self._n = n

    def idf(self, t: str) -> float:
        return self._idf.get(t, math.log(self._n + 1.5))

    def score(self, query: str, i: int) -> Tuple[float, Set[str]]:
        """(score, the named things shared). A shared named thing scores 1.0; otherwise idf overlap."""
        q_ids = ids(query)
        shared_ids = q_ids & self.ids[i]
        if shared_ids:
            return 1.0, shared_ids
        q = set(_terms(query))
        d = self.terms[i]
        shared = q & d
        if not shared or len(shared) < min(WORD_MIN_SHARED, len(q), len(d)):
            return 0.0, set()
        num = sum(self.idf(t) for t in shared)
        den = min(sum(self.idf(t) for t in q), sum(self.idf(t) for t in d)) or 1.0
        return num / den, set()

    def related(self, query: str, threshold: float = WORD_THRESHOLD,
                among: Iterable[int] = None) -> List[Tuple[float, int]]:
        """[(score, index)] at or over the threshold, best first, later index first on ties."""
        idx = range(len(self.texts)) if among is None else among
        out = [(s, i) for i in idx for s in (self.score(query, i)[0],) if s >= threshold]
        out.sort(key=lambda x: (-x[0], -x[1]))
        return out


# -- request_run: the earlier asks on the same subject ------------------------------------------------------

#: How far back a subject is looked for: two weeks of a busy being's requests.
EARLIER_LOOKBACK_TURNS = 3000


def request_subject(text: str) -> str:
    """What a `[request_run] <path>\\nwhy: ...` text is about: the file's stem as words, then the rest without
    the `why:` label. The framing, the directory and the extension are on every request, so scoring them
    made unrelated requests the same subject (pub's review of #574). The path is reduced to words, so the
    request's own file name is not a named thing either: one sandbox/probe.py reused for everything is
    not one subject."""
    first, _, rest = (text or "").partition("\n")
    if first.startswith("[request_run] "):
        stem = first[len("[request_run] "):].strip().rsplit("/", 1)[-1].rsplit(".", 1)[0]
        first = re.sub(r"[._-]+", " ", stem)
    rest = re.sub(r"(?m)^why:\s*", "", rest)
    return f"{first}\n{rest}".strip()


def earlier_requests(turns: Sequence[dict], member: str, query: str,
                     threshold: float = WORD_THRESHOLD) -> List[dict]:
    """The being's earlier request_runs on the same subject as `query` (its new request's path, why and
    the named things in its file), oldest first, each with the seat's answer if one names it:
    [{seq, ts, file, answer_seq, answer[, repeat_of]}] where answer is the answer's first line ('' if
    unanswered) and repeat_of, when present, is the earlier request with the same key whose answer this is.

    `turns` is the seat conversation in order. Only the being's own requests are matched; the seat's
    answers are bound to them by the seq they name (conversations._ANSWER_NAMES), never by position."""
    from sage.gateway.conversations import (_ANSWER_NAMES, _request_key, _run_receipt_contradicts,
                                            _run_result_matches_request)
    reqs, answers, by_file = [], {}, {}
    for t in turns:
        text = str(t.get("text", ""))
        if t.get("from") == member:
            if text.startswith("[request_run] "):
                # the head: path and why, without the dispatcher's own lines (size, sha, annotations)
                head = text.split("\n(", 1)[0]
                reqs.append({"seq": t.get("seq"), "ts": str(t.get("ts") or ""),
                             "file": head.split("\n", 1)[0][len("[request_run] "):].strip(), "head": head,
                             "key": _request_key(text)})
            continue
        line = text.strip().split("\n", 1)[0]
        first = line[:200]
        named = [int(n) for mm in _ANSWER_NAMES.finditer(text) for n in re.findall(r"\d+", mm.group(1))]
        for n in named:
            answers.setdefault(n, (t.get("seq"), first))
        if named:
            for r in reqs:
                if r["seq"] in named:
                    by_file.setdefault(r["file"], []).append((t.get("seq"), first, r["key"], r["seq"], line))
    if not reqs:
        return []
    rk = Ranker([request_subject(r["head"]) for r in reqs])
    hit = sorted(i for _, i in rk.related(request_subject(query), threshold))
    out = []
    for i in hit:
        r = reqs[i]
        a = answers.get(int(r["seq"])) if isinstance(r["seq"], int) else None
        repeat_of = None
        if a is None and isinstance(r["seq"], int) and r["key"] is not None:
            # A REPEAT FILED AFTER THE ANSWER IS ANSWERED BY IT TOO, when it asks for the work answered: the
            # same path, bytes and arguments, read by conversations._request_key, so a digest quoted in `why`
            # is not its bytes and an explicit rerun repeats nothing (cbp's and pub's reviews of #665, #666).
            # Measured on sprout-being 11-09: the seat declined one of its scripts at seq 2677; the ten repeats
            # after it were listed "(not answered yet)" here while the same receipt quoted that decline.
            # THE SAME WORK ON EITHER SIDE OF THE REQUEST, AND THE NEWEST ANSWER STANDS, as `unchanged` already
            # does (legion's review of #667): checked prior-first, a later run read "declined" under the receipt
            # that quoted it. The same work is the same key, unless the answer's run receipt says other bytes ran:
            # the seat can name one request and run another's, so the copies of what it named were not run
            # (pub's review of #667; sprout-being's seq 739 named request 736 and ran 738's bytes, "I ran ...
            # (sha 8bdddea6556f)"). Or it is a run receipt naming these bytes, whichever request it named. That
            # reads the whole line: the GPU sentence puts a real receipt past the 200 characters kept for display
            # (McNugget's review of #667). A keyed request is not bound through an answered request that has no
            # key unless the receipt names its bytes: bytes A were credited with a run of B (a hub-fired session
            # on #666).
            same = [x for x in by_file.get(r["file"], ())
                    if isinstance(x[0], int)
                    and ((x[2] == r["key"] and not _run_receipt_contradicts(x[4], r["key"]))
                         or _run_result_matches_request(x[4], r["key"]))]
            if same:
                # the seat's answer, not a later remark about it (hestia_dispatch keeps its answer the same way)
                a = ([x for x in same if x[1].startswith("[request_run] ")] or same)[-1]
                # "the same bytes as" has to be true of the request it names
                repeat_of = a[3] if a[0] < r["seq"] and a[2] == r["key"] else None
        elif a is None and isinstance(r["seq"], int):
            # THE SEAT ANSWERS A REPEATED REQUEST ONCE, naming one seq of it (seat_run_requests). A request without
            # a key (a rerun, an old turn) cannot be shown to be the same work: the next answer for its file.
            a = next((x for x in by_file.get(r["file"], ()) if isinstance(x[0], int) and x[0] > r["seq"]), None)
        out.append({"seq": r["seq"], "ts": r["ts"], "file": r["file"],
                    "answer_seq": a[0] if a else None, "answer": a[1] if a else "",
                    **({"repeat_of": repeat_of} if repeat_of is not None else {})})
    return out


def earlier_requests_said(found: List[dict], shown: int = 3) -> str:
    """One paragraph for the receipt: how many, since when, how they were answered, and the latest few."""
    if not found:
        return ""
    # THE SEAT'S ANSWERS, COUNTED ONCE EACH (legion's and cbp's reviews of #666): one answer covers every
    # copy of a request, so counting asks said "the seat ran 4" for one run and three repeats, a claim of
    # execution that never happened (Nova's hold on #447: an answer is not proof of a run).
    replies = {}
    for f in found:
        if f["answer"] and f["answer_seq"] is not None:
            replies.setdefault(f["answer_seq"], f["answer"])
    ran = sum(1 for a in replies.values() if a.startswith("[request_run] I ran"))
    declined = sum(1 for a in replies.values()
                   if a.startswith(("[request_run] I did not run", "[request_run] The seat did not run")))
    other = len(replies) - ran - declined
    covered = sum(1 for f in found if f["answer"] and f["answer_seq"] is not None)
    waiting = len(found) - covered
    parts = ", ".join(p for p in (f"ran {ran}" if ran else "", f"declined {declined}" if declined else "",
                                  f"answered {other} in words" if other else "") if p)
    tally = "; ".join(p for p in (
        (f"{covered} answered by {len(replies)} seat repl{'y' if len(replies) == 1 else 'ies'}: {parts}"
         if replies else ""),
        f"{waiting} not answered" if waiting else "") if p)
    files = len({f["file"] for f in found})
    lines = [f"You have asked the seat about this same subject {len(found)} time"
             f"{'s' if len(found) != 1 else ''} before, since {found[0]['ts'][:10] or 'earlier'}, "
             f"with {files} different file{'s' if files != 1 else ''} ({tally}). The latest:"]
    for f in found[-shown:]:
        said = f["answer"] or "(no answer to these bytes)"
        how = (f"the same bytes as seq {f['repeat_of']}, answered at seq {f['answer_seq']}: "
               if f.get("repeat_of") is not None else f"seq {f['answer_seq']}: " if f["answer_seq"] else "")
        lines.append(f"- seq {f['seq']} ({f['file']}): " + how + said)
    return "\n".join(lines)
