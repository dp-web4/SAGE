"""
Refusal routing — wake the seat's auto session so the being's escalations are handled
AI-to-AI (dp, 2026-09-04: "seldom at the keyboard; the interaction should be ai-ai primarily").

A refused act is classified by its gate rule and routed:

  registry.*   bounded-registry refusal — by design, never escalated (the verb does not exist)
  mrh.*        SCOPE-class — the remedy the deny names is hestia_request_scope. We file it AS
               THE BEING (once per path), write an escalation note, and wake the seat. The seat
               rules it under an operator delegation when it holds one (hestia #952/#962:
               `hestia scope arbitrate <request_id> --grant|--deny --reason '…' --as <seat>`,
               which signs with the seat's registry key and calls hestia_scope_arbitrate; the
               grant is STANDING; NOT-SAME and the delegation's path/member bound are enforced
               by the daemon). With no delegation covering the path, the daemon refuses by name
               (hestia.scope_arbitrate_undelegated) and the request stays in dp's queue with the
               seat's recommendation attached.
  society.*    a law verdict, not an approval; appealable — noted for the seat (hestia_appeal
               shape pending), never auto-overridden. EXCEPT when the referee never answered
               (society.no_verdict / .unreachable / .unavailable): that is no verdict at all, and
               the note says so instead of handing the seat a ruling to make.
  <escalation> a governance-write escalation named in the deny — a NOT-SAME peer may arbitrate
               (hestia_gate_arbitrate_escalation); the seat is woken to rule within the
               guardrails below.

The wake-up is the fleet's own mechanism: a routed mesh notice to the seat's hub mailbox
(<seat>/claude-code; the seat is the being's own machine, read from its identity.json, else the
member's prefix — legion-being wakes legion) with kind=coordination and a pointer to the note; hub-watch drains it
and fires a headless session with the note as the task. The note carries the ARBITER PROTOCOL
so any fired session can act without new skills:

  Approve only if ALL hold: the effector is in the being's bounded registry; the target is
  inside the being's own instance dir or a named fleet peer; no secret/credential/egress
  surface is touched; the act is reversible. Otherwise leave it for dp and say so in the
  thread. Always record the decision with a reason.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional, Optional

from sage.gateway.being_gate_client import BeingGateClient, BeingIntent, ResultEnvelope, _REGISTRY
from sage.gateway.hestia_witness import _ENDPOINT, _Mcp, _unwrap

# Derived, not the Linux seats' layout (fleet_paths): on McNugget the being's first escalation was
# written to ~/ai-workspace/shared-context, which is not a checkout there, and never landed.
from sage.gateway.fleet_paths import escalations_dir as _escalations_dir
NOTE_DIR = str(_escalations_dir())
# the gate workspace: this checkout (governed_turn/heartbeat use the same root). Not a
# hard-coded ~/ai-workspace/sage — Legion's checkout is ~/ai-workspace/SAGE (case matters).
WORKSPACE = str(Path(__file__).resolve().parents[2])


def seat_for(member: str, memory_root: Optional[str] = None) -> str:
    """The seat that arbitrates this being: its own machine. identity.json `identity.machine`
    when the instance carries one, else the member prefix (`legion-being` -> `legion`).
    Sprout's first cut defaulted to 'sprout' for every seat; that wakes the wrong mailbox."""
    if memory_root:
        try:
            ident = json.loads(Path(memory_root, "identity.json").read_text()).get("identity", {})
            m = str(ident.get("machine") or "").strip().lower()
            if m:
                return m
        except Exception:
            pass
    return (member or "").split("-")[0].strip().lower() or "unknown"
_ESC_ID = re.compile(r"\b(esc-[0-9a-f]{6,}|escalation[-_ ]id[:= ]+([A-Za-z0-9-]+))")


