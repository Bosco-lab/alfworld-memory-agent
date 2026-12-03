"""Behavioral regressions for final R1-R5; fixtures are not empirical exposures."""
from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

from agent.memory_contract import TaskSpec, empty_memory
from agent.verifier import RULES, record_transition, score_action, select_action
from tests.test_memory_rules import goal, object_entry, search_entry


PLAIN = TaskSpec('pick_and_place_simple', 'mug', 'diningtable')
CLEAN = TaskSpec('pick_clean_then_place_in_recep', 'mug', 'diningtable')


def score(command, memory, *, task=PLAIN, history=(), allowed=None):
    return score_action(command, task, memory, history=history, verifier_version='verifier-v3',
                        admissible_commands=allowed if allowed is not None else [command, 'look'])


def transition(command, memory, step, feedback, allowed):
    return record_transition(command, memory, memory, step, feedback=feedback, admissible_after=allowed)


@pytest.mark.parametrize('command', ['take knife 1 from countertop 1', 'move mug 1 to cabinet 1'])
def test_r1_irrelevant_actions_still_penalized(command):
    assert 'R1' in score(command, empty_memory())['rules']


@pytest.mark.parametrize('command', ['take mug 1 from diningtable 1', 'move mug 2 to diningtable 2'])
def test_r1_two_object_binding_preserved(command):
    memory = empty_memory([goal('place', status='done', obj='mug 1', instance='diningtable 1')])
    task = TaskSpec('pick_two_obj_and_place', 'mug', 'diningtable')
    assert 'R1' in score(command, memory, task=task)['rules']


def test_r2_still_discourages_an_observed_empty_revisit():
    memory = empty_memory()
    memory['searched'] = [search_entry('cabinet 1', found=())]
    assert score('go to cabinet 1', memory)['rules'] == ['R2']


@pytest.mark.parametrize('held', ['mug 1', 'knife 1'])
def test_r2_allows_transport_and_freeing_hand(held):
    memory = empty_memory()
    memory['holding'] = held
    memory['searched'] = [search_entry('cabinet 1')]
    assert 'R2' not in score('go to cabinet 1', memory)['rules']


@pytest.mark.parametrize('destination', ['diningtable 1', 'sinkbasin 1'])
def test_r2_task_preparation_is_not_empty_search(destination):
    memory = empty_memory()
    memory['searched'] = [search_entry(destination)]
    assert 'R2' not in score('go to ' + destination, memory, task=CLEAN)['rules']


def test_r2_known_lamp_preparation_before_target_pickup():
    task = TaskSpec('look_at_obj_in_light', 'mug', lamp_type='desklamp')
    memory = empty_memory()
    memory['searched'] = [search_entry('desk 1', found=['desklamp 1'])]
    memory['objects']['desklamp 1'] = object_entry('desk 1')
    assert 'R2' not in score('go to desk 1', memory, task=task)['rules']


def test_r2_closed_colocated_neighbor_regression():
    memory = empty_memory()
    memory['searched'] = [search_entry('cabinet 1')]
    history = [transition('open cabinet 1', memory, 2, 'Cabinet 1 is empty.',
                          ['examine cabinet 1', 'open cabinet 2', 'examine cabinet 2', 'look'])]
    assert 'R2' not in score('go to cabinet 1', memory, history=history)['rules']
    memory['searched'].append(search_entry('cabinet 2'))
    assert 'R2' in score('go to cabinet 1', memory, history=history)['rules']


@pytest.mark.parametrize('verb,state,station', [('clean', 'clean', 'sinkbasin'),
                                               ('heat', 'hot', 'microwave'), ('cool', 'cool', 'fridge')])
def test_r3_processing_repetition_and_first_operation(verb, state, station):
    memory = empty_memory()
    memory['objects']['mug 1'] = object_entry(states=[state])
    cmd = f'{verb} mug 1 with {station} 1'
    assert 'R3' in score(cmd, memory)['rules']
    memory['objects']['mug 1']['states'] = []
    assert 'R3' not in score(cmd, memory)['rules']


@pytest.mark.parametrize('verb,state', [('heat', 'cool'), ('cool', 'hot')])
def test_r3_opposite_temperature_is_not_redundant(verb, state):
    memory = empty_memory()
    memory['objects']['mug 1'] = object_entry(states=[state])
    assert 'R3' not in score(f'{verb} mug 1 with microwave 1', memory)['rules']


def test_r4_different_information_requests_are_allowed():
    memory = empty_memory()
    allowed = ['look', 'inventory']
    history = [transition('look', memory, 1, 'You see a room.', allowed)]
    assert 'R4' not in score('inventory', memory, history=history, allowed=allowed)['rules']
    assert 'R4' in score('look', memory, history=history, allowed=allowed)['rules']


def test_r4_repeat_inventory_without_progress_is_penalized():
    memory = empty_memory()
    allowed = ['look', 'inventory']
    history = [transition('inventory', memory, 1, 'You are carrying nothing.', allowed)]
    assert 'R4' in score('inventory', memory, history=history, allowed=allowed)['rules']


