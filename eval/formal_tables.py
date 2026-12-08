"""Recompute formal aggregate tables and E plots from private native summaries."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np

from eval.cli import read_jsonl, validate
from eval.formal_run_audit import canonical_metadata
from eval.formal_statistics import analyze, index_rows, stratified_draws, success

GROUPS = ('M1', 'M2', 'M3', 'M4', 'M5', 'M4-V', 'M5-V', 'M4-SC')


def csv_rows(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in row.items()} for row in rows)


def generate(rows, out, behavior=None, progress=None):
    if out.exists():
        raise ValueError('Output directory already exists')
    result = analyze(rows); out.mkdir(parents=True)
    (out/'statistics.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf8')
    main = sorted([r for r in result['descriptive'] if r['split']=='all_available' and r['budget_tokens']==1700], key=lambda r: GROUPS.index(r['group']))
    if behavior is None:
        main_output=[dict(r,progress_rate='pending semantic evaluation',repeat_search='pending facts-based evaluation') for r in main]
        all_output=result['descriptive']
    else:
        from eval.behavior_tables import add_behavior
        main_output=add_behavior(main,behavior);all_output=add_behavior(result['descriptive'],behavior)
        (out/'behavior_coverage.json').write_text(json.dumps(dict(
            schema_version=behavior['schema_version'],episodes=behavior['episodes'],
            input_receipt=behavior['input_receipt'],scope=behavior['scope'],
            progress_rate='pending_D_progress_result',memory_first_error='pending_C_formal_memory_scoring'),indent=2)+'\n',encoding='utf8')
    if progress is not None:
        from eval.progress_tables import add_progress
        main_output=add_progress(main_output,progress)
        all_output=add_progress(all_output,progress)
        (out/'progress_coverage.json').write_text(json.dumps(dict(
            schema_version=progress['schema_version'],metric_version=progress['metric_version'],
            episodes=progress['episodes'],steps=progress['steps'],
            summary_sha256=progress['summary_sha256'],metric_is_post_hoc=True,
            window='recorded episode termination; max_steps=100',
            at30='separate descriptive endpoint; early success carried forward',
            receipt='E accepted D exports; no new physical replay by E'),indent=2)+'\n',encoding='utf8')
        if behavior is not None:
            coverage=json.loads((out/'behavior_coverage.json').read_text(encoding='utf8'))
            coverage['progress_rate']='accepted_D_task_progress_facts_v1'
            (out/'behavior_coverage.json').write_text(json.dumps(coverage,indent=2)+'\n',encoding='utf8')
    csv_rows(out/'table1_main_mid_r0.csv',main_output)
    csv_rows(out/'table1_all_conditions_r0.csv',all_output)
    csv_rows(out/'table2_primary_SR30.csv', [dict(r, planning_MDE_pp=15 if r['comparison']=='P1b' else 10.5,
        MDE_note='v7 approximate planning values; not observed power or exact sensitivity') for r in result['primary']['comparisons']])
    csv_rows(out/'secondary_effects.csv', [r for endpoint in result['secondary'] for r in endpoint['comparisons']])
    csv_rows(out/'table6_stability_SR100.csv', result['stability_SR100'])
    csv_rows(out/'table6_stability_SR30_supplement.csv', result['stability_SR30'])
    body=[r'\begin{tabular}{lrrr}', r'\hline', r'Group & SR@30 (\%) & SR@100 (\%) & Nominal CNY/episode \\', r'\hline']
    for r in main:
        body.append(f"{r['group']} & {100*r['SR30']:.1f} & {100*r['SR100']:.1f} & {r['mean_cost_nominal']:.4f} "+r'\\')
    body += [r'\hline', r'\end{tabular}']
    (out/'table1_core.tex').write_text('\n'.join(body)+'\n', encoding='utf8')
    arms, types = index_rows(rows); curves=[]
    for baseline in ('M2', 'M3'):
        for budget in (None, 1700, 376):
            a, b = arms[baseline,budget,0], arms['M4',budget,0]
            # The protocol runs M3 budget curves only on unseen. This scope is
            # fixed before inspecting outcomes, never chosen as an intersection.
            ta = {t for t in a if baseline=='M2' or t[0]=='valid_unseen'}
            tb = {t for t in b if baseline=='M2' or t[0]=='valid_unseen'}
            if not ta or ta != tb:
                raise ValueError('Unpaired budget-curve tasks')
            tasks=sorted(ta)
            values=np.array([[success(b[t],k)-success(a[t],k) for k in (30,100)] for t in tasks])
            draws=stratified_draws(values,[(t[0],types[t]) for t in tasks])
            for index, endpoint in enumerate((30,100)):
                curves.append(dict(baseline=baseline,treatment='M4',budget_tokens=budget,
                    scope='pooled seen+unseen' if baseline=='M2' else 'unseen',n_tasks=len(tasks),endpoint=endpoint,
                    difference=float(values[:,index].mean()),ci95_unadjusted=np.quantile(draws[:,index],[.025,.975]).tolist()))
    csv_rows(out/'budget_effects.csv', curves)
    from eval.formal_plotting import render
    render(out, result, curves, main)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary',type=Path);parser.add_argument('--metadata',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--behavior',type=Path,help='Complete matching E aggregate.json; adds search/loop columns only')
    parser.add_argument('--progress',type=Path,help='E-accepted D progress JSON; adds post-hoc progress fields')
    args=parser.parse_args()
    rows,issues=read_jsonl(args.summary)
    if issues or validate(rows,'summary'):
        parser.error('Invalid summary')
    meta,_=canonical_metadata(json.loads(args.metadata.read_text(encoding='utf-8-sig')))
    jobs={j['config_id']:j for j in meta['config']['jobs']}
    for row in rows:row['budget_tokens']=jobs[row['config_id']]['budget_tokens']
    behavior=json.loads(args.behavior.read_text(encoding='utf8')) if args.behavior else None
    if behavior is not None:
        from eval.behavior_tables import validate_provenance
        validate_provenance(behavior,hashlib.sha256(args.summary.read_bytes()).hexdigest())
        for group in behavior['groups']:
            group['budget_tokens']=jobs[group['config_id']]['budget_tokens']
    progress=json.loads(args.progress.read_text(encoding='utf8')) if args.progress else None
    if progress is not None:
        from eval.progress_tables import validate_provenance
        validate_provenance(progress,hashlib.sha256(args.summary.read_bytes()).hexdigest())
        if progress['metadata_sha256']!=hashlib.sha256(args.metadata.read_bytes()).hexdigest():
            parser.error('Progress metadata hash mismatch')
    generate(rows,args.out,behavior=behavior,progress=progress)
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (args.summary,args.metadata)}
    (args.out/'provenance.json').write_text(json.dumps(dict(input_sha256=hashes,api_requests=0,
        behavior_sha256=hashlib.sha256(args.behavior.read_bytes()).hexdigest() if args.behavior else None,
        progress_sha256=hashlib.sha256(args.progress.read_bytes()).hexdigest() if args.progress else None,
        note='Aggregate output only; raw trajectories remain private. Behavior and progress use separately supplied matching accepted exports. Progress is post-hoc; C formal memory scores remain separate. No unrun ablations inferred.'),indent=2)+'\n',encoding='utf8')
    print('Formal aggregate tables and plots generated; no model calls')


if __name__=='__main__':
    main()