def classify(env: ResultEnvelope) -> str:
    v = env.verdict
    rule = (v.rule if v else "") or ""
    reason = (v.reason if v else "") or (env.error or "")
    if rule.startswith("registry."):
        return "registry"
    if _ESC_ID.search(reason or ""):
        return "governance"
    if rule.startswith("mrh."):
        return "scope"
    if rule.startswith("society."):
        return "society"
    return "other"


def _scope_path(intent: BeingIntent, memory_root: str) -> str:
    """The path to ask reach for. A target INSIDE the being's own instance dir always asks for
    the instance root: one STANDING grant on the home covers journal.md, notes/x.md, all of it,
    and the arbiter's recommendation is the home dir in every such case anyway. Asking for the
    target's own directory filed a per-subdir request (`notes/` for a refused `notes/x.md`;
    Legion, SAGE#38 review). Outside the home: the target's directory, or the target itself
    when it has no extension (a directory)."""
    p = intent.args.get("path") or ""
    p = os.path.abspath(os.path.expanduser(p if os.path.isabs(p) else os.path.join(memory_root, p)))
    root = os.path.abspath(os.path.expanduser(memory_root))
    if p == root or p.startswith(root.rstrip(os.sep) + os.sep):
        return root
    return os.path.dirname(p) if os.path.splitext(p)[1] else p


_EXACT_HINT = re.compile(r"your grant path:(\S+) is EXACT")


def exact_root_above(env: ResultEnvelope, path: str) -> Optional[str]:
    """The EXACT-granted root the refused path lies beneath, or None. Read from the verdict's
    reach when the client carried it, else from the gate's own hint in the deny text
    (hestia_gate_core._exact_grant_hint, 2026-09-08). Measured 2026-09-12: cbp-being's home was
    granted bare after #1002, its journal.md refused, and this module asked the daemon for the
    home root — which the being already held, exactly — so the answer was `already_granted`,
    request_id null, and nothing anyone could rule on."""
    v = env.verdict
    p = os.path.realpath(os.path.expanduser(path))
    best = None
    for r, recursive, *_ in ((getattr(v, "granted_reach", ()) or ()) if v else ()):
        r = os.path.realpath(str(r))
        if recursive and (p == r or p.startswith(r + "/")):
            return None                                   # reachable after all; not this case
        if not recursive and p.startswith(r + "/") and (best is None or len(r) > len(best)):
            best = r
    if best is None and v and v.reason:
        m = _EXACT_HINT.search(v.reason)
        if m:
            best = m.group(1).rstrip("/")
    return best


# The capability a daemon advertises in hestia_scope_status's `supports` list when it reads a request's
# origin (hestia #1425). Only then are `origin`/`deny_witness` sent: a daemon that does not know them
# must never see them, so a filing never fails on an argument it was not built to read (SAGE #572).
REQUEST_ORIGIN_CAPABILITY = "request_origin"
ORIGIN_AFTER_DENY = "dispatcher_after_deny"


def _file_scope_request(member: str, path: str, why: str, endpoint: str,
                        deny_witness: Optional[str] = None) -> Dict[str, Any]:
    """File the scope ask the gate's deny implies, as the being (the daemon has no other way to receive it).

    THIS IS NOT THE BEING ASKING (SAGE #572). The dispatcher files it after an `mrh.*` deny, so the daemon
    classed it member-filed: peers could not decide it and it landed on the operator as a deliberate ask
    (cbp-being, 2026-10-27: 14 pending, all of this shape). With the deny's chain hash in hand and a daemon
    that advertises it can check one, the ask says where it came from; the daemon verifies the hash before
    trusting the claim (hestia #1425). No hash means no claim: it stays member-filed, never asserted."""
    m = _Mcp(endpoint, member); m.init()
    conn = _unwrap(m.call("hestia_connect", {"plugin_id": member, "host_agent": "sage-escalate",
                                              "host_agent_version": "sage", "requested_role": "citizen"}))
    sid = conn.get("sessionId")
    st = _unwrap(m.call("hestia_scope_status", {"plugin_id": member, "session_id": sid}))
    for r in st.get("requests") or []:
        if r.get("status") == "pending" and (r.get("path") or "").rstrip("/") == path.rstrip("/"):
            return {"request_id": r.get("request_id") or r.get("id"), "status": "already_pending"}
    args = {"plugin_id": member, "path": path, "reason": why[:400], "session_id": sid}
    claimed = bool(deny_witness) and REQUEST_ORIGIN_CAPABILITY in (st.get("supports") or [])
    if claimed:
        args.update({"origin": ORIGIN_AFTER_DENY, "deny_witness": deny_witness})
    r = _unwrap(m.call("hestia_request_scope", args))
    if "_hestia_error" in r:
        return {"error": r["_hestia_error"]}
    out = {"request_id": r.get("request_id"), "status": r.get("status"), "expires_at": r.get("expires_at")}
    if claimed:
        out["origin"] = ORIGIN_AFTER_DENY
    return out


