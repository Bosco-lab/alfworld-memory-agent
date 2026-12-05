"""Post-freeze formal analysis: paired stratified task bootstrap, six tests.

No agent code, frozen evaluation code or input records are changed. SR@30 is
the endpoint selected by the training gate, not selected from formal outcomes.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from itertools import combinations
import json
import math
from pathlib import Path

import numpy as np
from scipy.stats import binomtest

from eval.statistics import holm_adjust

SEED = 20261124
FAMILY = ('P1a', 'P1b', 'P2', 'P3', 'P4', 'P5')
PAIRS = {'P1a': (('M2', None), ('M4', None)),
         'P2': (('M4', 1700), ('M5', 1700)),
         'P3': (('M3', 1700), ('M4', 1700)),
         'P4': (('M4', 1700), ('M4-V', 1700)),
         'P5': (('M4-SC', 1700), ('M4-V', 1700))}


def wilson95(wins, n):
    if type(wins) is not int or type(n) is not int or not 0 <= wins <= n or n < 1:
        raise ValueError('Require integer 0 <= wins <= n and n > 0')
    z = 1.959963984540054
    p = wins / n; denominator = 1 + z*z/n
    center = (p + z*z/(2*n)) / denominator
    half = z * math.sqrt(p*(1-p)/n + z*z/(4*n*n)) / denominator
    return [0. if wins == 0 else max(0., center-half), 1. if wins == n else min(1., center+half)]


def success(row, endpoint):
    if type(row.get('won')) is not bool or type(row.get('steps')) is not int or row['steps'] < 1:
        raise ValueError('Completed records require boolean won and positive integer steps')
    return int(row['won'] and row['steps'] <= endpoint)


def sign_flip_exact(values):
    """Exact two-sided random-sign distribution of integer paired contrasts."""
    values = np.asarray(values)
    if values.ndim != 1 or not len(values) or not np.isfinite(values).all() or not np.equal(values, values.astype(int)).all():
        raise ValueError('Nonempty finite integer contrast vector required')
    observed = abs(int(values.sum()))
    counts = {0: 1}
    nonzero = [abs(int(v)) for v in values if v]
    for value in nonzero:
        nxt = defaultdict(int)
        for total, count in counts.items():
            nxt[total + value] += count
            nxt[total - value] += count
        counts = nxt
    return sum(n for total, n in counts.items() if abs(total) >= observed) / (2 ** len(nonzero))


def stratified_draws(values, strata, *, seed=SEED, resamples=10000):
    """Joint paired draws preserve split x task-type stratum sample sizes."""
    values = np.asarray(values, dtype=float)
    if values.ndim == 1:
        values = values[:, None]
    if len(values) != len(strata) or not len(values) or not np.isfinite(values).all():
        raise ValueError('Finite values with one stratum per task required')
    if resamples < 100:
        raise ValueError('At least 100 resamples required')
    positions = defaultdict(list)
    for index, stratum in enumerate(strata):
        positions[stratum].append(index)
    rng = np.random.default_rng(seed)
    result = np.zeros((resamples, values.shape[1]))
    for start in range(0, resamples, 256):
        size = min(256, resamples - start)
        for stratum in sorted(positions):
            ids = np.asarray(positions[stratum])
            sample = ids[rng.integers(0, len(ids), size=(size, len(ids)))]
            result[start:start + size] += values[sample].sum(axis=1) / len(values)
    return result


def index_rows(rows):
    arms = defaultdict(dict)
    types = {}
    for row in rows:
        if row.get('status') != 'completed':
            raise ValueError('Incomplete/excluded records require an explicit common exclusion manifest')
        success(row, 100)
        task = (row['split'], row['task_id'])
        if row['task_type'] != types.setdefault(task, row['task_type']):
            raise ValueError('Conflicting task types')
        key = (row['group'], row['budget_tokens'], row['repeat_id'])
        if task in arms[key]:
            raise ValueError('Duplicate condition/task/repeat')
        arms[key][task] = row
    return arms, types


def comparisons(arms, types, endpoint, *, seed=SEED, resamples=10000):
    required = set(sum((list(v) for v in PAIRS.values()), [])) | {('M2', 376), ('M4', 376)}
    task_sets = [set(arms[g, b, 0]) for g, b in required]
    if not task_sets or not task_sets[0] or any(s != task_sets[0] for s in task_sets):
        raise ValueError('Unpaired primary task sets; no silent intersection allowed')
    tasks = sorted(task_sets[0]); strata = [(t[0], types[t]) for t in tasks]
    outcomes = {(g, b): np.array([success(arms[g, b, 0][t], endpoint) for t in tasks]) for g, b in required}
    vectors, result = [], []
    for name in FAMILY:
        if name == 'P1b':
            delta = (outcomes['M4', 376] - outcomes['M2', 376]) - (outcomes['M4', None] - outcomes['M2', None])
            row = dict(comparison=name, description='(M4-M2) tight - (M4-M2) wide',
                       test='two-sided exact paired sign-flip', p_raw=sign_flip_exact(delta),
                       contrast_counts={str(k): v for k, v in sorted(Counter(map(int, delta)).items())})
        else:
            baseline, treatment = PAIRS[name]; a, b = outcomes[baseline], outcomes[treatment]
            gains, losses = int(((a == 0) & (b == 1)).sum()), int(((a == 1) & (b == 0)).sum())
            delta = b - a
            row = dict(comparison=name, baseline=list(baseline), treatment=list(treatment),
                       baseline_wins=int(a.sum()), treatment_wins=int(b.sum()),
                       baseline_sr=float(a.mean()), treatment_sr=float(b.mean()),
                       gains=gains, losses=losses, test='two-sided exact McNemar',
                       p_raw=float(binomtest(gains, gains + losses, .5).pvalue) if gains + losses else 1.)
            both = [t for t, aa, bb in zip(tasks, a, b) if aa and bb]
            differences = [arms[treatment[0], treatment[1], 0][t]['steps'] - arms[baseline[0], baseline[1], 0][t]['steps'] for t in both]
            row['both_success_step_difference'] = dict(n_tasks=len(both),
                median=float(np.median(differences)) if differences else None,
                mean=float(np.mean(differences)) if differences else None,
                note='Descriptive conditional on both arms succeeding by this endpoint; not a causal speed effect.')
        row.update(n_tasks=len(tasks), endpoint=endpoint, difference=float(delta.mean()),
                   split_effects={split: float(delta[[t[0] == split for t in tasks]].mean()) for split in sorted({t[0] for t in tasks})})
        result.append(row); vectors.append(delta)
    draws = stratified_draws(np.array(vectors).T, strata, seed=seed, resamples=resamples)
    for index, (row, adjusted) in enumerate(zip(result, holm_adjust([r['p_raw'] for r in result]))):
        row['ci95_unadjusted'] = np.quantile(draws[:, index], [.025, .975]).tolist()
        if endpoint == 30:
            row.update(p_holm=adjusted, significant_holm_05=adjusted <= .05)
        else:
            # Preregistered exploratory endpoints: effects/CIs only, no testing claims.
            row.pop('p_raw'); row.pop('test')
    ni = dict(margin=-.05, method='Conservative one-sided Bonferroni .05/6 stratified percentile lower bound',
              lower_bound=float(np.quantile(draws[:, 0], .05 / 6)),
              sufficient_for_noninferiority=bool(np.quantile(draws[:, 0], .05 / 6) > -.05),
              note='Sufficient conservative bound, not a claimed implementation of an unspecified step-down NI test; failure does not prove inferiority.')
    return dict(endpoint=endpoint, comparisons=result, strata={f'{s}/{t}': n for (s, t), n in sorted(Counter(strata).items())},
                seed=seed, resamples=resamples, ci_method='paired task percentile; split x task-type stratified',
                noninferiority=ni if endpoint == 30 else None)


def stability(arms, types, endpoint):
    result = []
    task_sets = []
    for group in ('M2', 'M4', 'M4-V'):
        trials = [{t: r for t, r in arms[group, 1700, repeat].items() if t[0] == 'valid_unseen'} for repeat in range(3)]
        if not trials[0] or any(set(a) != set(trials[0]) for a in trials):
            raise ValueError('Three fully paired unseen repeats required')
        tasks = sorted(trials[0]); task_sets.append(set(tasks))
        a = np.array([[success(trials[repeat][t], endpoint) for repeat in range(3)] for t in tasks])
        rates = a.mean(axis=0)
        pairs = []
        for first, second in combinations(range(3), 2):
            x, y = a[:, first], a[:, second]
            pairs.append(dict(repeats=[first, second], flips=int((x != y).sum()), rate=float((x != y).mean()),
                              loss_to_win=int(((x == 0) & (y == 1)).sum()), win_to_loss=int(((x == 1) & (y == 0)).sum())))
        result.append(dict(group=group, endpoint=endpoint, n_tasks=len(tasks), repeat_ids=[0, 1, 2],
                           repeat_wins=a.sum(axis=0).tolist(), repeat_sr=rates.tolist(), mean_sr=float(rates.mean()),
                           between_run_sample_sd=float(rates.std(ddof=1)),
                           pass_power_3=float((a.sum(axis=1) == 3).mean()), pass_at_3=float((a.sum(axis=1) >= 1).mean()),
                           all_three_success_tasks=int((a.sum(axis=1) == 3).sum()),
                           any_success_tasks=int((a.sum(axis=1) >= 1).sum()),
                           any_disagreement_tasks=int((a.max(axis=1) != a.min(axis=1)).sum()),
                           pairwise_flips=pairs, mean_pairwise_flip_rate=float(np.mean([p['rate'] for p in pairs]))))
    if any(s != task_sets[0] for s in task_sets):
        raise ValueError('Stability groups must share tasks')
    return result


def descriptive(arms, types, *, seed=SEED, resamples=10000):
    results = []
    for (group, budget, repeat), records in sorted(arms.items(), key=lambda x: str(x[0])):
        if repeat != 0:
            continue
        for split in ('all_available', 'valid_seen', 'valid_unseen'):
            tasks = sorted(t for t in records if split == 'all_available' or t[0] == split)
            if not tasks:
                continue
            rs = [records[t] for t in tasks]
            costs = np.array([r['cost_yuan_nominal'] for r in rs])
            cash = np.array([r['cost_yuan_actual'] for r in rs])
            if not np.isfinite(costs).all() or not np.isfinite(cash).all() or (costs < 0).any() or (cash < 0).any():
                raise ValueError('Known nonnegative costs required')
            outcomes = np.array([[success(r, k) for k in (20, 30, 100)] for r in rs])
            draws = stratified_draws(np.column_stack((costs, outcomes)), [(t[0], types[t]) for t in tasks], seed=seed, resamples=resamples)
            row = dict(group=group, budget_tokens=budget, split=split, n_tasks=len(rs), actual_splits=sorted({t[0] for t in tasks}),
                       mean_cost_nominal=float(costs.mean()), total_cost_nominal=float(costs.sum()), total_cost_actual=float(cash.sum()),
                       mean_cost_nominal_ci95=np.quantile(draws[:, 0], [.025, .975]).tolist(),
                       mean_steps=float(np.mean([r['steps'] for r in rs])), median_success_steps=float(np.median([r['steps'] for r in rs if r['won']])) if any(r['won'] for r in rs) else None,
                       prompt_tokens=sum(r['prompt_tokens'] for r in rs), completion_tokens=sum(r['completion_tokens'] for r in rs))
            for index, endpoint in enumerate((20, 30, 100)):
                wins = int(outcomes[:, index].sum())
                ratios = np.divide(draws[:, 0], draws[:, index+1], out=np.full(resamples, np.inf), where=draws[:, index+1] > 0)
                ci = np.quantile(ratios, [.025, .975])
                row[f'SR{endpoint}'] = wins / len(rs); row[f'wins{endpoint}'] = wins
                row[f'SR{endpoint}_wilson95'] = wilson95(wins, len(rs))
                row[f'cost_per_success{endpoint}_nominal'] = float(costs.sum() / wins) if wins else None
                row[f'cost_per_success{endpoint}_ci95'] = [float(v) if np.isfinite(v) else None for v in ci]
            results.append(row)
    return results


def analyze(rows, *, seed=SEED, resamples=10000):
    arms, types = index_rows(rows)
    return dict(schema_version='e-formal-statistics-v1', primary=comparisons(arms, types, 30, seed=seed, resamples=resamples),
                secondary=[comparisons(arms, types, k, seed=seed, resamples=resamples) for k in (20, 100)],
                stability_SR100=stability(arms, types, 100), stability_SR30=stability(arms, types, 30),
                descriptive=descriptive(arms, types, seed=seed, resamples=resamples),
                policy='Primary: r0 only, six fixed hypotheses, SR@30, Holm .05. Secondary: exploratory effect/CI only. Repeat trials used only for stability. Nominal usage cost for comparisons; actual cash separate.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary', type=Path)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('Output already exists')
    from eval.cli import read_jsonl, validate
    from eval.formal_run_audit import canonical_metadata
    rows, issues = read_jsonl(args.summary)
    if issues or validate(rows, 'summary'):
        parser.error('Invalid summary')
    meta, _ = canonical_metadata(json.loads(args.metadata.read_text(encoding='utf-8-sig')))
    jobs = {j['config_id']: j for j in meta['config']['jobs']}
    for row in rows:
        row['budget_tokens'] = jobs[row['config_id']]['budget_tokens']
    result = analyze(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf8')
    print(f'Analyzed {len(rows)} episodes; six primary hypotheses; no model calls')


if __name__ == '__main__':
    main()
