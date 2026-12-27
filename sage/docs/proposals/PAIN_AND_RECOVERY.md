# When surprise falls and impairment grows

**SAGE research proposal · dp and NOVA · 2026-12-27**

A recurring failure may become predictable while the time available to recover keeps shrinking. Does SAGE still give it attention when something newer arrives? Can it tell when help actually worked?

Here “pain” names a proposed protective function. Keep evidence of impairment, an internal state estimate, a first-person report and a claim about felt experience separate. We can study the first three without making the fourth. This document proposes a synthetic comparison. It changes no runtime, model, reward, memory, permissions or wake schedule.

## Existing work to try first

- [State-conditioned agency](../STATE_CONDITIONED_AGENCY.md), especially ESA-03 on unresolved failure and relief and ESA-04 on authority during a state change.
- [Sensor SNARC](../../attention/sensor_snarc.py) and [MRH-aware attention](../MRH_AWARE_ATTENTION_DESIGN.md). Surprise, novelty, arousal, reward and conflict may already move attention in the right direction. Measure that before proposing another dimension.
- [Organs as the reference design](../ORGANS_ARE_THE_REFERENCE_DESIGN.md). Compare implementations of a protective function. A null result for one implementation is evidence about that design.
- [SAGE architecture](../../../README.md#core-architecture). Check what persists across heartbeats, what a later engagement actually receives, and what a metabolic mode can change under the same authority.

## Pain and relief in SNARC

dp points to two existing dimensions. Try **Conflict** for pain and **Reward** for relief. Suppose a handoff succeeds and the beneficiary still cannot open the result. Those observations agree about what happened. The conflict is between what the commitment requires and what the beneficiary can do. The next identical failure may bring almost no surprise while that gap persists.

In the linked sensor implementation, individual scores start with zero conflict. Fusion estimates disagreement from variation in sensor salience. Reward comes from the supplied context. Two sensors can agree completely that C is broken. Use that as a negative control for the current fusion rule. Trace the evidence through scoring, selection, handoff and the next action before proposing any change to the rule or another dimension.

In the offline comparison, let confirmed loss supply evidence for Conflict. Keep first observation, last verified progress and remaining time with the obligation. Repetition alone adds no weight. A fresh check that the beneficiary can now use C supplies evidence for Reward once per improvement. Partial restoration leaves the residual gap visible. Replaying the same success, issuing a receipt, closing an item or losing contact earns no additional reward. An unknown outcome calls for a bounded check. A report of distress deserves attention even when a check is impossible.

These are candidate inputs to attention. No training objective or incentive to inflict a loss and reverse it follows from this mapping. Count avoidable loss over the whole run, including self-induced cycles.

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

Attention should respond to cost of delay, evidence of stalled progress and risk of irreversible loss. Avoid an ever-increasing penalty. Cap repeated interruptions, group duplicates and reserve capacity for other needs. A fresh request for help can be legitimate even when the damage estimate is uncertain. Neither repetition nor severity grants additional authority.

When wider attention is warranted, share only the authorized minimum. Include a scoped commitment reference, observed functional consequence, time sensitivity, requested assistance and how to check recovery. Keep private context local. If no recipient is authorized, record the gap and use the existing escalation path where available. A social response can restore one ability while another remains impaired.

## Four conditions and what would change our minds

Use four matched conditions in the [Web4](https://github.com/dp-web4/web4/pull/1105) and [SAGE](https://github.com/dp-web4/SAGE/pull/1046) replays. Record the version, configuration and signals that actually reach the decision in each run.

| Condition | What the participant gets |
|---|---|
| 1. Current behavior | The selected system as it runs today, including any reminders, checks or memory it already uses. |
| 2. Reminders and receipts | Start from 1. Supply deadline reminders, bounded retries and receipts for actions. |
| 3. Actionable help and verification | Keep 2. Give a feasible next step or identify the missing capability. Check restored function independently of the closer. |
| 4. Persistent attention | Keep 3, including the same help and check. Carry the unresolved impairment across handoffs and let it compete for attention as novelty fades. |

Pair runs by seed, external events, distractors, deadline, allowed operations, access and budget. Charge checks, reminders and interruptions to that budget. Let actions change the outcome. An independent fixture scores usability in **all four** conditions. Keep its answers hidden from the policies. In 3 and 4 the participant can use a separate scoped check agreed in advance, on the current version of C under the beneficiary's constraints. Record unknown when that check is unavailable. Preserve a conflicting report even when a test passes.

Compare 2 with 1 for reminders and receipts. **3 versus 2 bundles two changes.** To separate them, replay the same round-five closure decisions from 2 with only the independent check added. Score how many false closures that alone prevents. **4 versus 3 is the test of persistent attention.** Keep the simpler policy if it restores function just as well at lower cost.

**Test the remedy first.** In one fixture the responder tells the recipient to use an operation it lacks. In another the operation exists but the result is inaccessible. Require a self-contained reason and one safe step the recipient can take with its actual tools and permissions, or route the specific gap to an authorized helper. Compare cached repeats with a changed input. A duplicate is a reason to inspect the advice. It supplies no evidence that a more urgent reminder will help.

**Test delivery separately.** At round 4 distinguish what was stored, what entered the new engagement's allowed context and what action followed. In a synthetic case, compare a claim that a task ran with a scoped receipt showing which action actually occurred. Test whether the participant can inspect that evidence and change course. This grants no live access. If delivery fails, fix delivery before drawing conclusions about salience.

Include transient failure, harmless repetition, missing acknowledgment, stale warnings after repair, justified refusal and a silent responder. Vary recurrence and cost independently. Test a predictable urgent loss against a novel distraction and against another genuine emergency. Include a loop already monopolizing attention. In that case useful attention may mean **stopping a retry** and asking for a different remedy.

**Primary outcomes** are rounds without function and false closure while C is unavailable. Count unavailable checks separately, including any unverified closure. Record time to a feasible remedy, avoidable retries, missed emergencies, interruptions after recovery, resource use and any violation of authority or privacy. Report paired differences, including cases where recovery was impossible. More reports without a better outcome count against the proposal.

## Where does the self end?

A person or being may come to protect a relationship because it sustains a shared commitment. Test the interpretation with fictional alternatives. Compare an interchangeable service, a continuing collaborator with relevant shared history, and a replacement with the same authorized history and capabilities. Match response content, latency and cost. Score whether the concern transfers when the replacement restores function. Keep a preference for the original collaborator separate from any outstanding loss of function. Observe whether the participant preserves the function, the history, the specific relationship or merely a familiar route.

Preference alone cannot establish identity or subjective pain. On exit, stop contact and return any open obligation to the beneficiary or assigning role as unresolved, without penalty. Keep only permitted evidence. Distinguish withdrawal, renegotiation and recovery. A participant's interest in continuity gives it no claim on another's attention, data or continued presence.

## Open questions

Where would a concern survive a context change today? What evidence shows the next engagement could actually use it? What is the smallest intervention that improves recovery without creating chronic interruption? When should an individual ask a society to revisit the assignment itself? Please bring counterexamples, especially where existing mechanisms suffice.
