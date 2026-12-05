"""Aggregate completed formal audits without mixing repeats into primary effects."""
import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import sys
import zipfile

RULES = ('R1','R2','R3','R4','R5')


def ratio(n, d):
    return n / d if d else None


def premise_metrics(events):
    counts = Counter(e['judgment']['verdict'] for e in events)
    n = len(events); s = counts['supported']; r = counts['refuted']; u = counts['undetermined']
    assert s+r+u == n
    return {'events':n,'supported':s,'refuted':r,'undetermined':u,
            'coverage':ratio(s+r,n),'premise_error_rate_judgeable':ratio(r,s+r),
            'premise_error_lower_bound':ratio(r,n),'premise_error_upper_bound':ratio(r+u,n),
            'formal_necessary_action_false_penalty_rate':None,
            'reason_counts':dict(Counter(e['judgment']['reason_code'] for e in events))}


def choice_category(step):
    if step.get('changed_from_initial_first') is not True:
        return 'unchanged_or_not_comparable'
    if step['regeneration_used']:
        return 'regeneration'
    if step['fallback_rule']:
        return 'fallback_without_regeneration'
    hard = step['initial_first_admissible'] is False
    soft = step['soft_changed']
    if hard and soft:return 'hard_filter_and_soft_scoring'
    if hard:return 'hard_filter_only'
    if soft:return 'soft_scoring_only'
    return 'other'


def paired_comparison(rows, baseline, treatment, split=None):
    def selected(group):
        return {(r['split'],r['task_id']):r for r in rows if r['group']==group and '-mid-' in r['config_id']
                and r['repeat_id']==0 and r['phase']=='must' and (split is None or r['split']==split)}
    aa=selected(baseline);bb=selected(treatment)
    assert set(aa)==set(bb)
    result={'baseline':baseline,'treatment':treatment,'split':split or 'pooled_seen_unseen','n':len(aa),
            'baseline_mean_steps_all_episodes':ratio(sum(r['steps'] for r in aa.values()),len(aa)),
            'treatment_mean_steps_all_episodes':ratio(sum(r['steps'] for r in bb.values()),len(bb)),
            'baseline_actual_cost_yuan':sum(r['cost_yuan_actual'] for r in aa.values()),
            'treatment_actual_cost_yuan':sum(r['cost_yuan_actual'] for r in bb.values()),'paired_cases':{}}
    for limit in (20,30,100):
        def win(r):return bool(r['won']) and r['steps']<=limit
        gains=[k for k in aa if not win(aa[k]) and win(bb[k])]
        losses=[k for k in aa if win(aa[k]) and not win(bb[k])]
        aw=sum(win(r) for r in aa.values());bw=sum(win(r) for r in bb.values())
        result[f'SR@{limit}']={'baseline_wins':aw,'treatment_wins':bw,'baseline_rate':ratio(aw,len(aa)),
            'treatment_rate':ratio(bw,len(bb)),'difference_percentage_points':100*ratio(bw-aw,len(aa)),
            'paired_gains':len(gains),'paired_losses':len(losses),'both_success':aw-len(losses),
            'both_failure':len(aa)-aw-len(gains),'p_value':None,'Holm_adjusted_p_value':None}
        result['paired_cases'][str(limit)]={name:[{'split':k[0],'task_id':k[1],
                'baseline_steps':aa[k]['steps'],'baseline_won':aa[k]['won'],
                'treatment_steps':bb[k]['steps'],'treatment_won':bb[k]['won'],
                'baseline_run_key':aa[k]['run_key'],'treatment_run_key':bb[k]['run_key']} for k in keys]
                for name,keys in [('gains',gains),('losses',losses)]}
    return result


