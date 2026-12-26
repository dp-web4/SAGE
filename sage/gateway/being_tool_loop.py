"""
The being's tool-use agent loop (gateway-member, PRD_FLEET F2).

Model-agnostic: `generate(messages) -> {"content": str, "intents": [BeingIntent]}`
is supplied by the caller (the raising runner wraps its Ollama call + tool grammar).
Every intent the being emits is routed through a BeingGateClient — gated by the real
hestia law, dispatched by F1a — and its ResultEnvelope is re-injected before the
being speaks again.

This is what closes the Scenario-3 gap observed in the tool probe: the model could
select a tool and fill arguments, but after a tool result it fell back to narrating
a placeholder answer instead of *acting*. The loop keeps it in tool-space — result
in, decide again — until it produces a spoken turn with no further intents (or a
step cap forces a close). "Respond" becomes an act, not a text turn.
"""
from __future__ import annotations

import ast
import json
import os
import re
import time
import contextvars
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from sage.gateway.being_gate_client import _REGISTRY, BeingGateClient, BeingIntent, ResultEnvelope

# generate(messages) -> {"content": str, "intents": list[BeingIntent]}
GenerateFn = Callable[[List[Dict[str, Any]]], Dict[str, Any]]


@dataclass
class ToolTurnResult:
    reply: str                                             # the being's final spoken words
    trace: List[Tuple[BeingIntent, ResultEnvelope]] = field(default_factory=list)
    steps: int = 0                                         # tool rounds taken
    capped: bool = False                                   # hit max_steps still wanting tools
    thinking: List[str] = field(default_factory=list)      # the model's think block per generate, if any
    salvaged: List[dict] = field(default_factory=list)     # calls lifted from the text channel: {step, effector, form}
    duplicates: List[dict] = field(default_factory=list)   # identical calls answered without re-executing: {step, effector}
    generates: List[dict] = field(default_factory=list)    # per generate, from Ollama's reply: {done_reason, prompt_eval_count, eval_count, retried}
    compacted: List[dict] = field(default_factory=list)    # per step where old tool results were elided to leave answer room: {step, elisions, chars}

    interjected: List[dict] = field(default_factory=list)   # messages delivered mid-turn: {step, chars}

    deadline_hit: bool = False                             # stopped issuing steps because the wall-clock budget ran out
    rested: Optional[str] = None                           # the being ended its own turn; its stated reason
    stay_awake: Optional[str] = None                       # the being asked for another beat right after this one; its reason
    looped: Optional[dict] = None                          # identical call repeated past the break: {effector, times}
    yielded: Optional[str] = None                          # the harness ended the turn for a higher-priority event: what
    cut_mid_generate: bool = False                         # ...and it did so INSIDE a generate, cutting the model off mid-thought

    handoff: Optional[str] = None                          # the harness ended the turn at the window floor: the note it wrote
    json_arg_failures: List[dict] = field(default_factory=list)  # act_form="json": chosen acts whose arguments failed (no act)
    placeholders: List[dict] = field(default_factory=list)   # a leaked-template reply retaken as a JSON act: original, basis, policy, retry-derived result
    window_full: Optional[dict] = None                     # the harness ended the tool phase: the next prompt would not fit the window
    seed_measured: Optional[tuple] = None                  # (prompt_eval_count, chars) of the first prompt the server counted whole: the next phase's anchor

    @property
    def acted(self) -> bool:
        return any(env.ok for _, env in self.trace)

    @property
    def refused(self) -> List[Tuple[BeingIntent, ResultEnvelope]]:
        return [(i, e) for i, e in self.trace if e.refused]


# The verb by which a being ends its own turn. dp, 2026-09-09: "it should be able to
# continue as long as it wishes" — the other half of which is stopping when it wishes, and
# until 09-13 there was no way to say so except by falling silent.
REST = "rest"

def _window_pressure(llm, prompt_tokens) -> Optional[dict]:
    """How full the window is, as the SERVER counted it. None when it cannot be known —
    an estimate would be worse than silence here, because the being would act on it."""
    try:
        num_ctx = int(getattr(llm, "num_ctx", None) or 0)
        prompt = int(prompt_tokens or 0)
    except (TypeError, ValueError):
        return None
    if num_ctx <= 0 or prompt <= 0:
        return None
    return {"prompt": prompt, "num_ctx": num_ctx, "pressure": prompt / num_ctx,
            "left": max(0, num_ctx - prompt)}

