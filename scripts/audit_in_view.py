"""Reproduce B13 selectors and report visibility sensitivity, with zero API calls."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.context import get_counter
from agent.memory_contract import TaskSpec
from agent.memory_render import render_memory
from agent.verifier import RULES, record_transition, select_action
from analysis.in_view_audit import POLICIES, choose, covered, evidence_flags, project, summarize_steps


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def audit(input_dir, output_dir):
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError('Use a new empty output directory; preserve earlier audits')
    index_path = input_dir / 'index.json'
    index = json.loads(index_path.read_text(encoding='utf-8'))
    counter = get_counter()
    steps, events, sources, excluded = [], [], [], []
    render_verified = 0
    for item in index:
        if item['group'] not in ('M4-V', 'M5-V'):
            continue
        path = input_dir / item['local_path']
        if digest(path) != item['sha256']:
            raise ValueError('Input checksum mismatch: ' + item['local_path'])
        rows = [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines() if x.strip()]
        sources.append({'source_member': item['source_member'], 'sha256': item['sha256'], 'steps': len(rows)})
        histories = {'verifier-v1': [], 'verifier-v3': []}
        initial = list(dict.fromkeys(re.findall(r'\b[a-z][a-z0-9_]* [1-9][0-9]*\b',
                                               rows[0]['observation'].split('Your task is to:')[0])))
        for row in rows:
            task, memory = TaskSpec(**row['task_spec']), row['memory_before']
            info = row.get('memory_render', {})
            paths = info.get('visible_paths')
            # Re-render the recorded BEFORE memory using the pinned tokenizer.
            view = render_memory(memory, row['budget_tokens'], info['format'], counter,
                                 omit=tuple(info['omitted_fields']), renderer_version=info['renderer'])
            if (view.info != info or view.truncated != row['context_truncated']
                    or counter(view.text) != row['part3_tokens']):
                raise ValueError(f'Render provenance mismatch: {item["local_path"]}:{row["step"]}')
            render_verified += 1
            rounds = row['decision']['selection_rounds']
            finals = {}
            for rnd, logged in enumerate(rounds):
                if 'audit' not in logged:
                    continue
                pool = [a['raw_command'] for a in logged['audit']]
                common = dict(initial_receptacles=initial, enabled_rules=logged.get('enabled_rules', RULES),
                              visible_paths=paths, regeneration_attempt=logged.get('regeneration_attempt', 0))
                old = select_action(pool, row['admissible_commands_before'], task, memory,
                                    history=histories['verifier-v1'], verifier_version='verifier-v1', **common)
                if old['scored_candidates'] != logged['scored_candidates'] or old['command'] != logged['command']:
                    raise ValueError('Original selector did not reproduce')
                if rnd != len(rounds) - 1 or not old['scored_candidates']:
                    continue
                if old['command'] != row['command']:
                    raise ValueError('Final pool is not the executed selector decision')
                finals = {'verifier-v1': old, 'verifier-v3': select_action(
                    pool, row['admissible_commands_before'], task, memory, history=histories['verifier-v3'],
                    verifier_version='verifier-v3', **common)}
            if not finals:
                excluded.append({'run_key': row['run_key'], 'step': row['step'], 'reason': 'no_final_scored_pool'})
            for version, selection in finals.items():
                candidates = selection['scored_candidates']
                flags = []
                for candidate in candidates:
                    candidate_flags = []
                    for p in candidate['penalties']:
                        for e in p['evidence']:
                            expected = (True if e['path'].startswith('/task') or e['path'] == '/admissible_commands_before'
                                        else covered(e['path'], paths))
                            if e['in_view'] is not expected:
                                raise ValueError('Inconsistent evidence visibility flag')
                        evs = [e['in_view'] for e in p['evidence']]
                        expected_all = False if False in evs else None if None in evs else True
                        if p['in_view'] is not expected_all:
                            raise ValueError('Inconsistent penalty visibility flag')
                        f = evidence_flags(p, paths, truncated=row['context_truncated'],
                                           omitted_fields=info['omitted_fields'], fmt=info['format'])
                        candidate_flags.append(f)
                        events.append({'version': version, 'group': row['group'], 'run_key': row['run_key'],
                                       'task_id': row['task_id'], 'step': row['step'], 'round': len(rounds) - 1,
                                       'candidate_index': candidate['candidate_index'], 'command': candidate['command'],
                                       'rule': p['rule'], 'in_view': p['in_view'], 'policy_flags': f,
                                       'outside_paths': [e['path'] for e in p['evidence'] if e['in_view'] is False]})
                    flags.append(candidate_flags)
                first = candidates[0]['command']  # first AFTER hard filtering, not raw candidate[0]
                projections = {policy: project(candidates, flags, policy) for policy in POLICIES}
                steps.append({
                    'version': version, 'group': row['group'], 'run_key': row['run_key'], 'task_id': row['task_id'],
                    'step': row['step'], 'round': len(rounds) - 1, 'budget_tokens': row['budget_tokens'],
                    'context_truncated': row['context_truncated'], 'visible_paths': paths,
                    'selected': selection['command'], 'first_admissible': first,
                    'soft_changed': selection['command'] != first, 'projections': projections,
                    'by_rule_budget_projection': {rule: project(candidates, flags, 'budget_memory_outside', only_rule=rule)
                                                  for rule in RULES},
                    'candidates': [{'command': c['command'], 'candidate_index': c['candidate_index'],
                                    'penalty': c['penalty'], 'rules': c['rules'], 'scope_flags': f}
                                   for c, f in zip(candidates, flags)],
                })
            for version, history in histories.items():
                public = ({'feedback': row['feedback'], 'admissible_after': row['admissible_commands']}
                          if version == 'verifier-v3' else {})
                history.append(record_transition(row['command'], memory, row['memory_after'], row['step'], **public))
                histories[version] = history[-5:]
    summary = {}
    for version in ('verifier-v1', 'verifier-v3'):
        summary[version] = {}
        for group in ('M4-V', 'M5-V'):
            subset = [s for s in steps if s['version'] == version and s['group'] == group]
            subevents = [e for e in events if e['version'] == version and e['group'] == group]
            by_rule = {}
            for rule in RULES:
                es = [e for e in subevents if e['rule'] == rule]
                by_rule[rule] = {'penalty_events': len(es),
                    'in_view_true': sum(e['in_view'] is True for e in es),
                    'in_view_false': sum(e['in_view'] is False for e in es),
                    'in_view_unknown': sum(e['in_view'] is None for e in es),
                    'budget_outside_events': sum(e['policy_flags']['budget_memory_outside'] is True for e in es),
                    'history_scope_outside_events': sum(e['policy_flags']['history_scope_outside'] is True for e in es),
                    'budget_only_rule_changed_steps': sum(s['by_rule_budget_projection'][rule]['status'] == 'changed' for s in subset)}
            summary[version][group] = {'denominators_and_rates': summarize_steps(subset),
                                       'penalty_scope_counts': by_rule}
    result = {'schema_version': 'd-in-view-audit-v1', 'source_index_sha256': digest(index_path),
              'source_episodes': len(sources), 'source_steps': render_verified,
              'render_and_token_counts_reproduced': render_verified, 'tokenizer': counter.info(),
              'logged_v1_scores_and_choices_reproduced': True, 'eligible_step_count_by_version':
                  dict(Counter(s['version'] for s in steps)), 'excluded_steps': excluded,
              'definitions': {
                  'primary': 'Budget-truncated declared memory evidence: remove its penalty, hold candidates/history/other scores fixed; denominator all eligible final selection steps.',
                  'secondary': 'Also report conditional rate among soft-changed steps and among budget-truncated steps.',
                  'scope': 'in_view is visibility of the complete declared evidence field, not the minimal semantic dependency of the rule.',
                  'history': 'A five-transition /history scope is not supplied as a whole in the generator prompt, independent of the part-3 budget.',
                  'unknown': 'Keep unknown penalties for a displayed choice; bound possible choices with optional removal. Unknown decisions are never silently dropped.',
                  'limits': 'Fixed historical candidate pools. V3 is a development counterfactual. No new rollout, future evidence, success claim, or tight-context extrapolation.',
              }, 'summary': summary, 'sources': sources, 'live_api_requests': 0}
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, data in [('summary.json', result), ('step_comparisons.json', steps), ('penalty_scopes.json', events),
                       ('case_studies.json', [s for s in steps if s['context_truncated']
                                             or any(p['status'] != 'unchanged' for p in s['projections'].values())])]:
        (output_dir / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'episodes': len(sources), 'source_steps': render_verified,
                      'summary': {v: {g: x['denominators_and_rates'] for g, x in groups.items()}
                                  for v, groups in summary.items()}}, indent=2))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input-dir', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    args = p.parse_args()
    audit(args.input_dir, args.output_dir)


if __name__ == '__main__':
    main()
