"""Correct legacy R2 premise-auditor false positives after verified target removal.

Never modifies frozen online code, original audit shards, or necessity labels.
Only successful observed actions strictly before the candidate may support a correction.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import sys


def key(event):
    return (event['run_key'],event['step'],event['round'],event['candidate_index'],event['rule'])


def review(event, rows, entity_type, parse_action):
    judgment=event['judgment']
    assert event['rule']=='R2' and judgment['reason_code']=='target_was_in_original_search_feedback'
    current=rows[event['step']-1]
    assert current['step']==event['step']
    destination=parse_action(event['command'])['destination']
    target_type=current['task_spec']['object_type']
    targets={obj for obj in judgment['evidence']['observed'] if entity_type(obj)==target_type}
    assert targets
    source_step=judgment['evidence']['search_step']
    present=set(targets);proof=[];returned_targets=[];later_placements=[]
    for row in rows[:event['step']-1]:
        if row['step']<=source_step or row['is_invalid_action']:continue
        action=parse_action(row['command']);obj=action.get('object')
        if action['verb']=='take' and obj in targets and action['destination']==destination:
            # The whole source episode has already replayed exactly. Require its explicit public success text too.
            expected=f'You pick up the {obj} from the {destination}.'
            if row['feedback'].strip()!=expected:continue
            present.discard(obj)
            proof.append({'step':row['step'],'command':row['command'],'feedback':row['feedback'],'effect':'removed_original_target'})
        if action['verb']=='move' and action['destination']==destination:
            later_placements.append(row['step'])
            if entity_type(obj)==target_type:
                returned_targets.append(row['step'])
                if obj in targets:present.add(obj)
    correction=not present and bool(proof) and not later_placements
    new=judgment
    if correction:
        new={'verdict':'supported','reason_code':'verified_targets_removed_since_original_search',
             'evidence':{'held_objects':judgment['evidence']['held_objects'],
                         'destination':destination,'original_search_step':source_step,'original_targets':sorted(targets),
                         'verified_removals':proof,'target_return_steps':returned_targets,'later_placement_steps':later_placements,
                         'current_target_absence':'checked by preceding frozen audit branch against exact replay truth'},
             'necessary_action':None}
    return {'key':list(key(event)),'episode_id':event['episode_id'],'group':event['group'],
            'command':event['command'],'original_judgment':judgment,'reviewed_judgment':new,
            'changed':correction,'proof_actions':proof,'original_targets_not_proven_removed':sorted(present),
            'return_steps':returned_targets,'later_placement_steps':later_placements,'evidence_prefix_end':event['step']-1,
            'future_evidence_used':False,'necessity_label_created':False}


def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--input-dir',type=Path,required=True);p.add_argument('--audit-dir',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    sys.path.insert(0,str(args.repo.resolve()))
    from agent.memory_contract import entity_type
    from agent.verifier import parse_action
    receipt=json.loads((args.audit_dir/'run_receipt.json').read_text());assert not receipt['failures'] and receipt['completed_episodes']==1090
    index={x['episode_id']:x for x in json.loads((args.input_dir/'index.json').read_text())}
    reviews=[]
    for path in sorted((args.audit_dir/'episodes').glob('*.json.gz')):
        with gzip.open(path,'rt',encoding='utf-8') as f:audited=json.load(f)
        assert audited['replay']['status']=='matched'
        targets=[e for e in audited['penalty_events'] if e['rule']=='R2'
                 and e['judgment']['verdict']=='refuted' and e['judgment']['reason_code']=='target_was_in_original_search_feedback']
        if not targets:continue
        item=index[audited['episode_id']];data=(args.input_dir/item['local_path']).read_bytes()
        assert hashlib.sha256(data).hexdigest()==audited['source_sha256']==item['sha256']
        rows=[json.loads(line) for line in data.decode().splitlines() if line.strip()]
        reviews.extend(review(event,rows,entity_type,parse_action) for event in targets)
    result={'schema_version':'formal-R2-removed-target-review-v1','reviewed_events':len(reviews),
            'corrected_to_supported':sum(r['changed'] for r in reviews),
            'unchanged_refuted':sum(not r['changed'] for r in reviews),
            'corrected_by_group':dict(Counter(r['group'] for r in reviews if r['changed'])),
            'scope':'Legacy offline auditor ignored successful removals after original observation. Online verifier and source logs unchanged.',
            'necessity_labels_created':0,'live_model_requests':0,'reviews':reviews}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='reviews'},ensure_ascii=False))

if __name__=='__main__':main()
