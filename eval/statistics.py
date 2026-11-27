"""Paired task bootstrap, exact McNemar, Holm adjustment and pass metrics."""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.stats import binomtest

from .cli import dump, identity, read_jsonl, validate


def holm_adjust(pvalues):
    values = list(pvalues)
    if any(not math.isfinite(p) or not 0 <= p <= 1 for p in values):
        raise ValueError("p values must be finite and in [0,1]")
    order = sorted(range(len(values)), key=values.__getitem__)
    adjusted, current = [0.0] * len(values), 0.0
    for rank, index in enumerate(order):
        current = max(current, min(1.0, values[index] * (len(values) - rank)))
        adjusted[index] = current
    return adjusted


def paired_comparison(baseline, treatment, *, seed=20261124, n_resamples=10000, confidence=.95):
    a, b = np.asarray(baseline), np.asarray(treatment)
    if a.ndim != 1 or a.shape != b.shape or not len(a):
        raise ValueError("paired nonempty one-dimensional arrays required")
    if not np.isin(a, [0, 1]).all() or not np.isin(b, [0, 1]).all():
        raise ValueError("binary outcomes required")
    if n_resamples < 100 or not 0 < confidence < 1:
        raise ValueError("at least 100 resamples and confidence in (0,1) required")
    delta = b.astype(float) - a.astype(float)
    rng = np.random.default_rng(seed)
    # Resample paired tasks, never individual arms or environment steps.
    draws = []
    for offset in range(0, n_resamples, 512):
        indices = rng.integers(0, len(a), size=(min(512, n_resamples-offset), len(a)))
        draws.extend(delta[indices].mean(axis=1))
    alpha = 1 - confidence
    low, high = np.quantile(draws, [alpha/2, 1-alpha/2])
    losses = int(np.sum((a == 1) & (b == 0)))
    gains = int(np.sum((a == 0) & (b == 1)))
    discordant = losses + gains
    pvalue = float(binomtest(gains, discordant, p=.5).pvalue) if discordant else 1.0
    return {
        "n_tasks": len(a), "baseline_success_rate": float(a.mean()), "treatment_success_rate": float(b.mean()),
        "success_rate_difference": float(delta.mean()), "bootstrap_ci": [float(low),float(high)],
        "bootstrap_method": "paired task percentile", "confidence": confidence,
        "n_resamples": n_resamples, "seed": seed, "baseline_only_success": losses,
        "treatment_only_success": gains, "mcnemar_exact_p": pvalue,
        "caution": "Small samples or degenerate intervals do not establish equivalence; development data are not confirmatory results.",
    }


def pass_metrics(n, successes, k):
    if any(not isinstance(v, int) or isinstance(v, bool) for v in (n, successes, k)) or not 0 <= successes <= n or not 1 <= k <= n:
        raise ValueError("require 0 <= successes <= n and 1 <= k <= n")
    denom = math.comb(n, k)
    return {"n": n, "successes": successes, "k": k,
            "pass_at_k": 1 - (math.comb(n-successes,k)/denom if n-successes >= k else 0),
            "pass_power_k": math.comb(successes,k)/denom if successes >= k else 0}


def select_completed(rows, split, repeat_id=None):
    filtered = [r for r in rows if r.get("split") == split and (repeat_id is None or r.get("repeat_id",0) == repeat_id)]
    # A content-filter exclusion applies across comparison arms, not only the triggering arm.
    excluded = {r["task_id"] for r in rows if r.get("split")==split and r.get("status") == "content_filter"}
    selected = {}
    for row in filtered:
        if row.get("status", "completed") == "completed" and row["task_id"] not in excluded:
            selected[identity(row)] = row
    return list(selected.values()), sorted(excluded)