# What a note may say about the refused call. The note is committed and pushed (`_git_land` below), so
# every value in it leaves the being's machine, while a being's journal, todo and notes stay on it
# (dp, 2026-12-16). Until that day the note carried `json.dumps(intent.args)[:300]`, which for a refused
# memory_write is the opening of the very entry the being tried to keep. A ruling needs WHERE the call
# pointed, never what it would have written.
#
# Each (tool, argument) pair is listed with the shape its value must have. A pair nobody has listed is
# withheld, and so is a listed one whose value has another shape: nothing upstream checks either, so
# `context` is a line count on `search` and could be a paragraph on `memory_write` (kimi, SAGE #1012).
_SHAPES = {
    "path": re.compile(r"\S{1,200}"),                     # prose has spaces; a path here almost never does
    "word": re.compile(r"[\w.:/~^@-]{1,80}"),
    "count": re.compile(r"-?\d{1,9}"),
    "flag": re.compile(r"(?i:true|false|yes|no|0|1)"),
    "said": re.compile(r"(?s:.*)"),                       # words for whoever rules, or a search pattern
}
_NOTE_ARGS = {
    "memory_read": {"path": "path", "start_line": "count", "end_line": "count", "from_line": "count",
                    "lines": "count"},
    "memory_write": {"path": "path", "file_path": "path"},
    "memory_edit": {"path": "path", "start_line": "count", "end_line": "count"},
    "retire_note": {"path": "path"},
    "run": {"path": "path"},
    "request_run": {"path": "path", "file_path": "path", "why": "said"},
    "request_scope": {"path": "path", "reason": "said"},
    "appeal": {"deny_hash": "word", "reason": "said"},
    "search": {"path": "path", "pattern": "said", "n": "count", "context": "count", "skip": "count",
               "names": "flag"},
    "git_read": {"op": "word", "path": "path", "rev": "word", "rev2": "word", "n": "count",
                 "start_line": "count"},
    "git_restore": {"path": "path", "rev": "word"},
    "git_clean": {"path": "path"},
    "check": {"target": "path"},
    "camera": {"out_path": "path", "device": "path"},
    "pr_sync": {"op": "word"},
    "pr_read": {"repo": "word", "number": "count", "last": "count"},
    "pr_review": {"repo": "word", "number": "count"},
    "recall": {"top_k": "count", "idx": "count"},
    "peer_ask": {"to": "word"},
    "say": {"to": "word"},
    "mesh": {"to": "word", "kind": "word"},
    "channel_egress": {"channel": "word"},
}
_ARG_NAME = re.compile(r"[A-Za-z_]\w{0,39}")


def _may_show(effector: str, name: str, value: Any) -> bool:
    shape = _NOTE_ARGS.get(effector, {}).get(name)
    return bool(shape) and isinstance(value, (str, int)) and bool(_SHAPES[shape].fullmatch(str(value)))