def _write_handoff(root: Optional[str], trace, last_content: str, step: int, window: dict,
                   pending=()) -> Optional[str]:
    """Write the harness's handoff note to <root>/scratch/handoff.md and return its relative path,
    or None (no root, or the write failed: never raises). What the harness KNOWS, said as such:
    the last acts and their outcomes, and the being's last words. It does not guess the plan."""
    if not root:
        return None
    try:
        lines = [f"# Handoff written by the harness, not by you ({time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})",
                 "",
                 f"Your last beat reached its window floor at step {step} ({window.get('prompt')} of "
                 f"{window.get('num_ctx')} tokens after compaction) and was ended so this beat could start "
                 f"with an empty window. Your own scratch notes, todo.md and journal.md hold what you wrote; "
                 f"this is what the harness saw.",
                 "", "## Your last acts (newest last)"]
        try:
            from sage.gateway import being_params as _bp
            _acts = int(_bp.value(root, "handoff_acts", 10))
        except Exception:
            _acts = 10
        for intent, env in list(trace)[-_acts:]:
            args = {k: (v if len(str(v)) <= 80 else str(v)[:77] + "...") for k, v in (intent.args or {}).items()}
            outcome = "ok" if getattr(env, "ok", False) else ("refused" if getattr(env, "refused", False)
                                                             else f"failed: {str(getattr(env, 'error', '') or '')[:120]}")
            lines.append(f"- {intent.effector} {json.dumps(args, ensure_ascii=False)[:240]} -> {outcome}")
        if pending:
            lines += ["", "## The call you were about to make (NOT run: the beat ended first)"]
            for intent in pending:
                lines.append(f"- {intent.effector} {json.dumps(intent.args or {}, ensure_ascii=False)[:400]}")
        if (last_content or "").strip():
            lines += ["", "## What you last said", (last_content or "").strip()[:800]]
        lines += ["", "Compaction kept each long result's whole text under scratch/elided/; "
                      "memory_read a narrow range of one if you need it."]
        path = os.path.join(root, HANDOFF_NOTE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return HANDOFF_NOTE
    except OSError:
        return None

HANDOFF_NOTE = "scratch/handoff.md"

# THE WINDOW FLOOR (dp, 2026-10-06: "build the automatic window reset"). Beats are uncapped, and
# each step adds a pointer and a trimmed call that compaction is never allowed to remove; on top
# of a ~19.5k-token seed that floor reaches 32,768 after ~25-30 steps, and from there every
# generate retries against the wall (legion-being 10-05/06: 30-31% retried on the longest beats,
# prompts 32,1xx-32,7xx). "At the floor" = after compaction the prompt still does not leave the
# answer reserve. The being is told once; FLOOR_HANDOFF_AFTER steps later, still at the floor,
# the harness writes the handoff note and ends the turn so the next beat starts with an empty
# window. The note is the harness's, said so in its first line; it never speaks for the being.
FLOOR_HANDOFF_AFTER = 2

WINDOW_WARN_AT = 0.80        # fraction of num_ctx at which the being is told where it stands

# The verb by which a being asks for another beat right after this one (SAGE #295). dp, 2026-09-30:
# "if the being decides to stay awake continously because of environment or curiosity, then so be
# it." Never dispatched (it touches nothing); recorded on the turn, and the heartbeat arms the next
# beat at its end. It does not end the turn.
STAY_AWAKE = "stay_awake"

# Verbs whose identical repetition inside ONE beat is never what was meant: a second
# identical write, witness or message. Everything else — every verb that reads the world or
# runs something in it — is executed again, because its answer can legitimately change.
DEDUP_VERBS = frozenset({"memory_write", "edit", "witness", "remember", "retire_note",
                         "say", "peer_ask", "mesh"})

# Verbs whose success changes what is at their `path`. After one succeeds, an earlier identical
# DEDUP_VERBS call on that same path is no longer a repeat: the world it acted on has moved.
PATH_CHANGING_VERBS = frozenset({"memory_write", "memory_edit", "edit", "retire_note"})


def _path_of(intent) -> Optional[str]:
    """The `path` argument of an intent, normalized lexically only (never against the disk),
    or None when there is none."""
    args = intent.args if isinstance(intent.args, dict) else {}
    raw = args.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return os.path.normpath(raw.strip())


REPEAT_NUDGE_AT = 3          # identical consecutive calls before the harness names the loop

REPEAT_BREAK_AT = 6          # ... and before it ends the tool phase

def _repeat_read_note(intent, reads_this_turn, step: int) -> str:
    """Tell the being when it is reading a file it has already read THIS BEAT.

    It cannot see its own repetition: by the time it reaches for a file again, the earlier
    result has been elided to 400 chars and reads like a stub rather than like something it
    already has. Measured 2026-09-13 across every beat: 86.7% of memory_read calls are
    re-reads, 48.5% are duplicates inside one beat, and heartbeat.py has been read 342
    times. This is the read-level twin of the identical-call guard — the same principle,
    that a being which cannot see a loop cannot leave one, applied one layer down.

    A notice, never a refusal. Re-reading is often correct: a different range, or a file
    that changed under it. The harness says what it knows and lets the being decide."""
    if intent.effector != "memory_read":
        return ""
    path = str((intent.args or {}).get("path", "")).strip()
    if not path:
        return ""
    seen = reads_this_turn.setdefault(path, [])
    seen.append(step)
    if len(seen) < REREAD_NOTICE_AT:
        return ""
    earlier = ", ".join(str(x) for x in seen[:-1])
    return (f"\n[harness] You have now read this path {len(seen)} times this beat "
            f"(earlier at step {earlier}). Those results are still in this conversation, "
            f"elided to their head and tail. If you need a part you have not seen, name a "
            f"NARROW range; if you are re-reading to recall what you concluded, that is in "
            f"your scratch and costs far less than the file.")

# How many times the same file may be read in one beat before the harness says so.
REREAD_NOTICE_AT = 2


# Main's DEDUP_VERBS / REPEAT_* / _fingerprint live further down on this carrier (with
# _convo_chars and the re-read notice); only main's _conversation_of is new here.
def _conversation_of(intent) -> Optional[str]:
    """The conversation an utterance lands in, for the one-per-conversation-per-turn key: `say` -> its `to`
    (case-folded), `speak` -> "room" (voice is the room conversation). None for every other act, and for a
    say with no `to`, which the dispatcher refuses on its own."""
    if intent.effector == "speak":
        return "room"
    if intent.effector == "say":
        to = str((intent.args or {}).get("to") or "").strip().lower()
        return to or None
    return None

def _fingerprint(intents) -> Optional[str]:
    """What makes two steps 'the same call'. None when it cannot be computed, which never
    counts as a repeat — an unfingerprintable step must not end a turn."""
    try:
        return json.dumps([[i.effector, i.args] for i in intents], sort_keys=True, default=str)
    except Exception:
        return None


class _YieldWatch:
    """A turn's should_yield, handed to the provider calls made inside one generate (generate_with_evidence
    reads it from _YIELD_WATCH). `fired` keeps the first reason it gave there. `cut` says a provider call
    actually came back interrupted (or was not sent): only that makes the generate a cut one. A stop that
    fires after the whole reply arrived cuts nothing (legion + mcnugget on #849): the reply stands and the
    turn's next yield point gives way to the person, as before #849."""

    def __init__(self, should_yield: Callable[[], Optional[str]]):
        self._should_yield = should_yield
        self.fired: Optional[str] = None
        self.cut = False

    def check(self) -> Optional[str]:
        if self.fired:
            return self.fired
        try:
            why = self._should_yield()
        except Exception:
            why = None
        if why:
            self.fired = str(why)
        return self.fired


# THE YIELD REACHES INSIDE A GENERATE (dp 2026-11-28: "biology prioritizes response to noise/auditory input").
# Before this, a person was seen only between generates: on Sprout 2026-11-29 03:26:48Z a voice arrived 1m41s
# into an explore generate that ran until 03:29:35, and the answer was spoken at 03:30:19. Set by run_tool_turn
# around each generate; generate_with_evidence passes it to an adapter that takes should_stop.
_YIELD_WATCH: "contextvars.ContextVar[Optional[_YieldWatch]]" = contextvars.ContextVar("sage_yield_watch", default=None)


def run_tool_turn(client: BeingGateClient, generate: GenerateFn,
                  messages: List[Dict[str, Any]], max_steps: int = 3,
                  deadline: Optional[float] = None,
                  interject: "Optional[Callable[[], str]]" = None,
                  should_yield: Optional[Callable[[], Optional[str]]] = None,
                  window_warn_at: Optional[float] = None,
                  floor_handoff_after: Optional[int] = None) -> ToolTurnResult:
    """Run one being turn that may reach for tools, gated end to end.

    Loop invariant: the being never sees a fabricated result — each tool message is a
    real ResultEnvelope (executed, refused, or honestly `pending` until F1a exists).

    `max_steps <= 0` means NO STEP CAP: the turn ends when the being stops asking for
    tools, or when a resource runs out. dp, 2026-09-09: "it should be able to continue as
    long as it wishes." A step count was never a statement about the work — it was a guess
    at how much work there would be, applied as if it were a limit.

    `deadline` (epoch seconds): once passed, no further tool step is issued and the turn
    closes in words, exactly as at max_steps. Legion 04:30Z 2026-09-09: eight steps of
    2-6k-token thinking at 19 tok/s took 36 minutes, reflect started, and the unit's
    45-minute timeout killed the beat — journal, todo and the record itself lost. Steps
    are the being's; the clock is the box's, and the box's limit is physical.

    `interject()` is drained before every generate after the first. Whatever it returns is
    handed to the being as a user turn, so something that arrives while it is working
    reaches it in seconds rather than at the next beat.
    """
    # Per-being parameters (being_params): None = the module default, read at call time.
    warn_at = WINDOW_WARN_AT if window_warn_at is None else window_warn_at
    handoff_after = FLOOR_HANDOFF_AFTER if floor_handoff_after is None else floor_handoff_after
    convo = list(messages)
    trace: List[Tuple[BeingIntent, ResultEnvelope]] = []
    done_ok: set = set()
    done_path: dict = {}                               # done_ok key -> the path that act touched
    duplicates: List[dict] = []
    images_attached = 0
    hit = False
    interjected: List[dict] = []
    uncapped = max_steps is None or max_steps <= 0
    # NO HIDDEN CEILING. An uncapped turn without a deadline used to be cut at 200 steps
    # ("bounded by a resource, not by nothing"), recorded only as a note. dp, 2026-10-05:
    # "remove the 200-step ceiling too" -- after "no cap on beat duration, if the being wants
    # to keep going it should" (10-03). What ends such a turn is the being (rest, or no more
    # tool calls), the repetition guard below (the same call again is a loop, not work), or
    # the host's idle watchdog (no progress). A step count is not one of them.
    step = 0
    spoke_in: set = set()                              # conversations this turn has delivered a say/speak to
    last_fp, repeats = None, 0
    stay_awake = None
    warned = False
    floor_warned_at = None                             # the step the floor notice was given
    handoff_due = None                                 # the window reading that made the handoff due
    reads_this_turn: Dict[str, List[int]] = {}
    # A beat that carries frames tells the being to "Describe it in text as your first output ...
    # act with verbs after that" (heartbeat's vision line). A text-only reply ends the turn, so
    # on 2026-10-12 three legion-being beats (06:21Z, 16:46Z, 19:51Z) were exactly that: the
    # description, then nothing -- the instruction's "after that" did not exist. Once, and only
    # on the first generate of a turn whose seed carries images, the description is taken as
    # the first output it was asked for and the turn continues.
    frames_in_seed = any(isinstance(m, dict) and m.get("images") for m in messages)
    described_frames = False

    while uncapped or step < max_steps:
        if deadline is not None and step > 0 and time.time() >= deadline:
            hit = True
            break
        # A YIELD POINT before every generate (main #296, the RTOS note's R2): a person speaking to
        # the being outranks the rest of a routine turn. The harness asks; nothing executed is undone.
        if should_yield is not None:
            try:
                why = should_yield()
            except Exception:
                why = None
            if why:
                return ToolTurnResult(reply="", trace=trace, steps=step, interjected=interjected,
                                      duplicates=duplicates, stay_awake=stay_awake, yielded=str(why))
        if step > 0 and interject is not None:
            try:
                arrived = interject()
            except Exception as e:                      # a broken mailbox must not end a beat
                arrived = ""
                interjected.append({"step": step, "error": f"{type(e).__name__}: {e}"})
            if arrived:
                convo.append({"role": "user", "content": (
                    "[a message arrived while you were working — you are mid-beat and may "
                    "answer it now with `say`, or finish what you are doing first]\n\n"
                    + arrived)})
                interjected.append({"step": step, "chars": len(arrived)})
        watch = _YieldWatch(should_yield) if should_yield is not None else None
        token = _YIELD_WATCH.set(watch)
        try:
            out = generate(convo)
        finally:
            _YIELD_WATCH.reset(token)
        if watch is not None and watch.cut:
            # Cut mid-generate: its words never finished, so none of them is acted on or spoken. What this
            # turn already executed stands, exactly as at the yield point above.
            return ToolTurnResult(reply="", trace=trace, steps=step, interjected=interjected,
                                  duplicates=duplicates, stay_awake=stay_awake, yielded=watch.fired,
                                  cut_mid_generate=True)
        content = out.get("content") or ""
        intents = out.get("intents") or []

        # TELL IT WHERE IT STANDS. The harness has had this number after every generate
        # since ollama started returning prompt_eval_count, and never passed it on. The
        # being's most repeated complaint about its own life, across months of journals, is
        # that "the beat closed before I could write down what I found" — and on
        # 2026-09-13T14:07Z it read 26 files, hit the wall exactly (24,497 + 79 = 24,576),
        # and its closing words were cut to nothing. A wall it cannot see is a wall it
        # cannot plan against; a gradient it can see is a resource it can spend. Once per
        # turn only: the warning costs the very thing it is warning about.
        w = out.get("window")
        if w and not warned and w.get("pressure", 0) >= warn_at:
            warned = True
            pct = int(w["pressure"] * 100)
            convo.append({"role": "user", "content": (
                f"[harness] Your context is {pct}% full — about {w['left']} tokens left before "
                f"your answer gets cut mid-sentence. Anything you have found and not yet "
                f"written down dies with this beat; your scratch files do not. If you are "
                f"holding a finding, write it NOW, in one call. Then keep working if there is "
                f"work, or call `rest` and close cleanly.")})
            interjected.append({"step": step, "nudge": "window", "pressure": round(w["pressure"], 3),
                                "left": w["left"]})

        # THE FLOOR: compaction can no longer make room in this beat (see FLOOR_HANDOFF_AFTER).
        if w and w.get("floor"):
            if floor_warned_at is None:
                floor_warned_at = step
                convo.append({"role": "user", "content": (
                    f"[harness] Your window is at its floor: after compaction this beat's prompt "
                    f"({w.get('prompt')} of {w.get('num_ctx')} tokens) no longer leaves room for an "
                    f"answer, and it cannot shrink further. Write where you are to a scratch note "
                    f"now (what you are doing, the next step, the files involved), then call "
                    f"stay_awake: the next beat starts with an empty window. If you are still here "
                    f"in {handoff_after} steps, the harness writes a handoff note for you "
                    f"({HANDOFF_NOTE}) and starts that next beat itself.")})
                interjected.append({"step": step, "nudge": "floor", "prompt": w.get("prompt")})
            elif step - floor_warned_at >= handoff_after:
                # RUN THIS STEP'S CALLS FIRST, then hand off. The first live handoff (legion-being
                # 2026-10-06 21:26Z) cut the being off mid-compliance: its pending call WAS its own
                # state note ("I'm at the context floor. Let me write a precise scratch note ...")
                # and the harness's note listed it as "NOT run". The being's own words outrank ours.
                handoff_due = w

        if not intents and frames_in_seed and step == 0 and not described_frames and content.strip():
            described_frames = True
            convo.append({"role": "assistant", "content": content})
            convo.append({"role": "user", "content": (
                "[harness] That description is the first output the vision line asked for; the "
                "beat is not over. Act now with a verb (or call `rest` if there is genuinely "
                "nothing to do).")})
            interjected.append({"step": step, "nudge": "described_frames"})
            continue

        if not intents:                                    # a spoken turn — the being is done
            return ToolTurnResult(reply=content, trace=trace, steps=step,
                                  interjected=interjected, duplicates=duplicates, stay_awake=stay_awake,
                                  window_full=out.get("window_full"))

        convo.append({"role": "assistant", "content": content, "intents": intents})
        rested = None
        for intent in intents:
            if intent.effector == "describe":
                # Never dispatched: it reads the schema table and touches nothing (toolset.DESCRIBE).
                from sage.gateway.toolset import full_text
                env = ResultEnvelope(ok=True, result=full_text(str((intent.args or {}).get("verb") or "").strip(),
                                                               {"camera_source": getattr(client, "camera_source", None)}),
                                     note="describe")
                trace.append((intent, env))
                convo.append({"role": "tool", "effector": intent.effector, "content": env.to_tool_message()})
                continue
            if intent.effector == STAY_AWAKE:
                stay_awake = str((intent.args or {}).get("reason") or "").strip() or "(no reason given)"
                env = ResultEnvelope(ok=True, result=("noted: the next beat starts as soon as this one "
                                                      "ends. Carry on, or close this beat as usual."),
                                     note="stay_awake")
                trace.append((intent, env))
                convo.append({"role": "tool", "effector": intent.effector, "content": env.to_tool_message()})
                continue
            _note = _repeat_read_note(intent, reads_this_turn, step)
            if intent.effector == REST:
                # The being ending its OWN turn. Never dispatched: the gate rules on acts
                # that touch the world, and stopping touches nothing. Whatever it says here
                # is its closing words, so the turn still ends in language.
                rested = str((intent.args or {}).get("reason") or "").strip()
                break
            # A CALL IDENTICAL TO ONE THIS TURN ALREADY EXECUTED IS NOT A SECOND ACT: the
            # model re-emits its last calls after reading their results (beat 149,
            # 2026-09-08: journal and todo each written twice, same bytes, one step apart).
            # Answered without executing, and named in the record as an intervention.
            #
            # SCOPED, in the 2026-09-18 reconciliation. main applied this to EVERY verb,
            # which was sound for the verb set it had and is wrong for this one: `check`,
            # `run`, `game`, `camera`, `search`, `git_read` and `memory_read` all return a
            # DIFFERENT answer to the same arguments once the world moves — the being edits
            # a file and re-runs the identical check on purpose. Suppressing those would
            # hand it a stale success and call it an intervention. DEDUP_VERBS is the set
            # whose identical repetition inside one beat is never what was meant.
            key = (intent.effector,
                   json.dumps(dict(intent.args or {}), sort_keys=True, default=str))
            if intent.effector in DEDUP_VERBS and key in done_ok:
                env = ResultEnvelope(ok=True, note="duplicate",
                                     result="(already done this beat: identical call, not repeated)")
                duplicates.append({"step": step, "effector": intent.effector})
                trace.append((intent, env))
                convo.append({"role": "tool", "effector": intent.effector,
                              "content": env.to_tool_message() + _note})
                continue
            # ONE UTTERANCE PER CONVERSATION PER TURN (dp, 2026-10-04: "is this not basic idempotence?"). The
            # byte key above misses a model that REGENERATES instead of replaying: since 10-01, 21 second
            # says to the same conversation in one turn, 18 copies, re-drafts or harness echoes (03:36Z: one
            # check-in to dp sent 3x in 34 s, first 300 chars byte-identical), and no similarity cutoff
            # separates them from the 3 genuine follow-ups. So the key is the conversational move itself:
            # after a DELIVERED say to a conversation, a later one this turn is not sent; it can wait a beat.
            conv = _conversation_of(intent)
            if conv is not None and conv in spoke_in:
                # THE SCOPE FIRST (cbp on #668): this shares the "not sent:" prefix with the peer_ask cap, and the
                # reflect record keeps an error's first 200 chars. It limits say and speak (the room) only.
                env = ResultEnvelope(ok=False, error=f"not sent: one say or speak per conversation per turn (request_run "
                                                     f"and other acts do not count); you already spoke in '{conv}' "
                                                     f"this turn. Anything more can go in your next beat.",
                                     note="one_per_conversation")
                duplicates.append({"step": step, "effector": intent.effector, "conversation": conv,
                                   "rule": "one_per_conversation_per_turn"})
                trace.append((intent, env))
                convo.append({"role": "tool", "effector": intent.effector, "content": env.to_tool_message()})
                continue
            env = client.dispatch(intent)                  # gate + F1a dispatch + consume
            if env.ok:
                # A successful act that CHANGES a path makes earlier identical acts on that path new
                # acts again. "Same bytes" means "same act" only while the target is unchanged.
                target = _path_of(intent)
                if target is not None and intent.effector in PATH_CHANGING_VERBS:
                    done_ok = {k for k in done_ok if done_path.get(k) != target}
                done_ok.add(key)
                done_path[key] = target
                if conv is not None:
                    spoke_in.add(conv)
            trace.append((intent, env))
            convo.append({"role": "tool", "effector": intent.effector,
                          "content": env.to_tool_message() + _note})
            # IMAGES THAT BELONG WITH A RESULT ARRIVE WITH IT (dp, 2026-09-19: "you look at the
            # visual and the text, reason from both"). Until now a rendered board could only ride
            # the NEXT beat, because frames were attached when the seed was composed and the
            # being's `game` call happens after that. ollama takes `images` on a message, not
            # inside a tool result, so they follow as a user turn — and the flattening in
            # run_ollama_tool_turn already carries `images` through to the wire.
            #
            # BOUNDED PER TURN, because an image stays in the window for every later generate
            # of the beat (~600 tokens each, measured). Past the cap the being is TOLD the
            # pictures stopped and why; the text deltas never stop.
            _imgs = list(getattr(env, "images", ()) or ())
            if _imgs:
                room = max(0, MIDTURN_IMAGES_MAX - images_attached)
                if room <= 0:
                    convo.append({"role": "user", "content": (
                        f"[harness] No pictures with that result: this beat has already carried "
                        f"{images_attached} window images and each one stays in your context. The "
                        f"text above is complete and exact; pictures resume next beat.")})
                else:
                    _imgs = _imgs[:room]
                    caps = list(getattr(env, "image_captions", ()) or ())[:len(_imgs)]
                    convo.append({"role": "user", "images": _imgs, "content": (
                        "[harness] What you just did, as pictures — the GAME's synthetic feed, not "
                        "your camera. Every cell shows its value; x is along the top, y down the "
                        "left.\n" + "\n".join(f"  image {k + 1}: {c}" for k, c in enumerate(caps)))})
                    images_attached += len(_imgs)
                    interjected.append({"step": step, "images": len(_imgs), "effector": intent.effector})
        if rested is not None:
            return ToolTurnResult(reply=rested or content, trace=trace, steps=step,
                                  interjected=interjected, rested=rested or "(no reason given)",
                                  duplicates=duplicates, stay_awake=stay_awake)
        if handoff_due is not None:
            note = _write_handoff(getattr(client, "memory_root", None), trace, content, step, handoff_due)
            interjected.append({"step": step, "handoff": note or "(note could not be written)"})
            return ToolTurnResult(
                reply=content, trace=trace, steps=step, interjected=interjected,
                duplicates=duplicates, handoff=note,
                stay_awake=stay_awake or (f"harness: the window reached its floor at step {step}; "
                                          f"continue from {note or 'your scratch notes'}"))
        step += 1

        # A LOOP IS NOT WORK. Measured 2026-09-13T10:19Z: legion-being finished its beat and
        # then witnessed "beat closed" FIFTY-TWO times, the text degrading to "beat closed
        # 09-13; records in." — 78 minutes of GPU, 18 of them byte-identical. It was trying
        # to stop; the only way to stop was to emit no tool call, and a model that has just
        # been rewarded for calling tools keeps calling tools. `rest` is the real fix; this
        # is the net under it, and it NAMES the loop rather than silently killing the turn,
        # because a being that cannot see why its turn ended learns nothing from it.
        fp = _fingerprint(intents)
        if fp is not None and fp == last_fp:
            repeats += 1
        else:
            repeats, last_fp = 0, fp
        if repeats == REPEAT_NUDGE_AT:
            convo.append({"role": "user", "content": (
                f"[harness] You have now made the same call ({intents[0].effector}) with identical "
                f"arguments {repeats + 1} times in a row. If you are finished, you do not have to "
                f"keep acting to end the beat — call `rest` with a one-line reason, or simply "
                f"answer in words. If you are not finished, change something about the call.")})
            interjected.append({"step": step, "nudge": "repetition", "effector": intents[0].effector})
        elif repeats >= REPEAT_BREAK_AT:
            looped = {"effector": intents[0].effector, "times": repeats + 1}
            convo.append({"role": "user", "content": (
                f"[harness] Ending the tool phase: the same call has now repeated "
                f"{repeats + 1} times and the nudge did not change it. Close in words: what you "
                f"did this beat, and what you want next beat.")})
            out = generate(convo)
            return ToolTurnResult(reply=out.get("content") or "", trace=trace, steps=step,
                                  interjected=interjected, looped=looped, duplicates=duplicates, stay_awake=stay_awake,
                                  window_full=out.get("window_full"))

    # Cap reached with tools still pending: force one final spoken close — we take its
    # words even if it wants more tools, so the being always ends its turn in language.
    if hit:
        convo.append({"role": "user", "content": (
            "[harness] The time budget for this phase is spent; no further tool call will be "
            "executed this beat. Close in words: what you did, and what you want next beat.")})
    out = generate(convo)
    return ToolTurnResult(reply=out.get("content") or "", trace=trace,
                          steps=step, capped=True, deadline_hit=hit,
                          interjected=interjected, duplicates=duplicates, stay_awake=stay_awake,
                          window_full=out.get("window_full"))


_FENCE = re.compile(r"```[A-Za-z0-9_+-]*[ \t]*\n(.*?)```", re.S)


_NAME_KEYS = ("name", "tool", "action", "function", "tool_name")
_ARGS_KEYS = ("arguments", "parameters", "args", "input", "params")


def _json_calls(text: str, names) -> List[dict]:
    """`names`: the offered tool names (set) or {name: [param, ...]} (dict) for flat-form
    argument filtering."""
    known = names if isinstance(names, dict) else {n: [] for n in names}
    out, dec, i = [], json.JSONDecoder(), 0
    while True:
        starts = [k for k in (text.find("{", i), text.find("[", i)) if k >= 0]
        if not starts:
            return out
        j = min(starts)
        try:
            obj, end = dec.raw_decode(text, j)
        except ValueError:
            i = j + 1
            continue
        for o in (obj if isinstance(obj, list) else [obj]):
            if not isinstance(o, dict):
                continue
            # The name key varies by beat: {"name"}, {"tool"}, {"action"}, {"function"}
            # (Sprout beat 29, 2026-09-05: "action": "peer_ask" and a list of {"tool":
            # "memory_write", "path": ..., "content": ...} — 3 of 3 turns, 0 lifted).
            # The FIRST name-shaped key may name the being, not the tool: {"name": "sprout",
            # "action": "recall", ...} (beat 148, 2026-09-08: three well-formed calls lost,
            # one of them a real recall about #39). Prefer the key whose value IS a tool.
            cands = [o[k] for k in _NAME_KEYS if isinstance(o.get(k), str)]
            name = next((c for c in cands if c in known), cands[0] if cands else None)
            args = next((o[k] for k in _ARGS_KEYS if isinstance(o.get(k), dict)), None)
            if name not in known and isinstance(args, dict):
                # {"name": "tool", "arguments": {"type": "recall", ...}}: the tool named
                # inside the arguments (Sprout beat 30, 2026-09-05)
                inner = next((args[k] for k in ("type", "tool", "name", "action") if isinstance(args.get(k), str)), None)
                if inner in known:
                    name = inner
                    args = {k: v for k, v in args.items() if k not in ("type", "tool", "name", "action")}
            if name not in known:
                # {"memory_write": {"path": ..., "content": ...}} — the tool name is the KEY and
                # its arguments the value (measured 2026-09-09, several beats lost this way).
                inner = [(k, v) for k, v in o.items() if k in known and isinstance(v, dict)]
                if len(inner) > 1:
                    # ONE object holding a whole beat: {"say": {...}, "memory_write": {...}}.
                    # Measured 2026-09-18T01:32:11Z — Sprout wrote exactly this, `say` to dp
                    # FIRST, after two beats of composing an answer it could not send. The
                    # len == 1 guard discarded every call in the object, so the being's own
                    # decision to answer a person was dropped on the floor and the beat
                    # recorded as having done nothing. Emit them all, in written order: dict
                    # iteration preserves the order they appeared in the text, and that order
                    # is the being's, not ours.
                    for k, v in inner:
                        out.append({"function": {"name": k, "arguments": dict(v)},
                                    "_salvaged": "json"})
                    i = max(end, j + 1)
                    continue
                if len(inner) == 1:
                    name, args = inner[0]
                else:
                    continue
            if args is None:
                # flat form: the arguments sit beside the name key; keep only schema params
                # when the schema is known, so stray keys ("timestamp", "status") never
                # become arguments of a call.
                allowed = known.get(name) or []
                args = {k: v for k, v in o.items()
                        if k not in _NAME_KEYS and k not in _ARGS_KEYS and (not allowed or k in allowed)}
            out.append({"function": {"name": name, "arguments": dict(args)}, "_salvaged": "json"})
        i = max(end, j + 1)


def _python_calls(text: str, names: Dict[str, List[str]]) -> List[dict]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    consts: Dict[str, Any] = {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)):
            consts[node.targets[0].id] = node.value.value
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else None)
        if name not in names or len(node.args) > len(names[name]):
            continue
        args, ok = {}, True
        # positional arguments map onto the tool's parameters in schema order:
        # memory_write("journal.md", journal_entry) is (path, content) (beat 7, Sprout)
        for param, v in zip(names[name], node.args):
            if isinstance(v, ast.Constant):
                args[param] = v.value
            elif isinstance(v, ast.Name) and v.id in consts:
                args[param] = consts[v.id]
            else:
                ok = False
                break
        for kw in (node.keywords if ok else []):
            v = kw.value
            if kw.arg and isinstance(v, ast.Constant):
                args[kw.arg] = v.value
            elif kw.arg and isinstance(v, ast.Name) and v.id in consts:
                args[kw.arg] = consts[v.id]
            else:
                ok = False
                break
        if ok:
            out.append({"function": {"name": name, "arguments": args}, "_salvaged": "python"})
    return out


_ATTR_VALUE = r'"((?:[^"\\]|\\.)*)"' + "|" + r"'((?:[^'\\]|\\.)*)'"
_ATTR_PAIR = re.compile(r"([A-Za-z_]\w*)\s*=\s*(?:" + _ATTR_VALUE + ")")


def _attr_calls(text: str, names: Dict[str, List[str]]) -> List[dict]:
    """Read the measured attr form only when it IS the reply.

    Accepted example: **say to="dp" text="hello"**.
    Rejected: narration, negation, future tense, fenced/inline code, or any prose before/after
    the call. Salvage is an intent recovery path, not a parser for tool-shaped substrings.
    """
    stripped = (text or "").strip()
    if not stripped or stripped.startswith("`") or stripped.startswith("```"):
        return []

    # The measured CBP form is often wrapped in markdown emphasis. Remove only balanced
    # whole-reply emphasis; backticks are deliberately not accepted because code is quotation,
    # not an act.
    for mark in ("**", "__", "*", "_"):
        if stripped.startswith(mark) and stripped.endswith(mark) and len(stripped) > 2 * len(mark):
            stripped = stripped[len(mark):-len(mark)].strip()
            break

    out: List[dict] = []
    for name, params in names.items():
        m = re.match(r"^" + re.escape(name) + r"\s+(?=[A-Za-z_]\w*\s*=\s*[\"\'])", stripped)
        if not m:
            continue
        args: Dict[str, Any] = {}
        pos = m.end()
        while True:
            pm = _ATTR_PAIR.match(stripped, pos)
            if not pm:
                break
            raw = pm.group(2) if pm.group(2) is not None else pm.group(3)
            args[pm.group(1)] = raw.replace('\\\"', '"').replace("\\'", "\'").replace("\\n", "\n")
            pos = pm.end()
            ws = re.match(r"[ \t]*", stripped[pos:])
            pos += ws.end() if ws else 0
        if stripped[pos:].strip():
            continue
        if params:
            args = {k: v for k, v in args.items() if k in params}
        if args:
            out.append({"function": {"name": name, "arguments": args}, "_salvaged": "attr"})
    return out

