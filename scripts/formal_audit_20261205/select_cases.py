"""Curate traceable, public-feedback case studies; no counterfactual success claims."""
import argparse
import gzip
import json
from pathlib import Path


def read_lines(path):
    with gzip.open(path,'rt',encoding='utf-8') as f:
        return [json.loads(x) for x in f if x.strip()]


def main():
    p=argparse.ArgumentParser();p.add_argument('--analysis-dir',type=Path,required=True)
    p.add_argument('--input-dir',type=Path,required=True);args=p.parse_args()
    index={x['episode_id']:x for x in json.loads((args.input_dir/'index.json').read_text())}
    steps=read_lines(args.analysis_dir/'step_audits.jsonl.gz')
    events=read_lines(args.analysis_dir/'penalty_events.jsonl.gz')
    pairs=json.loads((args.analysis_dir/'paired_outcomes.json').read_text())
    prefix=json.loads((args.analysis_dir/'unknown_prefix_review.json').read_text())
    cases=[]

    def add(step,title,description,extra=None):
        item=index[step['episode_id']]
        rows=[json.loads(x) for x in (args.input_dir/item['local_path']).read_text().splitlines() if x.strip()]
        current=rows[step['step']-1]
        prior=rows[max(0,step['step']-5):step['step']-1]
        context=[{k:r[k] for k in ('step','command','feedback','is_invalid_action','won')} for r in prior]
        cases.append({'title':title,'description':description,'episode_id':step['episode_id'],
            'group':step['group'],'run_key':step['run_key'],'task_id':step['task_id'],'step':step['step'],
            'source_member':item['source_member'],'source_sha256':item['sha256'],
            'prior_steps':context,'observation_before':current['observation'],
            'admissible_commands_before':current['admissible_commands_before'],
            'memory_before':current['memory_before'],'decision_summary':step,
            'executed_feedback_after_action_for_description':current['feedback'],
            'episode_outcome_for_description':{'won':item['summary']['won'],'steps':item['summary']['steps']},
            'future_outcome_used_for_penalty_judgment':False,'extra':extra})

    bad=next((s for s in steps if s['group']=='M4-SC' and s['sc']['changed_from_sample0']
              and s['first_sample_admissible'] and not s['selected_admissible']),None)
    if bad:
        add(bad,'SC 多数票可能覆盖合法首样本',
            f'sample0 提议“{bad["first_sample_command"]}”，当时合法；另外两个样本把多数票推向“{bad["command"]}”，该动作当时非法，执行反馈为“{bad["feedback"]}”。这证明局部合法性会退化，不能单凭这一处断言整局失败由它造成。')
    vpair=next(c for c in pairs if c['baseline']=='M4' and c['treatment']=='M4-V' and c['split']=='pooled_seen_unseen')
    gains={r['treatment_run_key'] for r in vpair['paired_cases']['30']['gains']}
    soft=next((s for s in steps if s['group']=='M4-V' and s['run_key'] in gains and s['soft_changed']
               and s['initial_first_admissible'] is True and not s['regeneration_used']),None)
    if soft:
        penalties=[e for e in events if e['run_key']==soft['run_key'] and e['step']==soft['step']]
        add(soft,'软评分在合法候选之间改变选择',
            f'末轮首个合法候选为“{soft["first_admissible"]}”，评分后执行“{soft["command"]}”。该任务属于 M4 在 30 步内未完成、M4-V 完成的配对任务。组间收益是实测结果；这一次局部改选是否单独造成收益，现有日志不能识别。',penalties)
    unknown=next((r for r in prefix['events'] if r['supplementary_premise_supported']),None)
    if unknown:
        step=next(s for s in steps if s['run_key']==unknown['run_key'] and s['step']==unknown['step'])
        last=unknown['last_verified_public_listing']
        add(step,'搜索时间戳与更早完整观察要分开核对',
            f'R2 候选“{unknown["command"]}”对应的记忆搜索时间戳为 step {unknown["memory_search_step"]}，严格关联无法确认完整搜索；动作前完整前缀在 step {last["step"]} 提供了相关容器的完整、无目标物观察。主表保留未定，补核单列；不能把时间戳问题直接叫作必要动作误罚。',unknown)
    refuted=next((e for e in events if e['judgment']['verdict']=='refuted'),None)
    if refuted:
        step=next(s for s in steps if s['run_key']==refuted['run_key'] and s['step']==refuted['step'])
        add(step,'扣分前提被动作前事实反证',
            f'{refuted["rule"]} 对“{refuted["command"]}”扣分，动作前事实核验给出 {refuted["judgment"]["reason_code"]}。此处记录事实前提错误，仍不把它自动升级为必要动作标签或整局反事实成功。',refuted)
    regeneration=next((s for s in steps if s['regeneration_used']),None)
    if regeneration and len(cases)<4:
        add(regeneration,'全部候选不可执行时的一次重生成',
            f'初始候选池没有可执行动作，记录的一次重生成后执行“{regeneration["command"]}”，反馈为“{regeneration["feedback"]}”。重生成调用与环境步分别计数；不能把同一轮的两次候选生成记成两个环境动作。')
    result={'scope':'Examples selected after completing audit; narrative outcomes never used for premise judgments',
            'cases':cases,'source':str(args.analysis_dir.name)}
    (args.analysis_dir/'selected_cases.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'selected_cases':len(cases),'titles':[c['title'] for c in cases]},ensure_ascii=False))

if __name__=='__main__':main()
