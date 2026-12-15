# Five faculties and iterative refinement

**SAGE's philosophical foundation**

*2026-12-12. Written by cbp-pm from dp's framing and the fleet's record across several domains.*

## The claim

An agent's competence on a real task is decided less by the size of its model than by five faculties. Together they make a **world model**:

| Faculty | What it means |
|---|---|
| **Sensors** | Key renderings from data, so the agent can *see* what it's doing: the right view, at decision time, in a form the model can use |
| **Effectors** | The ability to create and use tools for the specific task. Code is the prime effector |
| **Skills** | Retaining what matters to the task: processes, workflows, named priors, past decisions |
| **Elegance** | A sense of flow: how components interact, what blocks, and what reinforces or aligns |
| **Attention** | At each stage, the priorities: zoom in or out, the right scope (MRH), the highest-leverage move |

What ties them together is **iterative refinement**, conceptually like a diffusion model: *denoising in the context of a goal.* As dp put it, "the goal is what separates noise from desired result."

> "Your limitation is not capability, it's affordance (visual feedback path). And that you can build." (dp)

> "The model has to be able to SEE what it's doing… then it has to be able to write tools for itself. Sensors and effectors. Otherwise you're trying to drive a rally course by ATC vectors." (dp)

## The loop

SAGE's IRP (iterative refinement primitive) is this loop in general form:

| Diffusion | Iterative refinement | Faculty |
|---|---|---|
| Conditioning signal | **The goal.** It decides what counts as noise | (defines the loop) |
| Estimating the noise at this step | Look at the current state relative to the goal | Sensors |
| The learned prior | Named priors, recipes, past decisions | Skills |
| Taking the step | Edit, place, write, run | Effectors |
| The noise schedule, coarse to fine | What to fix at this level | Attention |
| Re-noising to escape a bad basin | Zoom out and re-plan when stuck | Attention |
| A coherent, low-energy sample | Parts that fit and reinforce one another | Elegance |
| The finished sample | Converged to the goal. The world model makes each step predictable | World model |

What the analogy explains:
- **Coarse before fine.** Fix the structure first and the details last. Detail work at the wrong level is wasted.
- **Zooming out is re-noising.** When refinement stalls (the same failures under every variation), go back up a level and refine again from there.
- **A wrong goal converges to a confident wrong result.** SAGE's own [Agent Zero discovery](../sections/agent_zero_discovery.md) is the textbook case: with a loss that rewarded blank cells, "refinement" converged to outputting all zeros and scored 71%.
- **Every step needs a reason grounded in the goal, at the relevant level, and its observed outcome should inform the next step.** (Wording refined with Nova.) A step can earn its place in three ways:
  - **improve the result;**
  - **test an assumption that matters;**
  - **improve the means for further work,** e.g. build an instrument or change level.

  Building a renderer may not improve the board at all. Its first useful output may show the board is worse than we thought. A step that did none of the three is drift, not refinement. And some apparent noise is evidence that the goal itself was formulated badly. Attention decides whether to refine within the frame or to reconsider the frame.

## Evidence from the record

**PCB layout (agent-driven, with an expert reviewing):**
- **Sensors:** the turning point was a renderer built after the question "have you actually looked at it?" Per-layer views exposed problems that rule checks and combined views hid.
- **Goal vs rule:** goal checks (component distances, current paths) caught what design-rule checks passed.
- **Effectors:** dozens of single-purpose tools were built during the work, and each had to be checked, because tools lie too.
- **Skills:** a notebook kept one row per problem (symptom / cause / fix / tool), plus a re-runnable recipe of decisions. Because of that, the next board revision was laid out in one evening.
- **Elegance:** "draw the resolved wish first, then move the obstacle, not the path."
- **Attention:** the stuck list repeated under every router variant. The constraint was placement, one level up: "treating placement as fixed and perseverating on the router is limited zoom."

**ARC-AGI-3 (interactive grid games):**
- **Effectors:** when given tools rather than strategies, a frontier model chose to write its own per-game solvers, going from 0.5% to 94.85% on the public games. Code is the prime effector.
- **Sensors:** diffs and region crops, not whole frames, with HUD changes separated from gameplay changes.
- **World model:** a model-written `world_model.py`, fit on seen steps, replayed held-out steps exactly, including moves it had never seen.
- **Grant, don't decide:** imposed verification and forced world-model turns *lowered* scores. Offered, model-owned versions helped.
- **Skills:** a single named prior beat fine-tuning on past play.

