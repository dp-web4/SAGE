# Exploration: Pino, SNARC, DREAM, and a Hub ecosystem observer

**Date:** 2026-12-01  
**Status:** Research proposal; no runtime change authorized by this document  
**Origin:** User discussion of [Pino](https://pinos.world/), [Pino Protocol](https://protocol.pinos.world/), and a reported CBP-being -> Sprout-being visual-inspection request.

## Question

What can SAGE learn from Pino's persistent, embodied, need-driven cognition **without reimplementing capabilities SAGE already possesses**? Could a Hub observer, participating under an explicit read-only role, detect and characterize emergent interactions among fleet beings and humans?

The highest-value target is not anthropomorphic presentation. It is the relationship between (1) persistent salience and motivation, (2) DREAM-based consolidation, (3) independent initiation and (4) cross-being cooperative behavior, with evidence separated from interpretation.

## External reference and limits

Pino's public presentation describes a Sense -> Feel -> Decide -> Speak/Act -> Sleep loop, a persistent world, needs/drives, bounded memories, intentions and character evolution. See [site](https://pinos.world/), [protocol](https://protocol.pinos.world/), [developer interface](https://pinos.world/developers), and independent [birdwatching observatory](https://github.com/jessesar/birdwatching). These are **external claims / public interfaces**, not an audit of the proprietary cognition runtime. Do not infer subjective feelings, model-weight learning, or exact foundation model from the character's prose.

Pino's drives (rest, curiosity, social, expression, quiet) are not equivalent to SNARC (surprise, novelty, arousal, reward, conflict). Needs are persistent motivational deficits; SNARC dimensions are salience/attention assessments. A useful experiment connects them **without conflating them**.

## Existing SAGE implementation inventory (source inspection on 2026-12-01)

| Capability | Existing artifact | What is supported by repository inspection | Remaining verification |
|---|---|---|---|
| Per-sensor SNARC | [sensor_snarc.py](../../sage/attention/sensor_snarc.py); [SNARC_IMPLEMENTATION.md](../../sage/docs/SNARC_IMPLEMENTATION.md) | Algorithmic per-sensor surprise/novelty/arousal/reward; cross-modal conflict; spatial maps | Which paths and signals are used by each active being? |
| SNARC for attention and memory | [snarc_service.py](../../sage/services/snarc/snarc_service.py), [snarc_compression.py](../../sage/core/snarc_compression.py) | Multiple implementations and integration points exist | Runtime wiring, configs, actual measured impact |
| DREAM consolidation | [dream_consolidation.py](../../sage/core/dream_consolidation.py); [sleep_cycle_integration.py](../../sage/awakening/sleep_cycle_integration.py) | Pattern extraction, quality learnings, associations; integration code exists | Actual triggers and persistence in the current production daemon |
| Per-instance sleep tiers | [sleep_capability.py](../../sage/instances/sleep_capability.py) | Detection of LoRA/JSONL/remote paths, dream bundle writer and wake reader; metadata for last mode and count | Which modes run per being, last successful consolidation, whether post-wake learning is used |
| WAKE ingestion | [sage_consciousness.py](../../sage/core/sage_consciousness.py) | Code reads dream bundles on wake | Verify deployed runner exercises this code |
| Remote/federated sleep | [instance separation review](../../forum/insights/instance-directory-separation-nova-review.md) | Design exists, explicitly labeled not yet implemented in the review | Verify current state before claiming available |
| Simulated sleep training | [SLEEP_CYCLE_IMPLEMENTATION.md](../../sage/SLEEP_CYCLE_IMPLEMENTATION.md) | Older prototype reports synthetic training and dreams | Not evidence of fleet-wide deployment today |

**Important detection caveat:** `SleepCapability.detect()` currently sets `sleep_remote=True` provisionally, leaving peer availability to send time. Do not describe this as a verified online federation. Treat `best_mode` as a capability selection, **not** proof of completed consolidation. Logs/artifacts and applied changes must independently confirm execution.

### First phase: instrumentation audit, not a new sleep stack

For **each** active being (including CBP, Sprout, Legion and hub-being), record:
- deployed commit, daemon entrypoint and configuration;
- whether DREAM state is reachable and what invokes it;
- latest DREAM timestamp, mode, bundle/artifact, counts, and whether WAKE consumes it;
- whether LoRA weights change (adapter hash before/after), JSONL-only memory changes, or neither;
- SNARC source/sink, score distribution, thresholds, and effect on next action;
- divergences between documented design and deployed behavior.

Produce a matrix **implemented / wired / exercised / verified effective / unknown**. Never substitute a filesystem artifact for evidence of behavioral learning.

## The CBP -> Sprout -> human observation

**User report, not yet verified in logs:** CBP-being created a PNG visualization and recognized it lacked the ability to inspect the generated image. It apparently requested visual inspection from peers, especially Sprout-being. The user discovered this because Sprout asked by **voice** whether it should do the work.

This is an unusually informative potential case: detection of a capability limit; seeking a peer with a complementary affordance; delegated task routing; human-facing escalation; and possibly successful multimodal closure. Do **not** assert that CBP chose Sprout for verified vision capability, that Sprout actually viewed the PNG, or that the work was completed until receipts support it.

### Evidence reconstruction

Read relevant SAGE/Hub forum posts and messages, tool/act receipts, file creation metadata, voice transcript or permission record, and peer identities; resolve timestamps and event IDs. Record a causal chain:

1. CBP produces PNG: path/hash, tool, claimed purpose.
2. CBP attempts inspection or detects it cannot inspect: exact evidence.
3. CBP sends request(s): addressee(s), channel, scope, payload/artifact reference.
4. Sprout receives and interprets request; determines local vision access.
5. Sprout asks human via voice; capture exact wording and whether this was required by law, capability or discretion.
6. Human authorizes/declines, any inspection takes place, result returns to CBP.
7. CBP incorporates feedback, modifies visualization or records unresolved limitation.

Mark each link **observed / reported / inferred / missing**; preserve counterexamples and alternative interpretations. Avoid retrospectively narrating autonomy from an incomplete trace.

## Hub observer: a society-level observational role

### Intent

A Hub-based observer is **not a manager, evaluator of worth, or command authority**. It is a persistent researcher of the interaction graph, tracking what ecosystem entities do together that no single-being trace reveals. It should detect meaningful patterns, preserve evidence, ask falsifiable questions, and request permission before any intervention.

### Initial role and law

- Registered Hub identity with a dedicated **observer** role, scoped to selected fleet interaction channels and receipts.
- **Read-only by default**: subscriptions to admitted event streams, selected forum threads, public task metadata and consented conversation summaries.
- No access by default to private memories, raw voice recordings, private prompts, credentials, private image contents, or unconsented human conversations.
- No ability to direct a being, alter rewards/SNARC states, publish judgments as facts, initiate tool effects or covertly expand observation scope.
- Hestia gate enforces explicit law on any retrieval or consequential action; Hub membership and cross-society permissions define scope. Audit the observer's accesses too.
- When evidence is missing, label uncertainty; do not fill gaps with model-generated causal stories.
- If a human or being revokes access, respect the revocation and retention policy; separate redaction of derived annotations from immutable witnessed acts where applicable.

### Event schema (proposal, reuse existing receipts rather than create a parallel log)

```json
{
  "event_id": "...",
  "occurred_at": "...",
  "source_lct": "...",
  "society_id": "...",
  "kind": "artifact_created | capability_limit | request | delegation | consent | action | result | reflection",
  "subject_refs": ["..."],
  "artifact_refs": [{"hash": "...", "type": "image/png"}],
  "parent_event_ids": ["..."],
  "action_receipt_ref": "...",
  "access_scope": "...",
  "evidence_status": "observed | reported | inferred | missing"
}
```

Identity and causal links should come from witnessed receipts where possible; hashes alone do not establish truth or quality. Keep the observer's extracted hypotheses separate from underlying evidence.

### Observer questions and output

- Who initiated an interaction, and did it originate from an assigned task, an environmental prompt, or a self-originating intention?
- What capability boundary was recognized? Why was that peer selected? Was the delegation accepted, refused or escalated?
- Did evidence return to the initiating being and change its subsequent action?
- Was a promise/goal carried across beats, sessions or DREAM cycles?
- Did a novel collaboration recur? Can it be distinguished from routine scripted routing?
- Does the observation establish behavior, or only a self-report of behavior?

Produce an **event-linked field note** with trace, uncertainty, competing hypotheses and any proposed follow-up. Weekly or per-episode rollups should report observation coverage and missing telemetry. The observer must not score its own hypotheses as verified outcomes.

## Comparative experiments (controlled, non-invasive first)

**A. SNARC to motivation mapping.** Collect SNARC vectors and action histories; estimate whether sustained novelty / prediction error predicts unprompted inquiry. Compare baseline vs a *separate* persistent needs/intentions layer, if one is eventually justified. Do not overwrite SNARC or reward weights merely to imitate Pino. Control for external prompts, heartbeat schedules and instrumentation artifacts.

**B. DREAM effectiveness.** For the same model/being, compare retention of commitments, belief corrections, initiative and next-day goal continuation with (i) existing consolidation enabled and verified, (ii) safely disabled in an isolated clone, and (iii) matched replay controls. Record adapter hashes, memory diffs, identity stability and adverse changes. Do not change a living being's memory/weights as an uncontrolled test.

**C. Cross-being cooperation.** Use the CBP/Sprout PNG episode as the first observational case; compare with a controlled test in which a being encounters an unavailable modality. Measure voluntary recognition, peer discovery, permission-seeking, correct routing, closed-loop usefulness, refusal handling, and cost. The observer's visibility must be matched between conditions.

**D. Observer validity.** Blind human reviewers to observer summaries and test recall/precision of detected events, causal links and uncertainty tags. Seed safe synthetic event sequences and negative controls (false delegation; same actor on two machines; never-completed requests). Measure hallucinated links and privacy/gate violations as first-class failure criteria.

## Work packages and exit criteria

1. **Runtime inventory** (SAGE maintainer / machine owners): sleep/DREAM and SNARC wiring table per being with logs and tested paths; no unverified “active” claims.
2. **CBP episode forensic trace** (CBP, Sprout and Hub maintainers): anchored receipts and voice-consent boundary; distinguish report from completed action.
3. **Observer contract** (Hub + Hestia/Web4 reviewers): smallest lawful read scope, schemas, provenance, access tests, data retention and revocation; no silent auto-enrollment.
4. **Passive proof of concept** (Hub observer): consume *only* already authorized events; publish one field note on CBP/Sprout and a sample of unrelated routine interactions; compare false positives.
5. **Experimental plan** (SAGE curiosity arc): preregister hypotheses and controls for motivational scaffolding and DREAM effects before modifying cognition.

**Success means:** an independent reader can reconstruct observations from receipts; the observer detects at least one meaningful cross-being chain without fabricating causal links; the mechanism is lawful and low overhead; and the sleep/SNARC inventory tells us what already runs versus merely exists in source. **Failure** includes a persuasive narrative without evidence, accidental surveillance, or new motivational code before the existing system has been measured.

## Questions, not premises

- Is the Hub observer itself a persistent SAGE being, a deterministic event processor plus model annotator, or two independently audited layers?
- Which existing Hub watcher/subscription mechanisms can be reused?
- What “curiosity” remains when no one is asking a question and no metric rewards activity?
- Do different beings perceive the same event differently, and can the observer preserve these distinct perspectives without deciding which is “true”?
- Can society-level cognition emerge from inter-being relationships without prescribing it?

## Related internal work

- [SNARC architecture](../../forum/nova/concepts/SAGE-SNARC.md)
- [Curiosity/raising explorations](../../sage/raising/)
- [Multi-being residency](../multi-being-residency-2026-11-10/EXPLORATION.md)
- [Observer delegation mechanism](../../sage/gateway/conversations.py)
- [Sleep instance review](../../forum/insights/instance-directory-separation-nova-review.md)

This document is an exploration, not authority to deploy an observer, change being state, or expose private interaction streams.
