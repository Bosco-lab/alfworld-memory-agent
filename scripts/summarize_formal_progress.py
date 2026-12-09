"""Check every scored shard, export sanitized episode/step data and E join rows."""
from __future__ import annotations
import argparse
from collections import Counter
from fractions import Fraction
import gzip
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from analysis.progress_tables import aggregate, fraction


def write_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes((json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode())


def validate_result(row,item,fingerprint):
    assert row['scorer_fingerprint']==fingerprint and row['source_log_sha256']==item['sha256']
    assert row['replay_matched'] and row['model_api_requests']==0
    for field in ('run_key','config_id','group','phase','split','repeat_id','task_id','task_type','gamefile','steps','won'):
        assert row[field]==item['summary'][field],field
    assert row['budget_tokens']==item['budget_tokens']
    assert row['goal_checks']==row['steps']==len(row['steps_detail'])
    for number,snapshot in enumerate(row['steps_detail'],1):
        assert snapshot['step']==number
        value=fraction(snapshot)
        assert float(value)==snapshot['progress_rate']
        assert snapshot['numerator']==sum(sum(x['milestones'].values()) for x in snapshot['assignment'])
        assert len({x['object'] for x in snapshot['assignment']})==len(snapshot['assignment'])
        assert (value==1)==snapshot['won']==snapshot['goal_satisfied']
    assert row['final']==row['steps_detail'][-1]
    assert row['at30']==row['steps_detail'][min(30,row['steps'])-1]
    assert row['final']['won']==row['won']


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input-dir',type=Path,required=True);p.add_argument('--scored-dir',type=Path,required=True)
    p.add_argument('--output-dir',type=Path,required=True);args=p.parse_args()
    index=json.loads((args.input_dir/'index.json').read_text(encoding='utf-8'))
    receipt=json.loads((args.scored_dir/'run_receipt.json').read_text(encoding='utf-8'))
    assert receipt['scored_episodes']==len(index)==4360 and not receipt['failures']
    args.output_dir.mkdir(parents=True,exist_ok=True)
    rows=[];selected=[];steps_count=0
    with gzip.open(args.output_dir/'episode_progress.jsonl.gz','wt',encoding='utf-8',newline='\n') as episode_file, \
         gzip.open(args.output_dir/'step_progress.jsonl.gz','wt',encoding='utf-8',newline='\n') as step_file:
        for item in index:
            with gzip.open(args.scored_dir/'episodes'/(item['episode_id']+'.json.gz'),'rt',encoding='utf-8') as stream:
                row=json.load(stream)
            validate_result(row,item,receipt['scorer_fingerprint'])
            steps=row.pop('steps_detail')
            rows.append(row)
            episode_file.write(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n')
            for step in steps:
                step_file.write(json.dumps(dict(episode_id=row['episode_id'],**step),ensure_ascii=False,separators=(',',':'))+'\n')
            steps_count+=len(steps)
    assert steps_count==receipt['verified_steps']==132344
    assert sum(r['won'] for r in rows)==3795
    assert sum(r['won'] and r['steps']<=30 for r in rows)==3046
    result=aggregate(rows)
    assert all(s['coverage']==1 for s in result['scopes'].values())
    assert all(r['n_scored']==274 and r['details']['n_unique_tasks']==274 for r in result['table1_main_mid_r0'])
    result.update(source_run_receipt=receipt,model_api_requests=0)
    write_json(args.output_dir/'summary.json',result)
    write_json(args.output_dir/'table1_progress_mid_r0.json',result['table1_main_mid_r0'])
    # Deterministic examples span task families and retain the source locator.
    for task_type in sorted({r['task_type'] for r in rows}):
        failures=[r for r in rows if r['task_type']==task_type and not r['won']]
        if failures:
            best=max(failures,key=lambda r:(fraction(r['final']),-int(r['episode_id'][3:])))
            selected.append(dict(reason='highest_partial_progress_failed_example',**best))
    regressions=sorted([r for r in rows if r['progress_decrease_steps']],key=lambda r:r['episode_id'])[:3]
    selected.extend(dict(reason='progress_regression_example',**r) for r in regressions)
    write_json(args.output_dir/'selected_progress_cases.json',selected)
    validation={'episodes':len(rows),'steps':steps_count,'unique_episode_ids':len({r['episode_id'] for r in rows}),
        'won_from_source':sum(r['won'] for r in rows),'won_by_30':sum(r['won'] and r['steps']<=30 for r in rows),
        'all_snapshot_numerators_recomputed':True,'all_goal_won_checks_matched':True,
        'scope_counts':{k:v['n_scored'] for k,v in result['scopes'].items()},'model_api_requests':0}
    write_json(args.output_dir/'aggregate_validation.json',validation)
    for row in result['table1_main_mid_r0']:
        print(json.dumps({k:row[k] for k in ('group','n_scored','progress_rate','progress_rate_failed',
            'progress_rate_failed_denominator','progress_rate_at30')},ensure_ascii=False))


if __name__=='__main__':main()
