"""Cross-check derived counters directly from raw logs via the frozen metrics module."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys


def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--input-dir',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--compare',type=Path)
    args=p.parse_args();sys.path.insert(0,str(args.repo.resolve()))
    from analysis.decision_metrics import summarize_decisions
    index=json.loads((args.input_dir/'index.json').read_text())
    groups=defaultdict(Counter);rules=defaultdict(Counter);ids=set()
    fields=['steps','logical_calls','uncached_logical_calls','cache_hits','format_error_steps','invalid_actions',
            'regeneration_steps','fallback_steps','repair_blocked_regeneration_steps','memory_update_failures',
            'illegal_memory_operations','sc_steps','sc_majority_steps','sc_unanimous_steps','sc_failed_samples',
            'initial_first_candidate_steps','initial_first_candidate_inadmissible_steps',
            'initial_first_comparable_steps','changed_from_initial_first_steps']
    for item in index:
        data=(args.input_dir/item['local_path']).read_bytes()
        assert hashlib.sha256(data).hexdigest()==item['sha256']
        rows=[json.loads(line) for line in data.decode().splitlines() if line.strip()]
        key=rows[0]['run_key'];assert key not in ids;ids.add(key)
        result=summarize_decisions(rows)
        assert len(result['groups'])==1
        values=next(iter(result['groups'].values()));group=rows[0]['group']
        for field in fields:groups[group][field]+=values.get(field,0)
        groups[group]['episodes']+=1
        groups[group]['context_truncated_steps']+=sum(row['context_truncated'] for row in rows)
        groups[group]['SC_changed_from_sample0']+=sum(row['decision'].get('sc',{}).get('changed_from_sample0',False) for row in rows)
        rules[group].update(values['penalties_by_rule_all_scored_pools'])
    receipt={'schema_version':'d-independent-raw-counter-check-v1','source_episodes':len(ids),
             'groups':{g:dict(v) for g,v in groups.items()},'rules':{g:dict(v) for g,v in rules.items()},
             'comparison_to_derived_summary':None,'live_model_requests':0}
    if args.compare:
        summary=json.loads(args.compare.read_text())['by_group']
        for g,counts in groups.items():
            dst=summary[g]
            mapping={'steps':'steps','episodes':'episodes','format_error_steps':'format_error_steps','invalid_actions':'invalid_action_steps',
                     'context_truncated_steps':'context_truncated_steps','memory_update_failures':'memory_update_failed_steps',
                     'illegal_memory_operations':'illegal_memory_operations','logical_calls':'logical_calls'}
            if g=='M4-SC':mapping.update(sc_steps='vote_steps',sc_majority_steps='majority_steps',sc_unanimous_steps='unanimous_steps',
                                        sc_failed_samples='failed_samples',SC_changed_from_sample0='changed_from_sample0')
            else:mapping.update(regeneration_steps='regeneration_steps',changed_from_initial_first_steps='changed_from_initial_first')
            for src,target in mapping.items():assert counts[src]==dst[target],(g,src,counts[src],dst[target])
            if g!='M4-SC':
                for rule in ('R1','R2','R3','R4','R5'):assert rules[g][rule]==dst['rules'][rule]['events'],(g,rule)
        receipt['comparison_to_derived_summary']='all matched'
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(receipt,ensure_ascii=False))

if __name__=='__main__':main()
