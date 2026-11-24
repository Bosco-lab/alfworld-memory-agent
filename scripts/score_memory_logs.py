"""Offline accuracy on genuine memory-loop logs; verifies replay before scoring."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent.memory_contract import TaskSpec,entity_type
from agent.memory_rules import instances
from agent.replay import replay_trajectory
from analysis.memory_accuracy import evaluate_memory,summarize_memory_checks


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('logs',type=Path,nargs='+')
    p.add_argument('--data-dir',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    results=[]
    for path in args.logs:
        rows=[json.loads(s) for s in path.read_text().splitlines() if s.strip()]
        facts,report=replay_trajectory(path,args.data_dir)
        if report['status']!='matched':raise ValueError(f'Replay mismatch: {path}')
        steps={r['step']:r for r in facts if r.get('event')=='step'}
        seen=set();checks=[];skipped=[]
        task=TaskSpec(**rows[0]['task_spec'])
        for row in rows:
            seen.update(n for n in instances(row['feedback']) if entity_type(n)==task.object_type)
            if row['memory_update'].get('diagnostics',{}).get('skipped'):
                skipped.append(row['step']);continue
            check=evaluate_memory(row['memory_after'],steps[row['step']]['truth_after'],task,observed_targets=seen)
            checks.append({'step':row['step'],**check})
        results.append({'source_log':str(path.resolve()),'run_key':rows[0]['run_key'],
                        'source_log_sha256':report['source_log_sha256'],'skipped_update_steps':skipped,
                        'summary':summarize_memory_checks(checks),'steps':checks})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps({'schema_version':'memory-accuracy-v1','episodes':results,'api_requests':0},indent=2))
    print(f'Scored {len(results)} episodes. API requests: 0. Output: {args.output}')


if __name__=='__main__':main()