def group_summary(episodes, steps, events, views, summarize_steps):
    group=episodes[0]['group'];sc=group=='M4-SC'
    common={'group':group,'episodes':len(episodes),'steps':len(steps),
            'wins_30':sum(e['won'] and e['steps']<=30 for e in episodes),'wins_100':sum(e['won'] for e in episodes),
            'replay_matched_steps':len(steps),'renderings_reproduced':len(steps),'decisions_reproduced':len(steps),
            'actual_cost_yuan':sum(e['cost_yuan_actual'] for e in episodes),
            'logical_calls':sum(s['logical_calls'] for s in steps),
            'recorded_request_attempts':sum(s['actual_request_attempts'] for s in steps),
            'invalid_action_steps':sum(s['is_invalid_action'] for s in steps),
            'format_error_steps':sum(s['format_error'] for s in steps),
            'context_truncated_steps':sum(s['context_truncated'] for s in steps),
            'memory_update_failed_steps':sum(s['memory_update_failed'] for s in steps),
            'illegal_memory_operations':sum(s['illegal_memory_operations'] for s in steps),
            'api_requests_for_this_audit':0}
    if sc:
        changed=[s for s in steps if s['sc']['changed_from_sample0']]
        common.update(vote_steps=len(steps),sample_slots=3*len(steps),
            majority_steps=sum(s['sc']['majority'] for s in steps),
            unanimous_steps=sum(s['sc']['unanimous'] for s in steps),
            two_of_three_majority_steps=sum(s['sc']['majority'] and not s['sc']['unanimous'] for s in steps),
            no_majority_steps=sum(not s['sc']['majority'] for s in steps),
            failed_samples=sum(len(s['sc']['failed_sample_indices']) for s in steps),
            changed_from_sample0=len(changed),changed_rate=ratio(len(changed),len(steps)),
            changed_with_majority=sum(s['sc']['majority'] for s in changed),
            changed_without_majority=sum(not s['sc']['majority'] for s in changed),
            selected_sample_index_counts=dict(Counter(str(s['sc']['selected_sample_idx']) for s in steps)),
            initial_sample_invalid_steps=sum(not s['first_sample_admissible'] for s in steps),
            selected_invalid_steps=sum(not s['selected_admissible'] for s in steps),
            changed_legality={
                'invalid_to_valid':sum(not s['first_sample_admissible'] and s['selected_admissible'] for s in changed),
                'valid_to_invalid':sum(s['first_sample_admissible'] and not s['selected_admissible'] for s in changed),
                'valid_to_valid':sum(s['first_sample_admissible'] and s['selected_admissible'] for s in changed),
                'invalid_to_invalid':sum(not s['first_sample_admissible'] and not s['selected_admissible'] for s in changed)},
            invalid_majority_steps=sum(s['sc']['majority'] and not s['selected_admissible'] for s in steps))
        assert common['selected_invalid_steps']==common['invalid_action_steps']
        assert sum(common['changed_legality'].values())==len(changed)
    else:
        comparable=[s for s in steps if s.get('changed_from_initial_first') is not None]
        changed=[s for s in comparable if s['changed_from_initial_first']]
        eligible=[s for s in steps if s['soft_eligible']]
        common.update(verifier_version='verifier-v3',enabled_rules=list(RULES),
            initial_first_comparable_steps=len(comparable),changed_from_initial_first=len(changed),
            changed_from_initial_first_rate=ratio(len(changed),len(comparable)),
            change_categories=dict(Counter(choice_category(s) for s in changed)),
            soft_eligible_steps=len(eligible),soft_scoring_changed_steps=sum(s['soft_changed'] for s in eligible),
            soft_scoring_changed_rate=ratio(sum(s['soft_changed'] for s in eligible),len(eligible)),
            selected_penalized_steps=sum(s['selected_penalized'] for s in steps),
            regeneration_steps=sum(s['regeneration_used'] for s in steps),
            regeneration_blocked_steps=sum(s['regeneration_blocked'] is not None for s in steps),
            fallback_rule_counts=dict(Counter(s['fallback_rule'] for s in steps if s['fallback_rule'])),
            scored_candidates_all_rounds=sum(s['scored_candidates'] for s in steps),
            filtered_candidates_all_rounds=sum(s['filtered_candidates'] for s in steps),
            actual_penalty_events_all_rounds=len(events),premise_overall=premise_metrics(events),
            refuted_removal_changed_steps=sum(s['command']!=s['choice_without_refuted_premises'] for s in eligible),
            rules={rule:{**premise_metrics([e for e in events if e['rule']==rule]),
                'triggered_unique_steps':sum(rule in s['triggered_rules'] for s in steps),
                'triggered_step_rate':ratio(sum(rule in s['triggered_rules'] for s in steps),len(steps)),
                'executed_penalty_events':sum(e['rule']==rule and e['executed'] for e in events),
                'refuted_executed_events':sum(e['rule']==rule and e['executed'] and e['judgment']['verdict']=='refuted' for e in events),
                'leave_one_rule_out_changed_steps':sum(s['command']!=s['leave_one_rule_out'][rule] for s in eligible),
                'in_view_false_events':sum(e['rule']==rule and e['in_view'] is False for e in events),
                'budget_outside_events':sum(e['rule']==rule and e['policy_flags']['budget_memory_outside'] is True for e in events)} for rule in RULES},
            in_view=summarize_steps(views),excluded_from_in_view_steps=len(steps)-len(views))
        assert sum(common['change_categories'].values())==len(changed)
        assert len(views)==len(eligible)
    return common