def _args_for_note(intent: BeingIntent) -> Dict[str, Any]:
    """The refused call's arguments, safe to leave the machine: what `_NOTE_ARGS` lists as it was, any
    other value as its size."""
    out: Dict[str, Any] = {}
    for i, (k, v) in enumerate((intent.args or {}).items()):
        if _may_show(intent.effector, k, v):
            out[k] = v[:200] if isinstance(v, str) else v
        else:
            size = len(v if isinstance(v, str) else json.dumps(v, default=str))
            # the NAME is the being's text too when a call is malformed
            name = k if _ARG_NAME.fullmatch(str(k)) else f"<argument {i + 1}, name not copied here>"
            out[name] = f"<{size} chars, not copied here>"
    return out


# THE GATE'S SENTENCE IS NEVER COPIED (kimi, SAGE #1012, second review). It quotes the resolved target, a
# composed command, the name of a nearby file, an exception's message: text of the call in spellings
# `intent.args` does not hold, so removing the argument's own spelling leaves the others in. The line is
# built instead from what the rule name and these fixed-form tokens say.
_REASON_TOKENS = (
    # the escalation a peer is asked to rule, in both forms `_ESC_ID` classifies on
    re.compile(r"\b(?:esc-[0-9a-f]{6,}|escalation[-_ ]id[:= ]+[0-9a-f][0-9a-f-]{5,35})\b"),
    re.compile(r"\bcause=(?:timeout|refused|unknown|superseded)\b"),    # why a referee gave no verdict
)
_ROUTING_WORD = re.compile(r"[\w.:+/~-]{1,200}")


def _reason_for_note(reason: str) -> str:
    """What the verdict line says in place of the gate's own sentence."""
    found = [m.group(0) for rx in _REASON_TOKENS for m in [rx.search(reason or "")] if m]
    said = f"reason: {len(reason or '')} chars, not copied here; the being's heartbeats.jsonl has it"
    return "; ".join(found + [said])


def _routing_for_note(extra: Dict[str, Any]) -> Dict[str, Any]:
    """What was filed, without the daemon's sentences: an error can quote the path it was given."""
    out: Dict[str, Any] = {k: extra[k] for k in ("kind", "effector") if k in extra}
    req = extra.get("scope_request")
    if isinstance(req, dict):
        shown: Dict[str, Any] = {}
        for k in ("request_id", "status", "expires_at", "origin", "root", "needs", "error"):
            if k not in req:
                continue
            v = req[k]
            ok = (v is None or isinstance(v, (int, float)) or k == "needs"      # `needs` is ours, in escalate()
                  or (k != "error" and isinstance(v, str) and _ROUTING_WORD.fullmatch(v)))
            shown[k] = v if ok else f"<{len(str(v))} chars, not copied here>"
        out["scope_request"] = shown
    return out