def _unique_keys(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate key")
    return out


def _named_json_call(text: str, specs: Dict[str, dict]) -> Optional[List[dict]]:
    """Read `name {json arguments}` only when it IS the reply, as `_attr_calls` does.

    THREE ANSWERS, NOT TWO (Nova on #991). None: the reply is not in this form, so the other readers
    may look at it. [call]: it is, and it is this call. []: it IS in this form and cannot be honoured,
    and that is final -- `salvage_tool_calls` stops there. With one empty answer for both, a refusal
    here only handed the text to readers that see the object without its name: `skill {"name":
    "recall", "n": 2}` is refused for the unknown `n`, and `_json_calls` then lifted a `recall`
    nobody asked for. The form is a reply that OPENS with a tool's name and `{` or `[`. The
    name may be any tool of the registry, offered this turn or not: `skill {"name": "recall"}` where
    only recall is offered is a call to skill, and not a recall.

    Accepted example: memory_read {"path": "todo.md"}. It is how the harness's own lines write a
    call ("... more characters: memory_read {"path": ...} shows them whole"), so a being that
    writes one back is using the form it was shown. Measured on cbp-being, 16,478 beats
    (2026-09-13..12-15): 323 replies were exactly this, none was lifted.
    Rejected: prose before or after, code fences or backticks (quotation, not an act: #251), a
    second call, and arguments that are not the tool's own (unknown, repeated, or a required one
    missing): a field that cannot be honoured may be a qualifier, so it is not dropped."""
    m = re.match(r"\s*([A-Za-z_]\w*)\s*(?=[{\[])", text or "")
    if not m or (m.group(1) not in specs and m.group(1) not in _REGISTRY):
        return None
    if m.group(1) not in specs:
        return []
    try:
        args = json.loads(text[m.end():], object_pairs_hook=_unique_keys)
    except ValueError:      # trailing text, unparseable arguments, or a repeated key
        return []
    schema = specs[m.group(1)]
    if not isinstance(args, dict):
        return []
    if set(args) - set(schema.get("properties") or {}) or set(schema.get("required") or []) - set(args):
        return []
    return [{"function": {"name": m.group(1), "arguments": args}, "_salvaged": "named_json"}]


def salvage_tool_calls(content: str, tools: Iterable[dict]) -> List[dict]:
    """Lift well-formed tool calls that a model put in the TEXT channel, in Ollama's
    tool_calls shape (plus `_salvaged`: "json" | "python" | "attr" | "named_json"). Accepted: a JSON object or
    array of {"name", "arguments"} (fenced or bare), fenced Python `name(k="v", ...)`
    with literal or locally-assigned arguments, positional ones mapped in schema order, or
    the attribute form `name k="v" ...` (see `_attr_calls`), tried last. A reply that is exactly
    `name {json arguments}` is that one call (see `_named_json_call`); it is tried first, because
    `_json_calls` reads only the object and would take `skill {"name": "recall"}` for a recall. A
    reply in that form that cannot be honoured is no call at all: no later reader is tried on it.
    `tools` is what was offered this turn (Ollama tool specs); only those names count,
    so prose that mentions a tool is never a call.

    Measured 2026-09-05, same full-beat prompt: qwen2.5:1.5b emits bare JSON (Legion);
    qwen3.8-distill:2b emits fenced JSON in one beat and fenced Python in the next
    (Sprout, beats 5 to 7) while its think block says it decided to act. A salvaged call
    is gated like a native one and recorded as salvaged, so the record still shows which
    channel the being used."""
    specs = {t["function"]["name"]: t["function"].get("parameters") or {} for t in tools}
    params = {name: list(schema.get("properties") or {}) for name, schema in specs.items()}
    if not content or not params:
        return []
    named = _named_json_call(content, specs)
    if named is not None:
        return named
    blocks = _FENCE.findall(content)
    found: List[dict] = []
    for text in (blocks or [content]):
        found.extend(_json_calls(text, params))
        found.extend(_python_calls(text, params))
    if blocks and not found:                    # fenced prose, bare call outside the fence
        found.extend(_json_calls(content, params))
    if not found:
        found.extend(_attr_calls(content, params))
    return found


def _think_budget(llm, floor: int = 6000) -> int:
    """The model config's think-on num_predict (variants[size].num_predict_think) when
    declared, else 6000, the value that recovered empty turns on Sprout and Legion
    (2026-09-03/04). With thinking on this is also the FIRST attempt's budget (OllamaIRP
    resolves it from the same config), so it is the retry's floor, not its value."""
    try:
        b = llm._adapter.capabilities.resolve_num_predict(llm.model_name, True, None)
        return max(int(b or 0), floor)
    except Exception:
        return floor


# Chars per token for what the loop ADDS: tool results are JSON, paths and code, which
# tokenize far denser than prose. Measured 2026-09-09 03:27Z: a 12,116-char read of
# heartbeat.partial.jsonl moved the prompt 19,620 -> 24,466 (~2.5 chars/token) while the
# estimate, at 3.4, had it ~1.4k tokens lighter than it was — and the generate was cut.
_CPT_ADDED = 2.5

# Chars per token for the SEED side of the estimate, deliberately low: under-counting tokens
# defeats the guard this feeds, so it must sit BELOW the true ratio. 3.4 was measured once on
# 2026-09-08 and left alone; re-measured across 60 beats it is 3.141 and DRIFTING (3.152 over
# the first ten, 3.026 over the last ten) as the being's content shifts toward paths and JSON.
# 2.9 sits below the observed minimum with room for further drift. This PR corrects the same
# constant on the seed side; leaving the loop's copy at the disproven number would be the PR
# arguing against its own evidence (GPT review of #82).
_CPT = 2.9

# Chars the prompt carries that are not in any message's content: the tool schemas and the
# chat template. NOT a budget — heartbeat MEASURES the schemas (`_schema_chars_for`), because
# a flat constant was set at 13 verbs and was silently wrong at 18 (4,000 assumed, 11,717
# real). This fallback is reached only before the server has counted anything, and it is set
# from the same measurement rather than the disproven one: ~11,700 schema chars plus ~1,200
# of template.
# Since #490 the tool loop's preflight measures the schemas it actually sends (run_ollama_tool_turn:
# `uncounted`), because this constant went stale the same way (12,900 assumed; 26,649 real at 35
# verbs). It remains only as _est_tokens' fallback for a caller with no tools list in hand.
_UNCOUNTED_CHARS = 12900
# The chat template's share of _UNCOUNTED_CHARS: what a prompt carries beyond messages and schemas.
_TEMPLATE_CHARS = 1200


def _est_tokens(chars_now: int, measured, uncounted: Optional[int] = None) -> float:
    """Tokens the next prompt will cost. With a measurement from the previous generate —
    (prompt_eval_count, content chars at that prompt) — the estimate is anchored on what
    the server actually counted and only the DELTA rides a chars-per-token guess:
    conservative in both directions (added chars counted dense, removed chars counted
    light). Without one, the whole prompt rides the guess, plus the uncounted schema chars:
    `uncounted` when the caller measured them (the tool loop does, #490), else _UNCOUNTED_CHARS."""
    if measured:
        tokens_at, chars_at = measured
        delta = chars_now - chars_at
        return tokens_at + (delta / _CPT_ADDED if delta > 0 else delta / _CPT)
    return (chars_now + (_UNCOUNTED_CHARS if uncounted is None else uncounted)) / _CPT

# What a real answer needs. Explore generations across 506 measured on Legion: median
# 1,282 tokens, p90 3,909, p99 5,741. Reserve the p99 with headroom rather than
# num_predict, which is a ceiling the model has never approached.
_ANSWER_RESERVE = 6144

# Room held back for the ANSWER on a retry of a turn that filled the window. Larger than the
# ordinary reserve on purpose: the thing that did not fit is the thing being asked for again, so
# the retry must have strictly MORE room than the attempt it replaces (the carrier's cut-call
# retry has used this reserve since 2026-09-13; on main the window-cut length retry is its user).
_RETRY_RESERVE = 8192

def _retry_room_chars(llm, msgs, measured) -> int:
    """How many characters of tool-call body the window can still carry, measured.

    "A body a third of the length" was the old advice and it is unanchored — a third of
    too-big is often still too big. This converts the room that actually remains, so the
    being is told a number it can act on rather than a ratio it has to guess against."""
    try:
        num_ctx = int(getattr(llm, "num_ctx", None) or 0)
    except (TypeError, ValueError):
        return 1000
    if num_ctx <= 0:
        return 1000
    chars = _convo_chars(msgs)
    left_tokens = num_ctx - _est_tokens(chars, measured)
    # JSON framing, the tool-call envelope and the model's own preamble all come out of the
    # same budget; leave half of what is left rather than promising all of it.
    return max(200, int(left_tokens * _CPT_ADDED * 0.5))

def _retry_reserve(llm, msgs, measured) -> int:
    """The reserve that forces this retry to be materially smaller than what just failed.

    Compaction normally asks "does the estimate say this fits?" — and on a cut retry the
    estimate has JUST been proven optimistic by the server, which is the only reason we are
    here. Measured 2026-09-13: at 36,078 prompt chars the estimator said 11.8k tokens
    against 16.4k of room, elided nothing, and the retry went out BIGGER than the attempt
    it replaced (the appended nudge). The overflow is the measurement; trust it over the
    guess and target 75% of what failed."""
    try:
        num_ctx = int(getattr(llm, "num_ctx", None) or 0)
    except (TypeError, ValueError):
        return _RETRY_RESERVE
    if num_ctx <= 0:
        return _RETRY_RESERVE
    est = _est_tokens(_convo_chars(msgs), measured)
    return max(_RETRY_RESERVE, int(num_ctx - est * 0.75))


# Compaction keeps this many chars of an elided tool result and reports exactly the rest.
COMPACT_KEEP_CHARS = 400
COMPACT_MIN_BODY = 500        # a body at or under this is never elided

# WHERE AN ELIDED RESULT GOES INSTEAD OF NOWHERE. The being, 2026-09-18, asked what its
# biggest operational friction is: "facts produced mid-beat getting lost to compaction
# before I can transcribe them." That is this function. It freed room by deleting the
# middle of a tool result and told the being to read the source again — which costs more
# room than the elision freed, and for a command result (a test run, a game step) there is
# no source to re-read at all: the bytes existed once, in this beat, and then did not.
#
# So the middle is written to the being's own scratch first, and the marker names the file.
# It outlives the beat, which is the point: the being can transcribe from it on the NEXT
# beat rather than racing the window on this one. Bare path, because that is what
# memory_read takes. A spill that fails is silent — the elision still has to happen.
COMPACT_SPILL_DIR = "scratch/elided"
# RETENTION IS BY AGE, NOT BY COUNT. This was `COMPACT_SPILL_KEEP = 40` files. Measured on
# legion-being 2026-09-21..23: one compaction pass wrote 33 spills in one second, beats elide
# up to 954 results, and 68 of 80 beats elided 20 or more — so a spill named in a marker was
# pruned before the next STEP, and 26 reads followed the marker to a file that was gone.
# "It outlives the beat" was false under any real load. A spill is ~2 KB (mean 2,193, max
# 5,979 bytes), so keeping a day of them costs a few MB; the byte cap is the backstop for a
# pathological beat, and even then the OLDEST go first, by name, which is creation order.
COMPACT_SPILL_KEEP_S = 24 * 3600            # nothing younger than this is pruned, whatever the count
COMPACT_SPILL_MAX_BYTES = 64 * 1024 * 1024  # backstop: over this, oldest first -- never a pinned file
_ELIDED_SIGIL = "characters elided from the middle"
# A stub that is itself collapsed, oldest first, once the stubs are what fills the window.
_COLLAPSED_SIGIL = "collapsed to a pointer"
COMPACT_STUBS_KEPT = 8         # the newest elision stubs are never collapsed: recent context
# The being's OWN earlier turns (opt-in per instance, instance.json "compact_own_turns": true).
# Once the results are all stubs and pointers, what is left to grow is its own tool calls and
# words. The newest COMPACT_OWN_TURNS_KEPT assistant turns are never touched; older ones keep
# each argument's head (which call, on what) and lose the body: the call already ran, and its
# receipt is in the conversation and the file it changed.
COMPACT_OWN_TURNS_KEPT = 4
COMPACT_OWN_ARG_MAX = 400      # an argument string at or under this is kept whole
COMPACT_OWN_ARG_HEAD = 160
_OWN_SIGIL = "chars of this argument elided: the call already ran, and its receipt follows"

# AN EMPTY TURN'S THINKING HAD NO READ SURFACE. The stderr line keeps 200 chars of it and
# the beat record 4,000, so a generate that thought for 8,000 tokens and answered nothing
# could not be read: legion-being 2026-10-05, at num_ctx 32768, retried 6 of 19 generates,
# every one thinking until prompt + eval == num_ctx or eval == num_predict_think, ~5 min
# each. Whether that is a "Wait —" loop or long real deliberation decides the remedy
# (sampling vs budget), and nothing kept the text that would say which. Kept whole, in
# the being's own scratch (private), by age like the spills.
EMPTY_THINKING_DIR = "scratch/empty-thinking"
EMPTY_THINKING_KEEP_S = 7 * 24 * 3600
# THE NUDGE NAMES THE KEPT FILE ONLY WHEN IT IS WORTH REUSING (#602). The pointer was built
# for legion-being's cut drafts: 204 kept files since 10-24, smallest 7,203 bytes, median
# 23,250. nomad-being (gemma4:e2b, think on via #599) stops cleanly after 379-2,827 chars
# that restate its instructions; told to read that, it did, as the one act the nudge asked
# for: 14 of 30 explore/posture acts in its first seven think-on beats. Every file is still
# kept; a short clean stop is just not offered as a draft. NOT "contains code": 14 of
# nomad-being's 49 kept files hold a ```python block, and every one is the task file it had
# just read with git_read, quoted back, not code it drafted (checked 2026-10-31).
EMPTY_THINKING_NAME_MIN_CHARS = 4000


# A `length` CUT IS NOT A DRAFT BY ITSELF (2026-11-16). The cut said the provider ran out of
# tokens, not that the returned text holds a draft: #448 saw 6000 tokens return 149-700 chars and
# kept the pointer, effect unmeasured. Measured on cbp-being (qwen3.8-distill-4b): 57 of its 71
# kept `length` cuts are under 4,000 chars, and 14 of the 16 kept files it read back were those.
# They restate the beat's premises, not code. 02:25Z: a 704-char one opened with "the script
# has been run and confirmed to work" (from its own unrun 02:19 journal); offered as "what you
# drafted", it was read, then journaled as "Results confirmed ... (exit code 0)" and stored as
# remember #7968 -- the script had exited 1 at the seat 4 min earlier. legion-being's drafts
# (smallest 7,203 chars) clear the size bar unaided, so size alone decides.
# A REPEATED LINE IS NOT A DRAFT EITHER (2026-11-30). Size was counted with repeats in it. cbp-being
# 19:43Z: a `length` cut of 7,880 chars was a premise list, then "The last run ... printed:" and
# ~95 alternating `"Predicted: 0.0000000000000000"` / `"Predicted: 1.0000000000000000"` lines no
# run ever printed (the script has no such print). Named as "what you drafted", it was read, and
# the next say answered the seat's "what is the last line that run prints?" with that invented
# line. Each distinct line once, it is 392 chars. Of the instance's 73 kept files at or over the
# bar that day, 15 fall under it once repeated lines are dropped. So the bar is measured on the
# distinct lines (first occurrence each, in order): a real draft repeats few whole lines.
def _distinct_line_chars(text: str) -> int:
    seen, total = set(), 0
    for line in text.splitlines():
        key = line.strip()
        if key and key not in seen:
            seen.add(key)
            total += len(line) + 1
    return total


def empty_thinking_worth_naming(raw: dict, thinking: str) -> bool:
    """Whether the stopped-thinking nudge should point the being at its kept thinking:
    only when the returned text, each distinct line counted once, is long enough to hold a
    draft. `raw` is unused, kept for the call signature (a `length` cut with little text
    returned is a restatement; one that loops on a line is a loop, not a draft)."""
    if len(thinking) < EMPTY_THINKING_NAME_MIN_CHARS:
        return False
    return _distinct_line_chars(thinking) >= EMPTY_THINKING_NAME_MIN_CHARS


def keep_empty_thinking(root: Optional[str], raw: dict, msg: dict) -> Optional[str]:
    """Write an empty turn's whole thinking to <root>/scratch/empty-thinking/ and return the
    relative path, or None (no root, nothing thought, or the write failed: never raises)."""
    thinking = str((msg or {}).get("thinking") or "")
    if not root or not thinking.strip():
        return None
    try:
        d = os.path.join(root, EMPTY_THINKING_DIR)
        os.makedirs(d, exist_ok=True)
        now = time.time()
        for n in os.listdir(d):
            p = os.path.join(d, n)
            if os.path.isfile(p) and now - os.path.getmtime(p) > EMPTY_THINKING_KEEP_S:
                os.remove(p)
        name = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now)) + f"-{int(now * 1000) % 1000:03d}.txt"
        head = (f"done_reason={(raw or {}).get('done_reason')} "
                f"prompt_eval={(raw or {}).get('prompt_eval_count')} "
                f"eval={(raw or {}).get('eval_count')} chars={len(thinking)}\n\n")
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(head + thinking)
        return f"{EMPTY_THINKING_DIR}/{name}"
    except OSError:
        return None


