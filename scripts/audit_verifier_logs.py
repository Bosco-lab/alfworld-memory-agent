"""Replay genuine memory-loop logs and audit R1-R5 offline, without model calls.

The output separates factual rule-premise errors, unresolved cases, and
fixed-pool selection sensitivity. It never claims counterfactual task success.
Supplementary R3/R5 checks use admissible actions, NOT model-generated samples.
"""
import argparse
from collections import Counter
from copy import deepcopy
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.memory_contract import TaskSpec
from agent.replay import ReplaySlotEnv, load_trajectory, replay_trajectory, sha256_file, write_replay
from agent.verifier import RULES, score_action, record_transition
from analysis.verifier_audit import AUDIT_VERSION, audit_penalty, rescore_pool, summarize


def audit_episode(rows, records, report, source):
    if report['status'] != 'matched' or not report['gamefile_checksum_verified']:
        raise ValueError('Exact replay and dataset checksum are required')
    steps = [r for r in records if r.get('event') == 'step']
    if len(steps) != len(rows):
        raise ValueError('Incomplete replay')
    initial = records[0]
    events, supplementary, sensitivity, prefix = [], [], [], []
    histories = {'verifier-v1': [], 'verifier-v3': []}
    base = {'source_log': str(source), 'source_log_sha256': report['source_log_sha256'],
            'run_key': rows[0]['run_key'], 'group': rows[0]['group'], 'config_id': rows[0]['config_id'],
            'task_id': rows[0]['task_id'], 'task_type': rows[0]['task_type']}
    for row, fact in zip(rows, steps):
        if (row.get('schema_version') != 'loop-memory-v1' or row.get('log_source') != 'agent_memory_loop'
                or row.get('evaluation_role') == 'scripted_interface_test_only' or not row.get('llm_calls')):
            raise ValueError('Expected real model memory-loop logs, not fixtures or non-memory logs')
        if (not fact.get('matches_log') or fact['step'] != row['step']
                or fact['command'] != row['command'] or fact['observation_before'] != row['observation']
                or (prefix and fact['truth_before'] != prefix[-1]['truth_after'])):
            raise ValueError('Replay chain mismatch')
        task, memory, truth = TaskSpec(**row['task_spec']), row['memory_before'], fact['truth_before']
        for rnd, selection in enumerate(row['decision']['selection_rounds']):
            version = selection.get('schema_version', 'verifier-v1')
            if version not in histories:
                if not selection.get('scored_candidates'):
                    continue  # malformed regeneration contains no selector scores
                raise ValueError('Unknown verifier version in selection log')
            history = histories[version]
            candidates = selection.get('scored_candidates', [])
            corrected = deepcopy(candidates)
            for cand, fixed in zip(candidates, corrected):
                expected = score_action(cand['command'], task, memory, history=history,
                                        enabled_rules=selection.get('enabled_rules', RULES),
                                        verifier_version=version,
                                        admissible_commands=row['admissible_commands_before'])
                if (expected['rules'] != cand['rules'] or expected['penalty'] != cand['penalty']
                        or [p['reason'] for p in expected['penalties']] != [p['reason'] for p in cand['penalties']]):
                    raise ValueError(f'Logged scores do not reproduce: {source}:{row["step"]}')
                def references(penalties):
                    return [[(e['path'], e['value']) for e in p['evidence']] for p in penalties]
                if references(expected['penalties']) != references(cand['penalties']):
                    raise ValueError('Logged penalty evidence differs from recomputed before-action evidence')
                def intervals(penalties):
                    return [(p.get('trigger_version'), p.get('interval_start')) for p in penalties]
                if intervals(expected['penalties']) != intervals(cand['penalties']):
                    raise ValueError('Logged penalty interval differs from recomputed interval')
                if cand['command'] not in row['admissible_commands_before']:
                    raise ValueError('Scored inadmissible candidate')
                fixed['penalties'] = []
                for penalty in cand['penalties']:
                    judged = audit_penalty(penalty, cand['command'], task, memory, prefix, truth, initial)
                    event = {**base, 'step': row['step'], 'round': rnd,
                             'candidate_index': cand['candidate_index'], 'command': cand['command'],
                             'rule': penalty['rule'], 'logged_reason': penalty['reason'],
                             'executed': row['command'] == cand['command'], 'judgment': judged}
                    events.append(event)
                    if judged['verdict'] != 'refuted':
                        fixed['penalties'].append(penalty)
            if candidates:
                original = rescore_pool(candidates)
                if original != selection['command']:
                    raise ValueError('Logged selection does not reproduce')
                sensitivity.append({**base, 'step': row['step'], 'round': rnd, 'selected': original,
                                    'filter_only': rescore_pool(candidates, RULES),
                                    'remove_refuted_premises_only': rescore_pool(corrected),
                                    'leave_one_rule_out': {r: rescore_pool(candidates, (r,)) for r in RULES}})
        # Fill exposure gaps conservatively: these actions were available but
        # not necessarily proposed by the model. Never pool with actual events.
        for command in sorted(set(row['admissible_commands_before']) - {'help'}):
            version = row['decision'].get('verifier_version', 'verifier-v1')
            scored = score_action(command, task, memory, history=histories[version], enabled_rules=('R3', 'R5'),
                                  verifier_version=version, admissible_commands=row['admissible_commands_before'])
            for penalty in scored['penalties']:
                supplementary.append({**base, 'step': row['step'], 'command': command, 'rule': penalty['rule'],
                                      'source_kind': 'admissible_action_probe_not_model_candidate',
                                      'judgment': audit_penalty(penalty, command, task, memory, prefix, truth, initial)})
        prefix.append(fact)
        for version, history in histories.items():
            public = ({'feedback': row.get('feedback', ''), 'admissible_after': row.get('admissible_commands', [])}
                      if version == 'verifier-v3' else {})
            history.append(record_transition(row['command'], memory, row['memory_after'], row['step'], **public))
            histories[version] = history[-5:]
    return events, supplementary, sensitivity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logs', type=Path, nargs='+')
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    out = args.output_dir.resolve()
    if out.exists() and any(out.iterdir()):
        parser.error('Use a new empty output directory to preserve earlier audits')
    out.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[1]
    manifests = [json.loads(line) for split in ('train', 'valid_seen', 'valid_unseen')
                 for line in (root / f'configs/tasks/{split}.jsonl').read_text().splitlines() if line.strip()]
    hashes = {r['gamefile']: r['sha256'] for r in manifests}
    events, supplementary, sensitivity, episodes, used = [], [], [], [], set()
    env = ReplaySlotEnv()
    try:
        for number, path in enumerate(args.logs, 1):
            rows = load_trajectory(path)
            if rows[0]['run_key'] in used:
                raise ValueError('Duplicate run_key: do not count copied logs twice')
            used.add(rows[0]['run_key'])
            game = rows[0]['gamefile']
            if game not in hashes:
                raise ValueError('Game missing from dataset manifest')
            records, replay = replay_trajectory(path, args.data_dir, env=env, expected_game_sha256=hashes[game])
            write_replay(records, out / f'episode_{number:02d}.replay.jsonl')
            actual, extra, choices = audit_episode(rows, records, replay, path.resolve())
            events.extend(actual); supplementary.extend(extra); sensitivity.extend(choices)
            episodes.append({'source_log': str(path.resolve()), 'run_key': rows[0]['run_key'],
                             'group': rows[0]['group'], 'task_id': rows[0]['task_id'],
                             'task_type': rows[0]['task_type'], 'steps': len(rows), 'success': rows[-1]['won'],
                             'prompt_version': rows[0].get('prompt_version'),
                             'config_id': rows[0]['config_id'], 'replay': replay})
            print(f'{number}/{len(args.logs)} {path.name}: {len(rows)} steps matched; {len(actual)} penalties', flush=True)
    finally:
        env.close()
    summary = {'version': AUDIT_VERSION, 'api_requests': 0, 'episodes': episodes,
               'episode_count': len(episodes), 'steps': sum(e['steps'] for e in episodes),
               'unique_tasks': len({e['task_id'] for e in episodes}),
               'task_types': dict(Counter(e['task_type'] for e in episodes)),
               'actual_penalties': summarize(events), 'supplementary_R3_R5': summarize(supplementary),
               'formal_action_necessity_false_penalty_rate': None,
               'selection_sensitivity': {'pools': len(sensitivity),
                  'different_from_filter_only': sum(x['selected'] != x['filter_only'] for x in sensitivity),
                  'changed_if_refuted_premises_removed': sum(x['selected'] != x['remove_refuted_premises_only'] for x in sensitivity),
                  'changed_if_rule_removed': {r: sum(x['selected'] != x['leave_one_rule_out'][r] for x in sensitivity) for r in RULES}},
               'limitations': ['Historical development trajectories; not independent test tasks or current p3 performance.',
                    'Premise error rate is refuted/(supported+refuted); undetermined excluded and coverage reported.',
                    'Supported rule premises do not establish that an action is unnecessary for every policy.',
                    'No necessity oracle/annotations: formal false-penalty rate remains null.',
                    'Supplementary admissible-action probes are not actual model candidate exposures.',
                    'Fixed-pool rescoring does not estimate changed-rollout success.'],
               'code_sha256': {str(p.relative_to(root)): sha256_file(p) for p in
                     (root/'analysis/verifier_audit.py', root/'agent/verifier.py', root/'agent/replay.py', Path(__file__).resolve())}}
    for name, value in [('summary.json', summary), ('penalties.json', events),
                        ('supplementary.json', supplementary), ('selection_sensitivity.json', sensitivity)]:
        (out/name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    with (out/'penalties.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        fields = ['group','config_id','task_id','step','round','candidate_index','command','rule','executed','verdict','reason_code']
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for event in events:
            writer.writerow({k: event.get(k, event['judgment'].get(k)) for k in fields})
    lines = ['OFFLINE R1-R5 PREMISE AUDIT', f'Episodes={len(episodes)}, steps={summary["steps"]}, API requests=0',
             'Actual model candidate penalties (supported / refuted / undetermined):']
    for rule, values in summary['actual_penalties'].items():
        lines.append(f'{rule}: {values["penalties"]} penalties; {values["supported"]} / {values["refuted"]} / {values["undetermined"]}')
    lines += ['Supplementary R3/R5 admissible-action probes: ' + json.dumps(summary['supplementary_R3_R5']),
              'Selection sensitivity: ' + json.dumps(summary['selection_sensitivity']), *summary['limitations']]
    (out/'REPORT.txt').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print('\n'.join(lines[:8]), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