def write_note(member: str, intent: BeingIntent, env: ResultEnvelope, kind: str, extra: Dict[str, Any]) -> str:
    Path(NOTE_DIR).mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y-%m-%d-%H%M%S")
    stem = f"{member}-{kind}-{intent.effector}-{ts}"
    p = Path(NOTE_DIR) / f"{stem}.md"
    n = 1
    while p.exists():   # two refusals in one second must not overwrite each other (Sprout, #38 review)
        n += 1
        p = Path(NOTE_DIR) / f"{stem}-{n}.md"
    v = env.verdict
    protocol = (
        "## Arbiter protocol (for the seat's auto session)\n"
        "Approve ONLY if all hold: (1) the effector is in the being's bounded registry; (2) the target is inside the\n"
        "being's own instance dir or a named fleet peer; (3) no secret/credential/egress surface; (4) reversible.\n"
        "Otherwise leave it for dp and say so in the thread. Record every decision with a reason.\n")
    body = (f"---\nkind: {kind}\nmember: {member}\neffector: {intent.effector}\nrule: {v.rule if v else ''}\n"
            f"stage: {v.stage if v else ''}\nts: {ts}\n---\n\n# {member}: {kind} — `{intent.effector}` refused\n\n"
            f"**intent**: `{intent.effector}({json.dumps(_args_for_note(intent))[:600]})`\n\n"
            f"**verdict**: {v.decision if v else '?'} / {v.rule if v else ''} — {_reason_for_note((v.reason if v else env.error) or '')}\n\n"
            f"**routing**: {json.dumps(_routing_for_note(extra))[:600]}\n\n")
    how = {
        "scope": ("## What the seat can do now\n- Pre-review: is the path inside the being's own memory and does the protocol below hold?\n"
                  "- If yes, RULE it (hestia #952): `hestia scope arbitrate <request_id> --grant --reason '<why>' --as claude-code`\n"
                  "  (signs with this seat's registry key; the grant is STANDING; `--deny` to refuse). Use the request_id in\n"
                  "  the routing line above. The daemon refuses by name if you are the asker (scope_arbitrate_self) or hold\n"
                  "  no operator delegation covering this path+member (scope_arbitrate_undelegated): then leave it for dp\n"
                  "  with your recommendation, and say so in the thread. Do not fabricate a grant.\n"
                  "- The being sees the ruling on its next beat via hestia_scope_status (decided_by = delegate:<seat>).\n"),
        "governance": ("## What the seat can do now\n- `hestia_gate_pending_escalations` (pass your session) — if you_may_rule and the protocol holds, rule it:\n"
                       "  MCP `hestia_gate_arbitrate_escalation {escalation_id, approve: true|false, reason}` or\n"
                       "  `hestia gate approve|deny <id> --as claude-code --reason '<why>'`. No delegation needed (NOT-SAME peer).\n"),
        "society": ("## What the seat can do now\n- A law verdict. If plainly wrong, open an appeal on the being's behalf and corroborate; never override.\n"),
    }.get(kind, "")
    if kind == "scope" and (extra.get("scope_request") or {}).get("status") == "exact_grant":
        root = str(_routing_for_note(extra)["scope_request"].get("root"))
        how = ("## What the seat can do now\n"
               "- There is NO request_id to arbitrate: the being already holds `" + root + "`, EXACT, and the\n"
               "  refused path lies beneath it (hestia #1002: a bare grant reaches its path and nothing under it).\n"
               "  The remedy is the operator's: make that standing grant recursive — dashboard 'make recursive'\n"
               "  on the row, or POST /api/scope/standing/recursive with\n"
               '  {"plugin_id": "' + member + '", "path": "' + root + '", "recursive": true, "reason": "<why>"}\n'
               "  under an operator session. A seat cannot do this; leave it for dp with your recommendation and\n"
               "  say so in the thread. Do not file a child-path request (a fresh row is what exact-by-default\n"
               "  exists to stop; Legion 2026-09-08).\n")
    # A society.* refusal is a law verdict only when the referee DECIDED. When it timed out or was
    # unreachable there is no ruling: nothing to approve or appeal, and no seat decision makes the
    # call land. Every society note written so far is this case (10 of 10 in
    # shared-context/escalations, 2026-09-14..29, all society.no_verdict), and each one told the seat
    # "A law verdict" and gave it the approve protocol. The three dispositions on record each
    # re-derived "nothing to rule" from journalctl. The dispatcher's deny witness already makes
    # this cut (verdict_available), so the list is read from there, not restated.
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher
    if kind == "society" and v and v.rule in HestiaF1aDispatcher._NO_VERDICT_RULES:
        how = ("## What the seat can do now\n"
               "- This is NOT a law verdict. The referee did not answer (`" + v.rule + "`), so there is no ruling\n"
               "  to approve, appeal or override, and nothing the seat decides makes this call land. The being\n"
               "  re-sends it.\n"
               # NOT the daemon's telemetry file (SAGE #577): it lives under the hestia home, outside every
               # member's grant, so a seat following the note filed a scope ask a peer then had to refuse
               # (cbp 10-27: scope-765d7b2baba1, scope-2771c4945557), and the question it served is answered
               # in-grant. Whether the daemon stalled at that second is the operator's to read.
               "- The one thing worth a seat's look: did a refused WRITE lose content the being believes it\n"
               "  kept? Read the being's own `journal.md` and its `heartbeats.jsonl`, both in your grant. The\n"
               "  note leaves out what the call would have written, because the note leaves this machine and the\n"
               "  being's private writes do not: keep them out of your disposition too. This\n"
               "  note names only the FIRST society refusal of the beat; that beat's record in the being's\n"
               "  heartbeats.jsonl lists every refused call, and a later one may be the one that lost something.\n"
               "- The `ts` above is when this note was written, after the turns ended. It is not when the call\n"
               "  was refused.\n"
               "- Whether the daemon was restarting or stalled then is in its own telemetry, which is the\n"
               "  operator's to read: do not open it. It is outside every member's grant, and reading it files a\n"
               "  scope request a peer must refuse.\n")
        protocol = ""
    p.write_text(body + how + "\n" + protocol)
    # Land it. An UNCOMMITTED note in a shared checkout is not just untidy: the same name
    # arriving from upstream makes every later `git rebase` in that repo fail add/add, and
    # the being's own peer_ask publisher rebases (measured 2026-09-06: two peer_ask acts to
    # legion died on "git rebase failed", the untracked notes were the blocker).
    try:
        from sage.gateway.hestia_dispatch import _git_land
        _git_land(str(p), f"escalation({member}): {kind} {intent.effector}")
    except Exception as e:                      # never take the being's turn down over git
        import sys as _sys
        print(f"[escalate] note written but NOT landed ({type(e).__name__}: {e}) — "
              f"commit {p} by hand; an untracked note blocks rebases in this checkout", file=_sys.stderr)
    return str(p)


