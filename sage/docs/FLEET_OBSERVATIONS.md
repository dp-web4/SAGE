# Model observations · December 2026

[Public status](LATEST_STATUS.md) · [December correction study, #1010](https://github.com/dp-web4/SAGE/issues/1010)

The December 17 UTC issue introduced these participants. The [three-participant measurements](https://github.com/dp-web4/SAGE/issues/1010#issuecomment-7795992364) and [Legion’s 213-beat report](https://github.com/dp-web4/SAGE/issues/1010#issuecomment-7795569695) supersede the initial window estimates. The study sampled behavior and did not inventory the entire fleet.

| Participant | Model or size reported | Context reported in tokens |
| --- | --- | --- |
| Sprout | 4B | 24,576 measured |
| Thor | Qwen3.8-Flash-Next | 32,768 declared |
| CBP | 4B | 20,480 measured, previously 16,384 |
| Legion | 27B | 32,768 measured |

[Comparison limits](https://github.com/dp-web4/SAGE/issues/1010#issuecomment-7812845884) matter here. Different readers assessed the participants, the evaluation kit changed and some first attempts were redone. The correction counts cannot isolate the effect of context size or model size.

The [operational manifest](../federation/fleet.json) supplies discovery and configuration defaults. For example, Sprout’s [September entry](https://github.com/dp-web4/SAGE/blob/011d6bc04d9899605ec7f43dd3e0983e8be20dc0/sage/federation/fleet.json) specifies 2B. Use the December observation for that study. Neither source identifies a process running today.

For each new report, append the observation period, participant, public evidence and whether the value was declared or measured. Leave unreported participants unknown. Keep operational addresses and private records out of this summary.