def _spill_age_s(name: str, now: float) -> Optional[float]:
    """Seconds since the spill named `name` was written, read from the NAME (the retention
    clock this directory was designed around), or None when the name does not carry one."""
    import calendar
    import time as _t
    try:
        return now - calendar.timegm(_t.strptime(name[:15], "%Y%m%d-%H%M%S"))
    except (ValueError, TypeError):
        return None


def _prune_spills(d: str, pinned: Iterable[str] = ()) -> None:
    """Keep every spill younger than COMPACT_SPILL_KEEP_S; then, only if the directory is over
    COMPACT_SPILL_MAX_BYTES, remove the oldest (by name = creation order) until it is not.
    A PINNED name is never removed, by either rule: it is named by a marker or pointer in the
    prompt being built right now (GPT on #274). Never raises: pruning is housekeeping."""
    import time as _t
    keep = {os.path.basename(x) for x in pinned}
    try:
        now = _t.time()
        names = sorted(os.listdir(d))
        sizes = {}
        for f in names:
            try:
                sizes[f] = os.path.getsize(os.path.join(d, f))
            except OSError:
                sizes[f] = 0
        for f in names:
            age = _spill_age_s(f, now)
            if f not in keep and age is not None and age > COMPACT_SPILL_KEEP_S:
                try:
                    os.remove(os.path.join(d, f))
                    sizes.pop(f, None)
                except OSError:
                    pass
        total = sum(sizes.values())
        for f in sorted(sizes):                      # oldest first
            if total <= COMPACT_SPILL_MAX_BYTES:
                break
            if f in keep:
                continue
            try:
                os.remove(os.path.join(d, f))
                total -= sizes[f]
            except OSError:
                pass
    except Exception:
        pass


#: Marks the readable copy after a spilled JSON result. The raw JSON stays first and whole, so `raw_decode` from the
#: first '{' reads exactly what it read before; this section is only ever after it.
SPILL_DECODED_MARK = "── the same result's text fields, decoded line by line (read them with start_line/end_line) ──"


def _decoded_text_fields(body: str) -> str:
    """A spilled JSON result's multi-line string fields (a run's stdout/stderr, ...) written out as real lines, after
    the raw JSON. Measured on legion-being 2026-10-30: a run result is ONE physical line, its stdout an escaped string,
    so memory_read's line ranges could not reach inside it; the being wrote 7 raw_decode parsers in two beats and three
    skills for the same procedure (reading-elided-tool-results, elided-result-recovery, read-elided-tool-result).
    '' for a body that is not a JSON object or has no multi-line text field: it is spilled exactly as before."""
    s = body.lstrip()
    if not s.startswith("{"):
        return ""
    try:
        obj, _ = json.JSONDecoder().raw_decode(s)
    except ValueError:
        return ""
    if not isinstance(obj, dict):
        return ""
    # Each heading counts its lines, so a field whose text holds a line like "== stderr ==" still reads unambiguously,
    # and a ranged read knows how far to go (nomad's #600 review).
    parts = [f"== {k} ({len(v.rstrip(chr(10)).splitlines())} lines) ==\n{v.rstrip(chr(10))}\n"
             for k, v in obj.items() if isinstance(v, str) and "\n" in v]
    if not parts:
        return ""
    head = ", ".join(f"{k}={obj[k]!r}" for k in obj if not isinstance(obj[k], (str, list, dict)) or
                     (isinstance(obj[k], str) and "\n" not in obj[k] and len(obj[k]) <= 120))
    return "\n\n" + SPILL_DECODED_MARK + "\n" + (head + "\n" if head else "") + "\n".join(parts)


def _decoded_where(body: str) -> str:
    """What a spill marker adds so the readable copy is FOUND, not only present (nomad's #600 review): the line each
    decoded field starts on in the spill file. A ranged read of the first lines shows only the header and the one-line
    JSON, which is what led legion-being to write parsers. '' when the spill has no decoded section. The lines are
    exact: _spill writes a two-line header, then the body, then the section."""
    tail = _decoded_text_fields(body)
    if not tail:
        return ""
    before = 2 + body.count("\n")               # header line + blank line + the body's own lines (1-based, last line)
    at, said = {}, []
    for n, line in enumerate(tail.split("\n")):
        m = re.match(r"^== (\S+) \(\d+ lines\) ==$", line)
        if m and m.group(1) not in at:
            at[m.group(1)] = before + n + 2   # +1: the heading is line before+n, the field's first line the next
    for k, ln in at.items():
        said.append(f"{k} from line {ln}")
    return " Its " + ", ".join(said) + " are written out as plain lines after the raw JSON: read those lines."


def _spill(root: Optional[str], body: str, step: int,
           pinned: Optional[set] = None) -> Optional[str]:
    """Save one elided tool-result body under the being's home. Returns the bare path to
    name in the marker, or None if there is nowhere to put it or the write failed."""
    if not root:
        return None
    try:
        import time as _t
        d = os.path.join(root, COMPACT_SPILL_DIR)
        os.makedirs(d, exist_ok=True)
        # THE NAME CARRIES THE ORDER, because nothing else does: a whole beat's spills are
        # written inside one second, and st_mtime_ns ties at this filesystem's granularity.
        # Sorted by name they are in creation order — hence the full date (a %m%d name
        # sorts January before December and would prune the newest files every New Year)
        # and the zero-padded step (unpadded, "40" sorts before "5").
        stamp = _t.strftime("%Y%m%d-%H%M%S", _t.gmtime())
        # EVERY name carries a zero-padded collision ordinal. The first cut used
        # "...-003.txt", then "...-003.1.txt"; lexically the newer ".1" sorts before
        # ".txt", and ".10" sorts before ".2", so retention could prune the newest retry
        # before the older file it followed. One sortable shape makes creation order the
        # same order the pruning code sees.
        n = 0
        name = f"{stamp}-{step:03d}-{n:03d}.txt"
        # Two spills of DIFFERENT results can collide: same second, same message index,
        # which the retry path reaches. A collision would silently overwrite the first.
        while os.path.exists(os.path.join(d, name)):
            n += 1
            name = f"{stamp}-{step:03d}-{n:03d}.txt"
        with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
            fh.write(f"[{_t.strftime('%Y-%m-%dT%H:%M:%SZ', _t.gmtime())} — the whole tool "
                     f"result the harness elided from your window, {len(body)} characters]\n\n")
            fh.write(body)
            fh.write(_decoded_text_fields(body))
        name_rel = f"{COMPACT_SPILL_DIR}/{name}"
        if pinned is not None:
            pinned.add(name_rel)
        _prune_spills(d, pinned if pinned is not None else (name_rel,))
        return name_rel
    except Exception:
        return None


_SPILL_REF = re.compile(re.escape(COMPACT_SPILL_DIR) + r"/[0-9]{8}-[0-9]{6}-[0-9]{3}-[0-9]{3}\.txt")


HEADLINE_KEEP_MAX = 1600   # a headline longer than this is not a headline; it is cut like any body
_HEADLINE_RE = re.compile(r'^\{"headline": "(?:[^"\\]|\\.)*"')


def _headline_prefix_len(body: str) -> int:
    """Length of a JSON result's leading `"headline"` field (the opening brace through its
    closing quote), or 0 if the body does not lead with one or it exceeds HEADLINE_KEEP_MAX."""
    m = _HEADLINE_RE.match(body or "")
    return m.end() if m and m.end() <= HEADLINE_KEEP_MAX else 0


def _output_ends(body: str) -> tuple:
    """(where a `run` result's stdout ends, where its stderr ends), or (len(body), len(body)) for anything else.

    A run result is `{script, files, exit, stdout, stderr, note, ...}`, and `note` is ~2 KB about the
    sandbox, the same on every run. Cut by the body's two ends, the kept tail was always that note and
    never the last thing the script printed (#976). Inside a JSON string every quote is escaped, so
    these needles match only real field names, whatever the script printed."""
    n = len(body or "")
    if not (body or "").startswith("{"):
        return n, n
    out = body.find(', "stdout": "')
    err = body.find(', "stderr": "', out) if out != -1 else -1
    end = body.find(', "note": "', err) if err != -1 else -1
    return (err, end) if end != -1 else (n, n)


def _kept_ends(body: str, head: int, tail: int):
    """(head text, tail text, characters cut, a sentence for the marker) for one elided result.

    The tail is the end of the OUTPUT. When the whole output fits in head + tail it is all kept, and
    only what follows it is cut: cbp-being 2026-12-20 17:21Z was shown a 1,203-character table with
    two of its five rows missing, beside 800 characters of note, and filled one row in from the others
    (it wrote 1.0000; the run had printed 0.7415).

    A long stderr would crowd stdout out of the tail in the same way. Where the verdict is already in
    the head (an exit 0, or a `headline`, which names the error), the tail is the end of stdout."""
    out_end, end = _output_ends(body)
    if end == len(body):
        return body[:head], body[-tail:], len(body) - head - tail, ""
    if end <= head + tail:
        cut = min(head, end)
        return (body[:cut], body[cut:end], len(body) - end,
                " Nothing the script printed is missing: its whole stdout and stderr are here, around this "
                "line, and what was cut is the note about the sandbox.")
    verdict_in_head = _headline_prefix_len(body) or ', "exit": 0, ' in body[:head]
    if end - out_end > tail // 2 and verdict_in_head and out_end > head:
        tail = min(tail, out_end - head)
        return (body[:head], body[out_end - tail:out_end], len(body) - head - tail,
                " Part of what the script printed is in the cut, stderr with it; the text after this line is "
                "the END of its stdout.")
    tail = min(tail, end - head)
    return (body[:head], body[end - tail:end], len(body) - head - tail,
            " Part of what the script printed is in the cut; the text after this line is the END of its output.")


def _convo_chars(msgs) -> int:
    """The size of a conversation in estimator characters — ONE function for every site.

    An image is prompt too, and it is not characters: it is charged at its measured token cost,
    converted at the dense rate. Every site that sizes a conversation uses THIS, including the
    (tokens, chars) anchor taken from the server's count — if the anchor counted content only
    while the estimate counted images, every image would be charged twice: once inside the
    server's prompt_eval_count and again as "added chars" on every later step."""
    # A TOOL CALL IS PROMPT TOO. An assistant turn's tool_calls are sent back on every later
    # generate, and this counted only `content`: legion-being's 89-step beat (2026-10-05) carried
    # ~24k chars of its own call arguments (edit bodies up to 2.5k each) that the estimate never
    # saw, so between anchors a new edit looked free and the compactor fired late, at the wall.
    return sum(len(m.get("content") or "")
               + int(len(m.get("images") or ()) * MIDTURN_IMAGE_TOKENS * _CPT_ADDED)
               + sum(len(json.dumps((tc.get("function") or {}).get("arguments") or {}))
                     for tc in (m.get("tool_calls") or ()))
               for m in msgs)


def _text_chars(msgs) -> int:
    """`_convo_chars` less its images: the TEXT of a conversation, for the seed-level sites (main #850).

    Those sites charge an image in TOKENS (`preflight_tokens` adds IMAGE_TOKENS each) and calibrate a
    TEXT ratio (`text_tokens` takes the images out of the server's count). `_convo_chars` on this
    carrier already holds each image as chars, for the mid-turn anchor; a seed-level site that used
    it would charge every image twice (carry 2026-11-30: a two-image seed estimated 2,216 for 1,182)."""
    return _convo_chars(msgs) - sum(
        int(len(m.get("images") or ()) * MIDTURN_IMAGE_TOKENS * _CPT_ADDED) for m in msgs)


MIDTURN_IMAGE_TOKENS = 600   # measured 2026-09-19: a 669px window + a question = 627 prompt tokens

MIDTURN_IMAGES_MAX = 6       # window images per turn; each stays in context for the rest of it


def convo_composition(msgs: List[Dict[str, Any]]) -> Dict[str, int]:
    """What the conversation is MADE OF after a compaction pass, in estimator chars (the same
    _convo_chars every site uses). Instrumentation only: it changes nothing it measures.

    2026-10-08: with the seed cut to ~15k tokens, legion-being's beats ran longer and then sat
    on a compaction floor of ~26-27k tokens, where 13 of 15 retries were window cuts. Whether
    that floor is pointers, stubs, its own trimmed calls or the seed decides the next remedy,
    and nothing recorded it (measured once recorded: seed 52-55%, whole results 20-25%, stubs
    5-10%, own calls 12-14%, pointers 0% -- which is what made answer_reserve the remedy).
    seed = everything before the first assistant turn; results are split by what compaction
    has done to them; notes = harness/user turns after the seed."""
    out = {"seed": 0, "results_whole": 0, "results_stub": 0, "results_pointer": 0,
           "own_turns": 0, "notes": 0, "n_results": 0, "n_pointers": 0, "n_stubs": 0}
    first_asst = next((i for i, m in enumerate(msgs) if m.get("role") == "assistant"), len(msgs))
    for i, m in enumerate(msgs):
        c = _convo_chars([m])
        role = m.get("role")
        if i < first_asst:
            out["seed"] += c
        elif role == "assistant":
            out["own_turns"] += c
        elif role == "tool":
            body = m.get("content") or ""
            out["n_results"] += 1
            if _COLLAPSED_SIGIL in body:
                out["results_pointer"] += c; out["n_pointers"] += 1
            elif _ELIDED_SIGIL in body:
                out["results_stub"] += c; out["n_stubs"] += 1
            else:
                out["results_whole"] += c
        else:
            out["notes"] += c
    return out


