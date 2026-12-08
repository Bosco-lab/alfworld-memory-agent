from copy import deepcopy

import pytest

from eval.progress_tables import add_progress, validate_provenance, VERSION, METRIC, SCOPES


def fixture():
    def endpoint(n, mean, wins):
        return dict(n_episodes=n, mean_progress=mean, full_progress_episodes=wins)
    condition = dict(group='M4', budget_tokens=1700, repeat_id=0, split='all_available',
                     phase='must', n_scored=4, n_unique_tasks=4,
                     all_final=endpoint(4, .875, 3), failed_final=endpoint(1, .5, 0),
                     all_at30=endpoint(4, .625, 2), failed_at30=endpoint(2, .25, 0))
    progress = dict(schema_version=VERSION, metric_version=METRIC, acceptance_status='passed',
                    metric_is_post_hoc=True, episodes=4360, steps=132344,
                    summary_sha256='correct', model_api_requests=0,
                    scopes={k:dict(n_scored=n, coverage=1) for k,n in SCOPES.items()},
                    conditions=[condition])
    row = dict(group='M4', budget_tokens=1700, split='all_available', n_tasks=4,
               wins100=3, wins30=2, repeat_search=7, loop_count=5, SR30=.5,
               progress_rate=None, progress_status='pending_D_progress_result')
    return row, progress


def test_join_preserves_behavior_and_primary_results_and_distinguishes_windows():
    row, progress = fixture(); before = deepcopy(row)
    result = add_progress([row], progress)[0]
    assert row == before
    assert result['SR30'] == .5 and result['repeat_search'] == 7 and result['loop_count'] == 5
    assert result['progress_rate'] == .875 and result['progress_rate_at30'] == .625
    assert result['progress_rate_failed'] == .5 and result['progress_rate_failed_denominator'] == 1
    assert result['progress_rate_failed_at30_denominator'] == 2
    assert result['progress_metric_post_hoc'] is True and result['progress_coverage'] == 1


def test_uses_macro_mean_and_never_micro_fraction():
    row, progress = fixture()
    progress['conditions'][0]['all_final']['micro_fraction_not_primary'] = .999
    assert add_progress([row], progress)[0]['progress_rate'] == .875


@pytest.mark.parametrize('field,value', [('budget_tokens',376),('repeat_id',1),
                                        ('split','valid_seen'),('phase','should')])
def test_incompatible_condition_never_fills_main(field,value):
    row, progress = fixture(); progress['conditions'][0][field] = value
    with pytest.raises(ValueError,match='Missing'):add_progress([row], progress)


def test_duplicate_and_partial_conditions_are_rejected():
    row, progress = fixture(); progress['conditions'].append(deepcopy(progress['conditions'][0]))
    with pytest.raises(ValueError,match='duplicate'):add_progress([row], progress)
    progress['conditions'].pop();progress['conditions'][0]['n_scored'] = 3
    with pytest.raises(ValueError,match='denominator'):add_progress([row], progress)


def test_failed_subset_counts_and_success_counts_must_match_native():
    row, progress = fixture();progress['conditions'][0]['failed_final']['n_episodes'] = 2
    with pytest.raises(ValueError,match='denominator'):add_progress([row], progress)
    row, progress = fixture();progress['conditions'][0]['all_at30']['full_progress_episodes'] = 3
    with pytest.raises(ValueError,match='success counts'):add_progress([row], progress)


@pytest.mark.parametrize('value', [100, float('nan'), float('inf'), None])
def test_invalid_ratio_or_unknown_is_not_silently_filled(value):
    row, progress = fixture();progress['conditions'][0]['all_final']['mean_progress'] = value
    with pytest.raises(ValueError,match='mean'):add_progress([row], progress)


def test_no_failure_subset_stays_null_with_zero_denominator():
    row, progress = fixture(); row['wins100'] = 4
    progress['conditions'][0]['all_final'].update(full_progress_episodes=4,mean_progress=1)
    progress['conditions'][0]['failed_final'].update(n_episodes=0,mean_progress=None)
    result = add_progress([row], progress)[0]
    assert result['progress_rate_failed'] is None and result['progress_rate_failed_denominator'] == 0


def test_provenance_requires_complete_coverage_and_exact_source_hash():
    _, progress = fixture();validate_provenance(progress, 'correct')
    with pytest.raises(ValueError,match='hash'):validate_provenance(progress, 'wrong')
    progress['scopes']['main_mid_r0']['coverage'] = .9
    with pytest.raises(ValueError,match='coverage'):validate_provenance(progress, 'correct')


def test_post_hoc_label_and_unique_condition_keys_required():
    _, progress = fixture();progress['metric_is_post_hoc'] = False
    with pytest.raises(ValueError,match='post-hoc'):validate_provenance(progress, 'correct')
    progress['metric_is_post_hoc'] = True;progress['conditions'] *= 2
    with pytest.raises(ValueError,match='Duplicate'):validate_provenance(progress, 'correct')
