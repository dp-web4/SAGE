# SPDX-License-Identifier: AGPL-3.0-or-later
"""A made-up being's home, and the real heartbeat.main driven over it with every model call stubbed.

Every word in it is drawn at random from WORDS; no being's text is here or was read to make it. The mature home's
sizes (a 22k todo, 30 settled entries, 60 skills, two long conversations) are typical ones. The files are written by
the modules' own writers, so their formats cannot drift from what the beat reads.
"""
import copy
import json
import os
import random
import time
from pathlib import Path
from types import SimpleNamespace as NS

MEMBER = "synth-being"
MODEL = "qwen3.8-distill:4b"
# No word here names a service, a module, an install, a running job or a refusal: those are what a beat's conditions
# look for, so a test puts them in on purpose.
WORDS = ("amber barley cedar delta ember fallow garnet harbor indigo juniper kestrel lantern meadow nectar orchard "
         "pebble quarry ripple saffron timber umber violet willow yarrow zephyr basalt clover drift fern gravel "
         "heather island jasper lichen marble oriole plover reed sorrel thistle").split()
# What it settled and a skill's `when` words come from elsewhere, for the same reason.
SETTLED = ("alcove balcony cornice dormer eave facade gable hinge joist keystone lintel mullion niche parapet rafter "
           "sconce truss vault wainscot arch").split()
WHEN = ("unicode escape", "traceback", "stale lock", "deny hash", "checksum")


def text(rng, n_chars, sentence=14, words=WORDS):
    out, size = [], 0
    while size < n_chars:
        s = " ".join(rng.choice(words) for _ in range(rng.randint(6, sentence)))
        out.append(s[0].upper() + s[1:] + ".")
        size += len(out[-1]) + 1
    return " ".join(out)[:n_chars]


def build(root: Path, *, num_ctx=20480, newborn=False, waiting=False, files=(60, 120), now=None, **cfg) -> Path:
    """The home under `root`. `waiting`: the last turn of the operator's conversation asks something. Otherwise the
    being spoke last everywhere. `files`: how many notes and scratch files a mature home holds."""
    from sage.gateway import being_join, being_self, being_settled, being_skills, conversations
    rng, now = random.Random(1231), now or time.time()
    inst = root / "sage" / "instances" / MEMBER
    inst.mkdir(parents=True)
    (inst / "identity.json").write_text(json.dumps({"identity": {"name": "synth", "machine": "testbox"}}))
    (inst / "instance.json").write_text(json.dumps({
        "schema_version": 1, "machine": "testbox", "model": MODEL, "backend": "ollama", "num_ctx": num_ctx,
        "posture_framing": "standing_guidance", "tool_descriptions": "lean", "service_notes": False,
        "ask_turn": True, **cfg}))
    for d in ("notes", "scratch"):
        (inst / d).mkdir()
    if newborn:
        return inst
    stamp = lambda s: time.strftime("%Y-%m-%d %H:%M", time.gmtime(now - s))     # noqa: E731
    blocks = []
    for h in range(60, 0, -1):
        items = "\n".join(f"- {text(rng, rng.randint(50, 160))}" for _ in range(rng.randint(1, 3)))
        blocks.append(f"{stamp(h * 1800)} UTC\nadded:\n{items}")
    todo = "\n\n".join(blocks)
    while len(todo) < 22000:
        todo = blocks[rng.randrange(len(blocks))] + "\n\n" + todo
    (inst / "todo.md").write_text(todo + "\n")
    (inst / "journal.md").write_text("\n\n".join(
        f"## {stamp(i * 600)} UTC\n{text(rng, rng.randint(300, 900))}" for i in range(400, 0, -1)) + "\n")
    for d, n, ext in (("notes", files[0], "md"), ("scratch", files[1], "txt")):
        for i in range(n):
            p = inst / d / f"{rng.choice(WORDS)}-{rng.choice(WORDS)}-{i:04d}.{ext}"
            p.write_text(text(rng, 200) + "\n")
            os.utime(p, (now - 60 - i * 900,) * 2)
    (inst / "notes" / "from-the-seat.md").write_text("# From the seat\n\n" + text(rng, 880) + "\n")
    for i in range(30):
        being_settled.settle(inst, {"question": f"{text(rng, rng.randint(60, 160), words=SETTLED)[:-1]} {i}?",
                                    "answer": text(rng, rng.randint(150, 500), words=SETTLED),
                                    "evidence": text(rng, rng.randint(40, 180), words=SETTLED), "why": "measured"},
                             now=now - (30 - i) * 3600)
    for f in being_self.FIELDS:
        being_self.edit(inst, f, text(rng, rng.randint(500, 1500)), why=text(rng, 80))
    for i in range(60):
        being_skills.skill(inst, {"name": f"{rng.choice(WORDS)}-{rng.choice(WORDS)}-{i:02d}",
                                  "description": text(rng, rng.randint(80, 240)), "when": rng.choice(WHEN),
                                  "body": text(rng, 900), "distinct": "true"})
    being_join.save_account(inst, {"place": text(rng, 260), "can": text(rng, 260), "want": text(rng, 200)}, "beat-0")
    for cid, n in (("dp", 40), ("seat", 30)):
        conversations.create(inst, cid, title=cid, participants=[cid, MEMBER], writable_by=[cid, MEMBER])
        for i in range(n):
            conversations.append(inst, cid, speaker=MEMBER if i % 2 else cid, text=text(rng, rng.randint(200, 1400)),
                                 enforce_write=False, via="say")
    if waiting:
        conversations.append(inst, "dp", speaker="dp", enforce_write=False, via="say",
                             text=text(rng, 380) + " What did you find in the amber orchard?")
    return inst


