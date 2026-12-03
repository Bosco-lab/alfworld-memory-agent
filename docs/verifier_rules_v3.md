# D final verifier v3 — 2026-12-03

This freeze supersedes the D proposal to enable only R1/R2 for **new final runs**.
M4-V and M5-V both enable R1–R5, with unit soft penalties. The original v1 code
path, historical annotations, and recorded experiment results remain available.
The name v2 is reserved for an earlier unmerged development variant.

## Rules and public inputs

| Rule | Final behavior |
|---|---|
| R1 | Penalize unrelated object pickup, wrong final receptacle type, undoing a completed first placement in a two-object task, or violating its bound receptacle instance. Unchanged. |
| R2 | Penalize returning to an observed target-free receptacle only when there is no later placement or known target. Exempt carrying an object, task destination/processing preparation, a known task lamp, and access to an unsearched closed neighbor established by a recent public command list. |
| R3 | Penalize repeating clean/heat/cool when that resulting object state is already recorded. Unknown state and the opposite temperature do not establish redundancy. Unchanged. |
| R4 | Remove the blanket consecutive-inspection penalty. Require the same inspection, unchanged memory/public access and no intervening progress; permit reinspection when public commands contradict memory. Returning to a searched location requires two previous identical public visits without progress. Unsearched destinations and justified task preparation are exempt. Explicitly ineffective repeated physical commands require unchanged access and memory. |
| R5 | Penalize actually placing the held target in its final receptacle while required processing is pending. Navigation to that receptacle is no longer penalized by this rule. |

All scoring still starts with exact admissible-command filtering. Ties follow
original candidate order; a penalized sole executable candidate is still usable.
The existing one-regeneration limit and F0–F5 fallback are unchanged. There are
no new LLM calls, changes to SC sample count, prompt changes or memory-schema changes.

The existing five-transition history additionally records public `feedback` and
`admissible_after` in v3. This does not create a full-history memory or hidden map.
Neighbor access older than that window is not inferred from hidden geometry.
Current admissible commands are passed to diagnostics through `score_action`.
No environment facts, file names, final outcomes or necessity labels enter online
scoring. M4 and M5 use exactly the same verifier logic and history window.

`suppressed_penalties` records removed v1 triggers and reasons. R4 logs its exact
interval start and current admissible-list evidence. Historical evidence can be
outside the generator's visible context; its `in_view` flag is not silently set
to true. A current public admissible list is marked separately as visible.

## Evidence and limits

The fixed-pool comparison used 40 existing development episodes (20 M4-V, 20
M5-V), 885 steps and 2,607 scored candidates. All v1 scores, evidence and choices
were reproduced before comparison. V3 retained 328 of 551 penalty events and
removed 223. The seven assisted-label `true` events and all 69 `unknown` events
were removed; 328 `false` events remained. No new penalties were introduced in
these candidate pools. Original labels were not rewritten.

| Group | R1 retained | R2 retained | R3 retained | R4 retained | R5 retained |
|---|---:|---:|---:|---:|---:|
| M4-V | 19 | 80 | 0 | 22 | 1 |
| M5-V | 96 | 104 | 0 | 5 | 1 |

For each nonempty cell, empirical necessary-action false-penalty rate is 0%,
annotation coverage is 100%, and finite-population unknown-label bounds are
[0%, 0%] **for those retained events under the existing assisted labels**. These
are not confidence intervals, independent human double annotation, or a claim
of zero future errors. R3 has no actual candidate exposure (rate is null), while
R5 has only one retained event per group. R3 is enabled on its direct state
semantics and processing regression tests; R5 on its narrowed placement trigger.

The 40 episodes and labels were used for development. They cannot independently
validate generalization. Fixed-pool choices change at 30 M4-V steps and 15 M5-V
steps; after a changed action, the old future trajectory is not a new rollout.
No success-rate improvement is inferred. Report final success on the group's
separately frozen task matrix, with this version held constant.

## Freeze and execution

Base: `bc769a501a283436d3c1339473cf380c3ce50257` (verified remote main).

The unified entry point remains `scripts/run_cd_experiment.py`. Add:

```text
--verifier-profile configs/verifier_final_v3_r2.json
```

Pass A's actual formal matrix as `--config`. First run with `--check`; remove
`--check` only for the intended paid experiment. The profile checks source-byte
hashes, R1–R5 with weight 1, `max_steps=100`, `p3`, `memory-p3`, and
`memory-render-v1` before constructing a model client. It rejects conflicting
version flags, memory omissions, and filter-only ablations in this main-matrix
profile. Separate ablations can use explicit `--verifier-version verifier-v3`.

Output directories and config IDs receive a `verifier-v3` suffix. Run metadata
records profile hash and per-verifier-group versions; each selection logs v3.
Default invocation without a version/profile still means v1 for compatibility:
**the final matrix must explicitly load the final profile**.

Existing pilot YAMLs are not the formal task matrix. Do not restart all eight
groups solely to test this patch. Identical non-V baselines may be reused only
when A/E confirm identical task IDs, repeats/seeds, model, prompts, context,
step limits and dataset hashes. V1 and v3 V-group results must stay separate.
Do not replace task lists or expand the payment budget as part of this patch.

## Offline checks

Use Python 3.11 and the group's installed dependencies. With ALFWORLD_DATA set:

```bash
python -m pytest tests/test_verifier_v3.py tests/test_memory_rules.py tests/test_verifier.py tests/test_decision.py tests/test_decision_metrics.py tests/test_cd_integration.py tests/test_memory_loop.py tests/test_verifier_audit.py -q
python scripts/compare_verifier_versions.py --input-dir /path/to/prepared_B13_input --labels /path/to/labels_reviewed_v2.jsonl --output-dir /path/to/new_comparison
```

The comparison tool requires the original hash-verified input index and episode
bytes. Necessity labels are used only for offline summaries, after selection.
Replay auditing supports both v1 and v3 logs and checks R4 interval metadata.
Full-loop tests use a fixture model transport in the real local environment:
those successful fixtures are integration checks, not model success results.

Integration release v3-r2 adds per-job rule lists and in_view analysis; see D_in_view_and_final_r2.md. Scoring is unchanged; the current profile supersedes the initial freeze.