def compare_rows(rows, pairs, *, split, repeat_id=0, seed=20261124, n_resamples=10000):
    if validate(rows, "summary"):
        raise ValueError("invalid or duplicate completed summary records; run eval.cli check first")
    complete, excluded = select_completed(rows, split, repeat_id)
    arms = defaultdict(dict)
    for row in complete:
        arms[row["config_id"]][row["task_id"]] = row["won"]
    comparisons = []
    for baseline, treatment in pairs:
        a, b = arms[baseline], arms[treatment]
        if not a or not b:
            raise ValueError(f"missing completed outcomes for {baseline} or {treatment}")
        if a.keys() != b.keys():
            raise ValueError(f"unpaired task sets for {baseline}/{treatment}: baseline-only={len(a.keys()-b.keys())}, treatment-only={len(b.keys()-a.keys())};补跑或提供统一排除名单，不静默取交集")
        tasks = sorted(a)
        result = paired_comparison([a[t] for t in tasks],[b[t] for t in tasks],seed=seed,n_resamples=n_resamples)
        result.update(baseline=baseline,treatment=treatment,task_ids=tasks)
        comparisons.append(result)
    for result, adjusted in zip(comparisons,holm_adjust([c["mcnemar_exact_p"] for c in comparisons])):
        result["holm_adjusted_p"] = adjusted
    return {"split": split,"repeat_id": repeat_id,"content_filter_exclusions": excluded,
            "holm_family": [list(p) for p in pairs],"comparisons": comparisons}


def stability_rows(rows, *, split, k):
    if not isinstance(k,int) or isinstance(k,bool) or k<1:
        raise ValueError("k must be a positive integer")
    if validate(rows, "summary"):
        raise ValueError("invalid or duplicate completed summary records")
    complete, excluded = select_completed(rows,split)
    buckets = defaultdict(list)
    for row in complete:
        buckets[(row["config_id"],row["task_id"])].append(row)
    tasks, insufficient = [], []
    for (config_id,task_id), trials in sorted(buckets.items()):
        if len(trials) < k:
            insufficient.append({"config_id":config_id,"task_id":task_id,"available_repeats":len(trials)})
            continue
        tasks.append({"config_id":config_id,"task_id":task_id,
                      **pass_metrics(len(trials),sum(t["won"] for t in trials),k)})
    groups=[]
    for config_id in sorted({t["config_id"] for t in tasks}):
        batch=[t for t in tasks if t["config_id"]==config_id]
        groups.append({"config_id":config_id,"tasks":len(batch),"k":k,
                       "mean_pass_at_k":sum(t["pass_at_k"] for t in batch)/len(batch),
                       "mean_pass_power_k":sum(t["pass_power_k"] for t in batch)/len(batch)})
    return {"split":split,"groups":groups,"tasks":tasks,"insufficient_repeats":insufficient,
            "content_filter_exclusions":excluded,
            "method":"Uniform k-subsets of recorded distinct repeat_ids; cache hits are not new trials."}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest="command",required=True)
    for name in ("compare","stability"):
        sub=subs.add_parser(name)
        sub.add_argument("files",type=Path,nargs="+")
        sub.add_argument("--split",required=True,choices=("train","valid_seen","valid_unseen"))
        sub.add_argument("--out",type=Path,required=True)
    subs.choices["compare"].add_argument("--pair",nargs=2,action="append",required=True,metavar=("BASELINE","TREATMENT"))
    subs.choices["compare"].add_argument("--repeat-id",type=int,default=0)
    subs.choices["compare"].add_argument("--seed",type=int,default=20261124)
    subs.choices["compare"].add_argument("--resamples",type=int,default=10000)
    subs.choices["stability"].add_argument("--k",type=int,default=3)
    args=parser.parse_args(argv)
    if args.out.exists():
        parser.error("output already exists")
    rows=[]
    for path in args.files:
        loaded,issues=read_jsonl(path)
        if issues:
            parser.error(str(issues))
        rows.extend(loaded)
    try:
        result=(compare_rows(rows,args.pair,split=args.split,repeat_id=args.repeat_id,seed=args.seed,n_resamples=args.resamples)
                if args.command=="compare" else stability_rows(rows,split=args.split,k=args.k))
    except ValueError as exc:
        parser.error(str(exc))
    dump(args.out,result)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