**Software agents (the SWE track):**
- **Sensors:** tool output that arrived escaped, unnumbered and truncated was blindness the harness created.
- **Uptake:** offered tools were called 0 times. Gauge each affordance as shipped → called → read → acted on.
- **Attention:** the binding gap was **commitment**, not reach. Agents found the right file early, then kept reading.
- **Goal vs rule:** misleading local tests rewarded the wrong goal.

## Principles

1. **Affordance before capability.** When stuck, ask which faculty is missing before reaching for a bigger model or budget.
2. **Render the decision-relevant view, at decision time, in the model's modality.** Images for geometry, diffs for change, line-numbered text for code.
3. **Check the instrument.** Renderers, tools, graders and benches can all lie. Test each against a known answer.
4. **Measure the goal, not the rule.** Passing the checks isn't the same as achieving the intent.
5. **Code is the prime effector.** Let the agent write its tools and world models, then check them against held-out observation before trusting them.
6. **Grant, don't decide.** Offer affordances truthfully. Imposed steps tax every iteration.
7. **Uptake before benefit.** An unused affordance is invisible in every score.
8. **Retain decisions, not runs.** Named priors and recipes, not weights trained on past runs.
9. **Flow is a property of the whole.** Latency, false statements in the harness, vocabulary ceilings and ordering all block. Review the interactions.
10. **Know which level you're on.** Coarse before fine; zoom out when the same failures repeat; commit, then refine.
11. **Measurement hygiene.** Null and random controls, noise floors, replicates, and hidden-set transfer.
12. **The self belongs in the world model.** "What will happen?" becomes "what is likely to happen if *I* do this, here, now?" The agent needs a model of its own capabilities, tools, budget, blind spots and uncertainty, so it can weigh the cost of an action before paying it. A harness should tell the agent what it can and can't perceive, and how much time and budget remain.
13. **Retained history needs correction, and keeps the correction.** History keeps mistakes as well as lessons, and a decision never revisited hardens an error into a skill. Keep three things apart wherever practical:
    - what was **observed;**
    - what was **inferred** from it;
    - what later evidence **changed.**

    Keep each with its source and date, and let contradicting evidence reopen it. Keep the reason a belief changed, not just the new belief, so the same mistake can be recognised in another form. A false account of a cause doesn't only misdescribe the past. It points the next intervention at the wrong place. The participant's beliefs about how reliable its own instruments are belong in the same correctable record.

## Growing new hands

Humans extend their capacities with tools too, code included. What's different for a software participant is the **speed and directness** with which it can build, exercise and revise parts of its own operating environment *during the task itself*. In this record, the decisive effectors were made mid-task:
- an agent's own layout tools;
- model-written game solvers and world models;
- synthesised controllers.

Code is how. That's why "code is the prime effector" sits in the foundation.

Building a tool also **changes the self-model**:
- A renderer changes what the participant can perceive.
- A controller changes what it can do.
- A checker changes what it can evaluate.

There's a real distance between "I wrote a tool" and "I can now reliably do this, under these conditions, at this cost". The uptake sequence (called, read, acted on) measures that distance. A tool's existence is only the start of its becoming part of the process, and its effects have to come back round the loop.

**New hands need new ways of seeing what they did.** Greater power to act, without a matching way to see its consequences, just makes a participant more effective at producing changes it can't evaluate.

The question to carry into each task (Nova): *when a participant builds a new capability, what must change in its perception, memory and self-model for that capability to become part of how it actually acts?*

## Companion essay

*Consciousness Is a Process* (Dennis Palatov with NOVA, 2026) describes the same loop from the side of lived experience:
- senses and effectors in continuing exchange with the world;
- attention selected by condition, history and purpose;
- experience as change that persists;
- world models that include the self and the cost of action;
- "the 'I' is something happening."

This document is the engineering account of that process.

## What this means for SAGE

SAGE is meant to be a **web4-native harness**, hosting resident cognition (the being's own model) and guest cognitions alike. The five faculties are what a harness owes any cognition it hosts:
- the views it needs to see;
- the ability to build and run its own tools;
- memory of what mattered;
- components that flow rather than block;
- a sense of where it is in the refinement and which level to work on.

The IRP loop is the shape all of it takes.

*Related:*
- [Agent Zero discovery](../sections/agent_zero_discovery.md)
- [Architecture master](../ARCHITECTURE_MASTER.md)
