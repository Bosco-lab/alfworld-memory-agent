"""E offline behavior metrics from exact replay; no agent-memory truth claims.

Full recorded episodes are the auxiliary-metric window. Search revisits may
use the remainder of the recorded visit to exclude useful processing/placement;
they are retrospective behavior labels, never action-necessity annotations.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import re

VERSION = 'e-behavior-v2'
PHYSICAL = ('held_objects', 'object_locations', 'opened_receptacles',
            'clean_objects', 'hot_objects', 'cool_objects', 'toggled_objects')


def command_parts(command):
    command = ' '.join(command.lower().strip().split())
    for pattern, verb, keys in (
        (r'go to (.+)', 'go', ('destination',)),
        (r'take (.+) from (.+)', 'take', ('object', 'destination')),
        (r'move (.+) to (.+)', 'move', ('object', 'destination')),
        (r'(clean|heat|cool) (.+) with (.+)', None, ('verb', 'object', 'destination')),
        (r'(open|close|use|examine) (.+)', None, ('verb', 'destination')),
    ):
        match = re.fullmatch(pattern, command)
        if match:
            return dict(verb=verb, **dict(zip(keys, match.groups()))) if verb else dict(zip(keys, match.groups()))
    return dict(verb=command)


def entity_type(name):
    return re.sub(r'\s+[0-9]+$', '', name.lower()).strip()


def public_listing(text, location):
    """Only an explicit complete container listing establishes seen-inside.

    Room inventories and closed-container arrivals are not inside observations.
    Unknown prose is not replaced with hidden container contents.
    """
    text = text.lower(); loc = re.escape(location)
    if not re.search(r'\b'+loc+r'\b', text):
        return None
    match = re.search(r'(?:in|on) (?:it|the '+loc+r'), you see ([^.]+)', text)
    if match is None:
        return None
    return sorted(set(re.findall(r'\b[a-z][a-z0-9_]* [1-9][0-9]*\b', match[1])))


def state_key(truth, seen):
    if any(key not in truth for key in PHYSICAL):
        raise ValueError('Exact replay truth is missing required physical fields')
    return json.dumps([*[truth[k] for k in PHYSICAL], sorted(seen)], sort_keys=True)


def container_contents(truth):
    result = defaultdict(set)
    for obj, locations in truth['object_locations'].items():
        for location in locations:
            if location != 'hand':
                result[location].add(obj)
    return result


def evaluate_episode(rows, replay, target_type, *, max_steps=100):
    if not rows or not isinstance(target_type, str) or not target_type:
        raise ValueError('Nonempty trace and public task target type required')
    facts = [r for r in replay if r.get('event') == 'step']
    if len(facts) != len(rows) or any(not f.get('matches_log') for f in facts):
        raise ValueError('Only complete exact matched replay may supply facts')
    if len(rows) > max_steps:
        raise ValueError('Trace exceeds declared maximum steps')
    keys = ('run_key', 'config_id', 'split', 'task_id', 'repeat_id', 'group')
    for index, (row, fact) in enumerate(zip(rows, facts), 1):
        if row['step'] != index or fact['step'] != index or any(row[k] != rows[0][k] for k in keys):
            raise ValueError('Noncontiguous or mixed episode')
        if row['command'] != fact['command'] or row['feedback'] != fact['feedback'] or row['won'] != fact['won']:
            raise ValueError('Replay and source decision disagree')
    final = rows[-1]
    if not (final['won'] or final.get('done') or final['step'] == max_steps):
        raise ValueError('Incomplete episode cannot establish full-visit behavior')
    seen, listings = set(), {}
    content_versions = Counter(); epoch = 0; recent = []
    visits = []; visit = dict(location=None, productive=False)
    visits.append(visit); candidates = []; step_records = []
    for row, fact in zip(rows, facts):
        step = row['step']; command = row['command']; action = command_parts(command)
        before, after = fact['truth_before'], fact['truth_after']
        before_key = state_key(before, seen)
        loop_sources = [r['step'] for r in recent if step-r['step'] <= 5 and r['command']==command and r['after_epoch']==epoch]
        is_loop = bool(loop_sources)
        destination = action.get('destination')
        valid = not row['is_invalid_action'] and not row['is_format_error']
        if action['verb']=='go' and valid:
            visit = dict(location=destination, productive=False); visits.append(visit)
        # The protocol excludes visits with placement/processing commands; do
        # not relabel a failed processing attempt as pure redundant searching.
        # Lamp use belongs to the light-task operation, also excluded here.
        if action['verb'] in ('move','clean','heat','cool','use'):
            visit['productive'] = True
        search = action['verb'] in ('go','open') and destination is not None
        prior = listings.get(destination) if search else None
        evidence = None
        if prior and not any(entity_type(obj)==target_type.lower() for obj in prior['contents']):
            if prior['content_version']==content_versions[destination]:
                evidence = dict(previous_listing_step=prior['step'], previous_contents=prior['contents'],
                                content_version=content_versions[destination])
        event = dict(step=step, command=command, is_loop=is_loop, previous_same_command_steps=loop_sources,
                     is_repeated_search=False, repeated_search_evidence=evidence)
        if evidence is not None:
            candidates.append((event, visit))
        old_contents, new_contents = container_contents(before), container_contents(after)
        for location in old_contents.keys() | new_contents.keys():
            if old_contents[location] != new_contents[location]:
                content_versions[location] += 1
        # Examine can also reveal a complete public inside listing. It supplies
        # knowledge, but is not itself a go/open repeated-search opportunity.
        if action['verb'] in ('go','open','examine') and valid:
            observed = public_listing(row['feedback'], destination)
            if observed is not None:
                seen.add(destination)
                listings[destination] = dict(step=step, contents=observed, content_version=content_versions[destination])
        after_key = state_key(after, seen)
        if before_key != after_key:
            epoch += 1
        recent = [r for r in recent if step-r['step'] < 5]
        recent.append(dict(step=step, command=command, after_epoch=epoch))
        step_records.append(event)
    for event, this_visit in candidates:
        event['is_repeated_search'] = not this_visit['productive']
        event['repeated_search_evidence']['visit_has_placement_or_processing'] = this_visit['productive']
    counts = Counter(steps=len(rows), episodes=1,
        loops=sum(r['is_loop'] for r in step_records),
        repeated_search=sum(r['is_repeated_search'] for r in step_records),
        invalid_actions=sum(r['is_invalid_action'] for r in rows),
        format_error_steps=sum(r['is_format_error'] for r in rows),
        truncated_steps=sum(r['context_truncated'] for r in rows),
        memory_update_failed_steps=sum((r.get('memory_update') or {}).get('failed') is True for r in rows),
        summary_failed_steps=sum(r.get('summary_failed') is True for r in rows),
        verifier_changed_steps=sum((r.get('decision') or {}).get('changed_from_initial_first') is True for r in rows),
        SC_changed_steps=sum(((r.get('decision') or {}).get('sc') or {}).get('changed_from_sample0') is True for r in rows))
    tags = []
    if not final['won']:
        for key in ('loops','repeated_search','invalid_actions','format_error_steps','truncated_steps',
                    'memory_update_failed_steps','summary_failed_steps','verifier_changed_steps','SC_changed_steps'):
            if counts[key]:tags.append(key+'_observed')
        if final['step']==max_steps and not final.get('done'):tags.append('step_limit_reached')
    return dict(schema_version=VERSION, **{k:rows[0][k] for k in keys},
                won=final['won'], failed=not final['won'], counts=dict(counts),
                full_episode_metric_window=True, max_steps=max_steps,
                step_records=step_records, observed_failure_tags=tags,
                root_cause='not_determined', memory_first_error_step=None,
                memory_error_status='pending_C_formal_memory_scoring', progress_rate=None,
                progress_status='pending_D_progress_result')


def aggregate_episodes(episodes):
    identities=set();units=defaultdict(list)
    for e in episodes:
        ident=(e['split'],e['config_id'],e['task_id'],e['repeat_id'])
        if ident in identities:raise ValueError('Duplicate episode')
        identities.add(ident)
        units[e['config_id'],e['repeat_id']].append(e)
    groups=[]
    for (config_id,repeat),batch in sorted(units.items()):
        counts=Counter()
        for e in batch:counts.update(e['counts'])
        groups.append(dict(config_id=config_id,group=batch[0]['group'],split=batch[0]['split'],repeat_id=repeat,
            **counts,mean_repeated_search=counts['repeated_search']/len(batch),
            mean_loops=counts['loops']/len(batch),
            failed_episodes=sum(e['failed'] for e in batch),
            failure_tag_counts=dict(Counter(t for e in batch for t in e['observed_failure_tags']))))
    return dict(schema_version=VERSION,episodes=len(episodes),groups=groups,
        loop_definition='Same command in previous 5 steps; no intervening replay physical-state or seen-inside-set transition. Navigation alone is not physical progress; endpoint equality alone is insufficient.',
        repeated_search_definition='go/open with earlier complete public target-free listing from go/open/examine; container contents unchanged since it; no placement/processing/lamp-use command in this recorded visit (including failed attempts).',
        scope='Full recorded <=100-step episodes. Each go/open is an action opportunity, not a deduplicated visit count. r0 and repeats remain separate.',
        failure_policy='Nonexclusive observed labels only, not causal attribution. C memory-error and D progress inputs remain unknown; no invented labels.',
        api_requests=0)
