"""Offline replay, selector reproduction, premise audit and SC verification.

Uses frozen production functions on recorded inputs, never an LLM transport.
Ground truth is confined to offline premise evaluation after reproducing choice.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from copy import deepcopy
import gzip
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import re
import sys
import time
import traceback

sys.dont_write_bytecode = True
STATE = {}


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def offline_guard():
    for key in list(os.environ):
        if 'API_KEY' in key or key in {'OPENAI_ACCESS_TOKEN', 'ANTHROPIC_AUTH_TOKEN'}:
            os.environ.pop(key, None)
    os.environ.update(PYTHON_DOTENV_DISABLED='1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                      TOKENIZERS_PARALLELISM='false')
    attempts = []
    def guard(event, args):
        if event == 'socket.connect' and isinstance(args[1], tuple):
            attempts.append(event)
            raise RuntimeError('This audit forbids IP connections')
    sys.addaudithook(guard)
    return attempts


def initialize(repo, data_dir, input_dir, output_dir, audit_sha):
    attempts = offline_guard()
    os.environ['ALFWORLD_DATA'] = data_dir
    sys.path.insert(0, repo)
    from agent.context import get_counter
    from agent.replay import ReplaySlotEnv
    hashes = {}
    for split in ('valid_seen', 'valid_unseen'):
        path = Path(repo) / 'configs/tasks' / f'{split}.jsonl'
        expected = {'valid_seen': 'f58904bbc7106b6a0c227c8a859c74c4ad22e28be4766d98c4dcefdc875bc21d',
                    'valid_unseen': 'f6e4e2b466a8a1e476590373d3c03ee161d19a0abec3f8948f8cad5449195dac'}[split]
        assert digest(path) == expected, split
        for line in path.read_text().splitlines():
            if line.strip():
                item = json.loads(line)
                hashes[item['gamefile']] = item['sha256']
    STATE.update(repo=Path(repo), data_dir=Path(data_dir), input_dir=Path(input_dir),
                 output_dir=Path(output_dir), hashes=hashes, env=ReplaySlotEnv(),
                 counter=get_counter(), attempts=attempts, audit_sha=audit_sha)


def decode_generation(log):
    from agent.generator import Candidate, GenerationResult
    return GenerationResult(
        thought=log['thought'], candidates=[Candidate(**candidate) for candidate in log['candidates']],
        format_error=log['format_error_step'], repaired=log['repaired'], purpose=log['purpose'],
        sample_idx=log['sample_idx'], temperature=log['temperature'], n_returned=log['n_returned'],
        n_dropped=log['n_dropped'], errors=log['parse_errors'], calls=log['llm_calls'])


class RecordedGenerator:
    """Replay parsed recorded responses; no client, network, repair or sampling."""
    def __init__(self, generations, group):
        self.entries = [decode_generation(g) for g in generations]
        self.used = 0
        self.k = 1 if group == 'M4-SC' else 3

    def next(self, purpose):
        entry = self.entries[self.used]
        assert entry.purpose == purpose
        self.used += 1
        return deepcopy(entry)

    def generate(self, *args, **kwargs):
        return self.next('generate')

    def sample(self, *args, **kwargs):
        return [self.next('generate') for _ in range(3)]

    def regenerate(self, *args, **kwargs):
        return self.next('regenerate')


def check_vote_independently(generations, logged, normalize):
    assert [g['sample_idx'] for g in generations] == [0, 1, 2]
    votes = [(g['sample_idx'], normalize(g['candidates'][0]['command'])) for g in generations
             if not g['format_error_step'] and g['candidates']]
    counts = Counter(command for _, command in votes)
    majorities = [command for command, n in counts.items() if n >= 2]
    selected = majorities[0] if majorities else votes[0][1] if votes else 'look'
    first = normalize(generations[0]['candidates'][0]['command']) if generations[0]['candidates'] else 'look'
    assert selected == logged['command']
    assert dict(counts) == logged['vote_counts']
    assert bool(majorities) == logged['majority']
    assert (len(votes) == 3 and len(counts) == 1) == logged['unanimous']
    assert (selected != first) == logged['changed_from_sample0']
    return first


def audit_one(item):
    from agent.decision import decide_step
    from agent.env import normalize_command
    from agent.memory_contract import TaskSpec
    from agent.memory_render import render_memory
    from agent.replay import replay_trajectory
    from agent.verifier import RULES, record_transition
    from analysis.verifier_audit import audit_penalty, rescore_pool
    from analysis.in_view_audit import POLICIES, covered, evidence_flags, project

    started = time.monotonic()
    identifier = item['episode_id']
    destination = STATE['output_dir'] / 'episodes' / f'{identifier}.json.gz'
    if destination.exists():
        with gzip.open(destination, 'rt', encoding='utf-8') as stream:
            previous = json.load(stream)
        assert previous['source_sha256'] == item['sha256']
        assert previous['audit_sha256'] == STATE['audit_sha']
        return {'episode_id': identifier, 'status': 'cached', 'group': item['summary']['group'],
                'steps': item['summary']['steps']}
    path = STATE['input_dir'] / item['local_path']
    assert digest(path) == item['sha256'], identifier
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    summary = item['summary']
    assert len(rows) == summary['steps']
    assert [row['step'] for row in rows] == list(range(1, len(rows) + 1))
    assert all(row['run_key'] == summary['run_key'] and row['group'] == summary['group'] for row in rows)
    assert rows[-1]['won'] == summary['won']
    records, replay = replay_trajectory(path, STATE['data_dir'], env=STATE['env'],
                                      expected_game_sha256=STATE['hashes'][summary['gamefile']])
    assert replay['status'] == 'matched' and replay['matched_steps'] == len(rows), replay['first_mismatch']
    facts = [row for row in records if row.get('event') == 'step']
    assert len(facts) == len(rows)
    initial = records[0]
    initial_receptacles = list(dict.fromkeys(re.findall(r'\b[a-z][a-z0-9_]* [1-9][0-9]*\b',
                               rows[0]['observation'].split('Your task is to:')[0])))
    history, prefix, steps, events, views = [], [], [], [], []
    counter = STATE['counter']
    for row, fact in zip(rows, facts):
        info = row['memory_render']
        view = render_memory(row['memory_before'], row['budget_tokens'], info['format'], counter,
                             omit=tuple(info['omitted_fields']), renderer_version=info['renderer'])
        assert view.info == info and view.truncated == row['context_truncated']
        assert counter(view.text) == row['part3_tokens']
        task = TaskSpec(**row['task_spec'])
        generator = RecordedGenerator(row['decision']['generations'], row['group'])
        decision = decide_step(generator, [], group=row['group'], task_id=row['task_id'], step=row['step'],
            admissible_commands=row['admissible_commands_before'], repeat_id=row['repeat_id'],
            task=task, memory=row['memory_before'], history=history, initial_receptacles=initial_receptacles,
            visible_paths=info['visible_paths'], enabled_rules=RULES, verifier_version='verifier-v3')
        actual = decision.to_log()
        if actual != row['decision']:
            fields = sorted(k for k in set(actual) | set(row['decision']) if actual.get(k) != row['decision'].get(k))
            raise AssertionError(f'Decision mismatch {identifier}:{row["step"]} fields={fields}')
        assert generator.used == len(generator.entries)
        assert normalize_command(decision.command) == row['command']
        assert decision.format_error == row['is_format_error']
        base = {key: row[key] for key in ('run_key', 'group', 'config_id', 'task_id', 'task_type', 'split', 'repeat_id', 'step')}
        base.update(episode_id=identifier, phase=summary['phase'])
        stat = {**base, 'command': row['command'], 'feedback': row['feedback'],
                'won_after': row['won'], 'is_invalid_action': row['is_invalid_action'],
                'format_error': row['is_format_error'], 'context_truncated': row['context_truncated'],
                'memory_update_failed': row['memory_update']['failed'],
                'illegal_memory_operations': len(row['memory_update']['illegal_operations']),
                'logical_calls': len(row['llm_calls']), 'actual_request_attempts': row['request_attempts'],
                'actual_cost_yuan': row['cost_yuan_actual'],
                'calls_by_purpose': dict(Counter(call['purpose'] for call in row['llm_calls'])),
                'regeneration_used': actual['regeneration_used'],
                'regeneration_blocked': actual['regeneration_blocked'],
                'fallback_rule': actual['fallback_rule']}
        if row['group'] == 'M4-SC':
            first = check_vote_independently(actual['generations'], actual['sc'], normalize_command)
            selected = actual['command']
            stat.update(sc=actual['sc'], first_sample_command=first,
                        first_sample_admissible=first in row['admissible_commands_before'],
                        selected_admissible=selected in row['admissible_commands_before'])
        else:
            assert actual.get('verifier_version') == 'verifier-v3'
            stat.update(changed_from_initial_first=actual.get('changed_from_initial_first'),
                        final_status=actual.get('final_selection', {}).get('status'),
                        initial_first_admissible=None, soft_changed=False, soft_eligible=False,
                        scored_candidates=0, filtered_candidates=0, penalty_events=0,
                        selected_penalized=False, triggered_rules=[])
            triggered = set()
            final_candidates = []
            final_flags = []
            final_corrected = []
            rounds = actual['selection_rounds']
            for rnd, selection in enumerate(rounds):
                candidates = selection.get('scored_candidates', [])
                if 'schema_version' in selection:
                    assert selection['schema_version'] == 'verifier-v3'
                    assert selection['enabled_rules'] == list(RULES)
                if rnd == 0:
                    stat['initial_first_admissible'] = selection.get('first_candidate_admissible')
                stat['scored_candidates'] += len(candidates)
                stat['filtered_candidates'] += selection.get('counts', {}).get('not_admissible', 0)
                flags, corrected = [], deepcopy(candidates)
                for candidate, fixed in zip(candidates, corrected):
                    fixed['penalties'] = []
                    candidate_flags = []
                    for penalty in candidate['penalties']:
                        flags_for_penalty = evidence_flags(penalty, info['visible_paths'],
                            truncated=row['context_truncated'], omitted_fields=info['omitted_fields'], fmt=info['format'])
                        for evidence in penalty['evidence']:
                            expected = (True if evidence['path'].startswith('/task') or evidence['path'] == '/admissible_commands_before'
                                        else covered(evidence['path'], info['visible_paths']))
                            assert evidence['in_view'] is expected
                        candidate_flags.append(flags_for_penalty)
                        judgment = audit_penalty(penalty, candidate['command'], task, row['memory_before'],
                                                 prefix, fact['truth_before'], initial)
                        events.append({**base, 'round': rnd, 'candidate_index': candidate['candidate_index'],
                            'command': candidate['command'], 'rule': penalty['rule'], 'penalty': penalty['penalty'],
                            'logged_reason': penalty['reason'], 'in_view': penalty['in_view'],
                            'policy_flags': flags_for_penalty, 'judgment': judgment,
                            'executed': candidate['command'] == row['command'],
                            'outside_paths': [e['path'] for e in penalty['evidence'] if e['in_view'] is False],
                            'logged_evidence': penalty['evidence']})
                        triggered.add(penalty['rule'])
                        stat['penalty_events'] += 1
                        if judgment['verdict'] != 'refuted':
                            fixed['penalties'].append(penalty)
                    flags.append(candidate_flags)
                if rnd == len(rounds)-1 and candidates:
                    assert rescore_pool(candidates) == row['command']
                    final_candidates, final_flags, final_corrected = candidates, flags, corrected
            stat['triggered_rules'] = sorted(triggered)
            if final_candidates:
                first = final_candidates[0]['command']
                chosen = next(candidate for candidate in final_candidates if candidate['command'] == row['command'])
                stat.update(soft_eligible=True, soft_changed=first != row['command'],
                            first_admissible=first, selected_penalized=chosen['penalty'] > 0,
                            final_candidates=[{k:c[k] for k in ('command','candidate_index','penalty','rules')} for c in final_candidates],
                            choice_without_refuted_premises=rescore_pool(final_corrected),
                            leave_one_rule_out={rule:rescore_pool(final_candidates,(rule,)) for rule in RULES})
                views.append({**base, 'version':'verifier-v3', 'budget_tokens':row['budget_tokens'],
                    'context_truncated':row['context_truncated'], 'selected':row['command'], 'first_admissible':first,
                    'soft_changed':first != row['command'],
                    'projections':{policy:project(final_candidates,final_flags,policy) for policy in POLICIES},
                    'by_rule_budget_projection':{rule:project(final_candidates,final_flags,'budget_memory_outside',only_rule=rule) for rule in RULES}})
        steps.append(stat)
        prefix.append(fact)
        history.append(record_transition(row['command'], row['memory_before'], row['memory_after'], row['step'],
                                         feedback=row['feedback'], admissible_after=row['admissible_commands']))
        history = history[-5:]
    # Use flattened calls only; nested generations are duplicate audit copies.
    for field in ('request_attempts', 'format_error_steps', 'invalid_actions'):
        observed = sum({'request_attempts':s['actual_request_attempts'], 'format_error_steps':int(s['format_error']),
                        'invalid_actions':int(s['is_invalid_action'])}[field] for s in steps)
        assert observed == summary[field], (identifier,field,observed,summary[field])
    assert abs(sum(s['actual_cost_yuan'] for s in steps)-summary['cost_yuan_actual']) < 1e-7
    assert not STATE['attempts']
    replay.pop('source_log')
    result = {'schema_version':'d-formal-episode-audit-v1', 'episode_id':identifier,
              'source_member':item['source_member'], 'source_sha256':item['sha256'],
              'audit_sha256':STATE['audit_sha'], 'summary':{k:v for k,v in summary.items() if k not in ('log_path',)},
              'replay':replay, 'renderings_verified':len(rows), 'decisions_reproduced':len(rows),
              'tokenizer':counter.info(), 'step_audits':steps, 'penalty_events':events,
              'visibility_steps':views, 'live_model_requests':0, 'blocked_ip_connections':len(STATE['attempts'])}
    temporary = destination.with_suffix('.tmp')
    with gzip.open(temporary,'wt',encoding='utf-8',newline='\n') as stream:
        json.dump(result,stream,ensure_ascii=False,separators=(',',':'))
    temporary.replace(destination)
    return {'episode_id':identifier,'status':'passed','group':summary['group'],'steps':len(rows),
            'penalties':len(events),'seconds':round(time.monotonic()-started,2)}


def worker(item):
    try:
        return audit_one(item)
    except Exception as exc:
        return {'episode_id':item['episode_id'],'status':'failed','group':item['summary']['group'],
                'error_type':type(exc).__name__,'error':str(exc),'traceback':traceback.format_exc()}


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--data-dir',type=Path,required=True)
    p.add_argument('--input-dir',type=Path,required=True)
    p.add_argument('--output-dir',type=Path,required=True)
    p.add_argument('--workers',type=int,default=2)
    p.add_argument('--pilot',action='store_true')
    args=p.parse_args()
    offline_guard()
    args.repo=args.repo.resolve();args.input_dir=args.input_dir.resolve();args.output_dir=args.output_dir.resolve()
    profile=args.repo/'configs/verifier_final_v3_r2.json'
    assert digest(profile)=='59c0ef6cd9f447517fdc49356367b8711eeb321d5bf60eaa4970f5a2dd223ab8'
    locked=json.loads(profile.read_text())
    for name,h in locked['source_sha256'].items():assert digest(args.repo/name)==h,name
    index=json.loads((args.input_dir/'index.json').read_text())
    if args.pilot:
        index=[max((i for i in index if i['summary']['group']==g),key=lambda i:i['summary']['steps'])
               for g in ('M4-V','M5-V','M4-SC')]
    (args.output_dir/'episodes').mkdir(parents=True,exist_ok=True)
    script_sha=digest(__file__)
    started=time.monotonic();results=[]
    initargs=tuple(map(str,(args.repo,args.data_dir,args.input_dir,args.output_dir)))+(script_sha,)
    with (args.output_dir/'progress.jsonl').open('a',encoding='utf-8') as log:
        with ProcessPoolExecutor(max_workers=args.workers,mp_context=multiprocessing.get_context('spawn'),
                                 initializer=initialize,initargs=initargs) as pool:
            futures=[pool.submit(worker,item) for item in index]
            for future in as_completed(futures):
                result=future.result();results.append(result)
                log.write(json.dumps(result,ensure_ascii=False)+'\n');log.flush()
                if len(results)%20==0 or result['status']=='failed' or args.pilot:
                    print(json.dumps({'completed':len(results),'total':len(index),
                                      'failed':sum(r['status']=='failed' for r in results),'last':result},ensure_ascii=False),flush=True)
    receipt={'schema_version':'d-formal-run-receipt-v1','expected_episodes':len(index),
             'completed_episodes':sum(r['status']!='failed' for r in results),
             'failures':[r for r in results if r['status']=='failed'],
             'verified_steps':sum(r.get('steps',0) for r in results if r['status']!='failed'),
             'profile_sha256':digest(profile),'frozen_sources_verified':len(locked['source_sha256']),
             'audit_script_sha256':script_sha,'input_index_sha256':digest(args.input_dir/'index.json'),
             'python':sys.version.split()[0],'workers':args.workers,
             'duration_seconds':round(time.monotonic()-started,2),'live_model_requests':0}
    (args.output_dir/'run_receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(receipt,ensure_ascii=False),flush=True)
    return 1 if receipt['failures'] else 0

if __name__=='__main__':raise SystemExit(main())