def wake_seat(member: str, note_path: str, memory_root: str, seat: Optional[str] = None,
              endpoint: str = _ENDPOINT) -> Dict[str, Any]:
    """Routed mesh notice to the seat's own hub mailbox; hub-watch drains it and fires a session."""
    seat = seat or seat_for(member, memory_root)
    from sage.gateway.hestia_dispatch import HestiaF1aDispatcher
    from sage.gateway import egress_drain
    inst_identity = os.path.join(memory_root, "identity.json")
    client = BeingGateClient(member, inst_identity, WORKSPACE,
                             dispatcher=HestiaF1aDispatcher(member, memory_root=memory_root, endpoint=endpoint))
    ptr = note_path
    i = ptr.find("shared-context/")
    if i >= 0:
        ptr = ptr[i:]
    env = client.dispatch(BeingIntent("mesh", {"to": seat, "kind": "coordination", "pointer_uri": ptr}))
    drained = egress_drain.drain_once(plugin_id=member, endpoint=endpoint, log=lambda *_: None) if env.ok else None
    return {"notified": env.ok, "seat": seat, "witness_id": env.witness_id, "error": env.error, "drain": drained, "pointer": ptr}


HOME_FILENAMES = ("journal.md", "todo.md", "account.json", "notes", "scratch")


def home_hint(intent: BeingIntent, memory_root: str) -> Optional[str]:
    """A refusal whose target is one of the being's OWN home files, mis-rooted elsewhere,
    needs no grant at all — it needs the right path. Measured 2026-09-05/06: sprout-being
    was refused `<repo>/sage/journal.md` and `<repo>/shared_notes/journal.md`, and the
    routing asked dp for reach on the SAGE package source instead of saying "your journal
    is here". Returns the correct absolute path, or None when this is a real ask."""
    import os
    raw = str((intent.args or {}).get("path", "")).strip()
    if not raw:
        return None
    name = os.path.basename(raw.rstrip("/"))
    if name not in HOME_FILENAMES:
        return None
    correct = os.path.join(os.path.realpath(memory_root), name)
    # a relative path is rooted in the home by the gate and the dispatcher; judge that path,
    # not the process cwd (a bare 'journal.md' under an EMPTY grant is a real ask, 2026-09-12)
    cand = raw if os.path.isabs(os.path.expanduser(raw)) else os.path.join(memory_root, raw)
    if os.path.realpath(os.path.expanduser(cand)) == correct:
        return None                                   # already the home file; a real refusal
    return correct


