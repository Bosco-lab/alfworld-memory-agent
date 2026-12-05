from copy import deepcopy

import pytest

from eval.behavior_tables import add_behavior,validate_provenance


def test_pooling_uses_episode_weights_and_excludes_stability_repeats():
    groups=[dict(group='M2',budget_tokens=1700,split='valid_seen',repeat_id=0,episodes=2,repeated_search=4,loops=2),
            dict(group='M2',budget_tokens=1700,split='valid_unseen',repeat_id=0,episodes=1,repeated_search=2,loops=0),
            dict(group='M2',budget_tokens=1700,split='valid_unseen',repeat_id=1,episodes=99,repeated_search=999,loops=999)]
    descriptor=dict(group='M2',budget_tokens=1700,split='all_available',n_tasks=3)
    original=deepcopy(descriptor)
    row=add_behavior([descriptor],dict(groups=groups))[0]
    assert row['repeat_search']==2 and row['loop_count']==2/3
    assert row['progress_rate'] is None and row['progress_status']=='pending_D_progress_result'
    assert descriptor==original
    descriptor['n_tasks']=4
    with pytest.raises(ValueError,match='denominator'):add_behavior([descriptor],dict(groups=groups))


def test_behavior_from_another_summary_or_partial_replay_is_rejected():
    good=dict(schema_version='e-behavior-v2',episodes=4360,exact_replay_episodes=4360,
              groups=[dict(episodes=4360)],input_receipt=dict(summary_sha256='a'))
    validate_provenance(good,'a')
    with pytest.raises(ValueError,match='hash'):validate_provenance(good,'b')
    good['exact_replay_episodes']=4359
    with pytest.raises(ValueError,match='coverage'):validate_provenance(good,'a')
