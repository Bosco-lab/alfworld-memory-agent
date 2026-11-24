from agent.memory_contract import empty_memory,TaskSpec
from analysis.memory_accuracy import evaluate_memory,summarize_memory_checks


def truth():
    return {'held_objects':[], 'object_locations':{'apple 1':['cabinet 1'],'apple 2':['cabinet 2']},
            'clean_objects':[],'hot_objects':['apple 1'],'cool_objects':[],'toggled_objects':[],
            'at_receptacles':['drawer 2','drawer 3'],'opened_receptacles':[]}


def test_unknown_is_not_an_error_but_missing_observed_target_affects_recall():
    m=empty_memory();m['at']='drawer 3'
    task=TaskSpec('pick_heat_then_place_in_recep','apple','countertop')
    r=evaluate_memory(m,truth(),task,observed_targets=['apple 1'])
    assert not r['errors']
    assert r['counts']['key_recall_denominator']==3  # hand + seen apple location + known hot
    assert r['counts']['key_recall_recovered']==1
    assert summarize_memory_checks([r])['precision']['location'] is None


def test_wrong_written_target_location_is_critical_and_false_state_counted():
    m=empty_memory()
    m['objects']['apple 1']={'location':'countertop 1','states':['clean'],'last_seen':1,'source':'feedback'}
    r=evaluate_memory(m,truth(),TaskSpec('pick_and_place_simple','apple','countertop'))
    assert len(r['errors'])==2 and r['critical_error']
