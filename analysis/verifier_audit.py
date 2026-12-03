"""Offline rule-premise audit, deliberately separate from action necessity.

Labels: supported/refuted/undetermined. A refuted premise is evidence that a
penalty relies on a false belief, NOT proof that removing it wins the episode.
The formal necessary-action false-penalty rate stays null without independent
necessity annotations. All inputs must come from an exact, hash-checked replay.
"""
from collections import Counter
import re

from agent.env import normalize_command
from agent.memory_contract import TASK_OPERATIONS, entity_type
from agent.memory_rules import instances
from agent.verifier import RULES, parse_action

AUDIT_VERSION = 'verifier-premise-audit-v1'
PHYSICAL_KEYS = ('held_objects', 'object_locations', 'opened_receptacles',
                 'clean_objects', 'hot_objects', 'cool_objects', 'toggled_objects')
STATE_KEYS = {'clean': 'clean_objects', 'heat': 'hot_objects', 'cool': 'cool_objects'}


def physical_state(truth):
    """Ignore navigation alone, matching the intended R4 progress boundary."""
    return {k: truth[k] for k in PHYSICAL_KEYS}


def listing(text, destination):
    """Narrow independent evidence check; unrecognized feedback stays unknown."""
    dest = re.escape(destination)
    if not re.search(r'\b' + dest + r'\b', text.lower()):
        return None
    match = re.search(r'(?:in|on) (?:it|the ' + dest + r'), you see ([^.]+)', text.lower())
    return None if match is None else instances(match[1])