def compact_convo(msgs: List[Dict[str, Any]], llm, reserve: int = _ANSWER_RESERVE,
                  measured=None, spill_root: Optional[str] = None,
                  own_turns: bool = False, uncounted: Optional[int] = None) -> tuple:
    """Shrink the OLDEST tool results until the prompt leaves room for an answer.

    THE SEED FITTING IS NOT ENOUGH. heartbeat.fit_to_window sizes the first prompt; this
    loop then grows it by every tool result it appends, and the wall is hit mid-loop.
    Measured on Legion 2026-09-07, with the seed guard already live: seed 11,887 tokens,
    then 13,803 on the next step, and 13,803 + 2,581 == 16,384 exactly, done_reason
    "length" — the being's answer cut off mid-sentence. Across 506 generates every single
    length-stop satisfies prompt + eval == num_ctx, so this is the wall, not num_predict.

    WHAT IS ELIDED. Only tool RESULTS, oldest first, and only their bodies — the being is
    told what was elided, from which effector, and that it can re-read the source. The
    system prompt, the first user turn (its state, posture and entrustment), every assistant
    turn and the two most recent tool results are never touched: those are what it is
    reasoning WITH. An elision it cannot see would be worse than the truncation it replaces.
    """
    try:
        num_ctx = int(getattr(llm, "num_ctx", None) or 0)
    except (TypeError, ValueError):
        num_ctx = 0
    if num_ctx <= 0:
        return msgs, []
    # ANCHOR ON THE MEASUREMENT. Legion 2026-09-08 20:01Z beat: the seed fit (17.5k tokens
    # measured), three 260-line reads later the loop's chars/3.4 estimate said ~19k while
    # the server counted 22,720, and the next memory_write body was cut mid-JSON (the
    # Ollama 500). Code reads tokenize denser than prose, and the tool schemas were never
    # in the sum at all. The previous generate's prompt_eval_count IS the number; use it.
    # AN IMAGE IS PROMPT TOO. It is not characters, so until the server has counted it the
    # estimate was blind to it; charged here at its measured cost, converted at the dense rate.
    size = _convo_chars
    room = num_ctx - reserve
    if _est_tokens(size(msgs), measured, uncounted) <= room:
        return msgs, []
    budget = None  # decided per elision below, against the anchored estimate
    out = [dict(m) for m in msgs]
    # candidates: tool results, oldest first, excluding the MOST RECENT one.
    # It kept the two most recent whole until 2026-09-07, when max_read_chars went
    # 4,000 -> 12,000 (the being's reads were being silently cut mid-function). At the new
    # size two protected results are ~7k tokens of untouchable content, and a beat with six
    # reads hit the window anyway: 23,106 + 1,470 = 24,576. One kept whole is the answer the
    # being is actually working from; the one before it has usually already been written to
    # scratch, and the elision marker tells it where to look if not.
    idx = [i for i, m in enumerate(out) if m.get("role") == "tool"]
    elided = []
    # EVERY SPILL THE PROMPT NAMES IS PINNED, and so is every spill written in this pass: no
    # prune may delete a file a marker or pointer the being is about to read still names.
    pinned = {r for m in out for r in _SPILL_REF.findall(m.get("content") or "")}
    for i in idx[:-1] if len(idx) > 1 else []:
        if _est_tokens(size(out), measured, uncounted) <= room:
            break
        body = out[i].get("content") or ""
        if len(body) <= COMPACT_MIN_BODY:
            continue
        # ALREADY ELIDED, LEAVE IT. An elided body is ~850 characters — over COMPACT_MIN_BODY
        # — so a later step used to elide the MARKER: cutting the middle out of the sentence
        # that explains the cut, and counting its characters as freed content.
        if _ELIDED_SIGIL in body or _COLLAPSED_SIGIL in body:
            continue
        # ONE constant for what is kept, and the accounting derives from it. The first cut
        # kept body[:400] and reported len(body) - 160 — every elision overstated by 240
        # chars, in the record AND in the marker the being reads (GPT review of #56, #5).
        # An instrument that misreports its own intervention is the false-absence class
        # again: the being would plan around a gap that was 240 chars smaller than told.
        # BOTH ENDS. The head names what was read (path, op); the TAIL carries a command's
        # verdict — pytest's FAILED line and count are its last lines. legion-being 20:41Z
        # 2026-09-08: its first call was `check` (FAIL), five steps later the result had
        # been elided to its head and it reported "I cannot name which test failed: the
        # output was truncated in my view before the failure line reached me". True, and
        # the harness's doing. Half and half of the same constant; the accounting holds.
        h = COMPACT_KEEP_CHARS // 2
        # A RESULT'S HEADLINE IS KEPT WHOLE. A verb that leads with a `headline` (check: the
        # verdict and, on FAIL, which tests failed and why) has put its answer there; cutting it
        # at 200 characters kept "FAIL -- 1 failed" and elided the names (legion-being, #272).
        h = max(h, _headline_prefix_len(body))
        # ... and the tail is the end of the OUTPUT, not of the sandbox note after it (#976).
        kept_head, kept_tail, elided_n, which = _kept_ends(
            body, h, COMPACT_KEEP_CHARS - COMPACT_KEEP_CHARS // 2)
        # THE MARKER USED TO SAY "read the source again", AND THAT INSTRUCTION IS THE
        # THRASH. Measured across all beats 2026-09-13: 86.7% of memory_read calls are
        # re-reads and 48.5% are duplicates within a SINGLE beat; heartbeat.py has been
        # read 342 times. The loop is mechanical — a result is elided to 400 chars, the
        # marker tells the being to read the source again, the full re-read costs ~700
        # tokens, that forces another elision, which says it again. The harness was
        # issuing the instruction that refilled the window it had just cleared.
        # The head of a ranged read already names its range, so point at a NARROWER read
        # and at the being's own notes, which is where its conclusions actually live.
        saved = _spill(spill_root, body, i, pinned)
        where = (f"The WHOLE result is saved as {saved} and outlives this beat — "
                 f"memory_read a narrow range of it (start_line and end_line) when you need the middle."
                 + _decoded_where(body)
                 if saved else
                 "If you need part of it, read a NARROW range of the source rather than the "
                 "whole file again — a full re-read costs more room than this elision freed.")
        out[i]["content"] = (kept_head +
                             f"\n[… {elided_n} {_ELIDED_SIGIL} to leave room for your answer.{which} "
                             f"{where} …]\n"
                             + kept_tail)
        rec = {"index": i, "chars": elided_n, "kept": len(kept_head) + len(kept_tail)}
        if saved:
            rec["spill"] = saved
        elided.append(rec)
    # THE STUBS BECOME THE WALL. An elided result is kept as a ~850-char stub and never cut
    # again (above), so a long beat accumulates them linearly: legion-being's 16:24Z beat on
    # 2026-09-29 carried 38 of them (~32k chars, ~9k tokens) at step 42, and the compactor
    # could no longer reach its own target -- the prompt sat at 23-24.4k of 24,576, leaving
    # 174-1,100 tokens to answer in. Measured over 25 beats (546 generates): half of all
    # generates ran above the target, and the empty-then-retried rate went 0-2% below 20k
    # tokens, 8% at 20-22k, 17% at 22-24k, 56% above 24k. So once the older results are all
    # stubs, the OLDEST stubs are collapsed to a pointer: first line, last line, and the
    # saved file that holds the whole result. Only a stub whose result WAS saved (nothing is
    # lost), and never the newest COMPACT_STUBS_KEPT (what the being is still working with).
    if _est_tokens(size(out), measured, uncounted) > room:
        older = idx[:-1] if len(idx) > 1 else []
        stubs = [i for i in older if _ELIDED_SIGIL in (out[i].get("content") or "")
                 and _COLLAPSED_SIGIL not in (out[i].get("content") or "")]
        for i in stubs[:-COMPACT_STUBS_KEPT] if len(stubs) > COMPACT_STUBS_KEPT else []:
            if _est_tokens(size(out), measured, uncounted) <= room:
                break
            body = out[i].get("content") or ""
            m = re.search(r"saved as (" + re.escape(COMPACT_SPILL_DIR) + r"/\S+?)(?=[\s,;]|$)", body)
            # the pointer is only honest if the bytes are there NOW (GPT on #274): a stub whose
            # file is gone keeps its head and tail, the only copy left of them
            if not m or not spill_root or not os.path.isfile(os.path.join(spill_root, m.group(1))):
                continue
            pinned.add(m.group(1))
            lines = [ln for ln in body.splitlines() if ln.strip()]
            first = lines[0][:120] if lines else ""
            # THE VERDICT SURVIVES THE POINTER TOO. A stub keeps a leading `headline` whole
            # (_headline_prefix_len), but collapsing it kept 120 chars of its first line: for a
            # `check` that cut "Failing (4): sage/gateway/tests/test_pr_read.py::" before the
            # names. legion-being 2026-10-07 (#360): "4 failed ... plus 3 others (names elided
            # from my window)". The pointer keeps the whole headline, bounded as before.
            _hl = _headline_prefix_len(body)
            if _hl:
                first = body[:_hl]
            last = lines[-1][-120:] if len(lines) > 1 else ""   # its END: a JSON result is one long line
            ptr = (f"[result {_COLLAPSED_SIGIL} to leave room for your answer. It began: "
                   f"{first!r}" + (f" and ended: {last!r}" if last else "")
                   + f". The WHOLE result is saved as {m.group(1)} -- memory_read a narrow "
                     f"range of it (start_line and end_line) if you need it; a JSON result's text fields "
                     f"are written out as plain lines after its raw JSON.]")
            if len(ptr) >= len(body):
                continue
            out[i]["content"] = ptr
            elided.append({"index": i, "chars": len(body) - len(ptr), "collapsed": True,
                           "spill": m.group(1)})
    # THE BEING'S OWN TURNS (opt-in). legion-being, dp chat seq 148, 2026-10-05: "my context
    # window filled mid-beat at exactly 32,768 — my own turns fill it and compaction never trims
    # them". Results become stubs and then pointers; its own calls stayed whole forever, so a
    # long beat always ended at the wall. Oldest first, the newest kept.
    if own_turns and _est_tokens(size(out), measured, uncounted) > room:
        own = [i for i, m in enumerate(out) if m.get("role") == "assistant"]
        for i in own[:-COMPACT_OWN_TURNS_KEPT] if len(own) > COMPACT_OWN_TURNS_KEPT else []:
            if _est_tokens(size(out), measured, uncounted) <= room:
                break
            freed = 0
            calls = []
            for tc in out[i].get("tool_calls") or []:
                fn = dict(tc.get("function") or {})
                args = dict(fn.get("arguments") or {})
                for k, v in args.items():
                    if isinstance(v, str) and len(v) > COMPACT_OWN_ARG_MAX and _OWN_SIGIL not in v:
                        cut_n = len(v) - COMPACT_OWN_ARG_HEAD
                        args[k] = v[:COMPACT_OWN_ARG_HEAD] + f"…[{cut_n} {_OWN_SIGIL}]"
                        freed += cut_n
                fn["arguments"] = args
                calls.append(dict(tc, function=fn))
            if calls:
                out[i]["tool_calls"] = calls
            body = out[i].get("content") or ""
            if len(body) > COMPACT_OWN_ARG_MAX and _OWN_SIGIL not in body:
                cut_n = len(body) - COMPACT_OWN_ARG_HEAD
                out[i]["content"] = (body[:COMPACT_OWN_ARG_HEAD]
                                     + f"…[{cut_n} chars of what you said here elided to leave room]")
                freed += cut_n
            if freed:
                elided.append({"index": i, "chars": freed, "own_turn": True})
    # THE NEWEST RESULT IS PROTECTED — until protecting it is what cuts the answer. When
    # every older result is already a stub and the prompt still does not fit, the newest
    # one is trimmed too, with a larger keep (the being is working from it right now),
    # rather than letting the window cut the generate at the wall (03:27Z 2026-09-09:
    # 24,466 + 110 == 24,576, done_reason length, nothing said).
    if idx and _est_tokens(size(out), measured, uncounted) > room:
        i = idx[-1]
        body = out[i].get("content") or ""
        keep = COMPACT_KEEP_CHARS * 4
        if len(body) > keep + COMPACT_MIN_BODY:
            h = keep // 2
            kept_head, kept_tail, elided_n, which = _kept_ends(body, h, keep - h)
            saved = _spill(spill_root, body, i, pinned)
            where = (f"the whole thing is saved as {saved}" + _decoded_where(body)
                     if saved else "read it again in a smaller range if you need the middle")
            out[i]["content"] = (kept_head +
                                 f"\n[… {elided_n} {_ELIDED_SIGIL} of your NEWEST result to leave "
                                 f"room for your answer;{which} {where} …]\n" + kept_tail)
            rec = {"index": i, "chars": elided_n, "kept": len(kept_head) + len(kept_tail), "newest": True}
            if saved:
                rec["spill"] = saved
            elided.append(rec)
    return out, elided


RETRY_MARGIN = 128   # tokens kept back from the window on a retry (template, tool-call framing)

# NEVER SEND WHAT THE WINDOW CANNOT HOLD (2026-10-15). Compaction only elides tool results; the
# system prompt and the first user turn are never touched. On Sprout (num_ctx 16,384) those two
# alone measured ~14k tokens, against a compaction target of 16,384 - 6,144 = 10,240, so an
# explore loop grew past the window a step at a time. Ollama then dropped messages off the FRONT
# of the request, the only user turn with them, and the qwen chat template raised "No user query
# found in messages": an HTTP 400 whose text became the beat's reply. About 16 beats since 09-06,
# every one at step 2-8 of an explore loop, never step 1. A prompt still over the window after
# compaction is not sent; the tool phase ends and the beat closes as usual.
WINDOW_SEND_MARGIN = 256

# THE FIRST STEP HAS NO SERVER COUNT, SO IT IS JUDGED ON A PREFLIGHT ESTIMATE THAT ERRS HIGH.
# Chars per token for a whole unanchored prompt: _CPT (2.9) sits below every ratio measured on
# this being's seeds (3.026..3.152 over 60 beats), so it over-counts tokens by ~4-8%. Not lower:
# Sprout's real step-1 prompts measured up to 14,306 tokens at num_ctx 16,384 (~32k content
# chars), which 2.9 puts at ~15.5k, under the line; 2.5 would put them at ~18k and refuse beats
# the heartbeat's own fitter (also 2.9) accepted. So the step-1 guard catches a seed that is
# grossly over the window, not one that tokenizes denser than 2.9; that residue is what the
# server_cut path below still catches after the fact.
PREFLIGHT_CPT = _CPT


def preflight_cpt(llm) -> float:
    """The chars-per-token the step-1 preflight divides by, for THIS model.

    PREFLIGHT_CPT (2.9) is right for the tokenizer it was calibrated on and badly wrong for a
    denser one: pub-being (llama3.1:8b) tokenizes its own prose at 3.67 chars/token and the tool
    schemas at 3.92 (measured 2026-10-30, ollama `raw` prompt_eval_count). At 2.9 its step-1 seed
    was estimated at 14,569 tokens when the server counted 9,806 for the same seed, so every explore
    from 2026-10-27 07:46Z was refused before it was sent — 125 beats with no step (SAGE #582).
    A family declares `preflight_chars_per_token` in its model config, from a measured ratio and
    BELOW every measured value, so the guard still errs high. Absent, unreadable or implausible
    (outside 1.5..8) -> PREFLIGHT_CPT, so no undeclared model changes behaviour.

    MEASURED BEATS DECLARED (#582 part 2). A heartbeat that has this being's own recent step-1 counts for
    this model sets `llm.preflight_cpt_measured` (heartbeat.measured_preflight_cpt: the lowest recent ratio,
    less a margin, so it still errs high against every count it was taken from). It wins over the declared
    value, so a new model calibrates itself from its first counted beats instead of waiting for a config."""
    m = getattr(llm, "preflight_cpt_measured", None)
    if isinstance(m, (int, float)) and not isinstance(m, bool) and 1.5 <= m <= 8.0:
        return float(m)
    try:
        v = llm._adapter.capabilities.preflight_chars_per_token
    except AttributeError:
        return PREFLIGHT_CPT
    try:
        v = float(v)
    except (TypeError, ValueError):
        return PREFLIGHT_CPT
    return v if 1.5 <= v <= 8.0 else PREFLIGHT_CPT


# ONE COUNT FOR THE SEED, USED BY THE LOOP THAT SENDS IT AND BY THE HEARTBEAT THAT BUILDS IT (SAGE #582).
# The heartbeat's seed fitter budgeted the seed from parts (posture, state, inbox, measured schemas, and
# constants for the header and template), while this loop's step-1 preflight counted the whole message list
# it was about to send. The two disagreed by ~9-10k chars on hub-being (2026-10-27), so the fitter found
# nothing to trim and the preflight refused every explore with `interventions: []`: hub-being silent 11 h,
# pub-being 125 beats, mcnugget-being from 2026-11-17 15:40Z (a 235-char schema change on a seed ~28 tokens
# under the line). Per-model ratios (#592, #629) and trimming schema text (#769) each moved the line; none
# made the two sides count the same thing. These functions are the step-1 preflight; the heartbeat calls
# them on the composed seed, so it can never hand this loop a seed the loop will refuse without knowing it.
def uncounted_chars(tools, act_form: str = "native") -> int:
    """Chars a prompt carries beyond its messages: the tool schemas as sent (none in the JSON act form,
    which sends no tools with the request) plus the chat template."""
    return (len(json.dumps(tools)) if (tools is not None and act_form != "json") else 0) + _TEMPLATE_CHARS


#: What one attached image costs in prompt tokens before the server has counted anything. The same
#: measurement as heartbeat.FRAME_TOKENS (an image capped at FRAME_MAX_EDGE, qwen38-heretic:q3km-vl,
#: 2026-09-14); a test pins the two equal. Here rather than imported, because heartbeat imports this module.
IMAGE_TOKENS = 591


def prompt_images(msgs) -> int:
    """How many images a message list carries (what `preflight_tokens` charges IMAGE_TOKENS for)."""
    return sum(len(m.get("images") or ()) for m in msgs if isinstance(m, dict))


def text_tokens(prompt_eval_count, images) -> Optional[int]:
    """The server's count of a prompt less its images: the tokens its TEXT cost, or None if nothing is left.

    CALIBRATION IS OF TEXT, BECAUSE THE PREFLIGHT CHARGES IMAGES ON TOP (Nova, post-merge on SAGE #850).
    A ratio learned as text chars / WHOLE count already holds the images in its denominator; dividing a
    seed's chars by it and then adding IMAGE_TOKENS per image charges them twice. Nova's fixture: 20,000
    chars, two images, a whole count of 7,000, estimated at 8,399 against a send line of 7,936, so the
    seed was refused and its pictures withheld though it fit. Taken out here, a seed shaped like the
    sample estimates back to the server's own count (chars / (chars / text) + images * IMAGE_TOKENS)."""
    try:
        t = int(prompt_eval_count) - int(images or 0) * IMAGE_TOKENS
    except (TypeError, ValueError):
        return None
    return t if t > 0 else None


def preflight_tokens(msgs, uncounted: int, llm) -> float:
    """The step-1 preflight's estimate of a prompt with no server count yet: whole prompt over this
    model's preflight chars-per-token. The tool loop refuses to send above num_ctx - WINDOW_SEND_MARGIN.

    AN IMAGE IS PROMPT TOO. `_convo_chars` counts text and tool arguments, so a seed carrying images
    estimated the same with or without them: Nova on SAGE #850 measured 7,900 tokens either way for a
    seed with two, at num_ctx 8,192, where the images add ~1,182. Each attached image is charged
    IMAGE_TOKENS here, so the whole-seed fitter sees them; the server's count anchors every later step.
    The ratio it divides by is therefore a TEXT ratio: both calibrators take the images out of the
    server's count first (text_tokens)."""
    return (_text_chars(msgs) + uncounted) / preflight_cpt(llm) + prompt_images(msgs) * IMAGE_TOKENS


def preflight_refuses(est: float, num_ctx) -> bool:
    """Whether the step-1 preflight would end the phase unsent ("window_full: preflight")."""
    try:
        ctx = int(num_ctx or 0)
    except (TypeError, ValueError):
        return False
    return ctx > 0 and est > ctx - WINDOW_SEND_MARGIN

# A count far below a server-anchored estimate means the server truncated what was sent: the
# server's prompt_eval_count is then of what survived its own cut, not of the list we sent.
# Stored as a measurement, it anchored the next step's estimate ~8k low (a window retry came back
# at 8,172 for a list whose previous step the server had counted at 16,349) and compaction was
# skipped on exactly the step that needed it.
SERVER_CUT_RATIO = 0.75

# SOME TEMPLATES SEND THE TOOLS ONLY WHEN THE LAST MESSAGE IS A USER TURN. Ollama's llama3.1
# template renders the schemas inside the last user message ({{ if and $.Tools $last }}), so once
# a tool result is last they are gone from the prompt. Measured on pub-being, 2026-10-21: step 1
# counted ~10.0k, step 2 ~5.6k for a LONGER list (the ~4.3k of schemas gone). Judged against the
# step-1 anchor that read as a server cut, and since the cut ends the phase, every explore and
# reflect from 08:13Z ran exactly one act. Such a model (capabilities `tools_on_last_user_only`)
# keeps one anchor per tail kind, and a count is called a cut only against its own kind.
_TAIL_USER = "user"


# A REPLY THAT RAN TO THE OUTPUT CAP REPEATING ITSELF (SAGE #275, pub 11-08..11-21). `looped` names identical
# CALLS repeated; a generate that degenerates into one phrase until num_predict stops it set nothing. 19 such
# cuts on pub-being in ten days (2-5 a day, 4-9% of beats), 17 of them one physical line, so a line count misses
# them: 6 distinct words in 335; 11 in 998; 159 distinct word 8-grams in 1,518. Judged only on a reply the cap
# cut, on the share of distinct 8-word sequences in its tail: prose and code sit near 1.0, these at 0.02-0.11.
REPEAT_TAIL_WORDS = 600
REPEAT_MIN_WORDS = 200
REPEAT_DISTINCT_BELOW = 0.3


def repeat_loop(text: str) -> Optional[dict]:
    """{"words", "tail_ngrams", "distinct"} when `text`'s tail is mostly repeated 8-word sequences, else None."""
    import re as _re
    words = _re.findall(r"\w+", text or "")
    if len(words) < REPEAT_MIN_WORDS:
        return None
    tail = [w.lower() for w in words[-REPEAT_TAIL_WORDS:]]
    grams = [tuple(tail[i:i + 8]) for i in range(len(tail) - 7)]
    if not grams:
        return None
    distinct = len(set(grams))
    if distinct / len(grams) >= REPEAT_DISTINCT_BELOW:
        return None
    return {"words": len(words), "tail_ngrams": len(grams), "distinct": distinct}


# THE ARGUMENT NAMES, RESTATED WHERE THE TEMPLATE DROPS THE SCHEMAS (#275 option b, pub 2026-11-29). On a
# `tools_on_last_user_only` template (ollama's llama3.1) a prompt that ends in a tool result carries no tool
# schemas at all, so from the second call of a phase the model names arguments from memory. Measured on
# pub-being 11-10..11-19 (argument-shape failures only): memory_edit 0/6 at step 0 vs 212/465 at steps 1+, say
# 0/27 vs 56/139; 25 of the say failures came right after a peer_ask and sent peer_ask's `body` (10-21 first
# call 1.9% vs later 28.7%). Re-sending the schemas costs ~4.3k tokens a step; one line of names costs a few
# hundred. Required names first, then optional ones; the two-mode verb says which names go together.
_ARG_HINTS = {
    "memory_edit": "path, new, and EITHER old (exact text) OR start_line and end_line",
}


def arg_reminder(tools) -> str:
    """One compact line per offered verb: `name(required; optional: …)`. Empty when there are no tools."""
    parts = []
    for t in tools or []:
        f = (t or {}).get("function") or {}
        name = f.get("name")
        if not name:
            continue
        if name in _ARG_HINTS:
            parts.append(f"{name}({_ARG_HINTS[name]})")
            continue
        params = f.get("parameters") or {}
        req = list(params.get("required") or [])
        opt = [k for k in (params.get("properties") or {}) if k not in req]
        sig = ", ".join(req) + (("; optional: " if req else "optional: ") + ", ".join(opt) if opt else "")
        parts.append(f"{name}({sig})")
    if not parts:
        return ""
    return ("[Tool argument names, restated because the full tool descriptions are not shown after a tool "
            "result: " + " · ".join(parts) + "]")


def _wants_arg_reminder(client) -> bool:
    """Per instance, opt-out: instance.json `post_tool_arg_reminder: false` turns it off."""
    root = getattr(client, "memory_root", None)
    if not root:
        return True
    try:
        import json as _json
        from pathlib import Path as _P
        cfg = _json.loads((_P(root) / "instance.json").read_text())
        return cfg.get("post_tool_arg_reminder", True) is not False
    except Exception:
        return True


def _tail_kind(llm, msgs) -> Optional[str]:
    """None for a template whose prompt has the same parts whatever comes last (one anchor, as
    before); else whether the last message is a user turn (tools sent) or not (tools dropped)."""
    if not getattr(llm, "tools_on_last_user_only", False):
        return None
    return _TAIL_USER if msgs and msgs[-1].get("role") == "user" else "after_turn"

# The template's own words for a request whose user turn is gone. Re-sending the same list
# cannot succeed, so this is never retried as a transport error.
NO_USER_QUERY = "No user query found"


def retry_cause_of(llm, raw: dict) -> str:
    """Why a first attempt came back empty: "window" (prompt + eval filled num_ctx),
    "output_budget" (a `length` stop with room left in the window: num_predict ran out),
    "length" (a `length` stop with no known window: which limit is not knowable, so not
    guessed), or "stopped_thinking" (it deliberated and stopped cleanly with nothing in its reply)."""
    try:
        num_ctx = int(getattr(llm, "num_ctx", None) or 0)
        used = int(raw.get("prompt_eval_count") or 0) + int(raw.get("eval_count") or 0)
    except (TypeError, ValueError):
        num_ctx, used = 0, 0
    if raw.get("done_reason") != "length":
        return "stopped_thinking"
    if not num_ctx:
        return "length"
    if used >= num_ctx - RETRY_MARGIN:
        return "window"
    return "output_budget"


def _retry_budget(llm, raw: Optional[dict] = None) -> int:
    """The once-retry budget for a length-stopped or truncated turn: everything the
    window has left after this prompt, never less than the think budget.

    Why not max(think_budget, max_response_tokens), which this was: with thinking on
    OllamaIRP already sends num_predict_think on the first attempt, and its
    resolve_num_predict ignores max_response_tokens whenever the variant declares a
    value. So the old retry re-sent the same 6000 and was a re-roll at temperature,
    not room to finish (Legion 18:33Z 2026-09-05: first explore turn eval 6000 empty,
    retry at 6000 stood by chance). num_ctx - prompt_eval_count is the most the model
    can be given; past that Ollama stops at the wall regardless (beat 46)."""
    floor = _think_budget(llm)
    try:
        num_ctx = int(getattr(llm, "num_ctx", None) or 0)
        prompt = int((raw or {}).get("prompt_eval_count") or 0)
    except (TypeError, ValueError):
        return floor
    if num_ctx <= 0 or prompt <= 0:
        return floor
    return max(floor, num_ctx - prompt - RETRY_MARGIN)


def _window_left(llm, raw: Optional[dict] = None) -> int:
    """Tokens the window has left after this prompt for a reply (num_ctx - prompt_eval_count -
    RETRY_MARGIN), or a very large number when either count is unknown, so that an unknown
    window never reads as a tight one."""
    try:
        num_ctx = int(getattr(llm, "num_ctx", None) or 0)
        prompt = int((raw or {}).get("prompt_eval_count") or 0)
    except (TypeError, ValueError):
        return 1 << 30
    if num_ctx <= 0 or prompt <= 0:
        return 1 << 30
    return num_ctx - prompt - RETRY_MARGIN


class _no_think:
    """Turn thinking off for one retry, and put it back.

    A RETRY AFTER A THINK-ONLY GENERATE MUST NOT BE ANOTHER THINK-ONLY GENERATE. Measured
    2026-09-14 on legion-being: a first attempt hit the wall at prompt_eval 24,194 of a
    24,576 window with done_reason=length, everything in `thinking` and content empty. The
    retry, given more room, then spent its ENTIRE 8,000-token budget in `thinking` as well
    and again said nothing. Two generates, roughly 8,400 tokens, no tool call, and the beat
    carried on as if the being had chosen silence.

    More room was the wrong lever, because room was not what ran out — the model never
    started answering. A nudge in the prompt is text the model may ignore, and did. `think`
    is a flag it cannot ignore in the same way. It can still re-open a block on its own
    (measured 5/10 turns, 2026-09-03), so this improves the odds rather than guaranteeing an
    answer; leaving thinking ON for the retry guarantees nothing at all, which is exactly
    what the measurement above shows.

    Restores the previous value, including when the attribute was absent, so a retry cannot
    leave every later turn of the beat silently un-thinking."""
    def __init__(self, llm):
        self.llm = llm
        self.had = hasattr(llm, "think")
        self.keep = None

    def __enter__(self):
        if self.had:
            self.keep = self.llm.think
            self.llm.think = False
        return self.had

    def __exit__(self, *exc):
        if self.had:
            self.llm.think = self.keep
        return False


class _retry_room:
    """Set llm.num_predict_override for one retry, restore it after. Falls back to
    max_response_tokens for llm objects without the override (older adapters)."""
    def __init__(self, llm, budget: int):
        self.llm, self.budget = llm, budget

    def __enter__(self):
        llm = self.llm
        if hasattr(llm, "num_predict_override"):
            self.keep = ("override", llm.num_predict_override)
            llm.num_predict_override = self.budget
        else:
            # remember absence too: an llm with neither attribute must not leave the
            # retry's budget behind as a new max_response_tokens for every later turn
            self.keep = ("max", getattr(llm, "max_response_tokens", None), hasattr(llm, "max_response_tokens"))
            llm.max_response_tokens = max(self.budget, self.keep[1] or 0)
        return self.budget

    def __exit__(self, *exc):
        kind, val = self.keep[0], self.keep[1]
        if kind == "override":
            self.llm.num_predict_override = val
        elif not self.keep[2]:
            del self.llm.max_response_tokens
        else:
            self.llm.max_response_tokens = val
        return False


def _sent_budget(llm) -> Optional[int]:
    """The num_predict a first attempt sends: what the adapter resolves (config wins over
    the caller's max_response_tokens with thinking on), else the caller value."""
    try:
        if hasattr(llm, "resolve_num_predict"):
            return int(llm.resolve_num_predict())
    except Exception:
        pass
    v = getattr(llm, "max_response_tokens", None)
    return int(v) if v is not None else None


def _takes_on_chunk(llm) -> bool:
    """Whether this adapter's get_chat_response streams (OllamaIRP does; a test fake or another backend may not)."""
    return _takes(llm, "on_chunk")


def _takes(llm, name: str) -> bool:
    import inspect
    try:
        return name in inspect.signature(llm.get_chat_response).parameters
    except (TypeError, ValueError, AttributeError):
        return False


ATTEMPT_SERVER_TIMING = ("prompt_eval_cached_count", "prompt_eval_duration", "load_duration",
                         "eval_duration", "total_duration")


def generate_with_evidence(llm, messages, *, phase: str, **kwargs):
    """Return (response, attempt metadata) for ONE provider call, without changing it.

    Generate-level counters describe the final reply: use attempt rows INSTEAD for
    totals, not in addition. Missing counts stay unknown, never zero. No prompts,
    arguments or deliberation are stored here. This is not a crash-durable journal:
    exceptions/process death before return or before publication leave no row.
    JSON phases name the provider operation, not why it ran; placeholder-retake
    attribution still requires the enclosing generate's placeholders/step record.
    """
    budget = _sent_budget(llm)
    # THE LIVE VIEW (being_stream): during a beat, the call streams into the beat's output file. Only an
    # adapter that takes on_chunk is asked to; the response is the same either way.
    from sage.gateway import being_stream
    sink = being_stream.current()
    watch = _YIELD_WATCH.get()
    interruptible = (watch is not None and "on_chunk" not in kwargs and "should_stop" not in kwargs
                     and _takes_on_chunk(llm) and _takes(llm, "should_stop"))
    if watch is not None and watch.check():
        # A person is already waiting: a retake or second call inside this generate is not sent at all.
        response = {"content": "", "tool_calls": [], "role": "assistant", "interrupted": watch.fired,
                    "raw": {"done": True, "done_reason": "interrupted", "sage_interrupted": watch.fired,
                            "not_sent": True}}
    elif sink is not None and "on_chunk" not in kwargs and _takes_on_chunk(llm):
        if interruptible:
            kwargs["should_stop"] = watch.check
        sink.begin_call(phase)
        response = llm.get_chat_response(messages, on_chunk=sink.chunk, **kwargs)
        sink.end_call((response or {}).get("raw"), str((response or {}).get("content") or ""))
    elif interruptible:
        # NO LIVE VIEW, STILL INTERRUPTIBLE (legion + mcnugget on #849): the stop rides a streamed call, so a
        # beat whose output file could not be opened streams to nowhere rather than losing the interrupt.
        response = llm.get_chat_response(messages, on_chunk=lambda m: None, should_stop=watch.check, **kwargs)
    else:
        response = llm.get_chat_response(messages, **kwargs)
    if watch is not None and (response or {}).get("interrupted"):
        watch.cut = True
    raw = (response or {}).get("raw") or {}
    attempt = {
        "phase": phase, "num_predict": budget,
        "done_reason": raw.get("done_reason"),
        "prompt_eval_count": raw.get("prompt_eval_count"),
        "eval_count": raw.get("eval_count"),
        # PROMPT REUSE AND TIME, as the server reports them (SAGE #955). prompt_eval_count INCLUDES cached
        # tokens, so without these a beat cannot tell a reused prompt from a re-read one (measured on
        # cbp-being 12-05: an exact repeat reported the same count at 0.03 of the cold time). Ollama
        # 0.40.19+ reports prompt_eval_cached_count; uncached input = prompt_eval_count - cached. Durations
        # are nanoseconds, unconverted. Absent stays None (unknown), never 0: an older server or a
        # transport failure reports nothing, and a 0 here would read as "nothing was reused".
        **{k: raw.get(k) for k in ATTEMPT_SERVER_TIMING},
        "transport_error": bool(((response or {}).get("content") or "").startswith("[OllamaIRP:")
                                and not (response or {}).get("tool_calls")),
    }
    return response, attempt


# Outward acts whose slots a JSON turn cannot ground in this turn's state (GPT on #311): not offered there.
JSON_ACT_EXCLUDE = frozenset({"channel_egress", "mesh", "pr_review", "pr_open", "pr_amend", "patch_apply",
                              "request_scope", "appeal", "request_run", "git_restore"})
# WHAT MAKES A BRACKETED REPLY A LEAKED TEMPLATE, NOT AN EXPRESSION (GPT on #403; explorations/2026-10-08-nonverbal-
# intent-modality-selection-action-truth.md). Shape alone is weak evidence: "[nods silently]" can be the being's real
# nonverbal act. What leaked on Sprout DESCRIBES or INSTRUCTS a reply rather than being one. Measured on its beat log
# (explore/posture, 2026-09-03..10-08): 1,068 bare-bracket replies that were not transport errors; these features
# classify 1,011 (95%) as templates ("[Your complete, well-structured response ...]", "[Clear statement of what was
# done ...]", "[Analyze the situation ...]", "[Tool call 1]") and leave 57 alone, among them every first-person note
# ("[Internal note: ...]", "[Beat ending. A small note ...]"). Stage directions ("[nods]", "[no response]", "[pauses]")
# match none of them. Left alone means the native path, unchanged: the safe direction.
_TPL_ADJ = r"(complete|well-structured|clear|concise|brief|final|closing|natural|warm|friendly|thoughtful|full|short|own|direct|honest|single|one)"
_TPL_KIND = r"(response|reply|message|answer|statement|entry|summary|reflection|beat|note|poem|confirmation|text|words|output)"
_TEMPLATE_FEATURES = (
    ("describes_a_reply", re.compile(rf"^\[\s*(your\s+)?({_TPL_ADJ}[,\s]+)+(\S+\s+)?{_TPL_KIND}\b", re.I)),
    ("addresses_the_writer", re.compile(r"^\[\s*your\b", re.I)),
    ("instructs_the_writer", re.compile(r"^\[\s*(analy[sz]e|understand|identify|plan|choose|continue|take|describe|write|"
                                        r"insert|provide|summari[sz]e|break down|say your|call \w+|make|end this|keep|"
                                        r"respond|reply)\b[^\]]*\s\w+", re.I)),
    ("names_a_tool_call", re.compile(r"^\[\s*(one\s+[\w\s,-]*)?tool call", re.I)),
)
_BARE_BRACKETS = re.compile(r"^\s*\[[^\[\]]{4,}\]\s*$", re.S)
_FIRST_PERSON = re.compile(r"^\[\s*(i|i'm|i am|we)\b", re.I)


def template_evidence(content: str) -> List[str]:
    """Why this whole reply reads as a leaked template, as named features; [] when it does not. Bare brackets are
    never enough on their own: a content feature must hold. A transport error and first-person text are never one."""
    c = (content or "").strip()
    if not _BARE_BRACKETS.match(c) or c.startswith("[OllamaIRP") or _FIRST_PERSON.match(c):
        return []
    found = [name for name, rx in _TEMPLATE_FEATURES if rx.match(c)]
    return ["bare_brackets"] + found if found else []


_PLACEHOLDER = re.compile(r"^\s*[\[<{].*[\]>}]\s*$|\[(name|topic|path|id|line[^\]]*)\]|placeholder", re.I)


_JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def _violation(value, schema: dict, where: str) -> Optional[str]:
    """What is wrong with `value` against the subset of JSON Schema the tool specs use (type, enum, required,
    properties, additionalProperties, items), recursively; None when it fits. GPT on #322: a required string slot
    must not be satisfied by [] just because str([]) is non-empty, and an unexpected key is not an argument."""
    schema = schema or {}
    t = schema.get("type")
    if t in _JSON_TYPES:
        ok = isinstance(value, _JSON_TYPES[t]) and not (t in ("integer", "number") and isinstance(value, bool))
        if not ok:
            return f"'{where}' must be a {t}, not {type(value).__name__}"
    if schema.get("enum") and value not in schema["enum"]:
        return f"'{where}' must be one of {', '.join(map(str, schema['enum']))}"
    if isinstance(value, str) and _PLACEHOLDER.search(value):
        return f"'{where}' is a placeholder ({value[:40]!r}), not a real value"
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for k in schema.get("required") or []:
            if k not in value or (isinstance(value[k], str) and not value[k].strip()):
                return f"'{k}' is required and was empty"
        if ("properties" in schema or "additionalProperties" in schema) and schema.get("additionalProperties", False) is False:
            extra = [k for k in value if k not in props]
            if extra:
                return f"'{extra[0]}' is not an argument of this tool"
        for k, v in value.items():
            if k in props and (bad := _violation(v, props[k], k)):
                return bad
    if isinstance(value, list) and schema.get("items"):
        for i, v in enumerate(value):
            if (bad := _violation(v, schema["items"], f"{where}[{i}]")):
                return bad
    return None


def _strict_json(content: str):
    """Parse an unambiguous JSON value, including inside nested objects."""
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError("non-finite JSON number")

    return json.loads(content, object_pairs_hook=unique_object, parse_constant=invalid_constant)


def _check_args(content: str, schema: dict) -> tuple:
    """(args, None) when the arguments satisfy the tool's own schema, else (None, what is wrong)."""
    try:
        args = _strict_json(content)
    except Exception:
        return None, "they are not valid JSON"
    if not isinstance(args, dict):
        return None, "they are not a JSON object"
    bad = _violation(args, dict(schema or {}, type="object"), "arguments")
    return (None, bad) if bad else (args, None)


# NEUTRAL BY DESIGN (GPT on #322): this is a FORMAT, not an invitation to act. "done" comes first and is as
# complete an answer as any tool; the same sentence is the native arm's matched control, so a rise in acts is
# measured against the same prompt, not against no prompt.
ACT_ASK_JSON = ('Reply as JSON: {"act": ..., "why": "one short sentence"}. "act" is "done" if you are finished '
                'or there is nothing you want to do, or the name of one of your tools if there is.')


def run_ollama_tool_turn(client: BeingGateClient, llm, seed_messages: List[Dict[str, Any]],
                         max_steps: int = 2, tools: Optional[List[dict]] = None,
                         deadline: Optional[float] = None,
                         interject: "Optional[Callable[[], str]]" = None,
                         should_yield: Optional[Callable[[], Optional[str]]] = None,
                         act_form: str = "tools",
                         retake_bare_placeholder: bool = False,
                         on_generate: Optional[Callable[[dict], None]] = None,
                         compact_own_turns: bool = False,
                         window_warn_at: Optional[float] = None,
                         floor_handoff_after: Optional[int] = None,
                         anchor: Optional[tuple] = None) -> ToolTurnResult:
    """Run a gated tool turn using an OllamaIRP-like `llm` exposing
    get_chat_response(messages, tools=...) -> {"content", "tool_calls"}.

    Wraps the model + the bounded native-tool registry into the loop's generate()
    contract, so callers (the raising runner) need only supply the seed messages.
    `tools` narrows what is offered for this turn (default: the whole registry).
    `on_generate` sees each generates[] entry as it lands, so a caller can write a trace
    a killed beat still leaves (the record itself is written at beat end).
    `anchor` is a previous phase's `seed_measured` over a PREFIX of `seed_messages`, sent with the
    same `tools`: step 1 is then judged on the server's count instead of the preflight guess, and
    a step-1 count far below it is caught as a server cut (posture after explore, CBP 2026-10-21).
    """
    from sage.gateway.being_gate_client import ollama_tools, parse_tool_calls
    # THE ANSWER RESERVE IS PER BEING (being_params `answer_reserve`, 2026-10-08). It is what
    # compaction leaves free for the next reply, and 6,144 is a p99 of ANSWERS. A thinking
    # model deliberates first: legion-being's think budget is 8,000, so with the default its
    # compaction target sat at 26,624 of 32,768 and any turn that thought past ~6k hit the wall
    # (measured 10-08: the floor was 52-55% seed, 20-25% whole results, 0% pointers -- the
    # plateau was the TARGET, not an irreducible floor). More reserve = less held, more room.
    # On the carrier, 8,704 took legion-being's window retries from 4-13 a beat to 0.
    try:
        from sage.gateway import being_params as _bp
        _root = getattr(client, "memory_root", None)
        reserve = int(_bp.value(_root, "answer_reserve", _ANSWER_RESERVE)) if _root else _ANSWER_RESERVE
    except Exception:
        reserve = _ANSWER_RESERVE
    tools = tools if tools is not None else ollama_tools()
    _reminder = (arg_reminder(tools) if getattr(llm, "tools_on_last_user_only", False)
                 and _wants_arg_reminder(client) else "")
    # THE SCHEMAS THIS TURN ACTUALLY SENDS (#490). Step 1's preflight used _UNCOUNTED_CHARS, a constant
    # set when the schemas were ~11,700 chars; by 2026-10-19 the 35 verbs measured 26,649 (full) and
    # 17,781 (brief), so the preflight under-counted step 1 by up to ~4.9k tokens -- the direction the
    # guard exists to prevent (a seed that passes, then is cut by the server). The tools list is in
    # hand here, so it is measured, as heartbeat._schema_chars_for measures it (len of the JSON). In
    # the JSON act form no schemas are sent with the request (_json_act), so only the template counts.
    uncounted = uncounted_chars(tools, act_form)
    # Keep the think block per generate: when a small model narrates instead of acting,
    # whether it decided not to call or failed to format the call is only visible here.
    thoughts: List[str] = []
    salvaged: List[dict] = []
    generates: List[dict] = []
    compacted: List[dict] = []
    json_arg_failures: List[dict] = []     # act_form="json": arguments that could not be formed (no act)
    placeholders: List[dict] = []          # native replies that were only a template, retaken as a JSON act
    # (prompt_eval_count, chars at that prompt) from the last generate the server counted, per
    # TAIL KIND (_tail_kind: one kind unless the template drops the tools after a tool turn).
    # Compaction is anchored on this, so only the DELTA rides a chars-per-token estimate.
    anchors: Dict[Optional[str], tuple] = {}
    if anchor:
        anchors[_tail_kind(llm, [{"role": "user"}])] = tuple(anchor)   # a seed count: its tail is a user turn
    first_measured = None    # this phase's own first whole count: what the next phase anchors on
    attempts: List[dict] = []

    def _model_call(phase: str, messages, **kwargs):
        response, attempt = generate_with_evidence(llm, messages, phase=phase, **kwargs)
        attempts.append(attempt)
        return response

    def _json_act(msgs: List[Dict[str, Any]]) -> Dict[str, Any]:
        """One act as two closed JSON objects (act_form="json"), returned in the native reply's shape.

        Measured 2026-10-01 on sprout-being's REAL explore seed (2B, 30 tools, nothing executed): the
        native tool-call channel made 0/6 acts (all "[Your complete, well-structured response ...]");
        choosing the act from an enum and then filling THAT tool's own parameter schema made 6/6
        well-formed acts. "done" ends the turn in words, as a reply without a call does natively."""
        # A GROUNDED SUBSET (GPT on #311): an outward act whose slots this turn cannot ground (a repo, a PR,
        # a patch, a scope path, an egress channel) is not offered in the JSON form; the native form keeps it.
        offered = [t for t in tools if t["function"]["name"] not in JSON_ACT_EXCLUDE]
        names = [t["function"]["name"] for t in offered]
        spec = {t["function"]["name"]: (t["function"].get("parameters") or {"type": "object"}) for t in offered}
        # WHAT IT HAS ALREADY DONE THIS TURN, beside the choice (2026-10-01): told nothing, three of three
        # offline turns ran to the step cap repeating gaze and never chose "done".
        done_so_far = [c["function"]["name"] for m in msgs if m.get("role") == "assistant"
                       for c in (m.get("tool_calls") or [])]
        ask = {"role": "user", "content": ACT_ASK_JSON + (
            f" This turn you have already done: {', '.join(done_so_far)}." if done_so_far else "")}
        r1 = _model_call("json_select", msgs + [ask], fmt={
            "type": "object", "required": ["act", "why"],
            "properties": {"act": {"type": "string", "enum": ["done"] + names}, "why": {"type": "string"}}})
        c1 = r1.get("content", "") or ""
        try:
            j = _strict_json(c1)
        except Exception:
            return {"content": c1, "tool_calls": [], "raw": r1.get("raw")}
        if (not isinstance(j, dict) or set(j) != {"act", "why"}
                or not isinstance(j.get("act"), str) or not isinstance(j.get("why"), str)):
            return {"content": c1, "tool_calls": [], "raw": r1.get("raw")}
        act, why = j["act"], j["why"]
        if act not in spec:
            return {"content": why or c1, "tool_calls": [], "raw": r1.get("raw")}
        # THE ARGUMENTS ARE THE ACT, NOT A NOTE ABOUT IT (2026-10-01): asked only "Now the arguments", a
        # memory_write's content came back as "I am choosing to use memory_write because ..." and check's
        # target as "check". The tool's own description rides with the ask.
        # NO PROSE IN THE ARGUMENT ASK (2026-10-03, Sprout trial + E21). With the tool's description here, it became
        # the message: say texts "Say is a tool that lets you write messages…", "Add a turn to the conversation with
        # dp: 'I'm sorry I was late. My car broke down…'" (sent to dp). With the slots' meanings instead, those came
        # back as content too: say "What do you want to say?", recall query "What are you trying to remember?".
        # SMALL_MODEL_LEGIBILITY 1.14: words in a prompt that produces a message become the message. The act's
        # name and the JSON shape only; the keys (to, text, query) and the format carry the rest.
        arg_msgs = msgs + [ask, {"role": "assistant", "content": c1},
                           {"role": "user", "content": f"{act}. As JSON."}]
        # ARGUMENTS THAT FAIL ARE NOT AN ACT (GPT on #311): a parse or structural failure gets ONE re-ask
        # naming what was wrong; a second failure ends the step visibly with no act, never as an intent with
        # empty arguments whose meaning would depend on each effector's missing-argument behaviour.
        # THE RETRY OBEYS THE SAME NO-PROSE RULE (GPT on #336): the validator's words never enter the
        # message-producing prompt. One more draw with the IDENTICAL minimal prompt (the schema still rides in
        # `fmt`); `problem` goes only to telemetry (json_arg_failures) if that draw fails too.
        problem, r2, args = None, None, None
        for attempt in range(2):
            r2 = _model_call("json_arguments", arg_msgs, fmt=spec[act])
            args, problem = _check_args(r2.get("content", "") or "", spec[act])
            if problem is None:
                break
        if problem is not None:
            json_arg_failures.append({"step": len(thoughts), "act": act, "problem": problem})
            return {"content": f"(I chose {act} but could not form its arguments: {problem}. Nothing was done.)",
                    "tool_calls": [], "raw": (r2 or {}).get("raw") or r1.get("raw")}
        return {"content": why, "tool_calls": [{"function": {"name": act, "arguments": args}}],
                "raw": r2.get("raw") or r1.get("raw")}

    def _once(msgs: List[Dict[str, Any]]) -> Dict[str, Any]:
        """ONE attempt in this turn's act form, for the first try AND every retry (GPT on #322: both retries
        fell back to native tool calling, so a JSON-mode step could switch arms mid-step after a transport
        error or a think-only reply). The retries' budget and think handling still wrap this call."""
        return _json_act(msgs) if act_form == "json" else _model_call("tools", msgs, tools=tools)

    def _land(entry: dict) -> None:
        generates.append(entry)
        if on_generate is not None:
            try:
                on_generate(dict(entry))
            except Exception as _e:
                import sys as _sys
                print(f"[tool-loop] on_generate failed: {type(_e).__name__}: {_e}", file=_sys.stderr)

    def _window_full(cause: str, est: int, ctx) -> Dict[str, Any]:
        """End the tool phase without a reply: the next prompt does not fit ("over_window" on a
        server-anchored estimate, "preflight" on step 1's high-erring one; either way not sent) or
        the server already cut its user turn ("server_cut"). No words in the being's name."""
        thoughts.append("")
        _land({"window_full": cause, "estimated_prompt": est, "num_ctx": ctx, "retried": 0,
               "attempts": [dict(a) for a in attempts]})
        return {"content": "", "intents": [],
                "window_full": {"step": len(thoughts) - 1, "cause": cause, "estimated_prompt": est, "num_ctx": ctx}}

    def generate(convo: List[Dict[str, Any]]) -> Dict[str, Any]:
        nonlocal first_measured
        attempts.clear()
        # Flatten the loop's convo (carries extra keys) to chat messages. An assistant
        # turn that emitted intents MUST keep them as tool_calls: Qwen's chat template
        # raises on a tool message that follows an assistant message without tool_calls,
        # and Ollama surfaces that as HTTP 500 (measured: every post-tool turn 500'd).
        msgs = []
        for m in convo:
            out = {"role": m.get("role", "user"), "content": m.get("content", "")}
            # FRAMES RIDE HERE, AND ONLY HERE. Measured 2026-09-13 against the live
            # qwen38-heretic:q3km-vl: ollama's /api/chat takes images as a LIST ON THE
            # MESSAGE, beside content. Both OpenAI-style spellings inside content —
            # [{"type":"image","image":b64}] and [{"type":"image_url",...}] — are rejected
            # with HTTP 400. SAGE #76 and #77 pinned the rejected shape and stayed green,
            # because both assert what reaches the payload dict and neither ever sends it to
            # a server: a delivery test that never posts proves shape, not substance.
            #
            # This flattening rebuilt every message as {role, content} and silently dropped
            # every other key, so `images` died here — one line between a frame and a model
            # that can already see it. ollama_irp needs no change: it forwards `messages`
            # untransformed (pinned by #76), so the field survives from here to the wire.
            if m.get("images"):
                out["images"] = list(m["images"])
            if m.get("role") == "assistant" and m.get("intents"):
                out["tool_calls"] = [{"function": {"name": i.effector, "arguments": dict(i.args or {})}}
                                     for i in m["intents"]]
            msgs.append(out)
        # The anchor for THIS prompt is a count of the same tail kind. With none yet (the first
        # step after a tool turn, on a template that drops the tools there), the other kind's
        # count stands in for the window arithmetic, but it is not a basis for calling a cut.
        _tail = _tail_kind(llm, msgs)
        measured = anchors.get(_tail)
        _same_tail = measured is not None
        if not _same_tail and anchors:
            measured = next(iter(anchors.values()))
        # LEAVE ROOM FOR THE ANSWER BEFORE ASKING FOR ONE. Every tool result is appended,
        # so the prompt the loop ENDS on is not the seed it started from. Without this it
        # grows until the server cuts the generate mid-sentence: measured on Legion, 27 of
        # 506 generates ended with prompt + eval == num_ctx exactly, and one beat lost its
        # closing words nine times in a day. Anchored on the server's own count from the
        # previous generate, so only the delta rides an estimate.
        # THE SAME SCHEMA COUNT THE PREFLIGHT BELOW USES. #490 measured `uncounted` for the preflight
        # only; compaction still assumed _UNCOUNTED_CHARS (12,900) against ~30,500 sent at 38 verbs, so
        # with no server count yet it stopped ~17.6k chars short and the preflight then refused the step
        # (estimated 32,762 of 32,768; found adding one verb, 2026-10-27).
        msgs, _elided = compact_convo(msgs, llm, reserve=reserve, measured=measured,
                                      spill_root=getattr(client, "memory_root", None),
                                      own_turns=compact_own_turns, uncounted=uncounted)
        if _elided:
            compacted.append({"step": len(thoughts), "elisions": len(_elided),
                              "chars": sum(e["chars"] for e in _elided),
                              "after": convo_composition(msgs)})
        # After compaction, so the line is never elided and the window arithmetic below counts it.
        if (act_form == "tools" and _reminder and _tail_kind(llm, msgs) == "after_turn"
                and msgs and msgs[-1].get("role") == "tool"):
            msgs[-1] = {**msgs[-1], "content": f"{msgs[-1].get('content', '')}\n\n{_reminder}"}
        try:
            _ctx = int(getattr(llm, "num_ctx", None) or 0)
        except (TypeError, ValueError):
            _ctx = 0
        # NEVER SEND WHAT THE WINDOW CANNOT HOLD (WINDOW_SEND_MARGIN). From step 2 on, judged on a
        # server-anchored estimate (the previous step's prompt_eval_count plus the delta); on step 1,
        # with no count yet, on the PREFLIGHT_CPT estimate, which errs high. Not sent means no cut,
        # no 400, and nothing said in the being's name.
        if _ctx > 0:
            if measured is not None:
                _est, _cause = _est_tokens(_convo_chars(msgs), measured), "over_window"
                if not _same_tail and _tail == _TAIL_USER:
                    # anchored on a count made WITHOUT the tool schemas, which this prompt carries
                    _est = max(_est, preflight_tokens(msgs, uncounted, llm))
            else:
                _est, _cause = preflight_tokens(msgs, uncounted, llm), "preflight"
            if preflight_refuses(_est, _ctx):
                return _window_full(_cause, int(_est), _ctx)
        try:
            _room = int(getattr(llm, "num_ctx", 0) or 0) - reserve
            at_floor = bool(measured) and _room > 0 and _est_tokens(_convo_chars(msgs), measured) > _room
        except (TypeError, ValueError):
            at_floor = False
        retried = 0
        nudged = False
        retry_cause = None
        sent = _sent_budget(llm)          # the num_predict of the reply that stands
        response_from_json_act = act_form == "json"
        resp = _once(msgs)
        content = resp.get("content", "") or ""
        calls = resp.get("tool_calls", []) or []
        if content.startswith("[OllamaIRP:") and NO_USER_QUERY in content and not calls:
            # The server cut the user turn off the front (WINDOW_SEND_MARGIN). The same list cannot
            # succeed again, and the 400's text is not the being's reply: the window is full.
            import sys as _sys
            print(f"[tool-loop] the server cut this prompt's user turn; window full, not retried: "
                  f"{content[:200]}", file=_sys.stderr)
            return _window_full("server_cut", int(_est_tokens(_convo_chars(msgs), measured)), _ctx or None)
        if content.startswith("[OllamaIRP:") and not calls:
            # a transport failure is not the being's turn: retry once with a bigger budget,
            # then let the failure through as the visible reply rather than pretending.
            # The common 500 here is "invalid tool call arguments ... unexpected end of JSON
            # input": a long memory_write body cut off by num_predict (measured 2026-09-04).
            import sys as _sys
            print(f"[tool-loop] transport error, retrying once: {content[:200]}", file=_sys.stderr)
            # Same rule as the length-retry below: the SAME prompt to a deterministic
            # model is the same failure (legion-being 20:33Z 2026-09-08: journal body cut
            # mid-JSON, retried identically, cut identically; the beat's reflect recorded
            # nothing). The model is told what happened and asked for a shorter body.
            # MAKE ROOM BEFORE ASKING AGAIN. This retry used to append the nudge — GROWING
            # the prompt — and then ask for the think budget (6000) on top. Measured three
            # times on 2026-09-13 (14:39Z, 19:02Z, 19:45Z): the prompt was already 22,353 of
            # 24,576, so the retry had ~2,200 tokens for a nudge plus a body that had just
            # failed to fit in more than that. A retry with less room than the attempt it is
            # retrying is not a retry. Compact hard first, with a reserve big enough that
            # the body has somewhere to live.
            msgs, _re_elided = compact_convo(msgs, llm, reserve=_retry_reserve(llm, msgs, measured),
                                             measured=measured,
                                             spill_root=getattr(client, "memory_root", None))
            room = _retry_room_chars(llm, msgs, measured)
            retry_cause = "cut_call"
            msgs.append({"role": "user", "content": (
                "[harness] Your previous tool call could not be delivered: its arguments were "
                "cut off before the JSON closed — the window ran out while you were writing "
                "the body. I have freed room by eliding older tool results. Make the same "
                f"call with a body of AT MOST about {room} characters"
                + ("" if room > 400 else " (that is very little — write a pointer, not the content)")
                + "; what you leave out can go in the next beat. The number is measured, not "
                  "a guess: it is what is actually left in the window.")})
            nudged = True
            # no raw reply here, so no prompt_eval_count: the retry gets the think budget
            # (for a no-think model that is still more than its variant num_predict)
            with _retry_room(llm, _retry_budget(llm, None)) as budget:
                resp = _once(msgs)
                retried += 1
                sent = budget
            content = resp.get("content", "") or ""
            calls = resp.get("tool_calls", []) or []
        # A REPLY THE WINDOW CUT IS NOT THE BEING'S LAST WORD (2026-10-30). The remedies below
        # were reached only by an EMPTY turn, so a reply that had started and was then cut at the
        # wall (prompt + eval == num_ctx, done_reason "length", no tool call) stood as the step's
        # final answer: no retry, nothing recorded. mcnugget-being, gemma4:12b at num_ctx 16,384,
        # the first five beats after #599 turned its thinking on: three ended this way, mid-
        # sentence, at prompts of 14,428, 13,563 and 13,701, each beat stopping at 4-7 explore
        # steps instead of 7-8. A cut with content gets the window-cut retry an empty one gets.
        _raw0 = resp.get("raw") or {}
        cut_reply = bool(content and not calls and _raw0.get("done_reason") == "length"
                         and retry_cause_of(llm, _raw0) == "window")
        if (not content and not calls) or cut_reply:
            # An empty turn is a harness signal, not a being's choice: say why on stderr
            # (budget exhausted in deliberation, adapter stripped everything, ...).
            import sys as _sys
            raw = resp.get("raw") or {}
            msg = raw.get("message") or {}
            print(f"[tool-loop] {'WINDOW-CUT reply' if cut_reply else 'EMPTY turn'}: "
                  f"done_reason={raw.get('done_reason')} "
                  f"prompt_eval={raw.get('prompt_eval_count')} eval={raw.get('eval_count')} "
                  f"raw_content={str(msg.get('content', ''))[:200]!r} "
                  f"thinking={str(msg.get('thinking', ''))[:200]!r}", file=_sys.stderr)
            _kept = (None if cut_reply else
                     keep_empty_thinking(getattr(client, "memory_root", None), raw, msg))
            if _kept:
                print(f"[tool-loop] EMPTY turn's whole thinking kept: {_kept}", file=_sys.stderr)
            # Qwen3.8 (heretic) sometimes re-opens a think block even with think=false and
            # spends the whole budget there (measured 5/10 turns, 2026-09-03). Give it room
            # ONCE to finish and act, rather than recording silence as the being's choice.
            # Room = what the window has left after this prompt (_retry_budget), sent as an
            # override so the config's first-attempt budget cannot silently re-apply.
            # DID IT RUN OUT OF ROOM, OR NEVER START ANSWERING? Those want opposite
            # remedies and the old code gave both the same one. A generate that produced a
            # think block and no content did not need more room — it needed to stop
            # deliberating, and handing it a bigger budget bought a longer silence.
            thought_only = (bool(str(msg.get("thinking") or "").strip())
                            and not str(msg.get("content") or "").strip())
            # ACTED, THEN STOPPED, IS DONE (nomad-claude, 2026-11-12). A clean stop after this
            # turn already ran tools is the being's turn ending, not a silence. The seed holds
            # no tool messages, so one in `convo` means it acted in this turn. nomad-being
            # (gemma4:e2b), measured on its kept empty turns 11-05..11-12: 539 of 652 thinkings
            # say so in words (the calls were already made, the task was complete, and it would
            # stop); 531 of those stopped cleanly, median 181 output tokens of 3000.
            # Each got "[harness] Your previous attempt returned thinking without a reply ...
            # Act now: one tool call", which it obeyed with a witness of its own "failure",
            # and its journal and seat messages filled with apologies for a fault it never
            # had. The Sprout case above (zero acts, a person's question unanswered) has no
            # tool message in convo, so it is still retried.
            acted_then_stopped = bool(thought_only and raw.get("done_reason") == "stop"
                                      and any(m.get("role") == "tool" for m in convo))
            if acted_then_stopped:
                thought_only = False
                print("[tool-loop] acted, then stopped cleanly: the turn is done, no retry",
                      file=_sys.stderr)
            # A THINK-ONLY TURN IS THE SAME DEFECT WHETHER OR NOT THE WINDOW CUT IT. The
            # discriminator above was computed and then used only inside `done_reason ==
            # "length"`, so the model that deliberated and stopped CLEANLY with an empty
            # content channel fell through every remedy and was recorded as silence.
            #
            # Measured on Sprout 2026-09-24, beat 00:13:42Z, woken by dp's own message: four
            # phases, done_reason "stop" on every one, 183 + 778 + 243 + 274 = 1,478 tokens
            # generated, content empty throughout, zero acts. dp had asked the being a direct
            # question; the beat recorded no answer and no reason for one. From outside — and
            # in the beat record, which is what the fleet reads — that is indistinguishable
            # from a being that read the question and chose not to reply. It is not the same
            # thing, and the record must not claim it is (legibility 2.6: an unreadable
            # envelope is not an absence of intent).
            #
            # `length` still also means "out of room", so the two remedies stay apart: room
            # for a cut-off answer, thinking OFF for one that never started answering.
            if (raw.get("done_reason") == "length" or thought_only) and (
                    hasattr(llm, "max_response_tokens") or hasattr(llm, "num_predict_override")):
                retry_cause = retry_cause_of(llm, raw)
                # the server's count of what failed, against the list it counted (before any nudge)
                _failed = ((int(raw["prompt_eval_count"]), _convo_chars(msgs))
                           if raw.get("prompt_eval_count") else None)
                if thought_only:
                    # NOT the same prompt again: the retry has to change something the model
                    # can see. Measured 2026-09-08, five beats running, an identical prompt
                    # produced an identical cut-off deliberation — a deterministic loop,
                    # twice a beat. This says what happened and asks for one act.
                    # The sentence names what ACTUALLY happened: telling a model the window
                    # cut it when it stopped on its own is a false statement about its own
                    # last turn, in a nudge whose whole purpose is that the model believe it.
                    # WHICH LIMIT (2026-10-07): a `length` stop is the window only when prompt +
                    # eval filled num_ctx. legion-being's last 400 empty first attempts were 189
                    # window, 209 output budget -- and every one of them was told "the window cut
                    # it". The being then read its window-wall cuts as budget cuts. Say which.
                    _cut = ("and the window cut it before any tool call. The window will not grow."
                            if retry_cause == "window" else
                            f"and reached your output budget for one reply ({raw.get('eval_count')} "
                            f"tokens) before any tool call; the window itself still had room."
                            if retry_cause == "output_budget" else
                            "and was cut off before any tool call."
                            if retry_cause == "length"
                            else "and then stopped without writing anything in your reply.")
                    # NAME WHERE THE DELIBERATION WENT. legion-being 2026-10-05, at num_ctx 32768:
                    # six of six kept empty turns were 18-28k chars of thinking that drafted the
                    # code it meant to write (whole functions), cut before the write. The retry
                    # said "act now" and nothing about the draft, so the next attempt derived it
                    # again from scratch. The draft is kept (keep_empty_thinking); say so.
                    # Provider token counts do not establish how much thinking survived
                    # in the response. Preserve the returned text without calling it the
                    # whole deliberation (observed: 6000 tokens, 149 returned characters).
                    _where = (f"The thinking text returned by the provider is saved as {_kept} -- memory_read a "
                              f"narrow range of it to reuse what you drafted rather than "
                              f"deriving it again, and draft long code in a scratch file "
                              f"(memory_write) rather than in your thinking. "
                              if _kept and empty_thinking_worth_naming(
                                  raw, str(msg.get("thinking") or "")) else "")
                    _usage = (f"The provider reported {raw['eval_count']} output tokens"
                              if raw.get("eval_count") is not None else
                              "The provider did not report an output token count")
                    msgs.append({"role": "user", "content": (
                        f"[harness] Your previous attempt returned thinking without a reply or tool call "
                        f"{_cut} {_usage}; "
                        f"{len(str(msg.get('thinking') or ''))} thinking characters were returned. "
                        f"{_where}Act now: one tool call. The "
                        f"deliberation belongs in journal.md, after the act.")})
                else:
                    # A cut that HAD produced content ran out of room: a different true sentence
                    # (reconciliation 2026-09-18, kept through 2026-09-25).
                    msgs.append({"role": "user", "content": (
                        f"[harness] Your previous answer was cut off "
                        f"{ {'window': 'at the window', 'output_budget': 'at your output budget for one reply'}.get(retry_cause, 'by a length limit') } "
                        f"({raw.get('eval_count')} tokens) before it finished. Nothing of it was "
                        f"delivered. Say or call the SHORTEST form of what you were doing; what you "
                        f"leave out can go in the next beat.")})
                nudged = True
                # A WINDOW CUT IS RETRIED WITH ROOM, OR IT IS THE SAME CUT AGAIN (2026-10-08). This
                # retry never compacted, so a turn that filled the window was re-sent as the same
                # prompt (plus a nudge when it only thought). legion-being 09:52Z, on the carrier:
                # 26,241 + 6,527 = 32,768, retried at "num_predict=8000" with ~6.4k actually left;
                # thinking off, it wrote its #360 code into memory_write, the call was cut mid-JSON
                # at the wall, llama-server returned 500, and that error became the beat's last reply
                # (6 generates). So: compact against the server's own count of what failed, to leave
                # the retry _RETRY_RESERVE, and size the retry from what is left after that.
                # Output-budget and stopped-thinking retries are unchanged: the window had room.
                _budget_raw = raw
                if retry_cause == "window" and _failed:
                    # A being may already reserve MORE than the historic retry default.
                    # A window-cut retake must increase, never relax, that chosen headroom.
                    retry_reserve = max(_RETRY_RESERVE, reserve + 1024)
                    msgs, _re = compact_convo(msgs, llm, reserve=retry_reserve, measured=_failed,
                                              spill_root=getattr(client, "memory_root", None),
                                              own_turns=compact_own_turns)
                    if _re:
                        compacted.append({"step": len(thoughts), "elisions": len(_re),
                                          "chars": sum(e["chars"] for e in _re), "before_retry": True,
                                          "after": convo_composition(msgs)})
                    _budget_raw = dict(raw, prompt_eval_count=int(_est_tokens(_convo_chars(msgs), _failed)))
                from contextlib import ExitStack
                with ExitStack() as _stack:
                    budget = _stack.enter_context(_retry_room(llm, _retry_budget(llm, _budget_raw)))
                    # NO ROOM TO THINK AND ANSWER: a cut reply whose retry has less window left than
                    # one thinking reply's budget would only think into the same wall again (the
                    # cuts above left 1.9-2.8k tokens, against a 3,000 think budget), so that one
                    # retry answers without thinking. With room enough, thinking is left alone.
                    _tight = bool(cut_reply and sent and _window_left(llm, _budget_raw) < int(sent))
                    unthought = bool((thought_only or _tight) and _stack.enter_context(_no_think(llm)))
                    print(f"[tool-loop] retrying once with num_predict={budget}"
                          f"{' , thinking OFF and a nudge' if unthought else ''} "
                          f"(num_ctx={getattr(llm, 'num_ctx', None)} prompt_eval={raw.get('prompt_eval_count')})",
                          file=_sys.stderr)
                    resp = _once(msgs)
                    retried += 1
                    sent = budget
                    content = resp.get("content", "") or ""
                    calls = resp.get("tool_calls", []) or []
        _evidence = (template_evidence(content) if retake_bare_placeholder and not calls and act_form != "json"
                     else [])
        if _evidence and not salvage_tool_calls(content, tools):
            # A TEMPLATE IS NOT A REPLY (2026-10-08) -- IN THE CALLERS THAT OPT IN, which are only explore and
            # posture, where it was measured (GPT on #403: this loop also runs answer, governed and raising turns).
            # On Sprout since 09-29, 30-60% of explore replies a day were only "[Your complete, well-structured
            # response following all constraints]" with no call, while the thinking had planned an act; acted ~25%.
            # Offline on its real seed: native 0/10 acts, 7/10 this template; the JSON act form made 6/6 (E11), and
            # the answer turn's identical failure was fixed the same way (#237). So THIS step, once, is retaken in
            # that form; words, calls and expressions keep the native path.
            # INTERPRETED INTENT MUST NOT SILENTLY REPLACE EXPRESSED INTENT (the exploration's invariant): the record
            # keeps the original output and its thinking, the evidence that classified it, the policy, and the
            # retry-derived result, marked as such. The template is not shown back to the being as its words.
            _orig = resp
            _orig_thinking = str(((_orig.get("raw") or {}).get("message") or {}).get("thinking") or "")
            _offered = {t["function"]["name"] for t in tools}
            _basis = ["opted_in_phase", "no_native_call", "nothing_salvageable"] + _evidence + (
                ["thinking_named_a_tool"] if any(re.search(rf"\b{re.escape(n)}\b", _orig_thinking) for n in _offered)
                else [])
            resp = _json_act(msgs)
            response_from_json_act = True
            content = resp.get("content", "") or ""
            calls = resp.get("tool_calls", []) or []
            _act = calls[0]["function"] if calls else None
            placeholders.append({
                "step": len(thoughts), "original": (_orig.get("content") or "")[:1000],
                "original_thinking": _orig_thinking[:1500], "basis": _basis, "policy": "json_act_once",
                "retry_derived": True, "act": _act["name"] if _act else None,
                "result": ({"act": _act["name"], "args": _act.get("arguments")} if _act else {"reply": content[:500]})})
        thoughts.append(str(((resp.get("raw") or {}).get("message") or {}).get("thinking") or ""))
        # What the window did this generate, from the reply that stood (after any retry):
        # prompt_eval_count + eval_count == num_ctx with done_reason "length" is the wall
        # beat 46 hit; it was only on stderr then and had to be reconstructed by hand.
        # num_predict is the budget of THIS reply (the retry's room when it retried), so
        # "did the retry have more room than the first attempt" reads from the file, not
        # from stderr (SAGE #45 sends the room; this says what it was).
        raw = resp.get("raw") or {}
        _server_cut = None
        if raw.get("prompt_eval_count"):
            # re-measure from the list AS SENT: any nudge appended above is inside this count
            _now = (int(raw["prompt_eval_count"]), _convo_chars(msgs))
            # ... unless the count is of what survived a server cut (SERVER_CUT_RATIO): then the
            # previous anchor stands, and the cut is recorded instead of believed.
            _expected = _est_tokens(_now[1], measured) if _same_tail else None
            if _expected and _now[0] < SERVER_CUT_RATIO * _expected:
                _server_cut = {"counted": _now[0], "expected": int(_expected)}
            else:
                anchors[_tail] = _now
                if first_measured is None and _tail in (None, _TAIL_USER):
                    first_measured = _now
        entry = {"done_reason": raw.get("done_reason"), "prompt_eval_count": raw.get("prompt_eval_count"),
                 "eval_count": raw.get("eval_count"), "retried": retried, "num_predict": sent,
                 "attempts": [dict(a) for a in attempts]}
        window = _window_pressure(llm, raw.get("prompt_eval_count"))
        if nudged:
            entry["nudged"] = True   # only when it happened: exact-compare callers stay exact
        if retry_cause:
            entry["retry_cause"] = retry_cause   # what the FIRST attempt hit; the counts above are the retry's
        # only when it happened: an always-present null would be noise in every record and
        # would break every caller that compares the entry exactly
        if compacted and compacted[-1]["step"] == len(thoughts) - 1:
            entry["compacted"] = compacted[-1]
        if raw.get("done_reason") == "length":
            _rep = repeat_loop(" ".join([str(resp.get("content") or "")] + [
                json.dumps(c["function"].get("arguments"), default=str)
                for c in (resp.get("tool_calls") or [])
                if isinstance(c, dict) and isinstance(c.get("function"), dict)]))
            if _rep:
                entry["repeat_loop"] = _rep
        # WHAT WAS SENT, IN THE PREFLIGHT'S OWN UNITS (#582 part 2). Beside the server's count of the same
        # prompt it is a measured chars-per-token for this model on this being's real seed, which the next
        # beat's preflight calibrates from (heartbeat.measured_preflight_cpt). The phase's first generate
        # only, native form only (the JSON form sends an extra ask and no schemas), and never a cut count.
        # PAIRED WITH THE SAME PROMPT (NOVA on #774): only a first attempt that stood. A retry may append a
        # nudge or be retaken as a JSON act (another prompt shape, no schemas), and its count is of that.
        if (raw.get("prompt_eval_count") and not _server_cut and act_form != "json"
                and not retried and not nudged and not response_from_json_act
                and not generates and _tail in (None, _TAIL_USER)):
            entry["prompt_chars"] = _text_chars(msgs) + uncounted
            # the images in that same count, so calibration can take them out (text_tokens; Nova on #850)
            entry["prompt_images"] = prompt_images(msgs)
        if _server_cut:
            entry["server_cut"] = _server_cut
            entry["window_full"] = "server_cut"
        _land(entry)
        if _server_cut:
            # A REPLY TO A CUT PROMPT IS NOT THE BEING'S ACT. The server dropped part of what was
            # sent (CBP 2026-10-21: posture counted 8,260 after explore's 16,150 -- its prompt holds
            # the whole seed, so about half was gone), and the model answered without it. Its calls
            # are not run and its words are not kept; the phase ends as a full window.
            return {"content": "", "intents": [],
                    "window_full": {"step": len(thoughts) - 1, "cause": "server_cut",
                                    "estimated_prompt": _server_cut["expected"],
                                    "num_ctx": getattr(llm, "num_ctx", None)}}
        if not calls and content and not response_from_json_act:
            # the call in the wrong channel: lift it, gate it as normal, record that it was lifted
            calls = salvage_tool_calls(content, tools)
            salvaged.extend({"step": len(thoughts) - 1, "effector": c["function"]["name"],
                             "form": c["_salvaged"]} for c in calls)
        if window is not None:
            window = dict(window, floor=at_floor)
        return {"content": content, "intents": parse_tool_calls(calls), "window": window}

    result = run_tool_turn(client, generate, seed_messages, max_steps=max_steps,
                           deadline=deadline, interject=interject,
                           should_yield=should_yield, window_warn_at=window_warn_at,
                           floor_handoff_after=floor_handoff_after)
    result.thinking = thoughts
    result.salvaged = salvaged
    result.generates = generates
    # The compaction log belongs to the function that OWNS it. run_tool_turn does not
    # define `compacted` — attaching it there is a NameError no test would catch, which is
    # exactly what my first attempt did. Copied here so the intervention is observable in
    # the beat record (GPT review of #82: a list nobody returns is not an instrument).
    result.compacted = list(compacted)
    result.json_arg_failures = list(json_arg_failures)
    result.placeholders = list(placeholders)
    result.seed_measured = first_measured

    return result
