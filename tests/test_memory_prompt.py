"""Operation examples and prompt boundaries, without real model requests."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from agent.memory import (MEMORY_PROMPT_VERSION, MEMORY_SYSTEM, ModelMemory,
                          build_memory_messages, memory_path_index)
from agent.memory_contract import empty_memory
from agent.memory_patch import apply_operations
from agent.plan import build_plan


def search(location, *, found=(), opened=None, step=1, placed=None):
    return dict(location=location, step=step, observed_inside=True, opened=opened,
                found=list(found), last_placed_step=placed)


class FakeClient:
    def __init__(self, parsed):
        self.parsed = parsed
        self.requests = []

    def chat(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        return SimpleNamespace(parsed=self.parsed, parse_error=None, truncated=False,
                               log={'purpose':'memory_update'})


def call(client, memory, plan, command, feedback, step):
    return ModelMemory(client).update(memory, task='put a clean mug in countertop.',
        plan=plan, command=command, feedback=feedback, step=step,
        task_id='SEED_ONLY_NOT_PROMPT', repeat_id=0)


def test_index_uses_existing_order_and_goal_ids_not_entity_or_plan_numbers():
    plan = build_plan('put a clean mug in countertop.')
    memory = empty_memory(plan.subgoals)
    memory['searched'] = [search('cabinet 12'), search('drawer 2')]
    memory['subgoals'][2]['name'] = 'Free-form name cannot supply an array index'
    before = deepcopy(memory)
    index = memory_path_index(memory)
    assert index['searched'] == {'cabinet 12':'/searched/0', 'drawer 2':'/searched/1'}
    assert index['subgoals']['take1'] == {'path':'/subgoals/1', 'kind':'take'}
    assert index['subgoals']['clean1'] == {'path':'/subgoals/2', 'kind':'clean'}
    messages = build_memory_messages('put a clean mug in countertop.',plan,memory,3,
                                      'look','You are facing the drawer 2.')
    assert json.dumps(index,ensure_ascii=False) in messages[1]['content']
    assert json.dumps(memory,ensure_ascii=False) in messages[1]['content']
    index['searched'].clear()
    assert memory == before


def test_embedded_open_example_is_executable_and_preserves_placement_history():
    start = MEMORY_SYSTEM.index('{"operations":[', MEMORY_SYSTEM.index('If cabinet 7'))
    example, _ = json.JSONDecoder().raw_decode(MEMORY_SYSTEM[start:])
    memory = empty_memory()
    memory['at'] = 'cabinet 7'
    memory['searched'] = [search('cabinet 7', found=['mug 7'], opened=False, placed=2)]
    before = deepcopy(memory)
    after, rejected = apply_operations(memory, example['operations'], step=4)
    assert not rejected and memory == before
    assert after['searched'] == [search('cabinet 7', opened=True, step=4, placed=2)]
    assert after['at'] == 'cabinet 7'


def test_group_remove_uses_index_and_rejects_personal_value_style():
    memory = empty_memory()
    memory['searched'] = [search('countertop 4', found=['plate 2','mug 7'])]
    after, rejected = apply_operations(memory,[
        {'op':'remove','path':'/searched/0/found/1','value':'mug 7'},
        {'op':'remove','path':'/searched/0/found/1'}],step=2)
    assert len(rejected)==1 and after['searched'][0]['found']==['plate 2']
    assert memory['searched'][0]['found']==['plate 2','mug 7']


def test_whole_list_and_duplicate_append_stay_illegal_valid_peer_survives():
    memory=empty_memory()
    memory['searched']=[search('cabinet 12',opened=False)]
    after,rejected=apply_operations(memory,[
        {'op':'set','path':'/searched','value':[]},
        {'op':'append','path':'/searched','value':search('cabinet 12',opened=True)},
        {'op':'set','path':'/searched/0/opened','value':True}],step=2)
    assert len(rejected)==2 and len(after['searched'])==1
    assert after['searched'][0]['opened'] is True


def test_take_then_clean_examples_keep_processing_separate():
    plan=build_plan('put a clean mug in countertop.')
    memory=empty_memory(plan.subgoals)
    memory['at']='countertop 4'
    memory['objects']['mug 7']={'location':'countertop 4','states':[],
                               'last_seen':3,'source':'feedback'}
    memory['searched']=[search('countertop 4',found=['mug 7'],step=3)]
    take_ops=[{'op':'set','path':'/holding','value':'mug 7'},
              {'op':'set','path':'/objects/mug 7/location','value':'hand'},
              {'op':'set','path':'/objects/mug 7/last_seen','value':4},
              {'op':'set','path':'/searched/0/found','value':[]},
              {'op':'set','path':'/subgoals/0/status','value':'done'},
              {'op':'set','path':'/subgoals/0/object','value':'mug 7'},
              {'op':'set','path':'/subgoals/1/status','value':'done'},
              {'op':'set','path':'/subgoals/1/object','value':'mug 7'}]
    client=FakeClient({'operations':take_ops})
    taken=call(client,memory,plan,'take mug 7 from countertop 4',
               'You pick up the mug 7 from the countertop 4.',4)
    assert not taken.failed and not taken.illegal_operations and len(client.requests)==1
    assert taken.memory['subgoals'][2]['status']=='todo'
    assert taken.memory['subgoals'][3]['status']=='todo'
    assert taken.memory['objects']['mug 7']['states']==[]
    assert 'SEED_ONLY_NOT_PROMPT' not in str(client.requests[0][0])
    assert taken.diagnostics['prompt_version']==MEMORY_PROMPT_VERSION=='memory-p3'
    client=FakeClient({'operations':[
        {'op':'set','path':'/objects/mug 7/states','value':['clean']},
        {'op':'set','path':'/objects/mug 7/last_seen','value':6},
        {'op':'set','path':'/subgoals/2/status','value':'done'},
        {'op':'set','path':'/subgoals/2/object','value':'mug 7'},
        {'op':'set','path':'/subgoals/2/instance','value':'sinkbasin 2'}]})
    at_sink=deepcopy(taken.memory);at_sink['at']='sinkbasin 2'
    cleaned=call(client,at_sink,plan,'clean mug 7 with sinkbasin 2',
                 'You clean the mug 7 using the sinkbasin 2.',6)
    assert not cleaned.illegal_operations and len(client.requests)==1
    assert cleaned.memory['objects']['mug 7']['states']==['clean']
    assert cleaned.memory['subgoals'][2]['status']=='done'
    assert cleaned.memory['subgoals'][3]['status']=='todo'


def test_m4_does_not_silently_repair_a_model_semantic_error(monkeypatch):
    def forbidden(*args,**kwargs):
        raise AssertionError('M4 update must not invoke M5 factual correction')
    monkeypatch.setattr('agent.memory.apply_feedback',forbidden)
    plan=build_plan('put a clean mug in countertop.')
    memory=empty_memory(plan.subgoals)
    client=FakeClient({'operations':[{'op':'set','path':'/subgoals/2/status','value':'done'}]})
    result=call(client,memory,plan,'inventory','You are not carrying anything.',1)
    assert result.memory['subgoals'][2]['status']=='done'  # false but structurally legal
    assert not result.illegal_operations and len(client.requests)==1


@pytest.mark.parametrize('parsed',[{'ops':[]},{'operations':{},'extra':True}])
def test_old_envelope_remains_invalid_and_failure_logs_prompt_version(parsed):
    plan=build_plan('put a clean mug in countertop.')
    memory=empty_memory(plan.subgoals)
    client=FakeClient(parsed)
    result=call(client,memory,plan,'look','You are in the middle of a room.',1)
    assert result.failed and result.memory==memory and len(client.requests)==1
    assert result.diagnostics['prompt_version']=='memory-p3'


def embedded_example(marker):
    start = MEMORY_SYSTEM.index('{"operations":[', MEMORY_SYSTEM.index(marker))
    return json.JSONDecoder().raw_decode(MEMORY_SYSTEM[start:])[0]['operations']


def test_new_surface_example_appends_without_overwriting_other_searches():
    memory = empty_memory()
    memory['searched'] = [search('cabinet 12', found=['plate 2'], placed=2)]
    before = deepcopy(memory)
    after, rejected = apply_operations(memory, embedded_example('NEW SURFACE EXAMPLE'), step=3)
    assert not rejected and memory == before
    assert after['at'] == 'countertop 4'
    assert after['searched'][0] == before['searched'][0]
    assert after['searched'][1] == search('countertop 4', found=['mug 7'], step=3)
    assert after['objects']['mug 7'] == dict(location='countertop 4', states=[], last_seen=3, source='feedback')


def test_empty_surface_example_records_search_without_losing_held_object():
    memory = empty_memory()
    memory['holding'] = 'mug 7'
    memory['objects']['mug 7'] = dict(location='hand', states=[], last_seen=4, source='feedback')
    after, rejected = apply_operations(memory, embedded_example('EMPTY SURFACE EXAMPLE'), step=5)
    assert not rejected and after['at'] == 'sinkbasin 2'
    assert after['searched'] == [search('sinkbasin 2', step=5)]
    assert after['holding'] == 'mug 7' and after['objects'] == memory['objects']
    assert after['failures'] == []


def test_new_closed_container_example_does_not_claim_interior_was_seen():
    memory = empty_memory()
    after, rejected = apply_operations(memory, embedded_example('NEW CLOSED CONTAINER EXAMPLE'), step=6)
    assert not rejected and after['at'] == 'cabinet 7'
    assert after['searched'] == [dict(location='cabinet 7', step=6, observed_inside=False,
                                    opened=False, found=[], last_placed_step=None)]


def test_empty_model_patch_remains_observable_omission_not_rule_repaired(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('M4 must not fill omissions using M5')
    monkeypatch.setattr('agent.memory.apply_feedback', forbidden)
    plan = build_plan('put a clean mug in countertop.')
    memory = empty_memory(plan.subgoals)
    client = FakeClient({'operations': []})
    result = call(client, memory, plan, 'go to sinkbasin 2',
                  'You arrive at sinkbasin 2. On the sinkbasin 2, you see nothing.', 5)
    assert result.memory == memory and not result.failed and not result.illegal_operations
    assert result.diagnostics['operations_proposed'] == 0
    assert len(client.requests) == 1
