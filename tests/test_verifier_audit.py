from copy import deepcopy
import pytest
from agent.memory_contract import TaskSpec, empty_memory
from agent.verifier import record_transition
from analysis.verifier_audit import audit_penalty, physical_state, rescore_pool, summarize


TASK = TaskSpec('pick_clean_then_place_in_recep', 'spoon', 'countertop')
INITIAL = {'feedback': 'You see a cabinet 1, a countertop 1, and a sinkbasin 1.'}


def truth():
    return {'held_objects': [], 'object_locations': {}, 'opened_receptacles': [],
            'clean_objects': [], 'hot_objects': [], 'cool_objects': [], 'toggled_objects': [],
            'at_receptacles': [], 'agent_locations': {}}


def row(step, command, before=None, after=None, feedback='Nothing happens.'):
    return {'step': step, 'command': command, 'truth_before': before or truth(),
            'truth_after': after or truth(), 'is_invalid_action': False, 'feedback': feedback}


def check(rule, command, *, memory=None, history=(), actual=None, evidence=(), task=TASK):
    return audit_penalty({'rule': rule, 'evidence': evidence}, command, task,
                         memory if memory is not None else empty_memory(), history,
                         actual if actual is not None else truth(), INITIAL)


def test_unrelated_object_is_supported_but_not_a_necessity_oracle():
    r = check('R1', 'take mug 1 from cabinet 1')
    assert r['verdict'] == 'supported' and r['necessary_action'] is None


def test_wrong_destination_is_not_relabelled_as_an_invalid_action():
    assert check('R1', 'move spoon 1 to sinkbasin 1')['reason_code'] == 'wrong_final_destination_type'


def search_memory():
    m = empty_memory()
    m['searched'] = [{'location': 'cabinet 1', 'step': 1, 'observed_inside': True,
                      'opened': True, 'found': [], 'last_placed_step': None}]
    return m


def test_R2_actual_target_refutes_false_empty_memory():
    t = truth(); t['object_locations']['spoon 1'] = ['cabinet 1']
    assert check('R2', 'go to cabinet 1', memory=search_memory(), actual=t)['verdict'] == 'refuted'


def test_R2_closed_arrival_does_not_prove_search():
    history = [row(1, 'go to cabinet 1', feedback='You arrive at cabinet 1. The cabinet 1 is closed.')]
    assert check('R2', 'go to cabinet 1', memory=search_memory(), history=history)['verdict'] == 'undetermined'


def test_R2_requires_actual_full_observation_and_no_later_placement():
    history = [row(1, 'open cabinet 1', feedback='You open the cabinet 1. The cabinet 1 is open. In it, you see nothing.')]
    assert check('R2', 'go to cabinet 1', memory=search_memory(), history=history)['verdict'] == 'supported'
    history.append(row(2, 'move mug 1 to cabinet 1'))
    assert check('R2', 'go to cabinet 1', memory=search_memory(), history=history)['reason_code'] == 'placement_after_recorded_search'


def test_R2_goal_in_original_observation_is_not_empty_search():
    history = [row(1, 'open cabinet 1', feedback='You open the cabinet 1. In it, you see a spoon 1.')]
    assert check('R2', 'go to cabinet 1', memory=search_memory(), history=history)['verdict'] == 'refuted'


@pytest.mark.parametrize('rule,command,key', [('R3', 'clean spoon 1 with sinkbasin 1', 'clean_objects'),
                                            ('R3', 'heat spoon 1 with microwave 1', 'hot_objects'),
                                            ('R3', 'cool spoon 1 with fridge 1', 'cool_objects')])
def test_R3_truth_not_memory_or_subgoal_done(rule, command, key):
    actual = truth()
    assert check(rule, command, actual=actual)['verdict'] == 'refuted'
    actual[key] = ['spoon 1']
    assert check(rule, command, actual=actual)['verdict'] == 'supported'


def test_R4_detects_real_open_close_progress_even_if_memory_is_frozen():
    m = empty_memory()
    opened = truth(); opened['opened_receptacles'] = ['cabinet 1']
    history = [row(1, 'close cabinet 1', opened, truth()), row(2, 'open cabinet 1', truth(), opened)]
    evidence = [{'path': '/history', 'value': [record_transition(r['command'], m, m, r['step']) for r in history]}]
    snapshot = deepcopy(m)
    answer = check('R4', 'close cabinet 1', memory=m, history=history, actual=opened, evidence=evidence)
    assert answer['verdict'] == 'refuted' and answer['evidence']['changed_steps'] == [1, 2]
    assert m == snapshot


def test_R4_navigation_alone_is_not_physical_progress():
    a, b = truth(), truth()
    b['at_receptacles'] = ['cabinet 1']; b['agent_locations'] = {'agent': ['location1']}
    assert physical_state(a) == physical_state(b)


def test_R4_pattern_match_does_not_claim_action_is_unnecessary():
    out = check('R4', 'inventory', history=[row(1, 'look')])
    assert out['verdict'] == 'supported' and out['necessary_action'] is None


