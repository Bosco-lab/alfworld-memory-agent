"""Export fixed training expert/random traces and validate real rule memory offline.

No LLM or API. Every memory update receives only task/plan/command/feedback.
Truth is attached after updating, for evaluation only. All output is development data.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from agent.env import AlfworldSlotEnv
from agent.loop import load_task_list
from agent.memory import RuleMemory
from agent.memory_contract import entity_type
from agent.memory_render import render_memory
from agent.memory_rules import instances
from agent.context import get_counter
from agent.plan import build_plan
from agent.prompts import split_initial_observation
from agent.replay import ReplaySlotEnv, replay_trajectory
from analysis.memory_accuracy import evaluate_memory, summarize_memory_checks
from scripts.smoke_env import run_episode, write_jsonl_atomic


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-dir',type=Path,default=os.environ.get('ALFWORLD_DATA'))
    p.add_argument('--tasks',type=Path,default=Path('configs/tasks/tuning20_train.txt'))
    p.add_argument('--output-dir',type=Path,default=Path('logs/c_memory_validation'))
    p.add_argument('--max-steps',type=int,default=50)
    args=p.parse_args()
    if not args.data_dir: p.error('ALFWORLD_DATA or --data-dir is required')
    games=load_task_list(args.tasks,args.data_dir,'train')
    dest=args.output_dir/('run_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    dest.mkdir(parents=True,exist_ok=False)
    reports, checks, unknown, ratios, errors=[],[],[],[],[]
    counter=get_counter()
    with AlfworldSlotEnv(include_expert=True) as env, ReplaySlotEnv() as replay:
        for policy in ['handcoded','random']:
            rng=random.Random(42)
            for index,game in enumerate(games):
                try:
                    rows,report=run_episode(env,game,policy,data_dir=args.data_dir,max_steps=args.max_steps,rng=rng)
                except Exception as exc:
                    errors.append({'policy':policy,'gamefile':str(game),'error':str(exc)})
                    print(f'SKIP {policy} {index+1}: {type(exc).__name__}',flush=True)
                    continue
                log=dest/f'{policy}_{index:02}.jsonl'
                write_jsonl_atomic(rows,log)
                facts,replay_report=replay_trajectory(log,args.data_dir,env=replay)
                if replay_report['status']!='matched': raise RuntimeError('Replay divergence')
                fact_steps={row['step']:row for row in facts if row.get('event')=='step'}
                room,task=split_initial_observation(rows[0]['observation'])
                plan=build_plan(task)
                if plan.task_spec.task_type!=rows[0]['task_type']: raise AssertionError('Task classifier mismatch')
                memory=RuleMemory().initialize(task=task,plan=plan,initial_observation=rows[0]['observation'])
                seen=set()
                annotated=[]
                episode_checks=[]
                for row in rows:
                    before=memory
                    update=RuleMemory().update(memory,task=task,plan=plan,command=row['command'],feedback=row['feedback'],
                        step=row['step'],task_id=row['task_id'],repeat_id=0)
                    memory=update.memory
                    if not update.diagnostics['recognized']:
                        unknown.append({'policy':policy,'task_id':row['task_id'],'step':row['step'],'feedback':row['feedback']})
                    seen.update(n for n in instances(row['feedback']) if entity_type(n)==plan.task_spec.object_type)
                    truth=fact_steps[row['step']]['truth_after']
                    evaluation=evaluate_memory(memory,truth,plan.task_spec,observed_targets=seen)
                    checks.append(evaluation)
                    episode_checks.append(evaluation)
                    for fmt in ['json','nl']:
                        for budget in [100,300,600,None]:
                            rendered=render_memory(memory,budget,fmt,counter)
                            if budget and counter(rendered.text)>budget: raise AssertionError('Budget exceeded')
                            if budget is None and fmt=='nl':ratios.append(rendered.info['nl_json_token_ratio'])
                    annotated.append({**row,'memory_before':before,'memory_after':memory,
                                      'memory_diagnostics':update.diagnostics,'offline_memory_check':evaluation})
                write_jsonl_atomic(annotated,dest/f'{policy}_{index:02}.memory.jsonl')
                report.update(memory_check=summarize_memory_checks(episode_checks),log_path=str(log),
                              critical_error=any(c['critical_error'] for c in episode_checks))
                reports.append(report)
                print(f'{policy} {index+1}/{len(games)} steps={len(rows)} unknown={len(unknown)} memory_errors={sum(len(c["errors"]) for c in episode_checks)}',flush=True)
    summary={'schema_version':'c-memory-validation-v1','purpose':'training development validation; not LLM experiment',
             'real_api_requests':0,'episodes':len(reports),'steps':len(checks),
             'policy_counts':dict(Counter(r['policy'] for r in reports)),
             'unknown_feedback_count':len(unknown),'unknown_feedback_rate':len(unknown)/len(checks) if checks else None,
             'unknown_feedback':unknown,'capture_errors':errors,'memory_accuracy':summarize_memory_checks(checks),
             'critical_error_episodes':sum(r['critical_error'] for r in reports),
             'nl_json_ratio':{'min':min(ratios) if ratios else None,'max':max(ratios) if ratios else None,
                              'outside_08_125':sum(not .8<=r<=1.25 for r in ratios)},'episode_reports':reports}
    (dest/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print('REPORT '+str(dest/'summary.json'),flush=True)


if __name__=='__main__':main()
