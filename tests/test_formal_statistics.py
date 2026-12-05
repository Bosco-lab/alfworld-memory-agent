from itertools import product

import numpy as np
import pytest

from eval.formal_statistics import sign_flip_exact, stratified_draws, success, comparisons, stability, wilson95, index_rows


@pytest.mark.parametrize('values', [[0, 0], [1, 1], [2, 1, -1, 0], [-2, -2, 1, -1], [1, -1, 1]])
def test_exact_sign_flip_matches_enumeration(values):
    draws = [abs(sum(v*s for v, s in zip(values, signs))) for signs in product((-1, 1), repeat=len(values))]
    assert sign_flip_exact(values) == sum(x >= abs(sum(values)) for x in draws) / len(draws)


def test_stratification_preserves_sizes_and_joint_pairing():
    # Constants inside strata must remain exactly fixed, even across resamples.
    values = np.array([[0, 0], [0, 0], [3, -3]])
    draws = stratified_draws(values, ['a', 'a', 'b'], resamples=100)
    np.testing.assert_allclose(draws, np.tile([1, -1], (100, 1)))


def test_endpoint_boundary_and_late_success():
    assert success(dict(won=True, steps=30), 30) == 1
    assert success(dict(won=True, steps=31), 30) == 0
    assert success(dict(won=False, steps=10), 30) == 0


def test_wilson_interval_boundaries_and_known_value():
    assert wilson95(0, 100)[0] == 0
    assert wilson95(100, 100)[1] == 1
    np.testing.assert_allclose(wilson95(50, 100), [.4038315303659956, .5961684696340044])


def test_missing_primary_arm_is_rejected():
    from collections import defaultdict
    with pytest.raises(ValueError, match='Unpaired'):
        comparisons(defaultdict(dict), {}, 30, resamples=100)


def test_six_primary_contrasts_keep_direction_pairing_and_repeat_zero():
    conditions=[('M2',None),('M4',None),('M2',376),('M4',376),
                ('M3',1700),('M4',1700),('M5',1700),('M4-V',1700),('M4-SC',1700)]
    rows=[]
    for group,budget in conditions:
        for split in ('valid_seen','valid_unseen'):
            for rep in (0,1):
                rows.append(dict(group=group,budget_tokens=budget,repeat_id=rep,split=split,
                    task_id='same-id-in-both-splits',task_type='t',status='completed',steps=10,
                    won=(group=='M4') if rep==0 else (group!='M4')))
    arms,types=index_rows(rows)
    report=comparisons(arms,types,30,resamples=100)
    assert [x['comparison'] for x in report['comparisons']]==['P1a','P1b','P2','P3','P4','P5']
    assert [x['difference'] for x in report['comparisons']]==[1,0,-1,1,-1,0]
    assert all(x['n_tasks']==2 for x in report['comparisons'])
    assert report['comparisons'][0]['gains']==2 and report['comparisons'][0]['losses']==0
    assert report['comparisons'][0]['p_raw']==.5
    assert report['comparisons'][0]['p_holm']==1
    with pytest.raises(ValueError,match='Duplicate'):
        index_rows(rows+[rows[0]])


def test_stability_does_not_mix_pass_power_and_pass_at():
    from collections import defaultdict
    arms = defaultdict(dict)
    outcomes = [[1, 1, 1], [1, 0, 0], [0, 0, 0]]
    for g in ('M2', 'M4', 'M4-V'):
        for rep in range(3):
            for i, values in enumerate(outcomes):
                arms[g, 1700, rep]['valid_unseen', str(i)] = dict(won=bool(values[rep]), steps=3)
    result = stability(arms, {}, 100)[0]
    assert result['pass_power_3'] == 1/3 and result['pass_at_3'] == 2/3
    assert [p['flips'] for p in result['pairwise_flips']] == [1, 1, 0]
    arms['M2', 1700, 2].pop(('valid_unseen', '2'))
    with pytest.raises(ValueError, match='Three fully paired'):
        stability(arms, {}, 100)
