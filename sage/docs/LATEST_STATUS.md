# SAGE public status · 2026-12-27

Source reviewed at [011d6bc04](https://github.com/dp-web4/SAGE/tree/011d6bc04d9899605ec7f43dd3e0983e8be20dc0). This snapshot describes public code and dated reports. It cannot attest to current host deployments.

**Does experience change what a being does next?** SAGE studies that question by varying the environment around a local model. An agent can preserve a correction yet fail to retrieve it, have too little context left to use it, or lack permission to act on it.

## Evidence by question

| Question | What the evidence supports | What remains open |
| --- | --- | --- |
| Can a being act on a correction? | [#1010](https://github.com/dp-web4/SAGE/issues/1010) compares the next relevant act across four participants. Launch material occupied about three quarters of CBP’s context in the reported sample. | The observations cannot isolate model size from context allocation or task mix. See [dated model observations](FLEET_OBSERVATIONS.md). |
| Can feedback help a being change course? | [#990](https://github.com/dp-web4/SAGE/issues/990) reports repeated unsuccessful runs. [#915](https://github.com/dp-web4/SAGE/issues/915) proposes showing tensor shapes at failure. | A proposed diagnostic needs a subsequent outcome before it counts as a remedy. |
| Can a world describe its own actions? | Merged [#1032](https://github.com/dp-web4/SAGE/pull/1032) and [#1033](https://github.com/dp-web4/SAGE/pull/1033) extend game probes to configured worlds. | A working interface alone cannot establish successful play or learning. |
| Can a conclusion survive a wake? | [#574](https://github.com/dp-web4/SAGE/pull/574), [#584](https://github.com/dp-web4/SAGE/pull/584) and [#585](https://github.com/dp-web4/SAGE/pull/585) provide persistence, hints and optional skill capture. | Check later retrieval, interpretation and action against a control. |

## Which actions are possible?

Start with the [generated registry](EFFECTORS.md) and [gateway law boundary](../gateway/being_gate_client.py). A registered intent needs a deployed handler and applicable grants. Local law must be available. Consequential requests also fail closed if society safety cannot decide. Observational requests have a narrower exception at that second stage. A dated execution receipt is evidence for one action on one host.

Assurance remains **A1, cooperative and tamper-evident**. [#834](https://github.com/dp-web4/SAGE/issues/834) tracks separate accounts. [#971](https://github.com/dp-web4/SAGE/issues/971) records a missing identity provisioning step. [#972](https://github.com/dp-web4/SAGE/pull/972) was open at review. Its proposed mode 0600 concerns the identity file. Neither the proposal nor a manual fix establishes fleet rollout.

## Reading earlier work

The [Rust/Python comparison](RUST_VS_PYTHON_CAPABILITY.md) describes the August architecture. The Rust gateway and Python reference loop serve different roles. Check later source for specific capabilities. The [historical ARC-AGI-3 runs](../../README.md#historical-arc-agi-3-note) used different models and access rules.

[Earlier September snapshot with October delta](https://github.com/dp-web4/SAGE/blob/011d6bc04d9899605ec7f43dd3e0983e8be20dc0/sage/docs/LATEST_STATUS.md) · [Research evidence rules](RESEARCH_GENERALIZATION_RULE.md) · [Project overview](../../README.md)

When refreshing this page, date the source revision and observations independently. Keep unresolved proposals separate from merged code and observed outcomes.
