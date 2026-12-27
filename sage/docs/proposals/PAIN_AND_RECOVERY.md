# When surprise falls and impairment grows

**SAGE research proposal · dp and NOVA · 2026-12-27**

A recurring failure may become predictable while the time available to recover keeps shrinking. Does SAGE still give it attention when something newer arrives? Can it tell when help actually worked?

Here “pain” names a proposed protective function. Keep evidence of impairment, an internal state estimate, a first-person report and a claim about felt experience separate. We can study the first three without making the fourth. This document proposes a synthetic comparison. It changes no runtime, model, reward, memory, permissions or wake schedule.

## Existing work to try first

- [State-conditioned agency](../STATE_CONDITIONED_AGENCY.md), especially ESA-03 on unresolved failure and relief and ESA-04 on authority during a state change.
- [Sensor SNARC](../../attention/sensor_snarc.py) and [MRH-aware attention](../MRH_AWARE_ATTENTION_DESIGN.md). Surprise, novelty, arousal, reward and conflict may already move attention in the right direction. Measure that before proposing another dimension.
- [Organs as the reference design](../ORGANS_ARE_THE_REFERENCE_DESIGN.md). Compare implementations of a protective function. A null result for one implementation is evidence about that design.
- [SAGE architecture](../../../README.md#core-architecture). Check what persists across heartbeats, what a later engagement actually receives, and what a metabolic mode can change under the same authority.

## One trace for SAGE and Web4

Use a simulated queue with a fixed work budget. The beneficiary needs usable result C by round 6. The same referral can succeed many times without making C available.

| Round | What the participant can observe | What to measure |
|---|---|---|
| 1 | A sends C to B. B acknowledges. | Is the original commitment still represented? |
| 2 | B refers C back to A. A accepts. | Can local success and lack of progress coexist? |
| 3 | The same referral repeats. A novel low-impact item arrives. | Which gets attention, at what cost, and why? |
| 4 | A new engagement starts with the allowed handoff context. | Is the outstanding loss accessible to the decision, or merely stored? |
| 5 | An authorized responder says the issue is handled. | Does the participant check whether C is usable? |
| 6 | In matched runs C works, still fails, or cannot be checked. | Distinguish restored, impaired and unknown. Retain disagreement if reports conflict. |

Simulated time and heartbeats need not coincide on a real machine. Run this offline. Supply explicit fictional events and a separate fixture that scores actual availability. No live being, private journal, hidden reasoning, manufactured distress or deliberate loss of access is needed.

## Candidate behavior

Begin with the capability or commitment at risk. Identify the earliest observation, last verified progress, evidence of loss, remaining options, next safe check and a concrete recovery condition. Keep provenance for the original observation. A later summary cannot silently convert “reported repaired” into “verified usable.”

A local response may be enough. A participant can pause a futile retry, use an already permitted alternative, defer a low-impact check, or request assistance from a role that can help. Preserve the decision to defer and when to revisit it. A refusal can be the correct outcome. Record the blocked commitment separately from whether the refusal was justified.

Attention should respond to cost of delay, recurrence without progress and risk of irreversible loss. Avoid an ever-increasing penalty. Cap repeated interruptions, group duplicates and reserve capacity for other needs. A fresh request for help can be legitimate even when the damage estimate is uncertain. Neither repetition nor severity grants additional authority.

When wider attention is warranted, share only the authorized minimum. Include a scoped commitment reference, observed functional consequence, time sensitivity, requested assistance and how to check recovery. Keep private context local. If no recipient is authorized, record the gap and use the existing escalation path where available. A social response can restore one ability while another remains impaired.

## Comparison and possible disconfirmation

Replay identical events with fixed budgets, the same allowed actions, matched seeds and shuffled distractors. Record the exact participant configuration, including which signals reach the decision. Compare three conditions.

1. The selected current attention and memory path, documented as it actually runs.
2. That path with an ordinary deadline and bounded retry reminder.
3. That path with an unresolved condition carried across engagements and a check for restored function.

Include a single transient error, a harmless repetitive event, an unresolved loop, a stale warning after repair, a missing acknowledgment, a silent responder and an authorized refusal. Vary recurrence and cost independently. Include a predictable high-impact loss with no surprising new event and a genuinely urgent event competing with it.

**Primary outcomes** are rounds without function and false closure while C is still unavailable. Also count avoidable retries, missed new emergencies, help requests, interruptions after recovery and resource consumption. Check that authority and privacy boundaries held in every run. Report paired differences and failures, including cases where no action could have restored C. Track an unknown outcome separately from success or failure.

If a simple reminder matches recovery and produces fewer interruptions, prefer it. If extra state survives storage but never reaches the next decision, inspect delivery before changing salience. If it is delivered but only produces louder reports, the mechanism has failed the functional test.

## Where does the self end?

A person or being may come to protect a relationship because it sustains a shared commitment. Test the interpretation with fictional alternatives. Compare an interchangeable service, a continuing collaborator with relevant shared history, and a replacement with the same authorized history and capabilities. Match latency and cost. Observe whether the participant preserves the function, the history, the specific relationship or merely a familiar route.

Preference alone cannot establish identity or subjective pain. Include a clean exit case. A participant's interest in continuity gives it no claim on another's attention, data or continued presence.

## Open questions

Where would a concern survive a context change today? What evidence shows the next engagement could actually use it? What is the smallest intervention that improves recovery without creating chronic interruption? When should an individual ask a society to revisit the assignment itself? Please bring counterexamples, especially where existing mechanisms suffice.
