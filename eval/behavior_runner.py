"""E-only resumable offline behavior analysis of the native formal run."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import sys
import time

from eval.behavior_metrics import evaluate_episode, aggregate_episodes, VERSION

WORKER = {}
# Exact hashes of the one local v1 producer whose immutable replay results may
# be reused. Its metric path is identical when no valid examine occurs.
LEGACY_CODE_HASH = '2a6004595a0809b66ef0146a0a0d1beab86c04cf6ea58ec7db4b20d72ffbd7c9'
V2_CODE_HASH = '1d2e4ec5b6b1045870fc701370ddd74012751afef795d3ef6d8467d5ac5b89c0'


def digest(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f, 'sha256').hexdigest()


def save(path, data):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)+'\n', encoding='utf8')
    temp.replace(path)


def initialize(data_dir, run_dir, output_dir, code_hash, reuse_v1=None,reuse_v2=None):
    for key in list(os.environ):
        if 'API_KEY' in key:os.environ.pop(key, None)
    os.environ.update(PYTHON_DOTENV_DISABLED='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',ALFWORLD_DATA=data_dir)
    def guard(event,args):
        if event=='socket.connect' and isinstance(args[1],tuple):raise RuntimeError('E offline behavior analysis forbids IP connections')
    sys.addaudithook(guard)
    from eval.replay_parse_cache import install
    install()
    from agent.replay import ReplaySlotEnv
    class SameGameReplay(ReplaySlotEnv):
        def reset_task(self,gamefile):
            path=str(Path(gamefile).resolve())
            if self._env is not None and self._loaded_gamefile==path:
                # Reset the identical game between arms; no recompilation.
                # Every reset observation and subsequent action is checked.
                self._fresh_start=False
                return self._pack_state(self._env.reset(),done=False)
            return super().reset_task(gamefile)
    WORKER.update(data=Path(data_dir),run=Path(run_dir),out=Path(output_dir),code_hash=code_hash,
                  reuse_v1=Path(reuse_v1) if reuse_v1 else None,
                  reuse_v2=Path(reuse_v2) if reuse_v2 else None,env=SameGameReplay())


def reusable_v2(path,source_hash,game_hash,run_key):
    """Same v2 metric algorithm; retain the actual original replay producer."""
    if not path.exists():return None
    result=json.loads(path.read_text(encoding='utf8'))
    if (result['source_sha256'],result['game_sha256'],result['run_key'],result['code_hash'],
            result['schema_version'],result['replay_matched'])!=(source_hash,game_hash,run_key,
                V2_CODE_HASH,VERSION,True):
        raise ValueError('Previous v2 result provenance mismatch')
    assert result.get('replay_producer_code_hash')
    result.update(previous_v2_result_reused=True,metrics_reused_from_code_hash=V2_CODE_HASH)
    return result


def reusable_v1(path,rows,source_hash,game_hash,run_key):
    """Carry forward exact replay provenance; rerun all valid-examine traces."""
    if not path.exists() or any(r['command'].startswith('examine ') and
            not r['is_invalid_action'] and not r['is_format_error'] for r in rows):
        return None
    result=json.loads(path.read_text(encoding='utf8'))
    if (result['source_sha256'],result['game_sha256'],result['run_key'],result['code_hash'],
            result['schema_version'],result['replay_matched'])!=(source_hash,game_hash,run_key,
                LEGACY_CODE_HASH,'e-behavior-v1',True):
        raise ValueError('Legacy replay provenance mismatch')
    result.update(schema_version=VERSION,replay_producer_code_hash=LEGACY_CODE_HASH,
                  v1_exact_replay_reused=True,
                  reuse_reason='No valid examine commands; unchanged metric execution path. Original replay producer hash retained.')
    return result


def replay_behavior(rows,env,gamefile):
    """Existing D environment, exact checks, only the truth projections needed.

    Avoid copying large raw PDDL fact lists and parsing source JSON a second
    time. ReplaySlotEnv returns new truth dicts per step; they are not mutated.
    """
    state=env.reset_task(gamefile)
    records=[dict(event='initial',feedback=state['feedback'],truth=state['truth'])]
    for row in rows:
        assert state['feedback']==row['observation']
        assert state['admissible_commands']==row['admissible_commands_before']
        assert not state['done']
        before=state['truth'];state=env.step(row['command'])
        for field in ('feedback','admissible_commands','won','done','is_invalid_action','command'):
            assert state[field]==row[field],(row['run_key'],row['step'],field)
        records.append(dict(event='step',step=row['step'],matches_log=True,command=state['command'],
                            feedback=state['feedback'],won=state['won'],truth_before=before,truth_after=state['truth']))
    return records


def calculate(job):
    from agent.prompts import split_initial_observation
    from agent.plan import build_plan
    s=job['summary'];key=hashlib.sha256(s['run_key'].encode()).hexdigest()
    out=WORKER['out']/'episodes'/f'{key}.json'
    path=WORKER['run']/s['config_id']/Path(s['log_path']).name
    if not path.resolve().is_relative_to(WORKER['run'].resolve()):raise ValueError('Unsafe source path')
    h=digest(path)
    if out.exists():
        result=json.loads(out.read_text(encoding='utf8'))
        if result['source_sha256']!=h or result['code_hash']!=WORKER['code_hash'] or result['run_key']!=s['run_key']:
            raise ValueError('Existing episode result has incompatible provenance')
        result.pop('step_records',None);return result
    rows=[json.loads(line) for line in path.read_text(encoding='utf8').splitlines() if line.strip()]
    gamefile=WORKER['data']/s['gamefile'];assert digest(gamefile)==job['game_sha256']
    result=reusable_v2(WORKER['reuse_v2']/'episodes'/f'{key}.json',h,job['game_sha256'],s['run_key']) if WORKER['reuse_v2'] else None
    if result is None:
        result=reusable_v1(WORKER['reuse_v1']/'episodes'/f'{key}.json',rows,h,job['game_sha256'],s['run_key']) if WORKER['reuse_v1'] else None
    if result is None:
        records=replay_behavior(rows,WORKER['env'],gamefile)
        _,task=split_initial_observation(rows[0]['observation'])
        target=build_plan(task).task_spec.object_type
        result=evaluate_episode(rows,records,target,max_steps=100)
        result.update(replay_producer_code_hash=WORKER['code_hash'],v1_exact_replay_reused=False)
    assert result['won']==s['won'] and result['counts']['steps']==s['steps']
    for actual,given in [('invalid_actions','invalid_actions'),('format_error_steps','format_error_steps')]:
        assert result['counts'][actual]==s[given]
    assert digest(path)==h
    result.update(source_sha256=h,game_sha256=job['game_sha256'],code_hash=WORKER['code_hash'],
                  budget_tokens=job['budget_tokens'],phase=s['phase'],replay_matched=True)
    save(out,result);result.pop('step_records');return result


def calculate_game(batch):
    results=[];failures=[]
    for job in batch:
        try:results.append(calculate(job))
        except Exception as e:failures.append(dict(run_key=job['summary']['run_key'],error_type=type(e).__name__,error=str(e)))
    return results,failures


def pooled_main(episodes):
    from collections import Counter,defaultdict
    grouped=defaultdict(list)
    for e in episodes:
        if e['repeat_id']==0 and e['budget_tokens']==1700:grouped[e['group']].append(e)
    rows=[]
    for group,batch in sorted(grouped.items()):
        assert len(batch)==274
        counts=Counter()
        for e in batch:counts.update(e['counts'])
        rows.append(dict(group=group,n_tasks=len(batch),metric_window='full recorded episode <=100 steps',
                        repeat_id=0,budget_tokens=1700,**{k:v for k,v in counts.items() if k!='episodes'},
                        repeat_search=counts['repeated_search']/len(batch),
                        loop_count=counts['loops']/len(batch),progress_rate=None,
                        progress_status='pending_D_progress_result',
                        failed_episodes=sum(e['failed'] for e in batch)))
    assert len(rows)==8 and sum(r['n_tasks'] for r in rows)==2192
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',type=Path,required=True);parser.add_argument('--data-dir',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True);parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--reuse-v1',type=Path,help='Optional exact-hash v1 cache; traces with valid examine always replay again')
    parser.add_argument('--reuse-v2',type=Path,help='Optional exact-hash original v2 results; preserves original replay producer')
    args=parser.parse_args();started=time.monotonic()
    source=Path(__file__).resolve().parents[1]
    profile=json.loads((source/'configs/verifier_final_v3_r2.json').read_text(encoding='utf8'))
    for rel,h in profile['source_sha256'].items():assert digest(source/rel)==h,rel
    summary=[json.loads(x) for x in (args.run_dir/'summary.jsonl').read_text(encoding='utf8').splitlines() if x.strip()]
    assert len(summary)==4360 and len({s['run_key'] for s in summary})==4360
    assert digest(args.run_dir/'summary.jsonl')=='16f182a604a364a1cafad6e7bfb38acecf1509fc1ab63920a7cc3d44656de05c'
    from eval.formal_run_audit import canonical_metadata
    meta,_=canonical_metadata(json.loads((args.run_dir/'run_meta.json').read_text(encoding='utf8')))
    jobs={j['config_id']:j for j in meta['config']['jobs']};games={}
    for split in ('valid_seen','valid_unseen'):
        for line in (source/f'configs/tasks/{split}.jsonl').read_text(encoding='utf8').splitlines():
            r=json.loads(line);games[r['gamefile']]=r['sha256']
    code_hash=hashlib.sha256(''.join(digest(source/p) for p in ['eval/behavior_metrics.py','eval/behavior_runner.py','eval/replay_parse_cache.py']).encode()).hexdigest()
    args.out.mkdir(parents=True,exist_ok=True);(args.out/'episodes').mkdir(exist_ok=True)
    receipt=dict(schema_version=VERSION,code_hash=code_hash,summary_sha256=digest(args.run_dir/'summary.jsonl'),
                 metadata_sha256=digest(args.run_dir/'run_meta.json'),expected_episodes=4360,api_requests=0,
                 legacy_cache_producer_code_hash=LEGACY_CODE_HASH if args.reuse_v1 else None,
                 previous_v2_producer_code_hash=V2_CODE_HASH if args.reuse_v2 else None,
                 worker_optimization='Deep-copied pure parse trees only; no facts, state, feedback or transitions cached')
    if args.reuse_v1:
        legacy=json.loads((args.reuse_v1/'input_receipt.json').read_text(encoding='utf8'))
        assert legacy['schema_version']=='e-behavior-v1' and legacy['code_hash']==LEGACY_CODE_HASH
        assert all(legacy[k]==receipt[k] for k in ('summary_sha256','metadata_sha256','expected_episodes','api_requests'))
    if args.reuse_v2:
        previous=json.loads((args.reuse_v2/'input_receipt.json').read_text(encoding='utf8'))
        assert previous['schema_version']==VERSION and previous['code_hash']==V2_CODE_HASH
        assert all(previous[k]==receipt[k] for k in ('summary_sha256','metadata_sha256','expected_episodes','api_requests'))
    header=args.out/'input_receipt.json'
    if header.exists():assert json.loads(header.read_text(encoding='utf8'))==receipt
    else:save(header,receipt)
    selected=[dict(summary=s,budget_tokens=jobs[s['config_id']]['budget_tokens'],game_sha256=games[s['gamefile']]) for s in summary]
    from collections import defaultdict
    game_batches=defaultdict(list)
    for job in selected:game_batches[job['summary']['gamefile']].append(job)
    results=[];failures=[]
    with ProcessPoolExecutor(max_workers=args.workers,mp_context=multiprocessing.get_context('spawn'),initializer=initialize,
            initargs=(str(args.data_dir.resolve()),str(args.run_dir.resolve()),str(args.out.resolve()),code_hash,
                      str(args.reuse_v1.resolve()) if args.reuse_v1 else None,
                      str(args.reuse_v2.resolve()) if args.reuse_v2 else None)) as pool:
        futures={pool.submit(calculate_game,b):game for game,b in game_batches.items()}
        for f in as_completed(futures):
            completed_results,completed_errors=f.result()
            results.extend(completed_results);failures.extend(completed_errors)
            completed=len(results)+len(failures)
            save(args.out/'progress.json',dict(completed=len(results),failed=len(failures),expected=4360,elapsed_seconds=round(time.monotonic()-started,1)))
            print('Progress',len(results),'/4360; errors',len(failures),flush=True)
    save(args.out/'failures.json',failures)
    if failures:raise SystemExit('Some episodes failed; no final aggregate certified. See private failures.json')
    result=aggregate_episodes(results)
    from collections import Counter
    result.update(input_receipt=receipt,frozen_source_hashes_verified=len(profile['source_sha256']),
                  exact_replay_episodes=len(results),main_mid_r0=pooled_main(results),duration_seconds=round(time.monotonic()-started,2),
                  unresolved_external_inputs=['D progress-rate results','C formal memory-error scores'],
                  frozen_runtime_modified=False,
                  replay_producer_counts=dict(Counter(e['replay_producer_code_hash'] for e in results)),
                  v1_exact_replays_reused=sum(e['v1_exact_replay_reused'] for e in results),
                  previous_v2_results_reused=sum(e.get('previous_v2_result_reused',False) for e in results))
    assert sum(g['steps'] for g in result['groups'])==132344
    save(args.out/'aggregate.json',result)
    # Task-level labels remain local and are not repository artifacts.
    with (args.out/'episode_labels.jsonl').open('w',encoding='utf8') as stream:
        for r in sorted(results,key=lambda r:r['run_key']):stream.write(json.dumps(r,ensure_ascii=False)+'\n')
    print('ALL 4360 EXACT REPLAYS AND E BEHAVIOR METRICS COMPLETED',flush=True)


if __name__=='__main__':main()