def test_R5_requires_the_real_held_object_and_its_real_state():
    m = empty_memory(); m['holding'] = 'spoon 1'
    actual = truth()
    assert check('R5', 'go to countertop 1', memory=m, actual=actual)['verdict'] == 'refuted'
    actual['held_objects'] = ['spoon 1']
    assert check('R5', 'go to countertop 1', memory=m, actual=actual)['verdict'] == 'supported'
    actual['clean_objects'] = ['spoon 1']
    assert check('R5', 'go to countertop 1', memory=m, actual=actual)['verdict'] == 'refuted'


def test_uncovered_and_undetermined_rules_do_not_become_zero_error_rates():
    result = summarize([{'rule': 'R2', 'judgment': {'verdict': 'undetermined'}}])
    assert result['R2']['premise_error_rate'] is None
    assert result['R2']['coverage'] == 0
    assert result['R3']['premise_error_rate'] is None and result['R3']['coverage'] is None
    assert all(r['formal_action_necessity_false_penalty_rate'] is None for r in result.values())


def test_rescoring_preserves_pool_and_tie_break_and_does_not_modify_input():
    candidates = [{'command': 'look', 'candidate_index': 0, 'penalties': [{'rule': 'R4', 'penalty': 1}]},
                  {'command': 'inventory', 'candidate_index': 1, 'penalties': []}]
    saved = deepcopy(candidates)
    assert rescore_pool(candidates) == 'inventory'
    assert rescore_pool(candidates, ('R4',)) == 'look'
    assert candidates == saved
    candidates[0]['votes'] = 1; candidates[1]['votes'] = 2
    assert rescore_pool(candidates, ('R4',)) == 'inventory'


def test_two_object_binding_requires_verified_placement():
    two = TaskSpec('pick_two_obj_and_place', 'spoon', 'cabinet')
    assert check('R1', 'take spoon 1 from cabinet 1', task=two)['verdict'] == 'refuted'
    before, after = truth(), truth()
    before['held_objects'] = ['spoon 1']; after['object_locations'] = {'spoon 1': ['cabinet 1']}
    history = [row(1, 'move spoon 1 to cabinet 1', before, after)]
    assert check('R1', 'take spoon 1 from cabinet 1', task=two, history=history, actual=after)['verdict'] == 'supported'
    assert check('R1', 'move spoon 2 to cabinet 1', task=two, history=history, actual=after)['verdict'] == 'refuted'


def episode_fixture():
    from agent.verifier import select_action
    memory = empty_memory()
    allowed = ['take mug 1 from cabinet 1', 'look']
    selection = select_action(allowed, allowed, TASK, memory)
    logged = {'schema_version': 'loop-memory-v1', 'log_source': 'agent_memory_loop',
              'run_key': 'test', 'group': 'M4-V', 'config_id': 'test', 'task_id': 'test',
              'task_type': TASK.task_type, 'step': 1, 'task_spec': TASK.to_dict(),
              'memory_before': memory, 'memory_after': deepcopy(memory), 'command': 'look',
              'observation': INITIAL['feedback'], 'llm_calls': [{'test_double': True}],
              'admissible_commands_before': allowed, 'decision': {'selection_rounds': [selection]}}
    fact = row(1, 'look')
    fact.update(event='step', matches_log=True, observation_before=INITIAL['feedback'])
    report = {'status': 'matched', 'gamefile_checksum_verified': True, 'source_log_sha256': 'test'}
    return [logged], [{'event': 'initial', **INITIAL}, fact], report


def test_episode_audit_reproduces_penalty_and_choice_without_mutation():
    from scripts.audit_verifier_logs import audit_episode
    rows, facts, report = episode_fixture()
    saved = deepcopy(rows)
    events, _, sensitivity = audit_episode(rows, facts, report, 'fixture')
    assert len(events) == 1 and events[0]['judgment']['verdict'] == 'supported'
    assert sensitivity[0]['selected'] == 'look'
    assert sensitivity[0]['filter_only'] == 'take mug 1 from cabinet 1'
    assert rows == saved


@pytest.mark.parametrize('failure', ['checksum', 'divergence', 'evidence', 'fixture'])
def test_episode_audit_rejects_unverified_or_tampered_inputs(failure):
    from scripts.audit_verifier_logs import audit_episode
    rows, facts, report = episode_fixture()
    if failure == 'checksum':
        report['gamefile_checksum_verified'] = False
    elif failure == 'divergence':
        facts[1]['matches_log'] = False
    elif failure == 'evidence':
        rows[0]['decision']['selection_rounds'][0]['scored_candidates'][0]['penalties'][0]['evidence'][0]['value']['object_type'] = 'cup'
    else:
        rows[0]['evaluation_role'] = 'scripted_interface_test_only'
    with pytest.raises(ValueError):
        audit_episode(rows, facts, report, 'fixture')