def test_r4_changed_access_allows_reinspection():
    memory = empty_memory()
    history = [transition('look', memory, 1, 'You see a room.', ['look'])]
    assert 'R4' not in score('look', memory, history=history, allowed=['look', 'open cabinet 1'])['rules']


def test_r4_stale_open_memory_allows_reinspection():
    memory = empty_memory()
    memory['searched'] = [search_entry('cabinet 1', opened=True)]
    allowed = ['look', 'examine cabinet 1', 'open cabinet 1']
    history = [transition('examine cabinet 1', memory, 1, 'The cabinet 1 is closed.', allowed)]
    assert 'R4' not in score('examine cabinet 1', memory, history=history, allowed=allowed)['rules']


def test_r4_return_to_unsearched_closed_drawer_is_allowed():
    memory = empty_memory()
    memory['searched'] = [search_entry('drawer 2', observed=False, opened=False)]
    allowed = ['look', 'examine drawer 2', 'open drawer 2']
    history = [transition('go to drawer 2', memory, i, 'The drawer 2 is closed.', allowed) for i in (1, 3)]
    assert 'R4' not in score('go to drawer 2', memory, history=history)['rules']


def test_r4_three_identical_empty_visits_are_still_a_loop():
    memory = empty_memory()
    memory['searched'] = [search_entry('cabinet 1')]
    allowed = ['look', 'examine cabinet 1', 'close cabinet 1']
    history = [transition('go to cabinet 1', memory, i, 'You see nothing.', allowed) for i in (1, 3)]
    assert 'R4' in score('go to cabinet 1', memory, history=history)['rules']


def test_r4_successful_physical_action_breaks_a_stale_memory_loop():
    memory = empty_memory()
    allowed = ['look', 'inventory']
    history = [transition('inventory', memory, 1, 'You are carrying nothing.', allowed),
               transition('open cabinet 1', memory, 2, 'You open the cabinet 1.', allowed)]
    assert 'R4' not in score('inventory', memory, history=history, allowed=allowed)['rules']


def test_r4_missing_public_feedback_is_not_proof_of_stagnation():
    memory = empty_memory()
    history = [record_transition('look', memory, memory, 1)]
    assert 'R4' not in score('look', memory, history=history)['rules']


def test_r5_navigation_allowed_but_actual_premature_placement_penalized():
    memory = empty_memory([goal('clean')])
    memory['holding'] = 'mug 1'
    memory['objects']['mug 1'] = object_entry()
    assert 'R5' not in score('go to diningtable 1', memory, task=CLEAN)['rules']
    assert 'R5' in score('move mug 1 to diningtable 1', memory, task=CLEAN)['rules']
    memory['objects']['mug 1']['states'] = ['clean']
    assert 'R5' not in score('move mug 1 to diningtable 1', memory, task=CLEAN)['rules']


def test_v3_soft_penalty_does_not_veto_the_only_executable_candidate():
    cmd = 'take knife 1 from countertop 1'
    result = select_action([cmd, 'not a command'], [cmd, 'look'], PLAIN, empty_memory(), verifier_version='verifier-v3')
    assert result['command'] == cmd
    assert result['scored_candidates'][0]['rules'] == ['R1']
    assert result['schema_version'] == 'verifier-v3'


def test_v3_bounded_regeneration_and_fallback_remain_executable():
    for attempt, status in [(0, 'needs_regeneration'), (1, 'fallback')]:
        result = select_action(['wrong'], ['look'], PLAIN, empty_memory(), verifier_version='verifier-v3',
                               regeneration_attempt=attempt)
        assert result['status'] == status
        assert result['command'] == ('look' if attempt else None)


def test_version_and_public_input_validation():
    with pytest.raises(ValueError, match='admissible_commands'):
        score_action('look', PLAIN, empty_memory(), verifier_version='verifier-v3')
    with pytest.raises(ValueError, match='version'):
        select_action(['look'], ['look'], PLAIN, empty_memory(), verifier_version='typo')


def test_v3_audit_can_reproduce_new_log_scores():
    from scripts.audit_verifier_logs import audit_episode
    from tests.test_verifier_audit import episode_fixture
    rows, facts, report = episode_fixture()
    row = rows[0]
    row['decision']['verifier_version'] = 'verifier-v3'
    row['decision']['selection_rounds'] = [select_action(
        row['admissible_commands_before'], row['admissible_commands_before'],
        TaskSpec(**row['task_spec']), row['memory_before'], verifier_version='verifier-v3')]
    events, _, sensitivity = audit_episode(rows, facts, report, 'fixture')
    assert len(events) == 1 and events[0]['rule'] == 'R1'
    assert sensitivity[0]['selected'] == row['command']


def test_audit_rejects_tampered_interval_metadata():
    from scripts.audit_verifier_logs import audit_episode
    from tests.test_verifier_audit import episode_fixture
    rows, facts, report = episode_fixture()
    penalty = rows[0]['decision']['selection_rounds'][0]['scored_candidates'][0]['penalties'][0]
    penalty['interval_start'] = 999
    with pytest.raises(ValueError, match='interval'):
        audit_episode(rows, facts, report, 'fixture')