def audit_penalty(penalty, command, task, memory, replay_prefix, current_truth, initial):
    """Assess a logged rule at its BEFORE-action state; never uses future rows."""
    rule = penalty['rule']
    if rule not in RULES:
        raise ValueError('Unknown rule')
    action = parse_action(command)
    verb, obj, dest = action['verb'], action['object'], action['destination']
    target = lambda name: entity_type(name) == task.object_type
    facts = {'held_objects': current_truth['held_objects']}

    def result(verdict, code, **evidence):
        return {'verdict': verdict, 'reason_code': code, 'evidence': {**facts, **evidence},
                'necessary_action': None}

    if rule == 'R1':
        if verb == 'take' and not target(obj):
            return result('supported', 'non_target_type', object=obj, target_type=task.object_type)
        if verb == 'move' and target(obj) and entity_type(dest) != task.receptacle_type:
            return result('supported', 'wrong_final_destination_type', destination=dest,
                          target_destination_type=task.receptacle_type)
        # Two-object bindings require actual successful placements, not C's done flags.
        placed = {}
        for row in replay_prefix:
            a = parse_action(row['command'])
            if a['verb'] == 'take' and a['object'] in row['truth_after']['held_objects']:
                placed.pop(a['object'], None)
            if (not row['is_invalid_action'] and a['verb'] == 'move' and target(a['object'])
                    and entity_type(a['destination']) == task.receptacle_type
                    and a['object'] in row['truth_before']['held_objects']
                    and a['destination'] in row['truth_after']['object_locations'].get(a['object'], [])):
                placed[a['object']] = a['destination']
        if task.task_type != 'pick_two_obj_and_place':
            return result('undetermined', 'unrecognized_R1_trigger')
        if verb == 'take':
            protected = placed.get(obj) == dest and dest in current_truth['object_locations'].get(obj, [])
            return result('supported' if protected else 'refuted', 'two_object_protection', placements=placed)
        if verb == 'move':
            others = {n: d for n, d in placed.items() if n != obj}
            if not others:
                return result('refuted', 'no_verified_first_object_placement')
            if len(set(others.values())) != 1:
                return result('undetermined', 'multiple_historical_destinations', placements=others)
            bound = next(iter(others.values()))
            return result('supported' if dest != bound else 'refuted',
                          'two_object_destination', actual_first_destination=bound)

    if rule == 'R2':
        targets = [n for n, locations in current_truth['object_locations'].items()
                   if target(n) and dest in locations]
        if targets:
            return result('refuted', 'target_really_in_revisited_container', targets=targets, destination=dest)
        if any(target(n) for n in current_truth['held_objects']):
            return result('refuted', 'target_really_held')
        search = next((s for s in memory['searched'] if s['location'] == dest), None)
        if search is None:
            return result('undetermined', 'missing_search_record')
        step = search['step']
        source = initial['feedback'] if step == 0 else next(
            (r['feedback'] for r in replay_prefix if r['step'] == step), None)
        observed = listing(source, dest) if source is not None else None
        if observed is None:
            return result('undetermined', 'full_search_not_independently_verified', search_step=step)
        if any(target(n) for n in observed):
            return result('refuted', 'target_was_in_original_search_feedback', observed=observed, search_step=step)
        later = [r['step'] for r in replay_prefix if r['step'] > step
                 and not r['is_invalid_action'] and parse_action(r['command'])['verb'] == 'move'
                 and parse_action(r['command'])['destination'] == dest]
        if later:
            return result('refuted', 'placement_after_recorded_search', placement_steps=later)
        return result('supported', 'verified_target_free_revisit', destination=dest,
                      search_step=step, original_search_feedback=source)

    if rule == 'R3':
        if verb not in STATE_KEYS:
            return result('undetermined', 'unrecognized_R3_trigger')
        already = obj in current_truth[STATE_KEYS[verb]]
        return result('supported' if already else 'refuted', 'processing_state_check',
                      object=obj, operation=verb, state_already_true=already)

    if rule == 'R4':
        if not replay_prefix:
            return result('undetermined', 'missing_history')
        previous = normalize_command(replay_prefix[-1]['command'])
        v3 = penalty.get('trigger_version') == 'verifier-v3'
        if not v3 and normalize_command(command) == previous:
            return result('supported', 'immediate_repeat_pattern', previous_command=previous)
        if not v3 and verb in {'look', 'inventory', 'examine'} and parse_action(previous)['verb'] in {'look', 'inventory', 'examine'}:
            return result('supported', 'consecutive_inspection_pattern', previous_command=previous)
        history = next((e['value'] for e in penalty['evidence'] if e['path'] == '/history'), None)
        if not history:
            return result('undetermined', 'missing_logged_R4_history')
        # The trigger is a return to the current memory signature. Recover the
        # exact interval from the logged signatures, then check independent facts.
        from agent.verifier import memory_signature
        signature = memory_signature(memory)
        start = penalty.get('interval_start') if v3 else next((h['step'] for i, h in enumerate(history)
                      if normalize_command(h['command']) == normalize_command(command)
                      and all(x['before_signature'] == signature and x['after_signature'] == signature
                              for x in history[i:])), None)
        if start is None:
            return result('undetermined', 'unrecognized_R4_interval')
        interval = [r for r in replay_prefix if r['step'] >= start]
        changed = [r['step'] for r in interval
                   if physical_state(r['truth_before']) != physical_state(r['truth_after'])]
        seen = set(instances(initial['feedback']))
        new_information = []
        for r in replay_prefix:
            new = set(instances(r['feedback'])) - seen
            if r['step'] >= start and new:
                new_information.append({'step': r['step'], 'new_entities': sorted(new)})
            seen.update(instances(r['feedback']))
        if changed or new_information:
            return result('refuted', 'real_progress_omitted_from_memory', interval_start=start,
                          changed_steps=changed, new_information=new_information)
        # Facts cannot exclude all information gains (e.g. re-observing a state).
        return result('supported', 'no_tracked_progress_in_recent_interval', interval_start=start,
                      limitation='Tracks physical facts and first-seen entity names, not all epistemic value.')

    if rule == 'R5':
        operation = TASK_OPERATIONS[task.task_type]
        held = memory['holding']
        if held not in current_truth['held_objects'] or not target(held):
            return result('refuted', 'held_target_premise_false', believed_held=held)
        if operation not in STATE_KEYS:
            return result('undetermined', 'no_required_processing')
        complete = held in current_truth[STATE_KEYS[operation]]
        return result('refuted' if complete else 'supported', 'required_processing_state_check',
                      object=held, operation=operation, already_processed=complete)
    return result('undetermined', 'unrecognized_trigger')


def summarize(events):
    result = {}
    for rule in RULES:
        rows = [r for r in events if r['rule'] == rule]
        counts = Counter(r['judgment']['verdict'] for r in rows)
        evaluated = counts['supported'] + counts['refuted']
        result[rule] = {'penalties': len(rows), **{k: counts[k] for k in ('supported', 'refuted', 'undetermined')},
                        'evaluated': evaluated,
                        'premise_error_rate': counts['refuted'] / evaluated if evaluated else None,
                        'coverage': evaluated / len(rows) if rows else None,
                        'formal_action_necessity_false_penalty_rate': None}
    return result


def rescore_pool(candidates, dropped_rules=()):
    """Same fixed candidate pool: local selection sensitivity, not a rollout."""
    if not candidates:
        return None
    def key(c):
        score = sum(p['penalty'] for p in c['penalties'] if p['rule'] not in dropped_rules)
        return (score, -c.get('votes', 0), c.get('first_sample_idx', c['candidate_index']))
    return min(candidates, key=key)['command']
