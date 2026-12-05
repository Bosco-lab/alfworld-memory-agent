# E formal results, 2026-12-05

Aggregate results from Release `formal-freeze-v3-r2-20261203`; raw run commit `9302dd0`. See [E13](../../docs/E13_正式统计复现.md) for methods and reproduction. Raw logs, private metadata and individual task outcomes are excluded from Git.

Primary: SR@30, r0 only, 274 paired tasks, six fixed tests and Holm .05; paired split × task-type bootstrap, 10,000 draws, seed 20261124. SR@20 and SR@100 are exploratory. Table 6 uses three repeats of 134 unseen tasks per group, separately from primary tests. MDE columns are preregistered approximate planning values, not observed power.

M4-V minus M4: +10.95pp (Holm p=8.30e-6); M4-V minus M4-SC: +7.66pp (p=.00301). Wide M4 minus M2: -10.95pp (p=.00113); mid M4 minus M3: -8.76pp (p=.01675). P1b and P2 do not establish an advantage; no equivalence or noninferiority claim. Full values and unadjusted intervals are in table2_primary_SR30.csv.

Table1 contains success/steps/cost columns. Facts-based progress and repeated-search columns await the corresponding semantic evaluation, never imputed as zero. Context counters by condition/repeat are in context_by_condition_repeat.csv; truncation comes from raw step flags, not absent summary counters. Comparisons use nominal usage cost, with actual cash recorded separately. `cost_success` uses Wilson success-rate intervals and task-bootstrap mean-cost intervals; these are descriptive marginals, not joint confidence regions. `budget_effects` uses 274 pooled tasks for M4-M2 and the preregistered 134 unseen tasks for M4-M3. Negative results and different endpoints are preserved.

Independent receipt: 4,360 episodes/132,344 steps logically checked, 274 game hashes, 256 hashed token recounts; 15 episodes/269 steps replayed without a model. Input hashes are in provenance.json. Frozen source/profile/tag preserved. Actual cost 157.8496112 CNY; nominal cost 186.5131518 CNY; 67 pause events; 0 HTTP429 with known coverage. Vendor billing and C/D semantic scoring are separate deliverables.
