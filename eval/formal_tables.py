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


def generate(rows, out):
    if out.exists():
        raise ValueError('Output directory already exists')
    result = analyze(rows); out.mkdir(parents=True)
    (out/'statistics.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf8')
    main = sorted([r for r in result['descriptive'] if r['split']=='all_available' and r['budget_tokens']==1700], key=lambda r: GROUPS.index(r['group']))
    csv_rows(out/'table1_main_mid_r0.csv', [dict(r, progress_rate='pending semantic evaluation', repeat_search='pending facts-based evaluation') for r in main])
    csv_rows(out/'table1_all_conditions_r0.csv', result['descriptive'])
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
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False})
    comparisons=result['primary']['comparisons']
    fig,ax=plt.subplots(figsize=(8.2,4.4),layout='constrained')
    names=['P1a: M4 - M2 (wide)','P1b: tight gap - wide gap','P2: M5 - M4 (mid)',
           'P3: M4 - M3 (mid)','P4: M4-V - M4 (mid)','P5: M4-V - M4-SC (mid)']
    for i,r in enumerate(comparisons):
        value=100*r['difference'];lo,hi=[100*x for x in r['ci95_unadjusted']]
        ax.errorbar(value,i,xerr=[[value-lo],[hi-value]],fmt='o',capsize=4,color='#216e80' if r['significant_holm_05'] else '#777777')
        ax.text(18,i,f"Holm p={r['p_holm']:.4g}",va='center',fontsize=9)
    ax.axvline(0,color='#999999',ls='--',lw=1);ax.set(yticks=range(6),yticklabels=names,xlim=(-25,36),xlabel='SR@30 difference (percentage points)',title='Six preregistered comparisons | r0, 274 paired tasks')
    ax.invert_yaxis();ax.text(.01,-.22,'Unadjusted 95% split x task-type stratified paired bootstrap CIs; 10,000 resamples.\nTeal: six-test Holm p <= .05. Direction is treatment minus baseline.',transform=ax.transAxes,fontsize=9)
    fig.savefig(out/'primary_SR30.png',dpi=180);fig.savefig(out/'primary_SR30.pdf');plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(10,4.3),layout='constrained')
    for ax, endpoint in zip(axes,(30,100)):
        for i,r in enumerate(main):
            x=r['mean_cost_nominal'];y=r[f'SR{endpoint}'];lo,hi=r[f'SR{endpoint}_wilson95'];xl,xh=r['mean_cost_nominal_ci95']
            ax.errorbar(x,100*y,xerr=[[x-xl],[xh-x]],yerr=[[100*(y-lo)],[100*(hi-y)]],fmt='o',capsize=2,color=plt.cm.tab10(i))
            offsets100={'M1':(-8,-22),'M2':(-7,-37),'M5':(-5,24),'M5-V':(9,10)}
            offsets30={'M1':(4,10),'M2':(4,-14),'M5-V':(6,12)}
            offset=(offsets100 if endpoint==100 else offsets30).get(r['group'],(5,8))
            ax.annotate(r['group'],(x,100*y),xytext=offset,textcoords='offset points',fontsize=8,
                        arrowprops=dict(arrowstyle='-',color='#888',lw=.5) if r['group'] in offsets100 else None)
        ax.set(xlabel='Nominal usage cost / episode (CNY)',ylabel=f'SR@{endpoint} (%)',title=f'Mid budget | r0 | n=274 | SR@{endpoint}',ylim=(50,101))
        ax.grid(alpha=.15)
    fig.savefig(out/'cost_success.png',dpi=180);fig.savefig(out/'cost_success.pdf');plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(9.5,4),layout='constrained')
    for ax,base in zip(axes,('M2','M3')):
        for endpoint,color in ((30,'#216e80'),(100,'#ba7638')):
            chosen=[r for r in curves if r['baseline']==base and r['endpoint']==endpoint]
            values=np.array([r['difference'] for r in chosen])*100
            ci=np.array([r['ci95_unadjusted'] for r in chosen])*100
            ax.errorbar(range(3),values,yerr=np.array([values-ci[:,0],ci[:,1]-values]),fmt='o-',capsize=4,label=f'SR@{endpoint}',color=color)
        ax.axhline(0,color='#999',ls='--',lw=1)
        ax.set(xticks=range(3),xticklabels=['wide','mid (1700)','tight (376)'],ylabel='M4 minus baseline (pp)',title=f'M4 - {base} | '+('274 pooled tasks' if base=='M2' else '134 unseen tasks'))
        ax.legend(frameon=False);ax.grid(alpha=.15)
    fig.savefig(out/'budget_effects.png',dpi=180);fig.savefig(out/'budget_effects.pdf');plt.close(fig)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('summary',type=Path);parser.add_argument('--metadata',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True);args=parser.parse_args()
    rows,issues=read_jsonl(args.summary)
    if issues or validate(rows,'summary'):
        parser.error('Invalid summary')
    meta,_=canonical_metadata(json.loads(args.metadata.read_text(encoding='utf-8-sig')))
    jobs={j['config_id']:j for j in meta['config']['jobs']}
    for row in rows:row['budget_tokens']=jobs[row['config_id']]['budget_tokens']
    generate(rows,args.out)
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (args.summary,args.metadata)}
    (args.out/'provenance.json').write_text(json.dumps(dict(input_sha256=hashes,api_requests=0,
        note='Aggregate output only; raw trajectories remain private. Progress/repeated-search await facts-based scoring. No unrun ablations inferred.'),indent=2)+'\n',encoding='utf8')
    print('Formal aggregate tables and plots generated; no model calls')


if __name__=='__main__':
    main()
