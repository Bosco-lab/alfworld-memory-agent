from copy import deepcopy
import csv

import pytest

from eval.memory_tables import validate_metric, validate_pool, validate_assessment, check_csv


def metric(correct=2, evaluated=3, unknown=1):
    return dict(claims=evaluated+unknown,correct=correct,evaluated=evaluated,
                incorrect=evaluated-correct,unevaluated=unknown,rate=correct/evaluated if evaluated else None)


def test_unevaluated_claims_are_not_in_accuracy_denominator():
    value=metric();validate_metric(value)
    value['rate']=2/4
    with pytest.raises(ValueError,match='denominator'):validate_metric(value)


def test_zero_evaluated_remains_null_not_zero():
    value=metric(0,0,3);validate_metric(value);value['rate']=0
    with pytest.raises(ValueError,match='denominator'):validate_metric(value)


def test_history_error_rate_is_separate_from_correct_rate():
    value=metric();value['error_rate']=1/3;validate_metric(value)
    value['error_rate']=2/3
    with pytest.raises(ValueError,match='History'):validate_metric(value)


def test_csv_join_matches_identity_instead_of_position_and_rejects_duplicates(tmp_path):
    path=tmp_path/'metrics.csv'
    targets=[dict(condition_id='a',metric='x',rate=None),dict(condition_id='b',metric='x',rate=.5)]
    with path.open('w',newline='',encoding='utf8') as f:
        w=csv.DictWriter(f,fieldnames=targets[0]);w.writeheader()
        w.writerow(dict(condition_id='b',metric='x',rate=.5));w.writerow(dict(condition_id='a',metric='x',rate='null'))
    assert check_csv(path,targets)==2
    path.write_text('condition_id,metric,rate\na,x,null\na,x,null\n',encoding='utf8')
    with pytest.raises(ValueError,match='Duplicate'):check_csv(path,targets)


def test_pooled_views_require_same_budget_repeat_and_nonduplicated_splits():
    pool=dict(conditions=dict(group='M4',budget_tokens=1700,repeat_id=0,split='all_available'))
    original=[dict(conditions=dict(group='M4',budget_tokens=1700,repeat_id=0,split='valid_seen')),
              dict(conditions=dict(group='M4',budget_tokens=1700,repeat_id=1,split='valid_unseen'))]
    with pytest.raises(ValueError,match='matching'):validate_pool(pool,original)
    original[1]['conditions'].update(repeat_id=0,split='valid_seen')
    with pytest.raises(ValueError,match='matching'):validate_pool(pool,original)


def test_received_M3_aggregate_arithmetic_and_sensitivity_are_checked():
    from pathlib import Path
    import json
    path=Path(__file__).parents[1]/'reports/c_formal_20261208/m3_assessment_summary.json'
    value=json.loads(path.read_text(encoding='utf8'));validate_assessment(value)
    wrong=deepcopy(value);wrong['accuracy']=47/90
    with pytest.raises(ValueError,match='accuracy'):validate_assessment(wrong)
    wrong=deepcopy(value);wrong['sensitivity_without_initial_placeholders']['counts']['not_stated']-=1
    with pytest.raises(ValueError):validate_assessment(wrong)
