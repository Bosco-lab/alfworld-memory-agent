# D: task progress for the 4,360 formal episodes

Delivery date: **2026-12-08**. Metric version: `task-progress-facts-v1`.

The project had a fixed Plan and an environment replay helper, but no task-progress implementation. This delivery adds an offline milestone scorer and separate main-matrix, budget, repeat, task-family, terminal and step-30 aggregates. It does not alter the recorded experiment, online Agent, verifier or success endpoint.

## E handoff

- [Complete downloadable handoff ZIP](handoff/D_task_progress_E_handoff_20261208.zip?raw=1) (about 2 MB): Chinese PDF/TXT instructions, source overlay, tests, 4,360 episode records, 132,344 step records, validation receipts and SHA-256 verification.
- [ZIP SHA-256](handoff/D_task_progress_E_handoff_20261208.zip.sha256).
- [Table 1 join rows](data/table1_progress_mid_r0.json): eight groups, 274 tasks each, `budget_tokens=1700`, `repeat_id=0`, `split=all_available`.
- [Full summary](data/summary.json): all 4,360 episodes, plus explicitly separated scopes and conditions.
- [Selected illustrative cases](data/selected_progress_cases.json) and [public action/feedback evidence](validation/case_evidence_review.json).
- [Metric definition and complete replay commands](../../docs/D_task_progress_v1.md).

The ZIP is the exact locally checked handoff snapshot. Its README records that it had not yet been uploaded at packaging time; this repository now publishes that snapshot unchanged.

After downloading and extracting the ZIP, E can run these commands from its root (Python 3.11, no API key and no ALFWorld required for this arithmetic check):

```bash
python verify_package.py
python source_overlay/scripts/verify_progress_exports.py --data-dir data --receipt independent_recheck.json
```

Pass `--core /path/to/BCDE_.4360._20261205.zip` to additionally check the original A summary and condition metadata. This export check is independent of the scoring module; full physical replay requires the frozen environment and original logs described in the metric documentation.

## Interpretation and integration

`progress_rate` is the arithmetic mean of per-episode milestone fractions at recorded termination, with the original 100-step maximum. It is **not SR@30**. The separate `progress_rate_at30` field provides the 30-step window. Always quote `progress_rate_failed` with `progress_rate_failed_denominator`; groups have different failure subsets.

The decomposition follows the frozen Plan: find/take/place (3), find/take/inspect-light (3), find/take/process/place (4), or two distinct objects each find/take/place (6). Only public discovery evidence and verified environment facts count. Instance binding is consistent; double-object placement requires one shared destination; current-state milestones may regress.

**This is a post-hoc auxiliary metric, not a preregistered primary endpoint or ALFRED native GCSR.** E should state its definition and window in the paper. It cannot substitute for necessary-action false-penalty labels. E's `eval/formal_tables.py` integration remains separate; this PR supplies the values to replace its pending progress field.

| Group | Terminal progress | Failed episodes | Progress among failed episodes | Step-30 progress |
|---|---:|---:|---:|---:|
| M1 | 91.03% | 28 | 12.20% | 75.27% |
| M2 | 92.91% | 26 | 25.32% | 81.30% |
| M3 | 92.49% | 28 | 26.49% | 79.01% |
| M4 | 86.98% | 40 | 10.83% | 68.95% |
| M5 | 90.85% | 27 | 7.10% | 71.11% |
| M4-V | 90.94% | 27 | 8.02% | 78.25% |
| M5-V | 91.45% | 26 | 9.94% | 77.49% |
| M4-SC | 87.47% | 39 | 11.97% | 70.89% |

## Validation and provenance

- 4,360/4,360 episodes and 132,344 steps matched the original environment replay; 274 pinned games validated.
- Every executed snapshot checked goal facts and full progress against the environment success flag.
- 31 unit tests passed on Python 3.11.18. Independent arithmetic validation checked all exported steps, windows, identities and aggregates against A's original core archive.
- 51 frozen source files and the original profile still match their recorded SHA-256 values.
- New model API requests: **0**. No credentials, request headers or model thought text are included in this delivery.
- The calculation used base commit `1e6fef58c14205e1a35f1a66977696f12375596b`. The delivery branch is based on the updated main; compatibility checks are recorded in `validation/github_delivery_checks.json`.

The complete original logs remain in the [formal release](https://github.com/Bosco-lab/alfworld-memory-agent/releases/tag/formal-freeze-v3-r2-20261203); this directory contains summaries and the compact derived-data handoff only. The report-level `SHA256SUMS.json` covers all report payloads except itself.