def test_v3_premise_audit_does_not_accept_repeat_pattern_alone():
    from analysis.verifier_audit import audit_penalty
    from tests.test_verifier_audit import INITIAL, row, truth
    memory = empty_memory()
    allowed = ['open cabinet 1', 'look']
    command = 'open cabinet 1'
    history = [transition(command, memory, 1, 'Nothing happens.', allowed)]
    penalty = next(p for p in score(command, memory, history=history, allowed=allowed)['penalties'] if p['rule'] == 'R4')
    before, after = truth(), truth()
    after['opened_receptacles'] = ['cabinet 1']
    # Independently replayed facts contradict the claimed no-effect transition.
    result = audit_penalty(penalty, command, PLAIN, memory, [row(1, command, before, after)], after, INITIAL)
    assert result['verdict'] == 'refuted'


def test_profile_detects_source_drift_before_client_creation(tmp_path):
    from hashlib import sha256
    from agent.verifier_profile import REQUIRED_SOURCES, load_verifier_profile
    for name in REQUIRED_SOURCES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# frozen fixture\n', encoding='utf-8')
    profile = {'schema_version': 'verifier-freeze-v1', 'verifier_version': 'verifier-v3',
               'enabled_rules': list(RULES), 'rule_weights': {r: 1 for r in RULES}, 'max_steps': 100,
               'source_sha256': {name: sha256((tmp_path / name).read_bytes()).hexdigest() for name in REQUIRED_SOURCES}}
    path = tmp_path / 'profile.json'
    path.write_text(json.dumps(profile), encoding='utf-8')
    assert load_verifier_profile(path, tmp_path)[0]['verifier_version'] == 'verifier-v3'
    (tmp_path / 'agent/verifier.py').write_text('# changed\n', encoding='utf-8')
    with pytest.raises(ValueError, match='hash mismatch'):
        load_verifier_profile(path, tmp_path)


def test_final_profile_cli_check_is_offline_and_version_isolated(monkeypatch, capsys):
    import sys
    from scripts import run_cd_experiment as entry
    root = Path(__file__).resolve().parents[1]
    def forbidden(*args, **kwargs):
        raise AssertionError('Check must never construct an API client')
    monkeypatch.setattr(entry, 'LLMClient', forbidden)
    command = ['run_cd_experiment.py', '--config', str(root / 'configs/cd_main8_pilot_s100.yaml'),
               '--verifier-profile', str(root / 'configs/verifier_final_v3_r2.json'), '--check']
    monkeypatch.setattr(sys, 'argv', command)
    assert entry.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result['verifier_version'] == 'verifier-v3'
    assert result['enabled_rules'] == list(RULES) and result['max_steps'] == [100]
    assert result['api_requests'] == 0 and len(result['verifier_profile_sha256']) == 64
    assert result['output_dir'].endswith('-verifier-v3-freeze-r2')
    assert all(cid.endswith('-verifier-v3-freeze-r2') for cid in result['config_ids'])
    for extra in (['--verifier-version', 'verifier-v1'], ['--filter-only']):
        monkeypatch.setattr(sys, 'argv', command + extra)
        with pytest.raises(SystemExit) as exc:
            entry.main()
        assert exc.value.code == 2


@pytest.mark.parametrize('group,k', [('M4-V', 3), ('M5-V', 3), ('M4-SC+V', 1)])
def test_v3_full_episode_in_real_environment_with_fixture_transport(group, k):
    data = os.environ.get('ALFWORLD_DATA')
    if not data:
        pytest.skip('ALFWORLD_DATA not configured')
    from agent.context import get_counter
    from agent.env import AlfworldSlotEnv
    from agent.experiment import make_episode_runner
    from agent.loop import EpisodeConfig
    from tests.test_cd_integration import PurposeFixture
    root = Path(__file__).resolve().parents[1]
    source = [json.loads(s) for s in (root / 'logs/samples/handcoded_sample.jsonl').read_text().splitlines()]
    client = PurposeFixture(source)
    run = make_episode_runner(counter=get_counter(), verifier_version='verifier-v3')
    with AlfworldSlotEnv() as env:
        result = run(env, client, Path(data) / source[0]['gamefile'],
                     EpisodeConfig(group, k=k, budget_tokens=300, max_steps=15), data_dir=data)
    assert result.summary['won'] and len(result.rows) == 11
    assert result.summary['verifier_version'] == 'verifier-v3'
    assert result.summary['enabled_rules'] == list(RULES)
    assert all(row['decision']['verifier_version'] == 'verifier-v3' for row in result.rows)
    assert all(row['command'] in row['admissible_commands_before'] for row in result.rows)
    # Fixture results verify wiring only. They are not success-rate observations.
    assert all(call.get('fixture') for row in result.rows for call in row['llm_calls'])
