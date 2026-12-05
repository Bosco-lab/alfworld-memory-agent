"""Join E's fact-based behavior aggregates without fabricating C/D columns."""
from copy import deepcopy


def add_behavior(descriptors, behavior):
    result=[]
    for descriptor in descriptors:
        row=deepcopy(descriptor)
        matches=[g for g in behavior['groups'] if g['repeat_id']==0 and g['group']==row['group']
                 and g['budget_tokens']==row['budget_tokens']
                 and (row['split']=='all_available' or g['split']==row['split'])]
        episodes=sum(g['episodes'] for g in matches)
        if not matches or episodes!=row['n_tasks']:
            raise ValueError('Behavior task denominator disagrees with formal descriptive row')
        row.update(repeat_search=sum(g['repeated_search'] for g in matches)/episodes,
                   loop_count=sum(g['loops'] for g in matches)/episodes,
                   repeat_search_unit='commands per episode',loop_count_unit='commands per episode',
                   behavior_metric_window='full recorded <=100-step episode',
                   behavior_replayed_episodes=episodes,progress_rate=None,
                   progress_status='pending_D_progress_result')
        result.append(row)
    return result


def validate_provenance(behavior,summary_sha256):
    if behavior.get('schema_version')!='e-behavior-v2' or behavior.get('episodes')!=4360:
        raise ValueError('Complete E behavior-v2 formal output required')
    if behavior.get('exact_replay_episodes')!=4360 or sum(g['episodes'] for g in behavior['groups'])!=4360:
        raise ValueError('Behavior replay coverage must include all 4360 episodes')
    if behavior['input_receipt']['summary_sha256']!=summary_sha256:
        raise ValueError('Behavior aggregates do not match the input native summary hash')
