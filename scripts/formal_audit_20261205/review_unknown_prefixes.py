"""Supplement strict R2 timestamp checks with complete earlier public evidence.

Keeps the original undetermined verdicts unchanged in the main audit tables.
This is a factual-evidence supplement, never a necessary-action label.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import sys


def inspect_prefix(event, rows, listing, entity_type, parse_action):
    current=rows[event['step']-1]
    assert current['step']==event['step']
    destination=parse_action(event['command'])['destination']
    target=current['task_spec']['object_type']
    before=[(0,rows[0]['observation'])]+[(row['step'],row['feedback']) for row in rows[:event['step']-1]]
    observations=[]
    for step,text in before:
        observed=listing(text,destination)
        if observed is not None:observations.append({'step':step,'feedback':text,'observed_entities':observed})
    last=observations[-1] if observations else None
    later=[]
    if last:
        later=[row['step'] for row in rows[:event['step']-1]
               if row['step']>last['step'] and not row['is_invalid_action']
               and parse_action(row['command'])['verb']=='move'
               and parse_action(row['command'])['destination']==destination]
    support=bool(last and not any(entity_type(obj)==target for obj in last['observed_entities']) and not later)
    result={'episode_id':event['episode_id'],'run_key':event['run_key'],'group':event['group'],
            'step':event['step'],'round':event['round'],'candidate_index':event['candidate_index'],
            'command':event['command'],'rule':event['rule'],'strict_verdict':event['judgment']['verdict'],
            'strict_reason':event['judgment']['reason_code'],
            'memory_search_step':event['judgment']['evidence'].get('search_step'),
            'complete_prior_prefix_through_step':event['step']-1,
            'last_verified_public_listing':last,'later_successful_placements':later,
            'supplementary_premise_supported':support,'necessary_action':None,
            'main_verdict_modified':False,'future_evidence_used':False}
    if last:assert last['step']<event['step']
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--input-dir',type=Path,required=True);p.add_argument('--analysis-dir',type=Path,required=True)
    args=p.parse_args();sys.path.insert(0,str(args.repo.resolve()))
    from analysis.verifier_audit import listing
    from agent.memory_contract import entity_type
    from agent.verifier import parse_action
    index={item['episode_id']:item for item in json.loads((args.input_dir/'index.json').read_text())}
    with gzip.open(args.analysis_dir/'penalty_events.jsonl.gz','rt',encoding='utf-8') as f:
        events=[json.loads(line) for line in f if line.strip()]
    targets=[e for e in events if e['rule']=='R2' and e['judgment']['reason_code']=='full_search_not_independently_verified'
             and e['judgment']['verdict']=='undetermined']
    loaded={};results=[]
    for e in targets:
        key=e['episode_id'];item=index[key]
        if key not in loaded:
            data=(args.input_dir/item['local_path']).read_bytes()
            assert hashlib.sha256(data).hexdigest()==item['sha256']
            loaded[key]=[json.loads(line) for line in data.decode().splitlines() if line.strip()]
        results.append(inspect_prefix(e,loaded[key],listing,entity_type,parse_action))
    summary={'scope':'Supplement of strict R2 search-timestamp unknowns; primary audit results remain unchanged',
             'events':len(results),'supported_from_other_prior_evidence':sum(r['supplementary_premise_supported'] for r in results),
             'still_unresolved':sum(not r['supplementary_premise_supported'] for r in results),
             'by_group':{group:{'events':sum(r['group']==group for r in results),
                'supported':sum(r['group']==group and r['supplementary_premise_supported'] for r in results)}
                for group in ('M4-V','M5-V')},
             'main_verdicts_modified':False,'necessary_action_labels_created':0,'live_model_requests':0}
    (args.analysis_dir/'unknown_prefix_review.json').write_text(json.dumps({'summary':summary,'events':results},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
