"""Offline check of task-string parser against all training manifest labels.

Only this validation script reads compiled grammar to obtain the exact visible
task sentence. build_plan receives that sentence alone, never game metadata.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent.plan import build_plan


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-dir',type=Path,required=True)
    p.add_argument('--manifest',type=Path,default=Path('configs/tasks/train.jsonl'))
    p.add_argument('--output',type=Path,default=Path('logs/cd_dev/plan_training_check.json'))
    args=p.parse_args()
    counts=Counter();errors=[]
    for line in args.manifest.read_text().splitlines():
        row=json.loads(line)
        if row['split']!='train':raise ValueError('This development check accepts train only')
        game=json.loads((args.data_dir/row['gamefile']).read_text())
        tasks=re.findall(r'"rhs"\s*:\s*"Your task is to:\s*([^"\n]+)"',game['grammar'])
        if not tasks:raise ValueError('No literal task sentence in compiled grammar')
        for task in tasks:
            counts['instructions']+=1
            try:actual=build_plan(task).task_spec.task_type
            except ValueError as exc:actual=str(exc)
            if actual!=row['task_type']:errors.append({'task_id':row['task_id'],'task':task,'expected':row['task_type'],'actual':actual})
            else:counts['matched']+=1
        counts['games']+=1
    report={**dict(counts),'accuracy':counts['matched']/counts['instructions'],'errors':errors,'api_requests':0}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False))
    return int(bool(errors))


if __name__=='__main__':raise SystemExit(main())
