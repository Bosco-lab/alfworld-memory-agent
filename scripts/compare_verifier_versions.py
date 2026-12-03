"""Offline fixed-candidate comparison. No API, environment facts, or success inference."""
from collections import Counter, defaultdict
from hashlib import sha256
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.memory_contract import TaskSpec
from agent.verifier import RULES, record_transition, select_action


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def key(row, rnd, candidate):
    return (row['run_key'], row['step'], rnd, candidate['candidate_index'], candidate['command'])


def metrics(rows):
    result = {}
    for group in ('M4-V', 'M5-V'):
        result[group] = {}
        for rule in RULES:
            subset = [r for r in rows if r['group'] == group and r['rule'] == rule]
            n = len(subset)
            true = sum(r['necessity_label'] is True for r in subset)
            false = sum(r['necessity_label'] is False for r in subset)
            unknown = n - true - false
            result[group][rule] = {
                'n': n, 'true': true, 'false': false, 'unknown': unknown,
                'conditional_false_penalty_rate': true / (true + false) if true + false else None,
                'coverage': (true + false) / n if n else None,
                'lower_bound': true / n if n else None,
                'upper_bound': (true + unknown) / n if n else None,
            }
    return result


def compare(input_dir, labels_path, output_dir):
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError('Use a new empty output directory')
    labels = [json.loads(line) for line in labels_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    label_map = {}
    for row in labels:
        k = (row['run_key'], row['step'], row['selection_round'], row['candidate_index'], row['command'])
        if k in label_map or row['label_status'] != 'annotated':
            raise ValueError('Labels must be unique and reviewed')
        label_map[k] = row
    index = json.loads((input_dir / 'index.json').read_text(encoding='utf-8'))
    inputs, events, selections = [], [], []
    seen = set()
    for item in index:
        if item['group'] not in ('M4-V', 'M5-V'):
            continue
        path = input_dir / item['local_path']
        if digest(path) != item['sha256']:
            raise ValueError('Source hash mismatch: ' + item['local_path'])
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        history_v1, history_v3 = [], []
        initial = list(dict.fromkeys(re.findall(r'\b[a-z][a-z0-9_]* [1-9][0-9]*\b',
                                               rows[0]['observation'].split('Your task is to:')[0])))
        inputs.append({'file': item['local_path'], 'sha256': item['sha256'], 'steps': len(rows)})
        for row in rows:
            task, memory = TaskSpec(**row['task_spec']), row['memory_before']
            for rnd, logged in enumerate(row['decision']['selection_rounds']):
                if 'audit' not in logged:  # malformed regeneration is not a scored selection
                    continue
                pool = [a['raw_command'] for a in logged['audit']]
                common = dict(initial_receptacles=initial, enabled_rules=logged.get('enabled_rules', RULES),
                              visible_paths=(row.get('memory_render') or {}).get('visible_paths'),
                              regeneration_attempt=logged.get('regeneration_attempt', 0))
                old = select_action(pool, row['admissible_commands_before'], task, memory,
                                    history=history_v1, verifier_version='verifier-v1', **common)
                new = select_action(pool, row['admissible_commands_before'], task, memory,
                                    history=history_v3, verifier_version='verifier-v3', **common)
                # Byte-level semantic reproduction of each old score, including evidence visibility.
                if old['scored_candidates'] != logged['scored_candidates'] or old['command'] != logged['command']:
                    raise ValueError(f'v1 does not reproduce: {item["local_path"]}:{row["step"]}:{rnd}')
                selections.append({'run_key': row['run_key'], 'group': row['group'], 'step': row['step'],
                                   'round': rnd, 'old_command': old['command'], 'new_command': new['command'],
                                   'changed': old['command'] != new['command'], 'new_status': new['status'],
                                   'candidate_count': len(old['scored_candidates'])})
                for before, after in zip(old['scored_candidates'], new['scored_candidates']):
                    if not set(after['rules']) <= set(before['rules']):
                        raise ValueError('Unexpected new penalty; needs new annotations')
                    if not before['rules']:
                        continue
                    k = key(row, rnd, before)
                    label = label_map[k]
                    if set(label['penalized_rules']) != set(before['rules']):
                        raise ValueError('Penalty label identity mismatch')
                    seen.add(k)
                    for rule in before['rules']:
                        events.append({'candidate_id': label['candidate_id'], 'group': row['group'],
                                       'task_id': row['task_id'], 'step': row['step'], 'round': rnd,
                                       'candidate_index': before['candidate_index'], 'command': before['command'],
                                       'rule': rule, 'necessity_label': label['necessity_label'],
                                       'assessment_code': label['assessment_code'], 'retained': rule in after['rules'],
                                       'suppression_reason': next((p['reason'] for p in after['suppressed_penalties']
                                                                   if p['rule'] == rule), None)})
            history_v1.append(record_transition(row['command'], memory, row['memory_after'], row['step']))
            history_v3.append(record_transition(row['command'], memory, row['memory_after'], row['step'],
                                               feedback=row['feedback'], admissible_after=row['admissible_commands']))
            history_v1, history_v3 = history_v1[-5:], history_v3[-5:]
    if seen != set(label_map):
        raise ValueError('Not all annotated candidates were matched')
    retained = [e for e in events if e['retained']]
    removed = [e for e in events if not e['retained']]
    report = {
        'schema_version': 'verifier-v3-fixed-pool-validation-20261203',
        'baseline_commit': 'bc769a501a283436d3c1339473cf380c3ce50257',
        'old_version': 'verifier-v1', 'new_version': 'verifier-v3', 'enabled_rules': list(RULES),
        'scope': 'Development traces reused for rule development; not a held-out success evaluation.',
        'episodes': len(inputs), 'steps': sum(x['steps'] for x in inputs),
        'selection_rounds': len(selections), 'scored_candidates': sum(s['candidate_count'] for s in selections),
        'v1_scores_and_selections_reproduced': True,
        'old_penalty_events': len(events), 'retained_penalty_events': len(retained),
        'removed_penalty_events': len(removed), 'new_penalty_events': 0,
        'known_necessary_penalties_before': sum(e['necessity_label'] is True for e in events),
        'known_necessary_penalties_after': sum(e['necessity_label'] is True for e in retained),
        'unknown_penalties_after': sum(e['necessity_label'] is None for e in retained),
        'changed_fixed_pool_choices': dict(Counter(s['group'] for s in selections if s['changed'])),
        'old_metrics': metrics(events), 'new_metrics': metrics(retained),
        'success_rate_change': None, 'live_api_requests': 0,
        'labels_sha256': digest(labels_path), 'index_sha256': digest(input_dir / 'index.json'), 'inputs': inputs,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, data in [('comparison.json', report), ('penalty_dispositions.json', events), ('selection_changes.json', selections)]:
        (output_dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('old_metrics', 'new_metrics', 'inputs')}, indent=2))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input-dir', type=Path, required=True, help='Prepared B13 input directory with index.json and episodes/')
    p.add_argument('--labels', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    args = p.parse_args()
    compare(args.input_dir, args.labels, args.output_dir)


if __name__ == '__main__':
    main()
