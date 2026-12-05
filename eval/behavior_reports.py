"""Aggregate full-trace symptoms for fixed paired outcome-discordant cohorts.

SR@30 selects the cohort; symptoms may occur later in its recorded trace.
These associations do not establish a cause of failure at step 30.
"""
from collections import Counter

from eval.formal_statistics import PAIRS, index_rows, success


def observed_tags(episode):
    keys=('loops','repeated_search','invalid_actions','format_error_steps','truncated_steps',
          'memory_update_failed_steps','summary_failed_steps','verifier_changed_steps','SC_changed_steps')
    tags=[key+'_observed' for key in keys if episode['counts'][key]]
    if episode['failed'] and episode['counts']['steps']==100:
        tags.append('step_limit_reached')
    return tags


def paired_diagnostics(summary, episodes):
    """No task IDs or episode rows are included in the returned aggregates."""
    by_key={e['run_key']:e for e in episodes}
    if len(by_key)!=len(episodes) or len(summary)!=len(episodes):
        raise ValueError('Complete unique episode labels required')
    if {s['run_key'] for s in summary}!=by_key.keys():
        raise ValueError('Summary and behavior episode identities differ')
    for s in summary:
        e=by_key[s['run_key']]
        if (s['won'],s['steps'])!=(e['won'],e['counts']['steps']):
            raise ValueError('Summary and behavior episode outcomes differ')
    arms,_=index_rows(summary)
    result=[]
    for endpoint in (30,100):
        for comparison in ('P1a','P1b','P2','P3','P4','P5'):
            if comparison=='P1b':
                # (M4-M2)tight - (M4-M2)wide, not a binary two-arm test.
                terms=[('M4',376,1),('M2',376,-1),('M4',None,-1),('M2',None,1)]
            else:
                baseline,treatment=PAIRS[comparison]
                terms=[(*baseline,-1),(*treatment,1)]
            selected=[arms[group,budget,0] for group,budget,_ in terms]
            tasks=set(selected[0])
            if not tasks or any(set(arm)!=tasks for arm in selected):
                raise ValueError('A fixed comparison has an incomplete paired task set')
            buckets={}
            for task in sorted(tasks):
                contrast=sum(sign*success(arm[task],endpoint) for arm,(_,_,sign) in zip(selected,terms))
                if contrast==0:
                    continue
                bucket=buckets.setdefault(contrast,dict(tasks=0,arms=[dict(failed_at_endpoint=0,
                    succeeded_after_endpoint=0,failed_at_SR100=0,tags=Counter()) for _ in terms]))
                bucket['tasks']+=1
                for arm,stats in zip(selected,bucket['arms']):
                    s=arm[task];e=by_key[s['run_key']]
                    if not success(s,endpoint):
                        stats['failed_at_endpoint']+=1
                        stats['succeeded_after_endpoint']+=int(s['won'])
                        stats['failed_at_SR100']+=int(not s['won'])
                        stats['tags'].update(observed_tags(e))
            for contrast,bucket in sorted(buckets.items()):
                for (group,budget,sign),stats in zip(terms,bucket['arms']):
                    result.append(dict(comparison=comparison,cohort_endpoint=f'SR@{endpoint}',
                        paired_tasks=len(tasks),signed_task_contrast=contrast,
                        contrast_cohort_tasks=bucket['tasks'],group=group,budget_tokens=budget,
                        contrast_coefficient=sign,**{k:v for k,v in stats.items() if k!='tags'},
                        full_trace_symptom_counts=dict(stats['tags'])))
    return dict(schema_version='e-paired-behavior-v1',
        scope='Repeat 0 only; exact paired task sets. P1b is a four-arm signed contrast.',
        symptom_window='Full recorded <=100-step episode, including steps after the cohort endpoint.',
        interpretation='Nonexclusive observed associations only; not causes of SR@30 failure. Late successes are explicit.',
        pending=['C memory-first-error scores','D progress-rate results'],rows=result)
