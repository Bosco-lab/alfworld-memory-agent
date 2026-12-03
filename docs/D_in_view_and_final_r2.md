# D closure: in_view and rule configuration, 2026-12-03

Integration release **v3-r2** supplements the initial verifier-v3 package.
R1–R5 scoring is unchanged. Use configs/verifier_final_v3_r2.json. D's completed
implementation and recommendation do not substitute for E's signature or A/B's
formal-matrix, budget, VM-preflight and tagging responsibilities.

## Metric definition

Count each environment step once at its final scored selection round. Hold the
candidate pool, hard filter, candidate order, memory and history fixed. Remove
specified soft penalties and choose again. A penalty event is not a changed
decision. Fallback-only, malformed and empty scored pools are excluded and
reported separately; this batch has none.

in_view describes visibility of the **complete declared evidence field**,
not the minimum semantic facts a rule uses. /memory covers its children; one
visible member cannot establish a whole collection. /history means the whole
five-transition verifier history. The prompt's last-round block does not contain
that structure. Thus in_view=false does not mean token-budget truncation.

Three interventions are separated:

1. budget_memory_outside: remove penalties with invisible /memory evidence
   when JSON memory was budget-truncated and no fields were explicitly omitted.
2. history_scope_outside: remove penalties referencing nonshared /history.
3. all_declared_outside: remove any penalty with in_view=false.

These are penalty-gating diagnostics, not agents restricted to reading only the
visible view: exemption logic, fallback and candidate-generating prompts remain
unchanged. No success effect or effect of a different prompt role is inferred.

The primary denominator is all eligible final selection steps. Secondary
denominators are steps where soft scoring changes the first *admissible*
candidate, and steps with actual budget truncation. Unknown penalties are kept
for a displayed projection; optional removal gives conservative possible-choice
bounds. Decision coverage, unknowns and bounds are always reported. Sample
bounds are not confidence intervals for future experiments.

## Reproduced results

40 source episodes: M4-V 20/385 steps; M5-V 20/500 steps. All use budget 1700.
All 885 BEFORE-memory renderings, visible paths, truncation flags and token
counts reproduce using the pinned tokenizer. Original v1 scores, evidence and
choices also reproduce. V3 columns are counterfactual scoring on v1 pools, not
new v3 trajectories.

| Version/group | Budget-only changes/all steps | All outside-scope changes/all steps | Outside-scope changes/soft-changed steps | Budget-only changes/truncated steps |
|---|---:|---:|---:|---:|
| v1 M4-V | 0/385 (0%) | 30/385 (7.79%) | 20/56 (35.71%) | 0/8 (0%) |
| v1 M5-V | 0/500 (0%) | 11/500 (2.20%) | 2/124 (1.61%) | 0/16 (0%) |
| v3 M4-V | 0/385 (0%) | 3/385 (0.78%) | 2/44 (4.55%) | 0/8 (0%) |
| v3 M5-V | 0/500 (0%) | 1/500 (0.20%) | 1/120 (0.83%) | 0/16 (0%) |

Unknown decisions: 0; coverage: 100%. Old 176/299 and 23/252 figures reproduce
as penalty-event ratios (174/21 R4 history-scope events plus 2/2 R2 budget-memory
events). They are not decision-change rates. V3 analogous event ratios are
24/122 and 7/206, also not decision-change rates. JSON outputs give per-rule and
per-step records and lower/upper bounds.

The four budget-memory penalty events occur in paired Plate→Cabinet-27 step26.
The object collection is incomplete in the view. The candidates are open cabinet10
(score0), go to countertop1 (R2 score1), go to diningtable1 (R2 score1).
Removing both penalties gives 0/0/0 and stable ordering still selects the opening
action. Exposure therefore does not imply a changed choice.

V3 history-scope cases, all with untruncated memory:

- M4-V Cup→Cabinet-30 steps85/96: removing R4 changes look to inventory.
- Same episode step97: the original tied scores select unrelated mug pickup
  by order; removing R4 selects inventory. It counts in 3/385 but not 2/44,
  because original soft scoring did not change the first admissible candidate.
- M5-V Cup→Fridge-12 step7: removing R4 changes look to inventory.

These are sensitivity examples, not necessity labels or success predictions.

## D recommendation

Keep v3 R1–R5 enabled for M4-V and M5-V, weight1, max_steps100.
Do not add paid truncated-view or role conditions **because of this audit**.
Budget-only change is zero. Broader v3 declared-scope rates are also below the
discussed 20% threshold under both all-step and soft-changed-step denominators.
The old v1 conditional 20/56=35.71% exceeds20%; it is retained explicitly and
must not be pooled away or misreported as v3 budget-truncation evidence.

No tight-budget V trajectories are included. Do not extrapolate the zero to tight
context. Use existing tight V logs if available, or recompute this diagnostic on
the already registered formal run, without additional model requests. Separate
pre-registered research questions are not cancelled. Prompt-role or
generator/verifier-role conditions require B's explicit definition; in_view
does not measure them. M4-NL/M5-NL are memory-representation conditions, not
automatically role ablations; their scope remains B's separate decision.

## Per-job rule configuration

Existing runner jobs now accept enabled_rules: [R1, R2, R3, R4, R5].
An empty list means hard filtering only. Missing/null uses the default. Lists
are normalized; duplicates, unknown rule names and lists on non-V groups fail.
Different V jobs can use different lists. CLI --enabled-rules R1 R3 overrides
every V job; --enabled-rules with no names is empty. --filter-only is an
incompatible CLI alias for empty rules.

Without a freeze: CLI > job YAML > all five rules.
With a freeze: resolved lists must equal enabled_rules_by_group or execution
stops before model-client construction. Lists flow through JobSpec, scheduled
EpisodeConfig, episode runner, selector, step/summary/run metadata. Custom lists
get distinct output/config-ID suffixes, preventing accidental resume mixing.

Continue using the unified entry point:

~~~text
python scripts/run_cd_experiment.py --config A_FORMAL_MATRIX.yaml --verifier-profile configs/verifier_final_v3_r2.json --check
~~~

Replace A_FORMAL_MATRIX.yaml with A's actual approved file. A removes --check
only for the agreed paid run and performs VM preflight, matrix review and tagging.
Local pilot checks do not certify the 4,360-episode formal matrix on A's VM.

Offline recomputation, after preparing A's original ZIP using the provided
replay index and preparation tool:

~~~text
python scripts/audit_in_view.py --input-dir PREPARED_INPUT --output-dir NEW_EMPTY_OUTPUT
~~~

Outputs: summary.json, step_comparisons.json, penalty_scopes.json, case_studies.json.
Keep v1, initial v3 and r2 packages separately.
