"""Recheck coverage/rendering against a previously truth-verified development run.

Requires exact equality of EVERY recomputed memory to the already replayed
snapshot. If behavior changes, abort: run validate_c_memory again for new truth.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent.context import get_counter
from agent.memory import RuleMemory
from agent.memory_render import render_memory
from agent.plan import build_plan
from agent.prompts import split_initial_observation


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('run_dir',type=Path)
    args=p.parse_args()
    parent=args.run_dir/'summary.json'
    report=json.loads(parent.read_text())
    unknown=[];ratios=[];steps=0;files=[]
    counter=get_counter()
    for path in sorted(args.run_dir.glob('*.memory.jsonl')):
        rows=[json.loads(s) for s in path.read_text().splitlines()]
        _,task=split_initial_observation(rows[0]['observation'])
        plan=build_plan(task)
        backend=RuleMemory()
        m=backend.initialize(task=task,plan=plan,initial_observation=rows[0]['observation'])
        for row in rows:
            assert m==row['memory_before'],f'Memory before changed: {path}:{row["step"]}'
            out=backend.update(m,task=task,plan=plan,command=row['command'],feedback=row['feedback'],
                               step=row['step'],task_id=row['task_id'],repeat_id=0)
            assert out.memory==row['memory_after'],f'Memory after changed: {path}:{row["step"]}'
            m=out.memory
            if not out.diagnostics['recognized']:unknown.append({'file':path.name,'step':row['step'],'feedback':row['feedback']})
            for fmt in ['json','nl']:
                for budget in [100,300,600,None]:
                    r=render_memory(m,budget,fmt,counter)
                    if budget:assert counter(r.text)<=budget
                    elif fmt=='nl':ratios.append(r.info['nl_json_token_ratio'])
            steps+=1
        files.append({'path':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    report.update(unknown_feedback_count=len(unknown),unknown_feedback_rate=len(unknown)/steps,
                  unknown_feedback=unknown,source_report_sha256=hashlib.sha256(parent.read_bytes()).hexdigest(),
                  rechecked_steps=steps,recomputed_memories_identical=True,source_memory_logs=files,
                  nl_json_ratio={'min':min(ratios),'max':max(ratios),'outside_08_125':sum(not .8<=v<=1.25 for v in ratios)})
    output=args.run_dir/'summary_rechecked.json'
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:report[k] for k in ['episodes','steps','unknown_feedback_count','nl_json_ratio','recomputed_memories_identical']},indent=2))
    print('REPORT',output)


if __name__=='__main__':main()