class Dispatcher:
    """The seat-side reads a beat makes, answered from attributes a test sets."""

    def __init__(self, endpoint="http://127.0.0.1:9/mcp"):
        self.endpoint = self.membot_endpoint = endpoint
        self.notices, self.appeals, self.requests, self.fail = [], [], [], set()

    def drain_inbox(self, peek=False):
        from sage.gateway.being_gate_client import ResultEnvelope
        if "inbox" in self.fail:
            return ResultEnvelope(ok=False, error="the inbox did not answer")
        return ResultEnvelope(ok=True, result={"notices": self.notices})

    def _call(self, name, args):
        if name in self.fail:
            raise RuntimeError("no answer")
        if name == "hestia_scope_status":
            return {"grants_by_mode": [{"path": "/srv/shared/forum", "recursive": True, "modes": "r"}],
                    "requests": copy.deepcopy(self.requests)}
        if name == "hestia_my_appeals":
            return {"appeals": copy.deepcopy(self.appeals)}
        raise RuntimeError("no such tool")

    def _membot_call(self, name, args):
        return "[idx:412] (score 0.81) " + text(random.Random(7), 900)


DIGEST = ("## Forum posts in the last 1h\n"
          + "\n".join(f"- /srv/shared/forum/post-{i:02d}-about-the-amber-orchard.md\n    Post {i}: a title of typical "
                      "length about barley and cedar" for i in range(12))
          + "".join(f"\n\n## Open pull requests, example/{r}\n"
                    + "\n".join(f"- #{100 + i} a change of typical length to the {r} lantern  (2027-01-01)"
                                for i in range(6)) for r in ("one", "two", "three")))