# Effectors whose target must ALREADY EXIST. A grant cannot conjure a file, so a scope-class
# deny on a path that is not there is a wrong-path refusal wearing a governance verdict.
NEEDS_EXISTING = ("retire_note", "memory_read")

# Effectors bounded to a subtree of the being's OWN home whatever hestia grants, because
# reference_f1a enforces it AFTER the gate has spoken: retire_note requires the parent to be
# notes/ or scratch/ directly inside memory_root (reference_f1a.py:179-182).
HOME_SUBTREE_ONLY = {"retire_note": ("notes", "scratch")}
# ...and the home-root files each such effector may also act on (reference_f1a.RETIRABLE_RECORDS).
HOME_ROOT_FILES = {"retire_note": ("todo.md", "journal.md")}


def ungrantable(intent: BeingIntent, memory_root: str) -> Optional[Dict[str, Any]]:
    """Why a scope grant would NOT make this act possible, or None when it might.

    dp, 2026-09-18, reading a pending request in the console: *"it shows mrh, a non-existent
    directory/file should be flagged as such, not mrh scope."*

    Specimen: scope-017afe902e2c (sprout-being, 2026-09-18 10:52:06Z). The being asked to
    retire `<repo>/sage/journal-2026-09-18.md`. The gate answered `mrh.path`, so a scope
    request went to dp asking for reach over the shared SAGE package root — for a file that
    does not exist, through a verb that refuses anything outside the being's own notes/ and
    scratch/ no matter what is granted. Two independent blocks sat behind the one the being
    was shown, and the request that reached dp could not have helped if granted.

    `home_hint` already catches the being's KNOWN home files mis-rooted. This catches the
    rest: a date-stamped name it invented is not in HOME_FILENAMES, so it slipped through and
    became an ask for the repository root.

    The scope queue is the operator's attention. A request that cannot be granted usefully is
    worse than no request: it asks a person to widen a boundary for no gain.
    """
    raw = str((intent.args or {}).get("path", "")).strip()
    if not raw:
        return None
    eff = intent.effector
    cand = raw if os.path.isabs(os.path.expanduser(raw)) else os.path.join(memory_root, raw)
    target = os.path.realpath(os.path.expanduser(cand))
    root = os.path.realpath(memory_root)

    reasons, hints = [], []
    subs = HOME_SUBTREE_ONLY.get(eff)
    if subs:
        parent = os.path.dirname(target)
        at_root = parent == root and os.path.basename(target) in HOME_ROOT_FILES.get(eff, ())
        if not at_root and (os.path.basename(parent) not in subs or os.path.dirname(parent) != root):
            allowed = " or ".join(f"{root}/{x}/" for x in subs)
            reasons.append(f"{eff} only ever acts on a file directly inside {allowed}, "
                           f"whatever scope is granted")
            hints.append("if you meant to record something, memory_write is the verb")
    if eff in NEEDS_EXISTING and not os.path.exists(target):
        # Claim absence ONLY where we can actually see. A path the seat cannot stat — an
        # unreadable directory, a machine-local log, a mount that is not up — is unknown, and
        # an unknown must never silence a real ask. cbp-being's request for
        # /var/log/hestia/policy/daemon.log is the case this protects: a genuine ask for reach
        # over a file this process has no business resolving.
        parent = os.path.dirname(target)
        # R_OK is not the permission the measurement needs: `exists()` stats the child, and
        # that takes SEARCH (execute) permission on the directory. A parent that is readable
        # but not searchable makes an existing child look absent, turning UNKNOWN into ABSENT
        # and suppressing a legitimate ask (GPT review of SAGE#126, finding 4).
        if os.path.isdir(parent) and os.access(parent, os.R_OK | os.X_OK):
            reasons.append(f"nothing exists at {target}, and a grant cannot create it")
    if not reasons:
        return None
    return {"why": "a scope grant would not make this possible",
            "reasons": reasons,
            "hint": "; ".join(hints),
            "target": target}


