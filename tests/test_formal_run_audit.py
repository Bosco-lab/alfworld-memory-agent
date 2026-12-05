from copy import deepcopy

import pytest

from eval.formal_run_audit import audit_formal, canonical_metadata
from tests.test_e_handoff_audit import config_row


def metadata():
    job = dict(config_id='M2-wide', group='M2', split='train', task_file='tasks.txt',
               phase='must', repeat_ids=[0], repeats=1, thought=True, k=1,
               max_steps=50, budget_tokens=None, temperature=0)
    return dict(prompt_version='p3', llm_metadata=dict(model='qwen-snapshot'),
                config=dict(jobs=[job, dict(job, phase='should', repeat_ids=[1, 2], repeats=2)]))


def test_equivalent_repeat_jobs_supply_missing_conditions_without_mutating_input():
    meta = metadata(); original = deepcopy(meta)
    row = config_row(repeat_id=2)
    for field in ('thought', 'k', 'max_steps'):
        row.pop(field)
    report = audit_formal([row], meta)
    assert report['configuration_complete']
    assert report['accepted_repeat_jobs'][0]['repeat_ids'] == [0, 1, 2]
    assert meta == original


@pytest.mark.parametrize('field,value', [('max_steps', 100), ('thought', False), ('k', 3),
    ('budget_tokens', 1700), ('task_file', 'other.txt'), ('split', 'valid_seen'),
    ('group', 'M4'), ('enabled_rules', ['R1']), ('temperature', .7)])
def test_scheduling_compatibility_never_hides_changed_conditions(field, value):
    meta = metadata(); meta['config']['jobs'][1][field] = value
    with pytest.raises(ValueError, match='Conflicting conditions'):
        canonical_metadata(meta)


@pytest.mark.parametrize('values', [[0, 1], [1, 1], [True], [], [-1]])
def test_ambiguous_or_malformed_repeats_are_rejected(values):
    meta = metadata(); meta['config']['jobs'][1]['repeat_ids'] = values
    with pytest.raises(ValueError):
        canonical_metadata(meta)


def test_original_schedule_is_not_collapsed_in_caller():
    meta = metadata(); view, accepted = canonical_metadata(meta)
    assert len(meta['config']['jobs']) == 2 and len(view['config']['jobs']) == 1
    assert len(accepted) == 1