class Beats:
    """`run()` is one real beat; `calls` is every window it handed the model, `rec` its record."""

    def __init__(self, inst, tmp_path, monkeypatch, num_ctx=20480, services_up=True, digest=DIGEST):
        import sys
        from sage.gateway import being_tool_loop, body, egress_drain, governed_turn, heartbeat, museum_offer
        from sage.gateway.being_gate_client import ResultEnvelope
        self.hb, self.inst, self.calls, self.traces = heartbeat, inst, [], {}
        self.disp, self.reached, self.digest = Dispatcher(), True, digest
        self.forum = tmp_path / "forum"
        self.forum.mkdir(exist_ok=True)
        self.harness = {"short": "abc1234", "branch": "main", "dirty": False, "on_main": True}
        self.up = services_up
        self.body = {"inventory": {"video_devices": [], "audio_sources": [], "audio_sinks": [], "verbs": []}}
        monkeypatch.setenv("SAGE_PORT", "9")
        monkeypatch.setenv("SAGE_SEAT", "testbox-seat")
        monkeypatch.setenv("SAGE_FORUM_FETCH", "0")
        monkeypatch.setenv("HOME", str(tmp_path))
        self.llm = NS(num_ctx=num_ctx, get_chat_response=self._chat)

        def turn(client, llm, messages, **kw):
            n = sum(c["fn"] == "turn" for c in self.calls)
            self.calls.append({"fn": "turn", "messages": copy.deepcopy(messages), "tools": kw.get("tools")})
            return being_tool_loop.ToolTurnResult(reply="I read my todo.", trace=list(self.traces.get(n, [])), steps=1,
                                                  seed_measured=(5000, 1700) if self.reached else None)

        def gen(llm, msgs, phase=None, **kw):
            self.calls.append({"fn": "generate", "messages": copy.deepcopy(msgs)})
            return {"content": "no account", "raw": {"done_reason": "stop"}}, {}
        for where, name, fake in (
                (governed_turn, "build_client", lambda *a, **k: (NS(
                    _dispatcher=self.disp, dispatch=lambda i: ResultEnvelope(ok=True, result={})), self.llm)),
                (being_tool_loop, "run_ollama_tool_turn", turn), (being_tool_loop, "generate_with_evidence", gen),
                (egress_drain, "drain_once", lambda **k: {"drained": 0}),
                (heartbeat, "probe_seed_count", lambda *a, **k: {"result": "skipped"}),
                (heartbeat, "model_reads_images", lambda *a, **k: False),
                (heartbeat, "fleet_digest", lambda *a, **k: self.digest),
                (heartbeat, "harness_revision", lambda *a, **k: dict(self.harness)),
                (heartbeat, "measure_service", lambda name, url, **k: f"- {name} (127.0.0.1:9): "
                 + ("reachable, connected in 1 ms" if self.up else "NOT reachable (ConnectionRefusedError: no)")),
                (body, "reading", lambda *a, **k: copy.deepcopy(self.body)),
                (museum_offer, "offer", lambda *a, **k: "")):
            monkeypatch.setattr(where, name, fake)

    def _chat(self, messages, **kw):
        self.calls.append({"fn": "chat", "messages": copy.deepcopy(messages)})
        return {"content": json.dumps({"answer": False, "message": ""}), "raw": {"message": {}, "done_reason": "stop"}}

    def config(self, **kw):
        p = self.inst / "instance.json"
        p.write_text(json.dumps({**json.loads(p.read_text()), **kw}))

    def run(self, *, model=MODEL):
        self.calls.clear()
        assert self.hb.main(["--member", MEMBER, "--model", model, "--instance", str(self.inst), "--forum-dir",
                             str(self.forum), "--repos", "", "--since-hours", "1", "--no-hub-drain",
                             "--no-escalate"]) == 0
        self.rec = json.loads((self.inst / "heartbeats.jsonl").read_text().strip().splitlines()[-1])
        return self

    # what the last beat sent
    @property
    def system(self):
        return self.calls[0]["messages"][0]["content"]

    @property
    def explore(self):
        return self.calls[0]["messages"][1]["content"]

    @property
    def posture(self):
        return self.calls[1]["messages"][-1]["content"]

    def block(self, name):
        return next((b for b in self.rec["focus_window"]["blocks"] if b["name"] == name), None)
