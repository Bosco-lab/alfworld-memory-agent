from copy import deepcopy

import pytest

from eval.behavior_metrics import evaluate_episode,aggregate_episodes,public_listing


def truth(held=(),clean=(),hot=(),opened=(),locations=None):
    return dict(held_objects=list(held),object_locations=locations or {},opened_receptacles=list(opened),
                clean_objects=list(clean),hot_objects=list(hot),cool_objects=[],toggled_objects=[])


def trace(commands,feedbacks=None,states=None,*,won=True):
    states=states or [truth() for _ in range(len(commands)+1)]
    feedbacks=feedbacks or ['Nothing happens.' for _ in commands]
    rows=[];replay=[dict(event='initial',feedback='Room.',truth=states[0])]
    for i,(command,feedback) in enumerate(zip(commands,feedbacks),1):
        r=dict(run_key='c:t:r0',config_id='c',split='valid_seen',task_id='t',repeat_id=0,group='M2',step=i,
            command=command,feedback=feedback,won=won and i==len(commands),done=won and i==len(commands),
            is_invalid_action=feedback=='Nothing happens.',is_format_error=False,context_truncated=False)
        rows.append(r);replay.append(dict(event='step',step=i,matches_log=True,command=command,feedback=feedback,
            won=r['won'],truth_before=deepcopy(states[i-1]),truth_after=deepcopy(states[i])))
    return rows,replay


def evaluate(commands,**kwargs):
    rows,replay=trace(commands,**kwargs)
    return evaluate_episode(rows,replay,'mug',max_steps=len(rows))


def test_same_command_without_progress_counts_each_repetition_once():
    x=evaluate(['look','look','look'])
    assert x['counts']['loops']==2
    assert x['step_records'][2]['previous_same_command_steps']==[1,2]


def test_intermediate_change_then_return_to_same_endpoint_is_not_a_loop():
    x=evaluate(['look','take mug 1 from desk 1','move mug 1 to desk 1','look'],
        states=[truth(),truth(),truth(held=['mug 1']),truth(),truth()])
    assert x['counts']['loops']==0


def test_new_inside_observation_breaks_loop_even_with_unchanged_facts():
    x=evaluate(['look','go to desk 1','look'],feedbacks=['Room.','On the desk 1, you see a spoon 1.','Room.'])
    assert x['counts']['loops']==0


def test_commands_outside_five_step_window_do_not_count():
    x=evaluate(['look','a','b','c','d','e','look'])
    assert x['counts']['loops']==0


def test_public_room_inventory_does_not_establish_inside():
    assert public_listing('You see a cabinet 1 and a desk 1.','cabinet 1') is None
    assert public_listing('You arrive at cabinet 1. The cabinet 1 is closed.','cabinet 1') is None
    assert public_listing('On the desk 1, you see nothing.','desk 1')==[]


def test_target_free_revisit_counts_but_first_visit_and_target_listing_do_not():
    x=evaluate(['go to desk 1','go to desk 1'],feedbacks=['On the desk 1, you see a spoon 1.']*2)
    assert x['counts']['repeated_search']==1
    y=evaluate(['go to desk 1','go to desk 1'],feedbacks=['On the desk 1, you see a mug 1.']*2)
    assert y['counts']['repeated_search']==0


def test_examine_provides_public_knowledge_without_being_a_search_opportunity():
    x=evaluate(['look','examine desk 1','look','go to desk 1'],
        feedbacks=['Room.','On the desk 1, you see nothing.','Room.',
                   'On the desk 1, you see nothing.'])
    assert x['counts']['repeated_search']==1
    assert x['step_records'][0]['is_repeated_search'] is False
    assert x['step_records'][1]['is_repeated_search'] is False
    assert x['step_records'][2]['is_loop'] is False


def test_examine_refreshes_public_listing_after_a_content_change():
    a=truth(locations={'spoon 1':['desk 1']});b=truth(held=['spoon 1'],locations={'spoon 1':['hand']})
    x=evaluate(['go to desk 1','take spoon 1 from desk 1','examine desk 1','go to desk 1'],
        feedbacks=['On the desk 1, you see a spoon 1.','Taken.',
                   'On the desk 1, you see nothing.','On the desk 1, you see nothing.'],
        states=[a,a,b,b,b])
    assert x['counts']['repeated_search']==1


def test_take_then_put_back_invalidates_old_empty_target_free_listing():
    a=truth(locations={'spoon 1':['desk 1']});b=truth(held=['spoon 1'],locations={'spoon 1':['hand']})
    x=evaluate(['go to desk 1','take spoon 1 from desk 1','move spoon 1 to desk 1','go to desk 1'],
        feedbacks=['On the desk 1, you see a spoon 1.','Taken.','Placed.','On the desk 1, you see a spoon 1.'],
        states=[a,a,b,a,a])
    assert x['counts']['repeated_search']==0


def test_later_processing_makes_current_visit_productive_without_leaking_into_loop():
    x=evaluate(['go to sinkbasin 1','go to sinkbasin 1','clean mug 1 with sinkbasin 1'],
        feedbacks=['On the sinkbasin 1, you see nothing.']*2+['Cleaned.'],
        states=[truth(),truth(),truth(),truth(clean=['mug 1'])])
    assert x['counts']['repeated_search']==0
    assert x['step_records'][1]['is_loop']
    assert x['step_records'][1]['repeated_search_evidence']['visit_has_placement_or_processing']


def test_failed_processing_attempt_and_lamp_use_are_not_pure_search_visits():
    for command in ('clean mug 1 with sinkbasin 1','use desklamp 1'):
        x=evaluate(['go to desk 1','go to desk 1',command],
            feedbacks=['On the desk 1, you see nothing.']*2+['Nothing happens.'])
        assert x['counts']['repeated_search']==0


def test_failure_tags_are_nonexclusive_and_do_not_invent_C_or_D_results():
    rows,replay=trace(['look','look'],won=False)
    rows[0]['context_truncated']=True;rows[1]['is_format_error']=True
    x=evaluate_episode(rows,replay,'mug',max_steps=2)
    assert {'loops_observed','invalid_actions_observed','truncated_steps_observed','format_error_steps_observed','step_limit_reached'}<=set(x['observed_failure_tags'])
    assert x['root_cause']=='not_determined' and x['memory_first_error_step'] is None and x['progress_rate'] is None


def test_unmatched_incomplete_and_duplicate_inputs_are_rejected():
    rows,replay=trace(['look']);replay[1]['matches_log']=False
    with pytest.raises(ValueError,match='exact matched'):evaluate_episode(rows,replay,'mug')
    rows,replay=trace(['look'],won=False)
    with pytest.raises(ValueError,match='Incomplete'):evaluate_episode(rows,replay,'mug')
    x=evaluate(['look'])
    with pytest.raises(ValueError,match='Duplicate'):aggregate_episodes([x,x])
