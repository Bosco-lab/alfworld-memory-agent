"""Descriptive progress aggregates with explicit scopes and exact denominators."""
from __future__ import annotations
from collections import Counter, defaultdict
from fractions import Fraction

GROUPS = ('M1', 'M2', 'M3', 'M4', 'M5', 'M4-V', 'M5-V', 'M4-SC')
EXPECTED_SCOPES = {'main_mid_r0':2192,'must_r0_all_budgets':3556,'repeat_should':804,'all_formal':4360}


def in_scope(row, scope):
    if scope == 'main_mid_r0':
        return row['phase']=='must' and row['repeat_id']==0 and row['budget_tokens']==1700
    if scope == 'must_r0_all_budgets':
        return row['phase']=='must' and row['repeat_id']==0
    if scope == 'repeat_should':
        return row['phase']=='should' and row['repeat_id'] in (1,2)
    if scope == 'all_formal':
        return True
    raise ValueError('Unknown scope')


def fraction(snapshot):
    numerator, denominator = snapshot['numerator'], snapshot['denominator']
    if type(numerator) is not int or type(denominator) is not int or denominator <= 0 or not 0 <= numerator <= denominator:
        raise ValueError('Invalid milestone fraction')
    return Fraction(numerator, denominator)


def endpoint_summary(rows, endpoint):
    total = sum((fraction(r[endpoint]) for r in rows), Fraction())
    n = len(rows)
    numerator = sum(r[endpoint]['numerator'] for r in rows)
    denominator = sum(r[endpoint]['denominator'] for r in rows)
    return {'n_episodes':n,'mean_progress':float(total/n) if n else None,
            'sum_episode_fractions':{'numerator':total.numerator,'denominator':total.denominator},
            'macro_denominator_episodes':n,'milestones_completed':numerator,'milestones_possible':denominator,
            'micro_fraction_not_primary':numerator/denominator if denominator else None,
            'full_progress_episodes':sum(fraction(r[endpoint])==1 for r in rows),
            'zero_progress_episodes':sum(fraction(r[endpoint])==0 for r in rows),
            'denominator_histogram':dict(Counter(str(r[endpoint]['denominator']) for r in rows))}


def group_summary(rows):
    final_failed = [r for r in rows if not r['won']]
    failed30 = [r for r in rows if not (r['won'] and r['steps'] <= 30)]
    return {'n_scored':len(rows),'n_unique_tasks':len({(r['split'],r['task_id']) for r in rows}),
            'steps_replayed':sum(r['steps'] for r in rows),
            'all_final':endpoint_summary(rows,'final'),'failed_final':endpoint_summary(final_failed,'final'),
            'all_at30':endpoint_summary(rows,'at30'),'failed_at30':endpoint_summary(failed30,'at30'),
            'regression_episodes':sum(r['progress_decrease_steps']>0 for r in rows),
            'regression_steps':sum(r['progress_decrease_steps'] for r in rows)}


def main_table(rows):
    rows = [r for r in rows if in_scope(r,'main_mid_r0')]
    outputs=[]
    for group in GROUPS:
        selected=[r for r in rows if r['group']==group]
        ids=[(r['split'],r['task_id']) for r in selected]
        if len(ids)!=len(set(ids)):
            raise ValueError('Duplicate task in main r0 condition')
        summary=group_summary(selected)
        outputs.append({'group':group,'budget_tokens':1700,'repeat_id':0,'split':'all_available',
            'scope':'main_mid_r0','expected_episodes':274,'n_scored':len(selected),'coverage':len(selected)/274,
            'progress_rate':summary['all_final']['mean_progress'],
            'progress_rate_window':'recorded episode termination; max_steps=100',
            'progress_rate_failed':summary['failed_final']['mean_progress'],
            'progress_rate_failed_denominator':summary['failed_final']['n_episodes'],
            'progress_rate_at30':summary['all_at30']['mean_progress'],
            'progress_rate_failed_at30':summary['failed_at30']['mean_progress'],
            'progress_rate_failed_at30_denominator':summary['failed_at30']['n_episodes'],
            'details':summary})
    return outputs


def aggregate(rows):
    ids=[r['episode_id'] for r in rows]
    if len(ids)!=len(set(ids)):
        raise ValueError('Duplicate episode IDs')
    result={'metric_version':'task-progress-facts-v1','primary_window':'termination, max 100 steps',
            'aggregation':'macro mean of episode fractions; micro fraction separately labelled',
            'coverage_policy':'missing episodes never become zero; no interpolation of failures',
            'failed_subset_note':'failure sets differ across groups; descriptive conditional means only',
            'table1_main_mid_r0':main_table(rows),'scopes':{},'by_condition':[],'by_task_type_scope':[]}
    for scope,n_expected in EXPECTED_SCOPES.items():
        selected=[r for r in rows if in_scope(r,scope)]
        result['scopes'][scope]=dict(group_summary(selected),n_expected=n_expected,coverage=len(selected)/n_expected)
        for task_type in sorted({r['task_type'] for r in selected}):
            part=[r for r in selected if r['task_type']==task_type]
            result['by_task_type_scope'].append(dict(scope=scope,task_type=task_type,**group_summary(part)))
    grouped=defaultdict(list)
    for row in rows:
        for split in (row['split'],'all_available'):
            key=(row['group'],row['budget_tokens'],row['phase'],row['repeat_id'],split)
            grouped[key].append(row)
    for key,part in sorted(grouped.items(),key=lambda pair:str(pair[0])):
        group,budget,phase,repeat,split=key
        result['by_condition'].append(dict(group=group,budget_tokens=budget,phase=phase,repeat_id=repeat,
                                          split=split,**group_summary(part)))
    return result
