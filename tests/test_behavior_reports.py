from copy import deepcopy

import pytest

from eval.behavior_reports import paired_diagnostics


def fixture():
    summary=[];episodes=[]
    for group,budget in [('M2',None),('M4',None),('M2',376),('M4',376),
                         ('M3',1700),('M4',1700),('M5',1700),('M4-V',1700),('M4-SC',1700)]:
        key=f'{group}:{budget}'
        won=group!='M4';steps=40 if group=='M2' else 100
        summary.append(dict(run_key=key,config_id=key,group=group,budget_tokens=budget,
            split='valid_seen',task_id='fixture',repeat_id=0,task_type='pick_and_place_simple',
            status='completed',won=won,steps=steps))
        counts={k:0 for k in ('loops','repeated_search','invalid_actions','format_error_steps','truncated_steps',
            'memory_update_failed_steps','summary_failed_steps','verifier_changed_steps','SC_changed_steps')}
        counts.update(loops=2,steps=steps)
        episodes.append(dict(run_key=key,won=won,failed=not won,counts=counts))
    return summary,episodes


def test_discordant_cohort_uses_full_trace_symptoms_and_reports_late_winners():
    s,e=fixture();result=paired_diagnostics(s,e)
    # M2 succeeds after 30, so P1a is discordant at 100, not at 30.
    assert not [r for r in result['rows'] if r['comparison']=='P1a' and r['cohort_endpoint']=='SR@30']
    row=next(r for r in result['rows'] if r['comparison']=='P1a' and r['group']=='M4')
    assert row['signed_task_contrast']==-1
    assert row['full_trace_symptom_counts']['loops_observed']==1
    assert row['failed_at_SR100']==1
    # SC succeeds early and M4-V late. Count M4-V's observed full-trace symptoms,
    # although it eventually won and so has no final-failure-only tags.
    e[-1]['counts']['steps']=20;s[-1]['steps']=20
    result=paired_diagnostics(s,e)
    row=next(r for r in result['rows'] if r['comparison']=='P5' and r['cohort_endpoint']=='SR@30' and r['group']=='M4-V')
    assert row['failed_at_endpoint']==1 and row['succeeded_after_endpoint']==1
    assert row['failed_at_SR100']==0 and row['full_trace_symptom_counts']['loops_observed']==1


def test_P1b_preserves_four_arm_contrast_instead_of_inventing_a_binary_pair():
    s,e=fixture()
    # Tight M4 wins; wide M4 fails. Both M2 arms win at SR100.
    s[3]['won']=True;e[3]['won']=True;e[3]['failed']=False
    result=paired_diagnostics(s,e)
    rows=[r for r in result['rows'] if r['comparison']=='P1b' and r['cohort_endpoint']=='SR@100']
    assert len(rows)==4 and {r['signed_task_contrast'] for r in rows}=={1}
    assert sum(r['contrast_coefficient'] for r in rows)==0


def test_partial_duplicate_or_wrong_outcome_labels_are_rejected():
    s,e=fixture()
    with pytest.raises(ValueError,match='Complete'):paired_diagnostics(s,e[:-1])
    duplicate=deepcopy(e);duplicate[-1]=deepcopy(duplicate[0])
    with pytest.raises(ValueError,match='unique'):paired_diagnostics(s,duplicate)
    wrong=deepcopy(e);wrong[0]['won']=False
    with pytest.raises(ValueError,match='outcomes'):paired_diagnostics(s,wrong)
    with pytest.raises(ValueError,match='paired task set'):paired_diagnostics(s[:-1],e[:-1])
