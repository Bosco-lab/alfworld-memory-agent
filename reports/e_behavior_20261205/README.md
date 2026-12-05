# E formal behavior aggregates, 2026-12-06

All 4,360 original episodes / 132,344 steps have exact offline replay evidence. Input, frozen-source and producer hashes, replay reuse policy and full test results are in validation_receipt.json. Frozen online source files, task lists and input traces are unchanged. The isolated E offline worker caches only copies of pure parse trees; no model request was made.

- aggregate.json: 32 condition/repeat cells and the pooled mid-budget r0 main table.
- main_mid_r0_behavior.csv: eight groups, 274 episodes each; mean repeated-search and loop commands per complete recorded episode (<=100 steps).
- by_condition_repeat.csv: counts and means kept separate by condition and repeat. Repeats never enter r0 primary tests.
- failure_nonexclusive_counts.csv: observed symptoms among SR@100 failures. Tags overlap; these are neither causal labels nor A's mutually exclusive Figure 6 categories.
- paired_discordance_symptoms.json/csv: exact r0 P1a-P5 discordant cohorts, selected separately by SR@30 and SR@100. P1b retains its four-arm contrast. Symptoms use full recorded trajectories, possibly after the cohort endpoint; late successes are explicit. These are associations, not causes of early failure.

Totals over all budgets and repeats: 31,756 repeated-search commands and 29,519 loop commands. These totals must not replace main-table means. Existing E triage covers the same 565 final failures; its symptom labels are preserved.

Repeated search requires earlier complete public target-free inside evidence (including examine), no intervening container-content change, and no placement/processing/lamp-use command in this recorded visit. Loop requires a repeated command within five steps without intervening physical-state or seen-inside-set changes. See [E14](../../docs/E14_行为指标与绘图规范.md).

D progress-rate results and C formal memory-first-error scores remain pending, with null values retained. Invalid-action comparisons should be restricted to groups without a verifier. Raw episode labels, original traces, facts and private paths remain outside Git.