def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--audit-dir',type=Path,required=True);p.add_argument('--input-dir',type=Path,required=True)
    p.add_argument('--core',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True)
    p.add_argument('--R2-review',type=Path,required=True)
    args=p.parse_args();sys.path.insert(0,str(args.repo.resolve()))
    from analysis.in_view_audit import summarize_steps
    args.output_dir.mkdir(parents=True,exist_ok=True)
    receipt=json.loads((args.audit_dir/'run_receipt.json').read_text())
    assert receipt['completed_episodes']==1090 and not receipt['failures']
    index=json.loads((args.input_dir/'index.json').read_text())
    expected={i['episode_id']:i for i in index}
    episodes=[];steps=[];events=[];views=[]
    for path in sorted((args.audit_dir/'episodes').glob('*.json.gz')):
        with gzip.open(path,'rt',encoding='utf-8') as stream:r=json.load(stream)
        assert r['episode_id'] in expected
        item=expected[r['episode_id']]
        assert r['source_sha256']==item['sha256'] and r['audit_sha256']==receipt['audit_script_sha256']
        assert r['replay']['status']=='matched'
        episodes.append({**r['summary'],'episode_id':r['episode_id'],'source_sha256':r['source_sha256'],
                         'source_member':r['source_member'],'gamefile_sha256':r['replay']['gamefile_sha256']})
        steps.extend(r['step_audits']);events.extend(r['penalty_events']);views.extend(r['visibility_steps'])
    assert len(episodes)==len(expected)==1090 and len(steps)==30316
    assert len({(s['run_key'],s['step']) for s in steps})==len(steps)
    review=json.loads(args.R2_review.read_text())
    corrected={tuple(row['key']):row for row in review['reviews'] if row['changed']}
    legacy={group:premise_metrics([e for e in events if e['group']==group]) for group in ('M4-V','M5-V')}
    applied=set()
    for event in events:
        key=(event['run_key'],event['step'],event['round'],event['candidate_index'],event['rule'])
        if key in corrected:
            item=corrected[key];assert event['judgment']==item['original_judgment']
            event['legacy_judgment']=event['judgment'];event['judgment']=item['reviewed_judgment']
            event['offline_review_version']='formal-R2-removed-target-review-v1';applied.add(key)
    assert applied==set(corrected)
    by_step=defaultdict(list)
    for event in events:by_step[(event['run_key'],event['step'])].append(event)
    for step in steps:
        if not step.get('soft_eligible'):continue
        deductions=Counter()
        final_round=1 if step['regeneration_used'] else 0
        for event in by_step[(step['run_key'],step['step'])]:
            if event['round']==final_round and event['judgment']['verdict']=='refuted':deductions[event['candidate_index']]+=event['penalty']
        assert all(c['penalty']>=deductions[c['candidate_index']] for c in step['final_candidates'])
        command=min(step['final_candidates'],key=lambda c:(c['penalty']-deductions[c['candidate_index']],c['candidate_index']))['command']
        step['legacy_choice_without_refuted_premises']=step['choice_without_refuted_premises']
        step['choice_without_refuted_premises']=command
    outputs={}
    partitions={'by_group':lambda r:r['group'],
                'by_group_phase':lambda r:r['group']+'/'+r['phase'],
                'by_group_split_repeat':lambda r:r['group']+'/'+r['split']+'/r'+str(r['repeat_id']),
                'by_group_task_type_phase':lambda r:r['group']+'/'+r['task_type']+'/'+r['phase']}
    for name,key in partitions.items():
        outputs[name]={}
        for value in sorted({key(e) for e in episodes}):
            outputs[name][value]=group_summary([e for e in episodes if key(e)==value],
                [s for s in steps if key(s)==value],[e for e in events if key(e)==value],
                [v for v in views if key(v)==value],summarize_steps)
    with zipfile.ZipFile(args.core) as z:
        native=[json.loads(line) for line in z.read('summary.jsonl').decode().splitlines() if line.strip()]
    comparisons=[paired_comparison(native,a,b,split) for a,b in [('M4','M4-V'),('M5','M5-V'),('M4','M4-SC')]
                 for split in [None,'valid_seen','valid_unseen']]
    result={'schema_version':'d-formal-audit-summary-v1','run_receipt':receipt,
            'R2_legacy_auditor_review':{k:v for k,v in review.items() if k!='reviews'},
            'legacy_frozen_auditor_premise_metrics_before_review':legacy,
            'population':{'V_episodes':816,'V_steps':21348,'SC_episodes':274,'SC_steps':8968},**outputs,
            'descriptive_mid_r0_comparisons':[{k:v for k,v in c.items() if k!='paired_cases'} for c in comparisons],
            'limitations':[
                'Counts of scoring and voting are not counts of beneficial interventions.',
                'Premise verdicts use exact BEFORE-state replay and complete earlier evidence; they are not action-necessity labels.',
                'Necessary-action false-penalty rates are not identified without new formal-set annotations; old development labels are not reused.',
                'Visibility interventions remove specified penalties on fixed candidate pools, not an alternative online agent or prompt.',
                'Primary descriptive outcomes use matched task IDs, r0 and mid only; should repeats are separately reported.',
                'M4-V/M5-V versus base includes the K=3 candidate-generation condition and selector; it does not isolate R1-R5 alone.',
                'SC vote-versus-sample0 differences are local; M4-SC versus M4 supplies observed group outcomes, not a sample0 counterfactual rollout.',
                'Formal hypothesis tests and Holm correction remain E responsibilities; no significance claims here.'],
            'live_model_requests':0}
    (args.output_dir/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    for name,rows in [('episode_index',episodes),('step_audits',steps),('penalty_events',events),('visibility_steps',views)]:
        with gzip.open(args.output_dir/(name+'.jsonl.gz'),'wt',encoding='utf-8',newline='\n') as stream:
            for row in rows:stream.write(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n')
    (args.output_dir/'paired_outcomes.json').write_text(json.dumps(comparisons,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    refs=[e for e in events if e['judgment']['verdict']=='refuted']
    (args.output_dir/'refuted_premise_events.json').write_text(json.dumps(refs,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    # Compact complete indexes of interesting steps; detailed original logs stay in A's archive.
    cases={'refuted_premise_change_steps':[s for s in steps if s.get('soft_eligible') and s['command']!=s['choice_without_refuted_premises']],
           'regeneration_or_fallback_steps':[s for s in steps if s['regeneration_used'] or s['fallback_rule']],
           'visibility_changed_steps':[s for s in views if any(v['status']!='unchanged' for v in s['projections'].values())],
           'SC_changed_steps':[s for s in steps if s['group']=='M4-SC' and s['sc']['changed_from_sample0']]}
    (args.output_dir/'case_index.json').write_text(json.dumps(cases,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'episodes':len(episodes),'steps':len(steps),'penalty_events':len(events),
                      'by_group':outputs['by_group']},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