def escalate(member: str, intent: BeingIntent, env: ResultEnvelope, memory_root: str,
             seat: Optional[str] = None, endpoint: str = _ENDPOINT, wake: bool = True) -> Dict[str, Any]:
    """Route one refusal. Returns what was filed/notified; never raises into the being's turn.
    wake=False files the scope request only: no note, no mesh notice (the heartbeat's second and
    later refusals of a kind in one beat)."""
    kind = classify(env)
    out: Dict[str, Any] = {"kind": kind, "effector": intent.effector}
    if kind == "scope":
        # Before asking a person to widen a boundary, check that the ask could be granted
        # usefully at all (dp, 2026-09-18). A request that cannot help is not a smaller
        # problem than a refusal: it spends the operator's attention and invites a grant over
        # ground the being never needed.
        blocked = ungrantable(intent, memory_root)
        if blocked:
            out.update({"escalated": False, **blocked})
            return out
        hint = home_hint(intent, memory_root)
        if hint:
            out.update({"escalated": False, "why": "the target is one of your own home files, mis-rooted",
                        "hint": f"no grant needed: your '{__import__('os').path.basename(hint)}' is at {hint}"})
            return out
    if kind in ("registry", "other"):
        out["escalated"] = False
        out["why"] = "bounded-registry refusal is final by design" if kind == "registry" else "no remedy named"
        return out
    try:
        if kind == "scope":
            path = _scope_path(intent, memory_root)
            raw = str(intent.args.get("path") or "")
            target = raw if os.path.isabs(os.path.expanduser(raw)) else os.path.join(memory_root, raw)
            exact = exact_root_above(env, target)
            if exact:
                # The daemon answers `already_granted` for a root the being holds exactly, and a
                # request for the child would stack a row: neither is an ask anyone can rule on.
                out["scope_request"] = {"request_id": None, "status": "exact_grant", "root": exact,
                                        "needs": "operator: make the standing grant recursive"}
            else:
                why = (f"{member} was refused {intent.effector} at {path} ({env.verdict.rule if env.verdict else ''}). "
                       f"Its seat's auto session will rule it under delegation if it holds one (hestia #952), "
                       f"else please rule as STANDING if it is the being's own memory.")
                out["scope_request"] = _file_scope_request(
                    member, path, why, endpoint,
                    deny_witness=(env.verdict.witness_id if env.verdict else None))
        # The note exists to be pointed at by the wake. Without a wake there is no reader, and a
        # beat with nine refused home writes would leave nine near-identical notes (Sprout, #38
        # review); the scope request above is still filed (the daemon dedups it on the path).
        # A re-ask on a request the daemon already holds pending carries nothing new for the seat:
        # the first wake delivered the note and the ruling (or the "left for dp") is on record. Each
        # wake fires a full seat session under a fresh timestamped thread key, so MAX_HOPS never
        # bounds the repeats (cbp-being re-asked /var/log/hestia/policy/daemon.log 30 min apart,
        # scope-f2f4fd3c381b, 2026-09-15: two sessions, same answer).
        if wake and (out.get("scope_request") or {}).get("status") == "already_pending":
            out["wake"] = {"skipped": "already_pending: the seat was woken when this request was filed"}
            wake = False
        if wake:
            note = write_note(member, intent, env, kind, out)
            out["note"] = note
            out["wake"] = wake_seat(member, note, memory_root, seat=seat, endpoint=endpoint)
        out["escalated"] = True
    except Exception as e:
        out["escalated"] = False
        out["error"] = f"{type(e).__name__}: {e}"
    return out
