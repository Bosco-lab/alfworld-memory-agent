"""Exact replay must reject disagreement before any behavior score is trusted."""
from copy import deepcopy
import json

import pytest

from eval.behavior_runner import replay_behavior,reusable_v1,reusable_v2,LEGACY_CODE_HASH,V2_CODE_HASH


class ReplayEnv:
    def __init__(self, *, corrupt=None):
        self.corrupt=corrupt

    def reset_task(self, gamefile):
        return dict(feedback='Initial observation.', admissible_commands=['look'],
                    truth={'held_objects': []}, done=False)

    def step(self, command):
        state=dict(feedback='Final observation.', admissible_commands=[], won=True,
                   done=True, is_invalid_action=False, command=command,
                   truth={'held_objects': ['mug 1']})
        if self.corrupt:
            state[self.corrupt] = 'wrong' if isinstance(state[self.corrupt],str) else None
        return state


def row():
    return dict(run_key='fixture', step=1, command='look', observation='Initial observation.',
                admissible_commands_before=['look'], feedback='Final observation.',
                admissible_commands=[], won=True, done=True, is_invalid_action=False)


def test_replay_preserves_before_and_after_truth_without_mutating_source():
    source=row(); original=deepcopy(source)
    records=replay_behavior([source],ReplayEnv(),'fixture-game')
    assert source==original
    assert records[1]['truth_before']['held_objects']==[]
    assert records[1]['truth_after']['held_objects']==['mug 1']
    assert records[1]['matches_log'] is True


@pytest.mark.parametrize('field', ['feedback','admissible_commands','won','done',
                                  'is_invalid_action','command'])
def test_each_post_action_field_must_match(field):
    with pytest.raises(AssertionError):
        replay_behavior([row()],ReplayEnv(corrupt=field),'fixture-game')


@pytest.mark.parametrize('field', ['observation','admissible_commands_before'])
def test_pre_action_observation_and_action_space_must_match(field):
    source=row(); source[field]='wrong'
    with pytest.raises(AssertionError):
        replay_behavior([source],ReplayEnv(),'fixture-game')


def test_verified_legacy_cache_retains_its_original_producer(tmp_path):
    path=tmp_path/'episode.json'
    value=dict(source_sha256='source',game_sha256='game',run_key='fixture',
               code_hash=LEGACY_CODE_HASH,schema_version='e-behavior-v1',replay_matched=True)
    path.write_text(json.dumps(value))
    source=row();source.update(is_format_error=False)
    result=reusable_v1(path,[source],'source','game','fixture')
    assert result['replay_producer_code_hash']==LEGACY_CODE_HASH
    assert result['schema_version']=='e-behavior-v2' and result['v1_exact_replay_reused']
    assert json.loads(path.read_text())==value
    for command in ('examine desk 1','examine cabinet 1'):
        source['command']=command
        assert reusable_v1(path,[source],'source','game','fixture') is None


def test_legacy_cache_with_changed_input_or_producer_is_rejected(tmp_path):
    path=tmp_path/'episode.json';source=row();source['is_format_error']=False
    value=dict(source_sha256='source',game_sha256='game',run_key='fixture',
               code_hash=LEGACY_CODE_HASH,schema_version='e-behavior-v1',replay_matched=True)
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='provenance'):reusable_v1(path,[source],'different','game','fixture')
    value['code_hash']='different';path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='provenance'):reusable_v1(path,[source],'source','game','fixture')


def test_previous_v2_result_preserves_actual_replay_producer(tmp_path):
    path=tmp_path/'episode.json'
    value=dict(source_sha256='source',game_sha256='game',run_key='fixture',code_hash=V2_CODE_HASH,
               schema_version='e-behavior-v2',replay_matched=True,replay_producer_code_hash=LEGACY_CODE_HASH)
    path.write_text(json.dumps(value))
    result=reusable_v2(path,'source','game','fixture')
    assert result['replay_producer_code_hash']==LEGACY_CODE_HASH
    assert result['metrics_reused_from_code_hash']==V2_CODE_HASH and result['previous_v2_result_reused']
    assert json.loads(path.read_text())==value


def test_previous_v2_cache_rejects_changed_source_or_producer(tmp_path):
    path=tmp_path/'episode.json'
    value=dict(source_sha256='source',game_sha256='game',run_key='fixture',code_hash=V2_CODE_HASH,
               schema_version='e-behavior-v2',replay_matched=True,replay_producer_code_hash=V2_CODE_HASH)
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='provenance'):reusable_v2(path,'different','game','fixture')
    value['code_hash']='unverified';path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='provenance'):reusable_v2(path,'source','game','fixture')
