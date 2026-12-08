"""Replay every recorded action and score all formal tasks offline; no API calls."""
from __future__ import annotations
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
import gzip
import hashlib
from importlib.metadata import version
import json
import multiprocessing
import os
from pathlib import Path
import sys
import time
import traceback

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True
from analysis.task_progress import ProgressSpec, ProgressTracker, validate_goal, VERSION, LOOK

PROFILE_SHA = '59c0ef6cd9f447517fdc49356367b8711eeb321d5bf60eaa4970f5a2dd223ab8'
STATE = {}


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_json(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix+'.tmp')
    temporary.write_bytes((json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode())
    temporary.replace(path)


def offline_guard():
    for key in list(os.environ):
        if 'API_KEY' in key or key in {'OPENAI_ACCESS_TOKEN', 'ANTHROPIC_AUTH_TOKEN'}:
            os.environ.pop(key, None)
    os.environ.update(PYTHON_DOTENV_DISABLED='1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
    def guard(event, args):
        if event == 'socket.connect' and isinstance(args[1], tuple):
            raise RuntimeError('This offline scorer forbids IP connections')
    sys.addaudithook(guard)


def preflight(data_dir, input_dir, output_dir):
    profile = REPO/'configs/verifier_final_v3_r2.json'
    if digest(profile) != PROFILE_SHA:
        raise ValueError('Frozen profile changed')
    frozen = json.loads(profile.read_text())
    for name, h in frozen['source_sha256'].items():
        if digest(REPO/name) != h:
            raise ValueError(f'Frozen source changed: {name}')
    source_hashes = {name: digest(REPO/name) for name in (
        'analysis/task_progress.py', 'scripts/score_formal_progress.py', 'configs/task_progress_v1.json')}
    fingerprint = hashlib.sha256(json.dumps(source_hashes, sort_keys=True).encode()).hexdigest()
    games = {}
    for split in ('valid_seen', 'valid_unseen'):
        path = REPO/'configs/tasks'/f'{split}.jsonl'
        expected = {'valid_seen':'f58904bbc7106b6a0c227c8a859c74c4ad22e28be4766d98c4dcefdc875bc21d',
                    'valid_unseen':'f6e4e2b466a8a1e476590373d3c03ee161d19a0abec3f8948f8cad5449195dac'}[split]
        assert digest(path) == expected
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            gamefile = (data_dir/row['gamefile']).resolve()
            assert gamefile.is_relative_to(data_dir) and digest(gamefile) == row['sha256']
            folder = Path(row['gamefile']).parent.parent.name.split('-')
            spec = (ProgressSpec(row['task_type'],folder[1].lower(),lamp_type=folder[3].lower())
                    if row['task_type'] == LOOK else ProgressSpec(row['task_type'],folder[1].lower(),folder[3].lower()))
            problem = json.loads(gamefile.read_text())['pddl_problem']
            expression = validate_goal(spec, problem)
            games[row['gamefile']] = {'task_id':row['task_id'],'split':split,'task_type':row['task_type'],
                'gamefile_sha256':row['sha256'],'spec':asdict(spec),
                'pddl_goal_sha256':hashlib.sha256(json.dumps(expression,sort_keys=True).encode()).hexdigest(),
                'denominator':spec.denominator}
    assert len(games) == 274
    index = json.loads((input_dir/'index.json').read_text(encoding='utf-8'))
    assert len(index) == 4360 and sum(i['summary']['steps'] for i in index) == 132344
    for item in index:
        row = item['summary']; game = games[row['gamefile']]
        assert all(row[k] == game[k] for k in ('task_id','split','task_type'))
        assert row['won'] or row['steps'] == 100
    out = {'schema_version':VERSION,'profile_sha256':PROFILE_SHA,
           'frozen_sources_verified':len(frozen['source_sha256']),'source_sha256':source_hashes,
           'scorer_fingerprint':fingerprint,'input_index_sha256':digest(input_dir/'index.json'),
           'supported_games':len(games),'task_types':dict(Counter(g['task_type'] for g in games.values())),
           'milestone_denominators':dict(Counter(g['denominator'] for g in games.values())),
           'expected_episodes':len(index),'expected_steps':132344,'model_api_requests':0}
    write_json(output_dir/'preflight.json', out)
    write_json(output_dir/'game_goal_manifest.json', games)
    return index, games, out


def initialize(data_dir, input_dir, output_dir, fingerprint, games):
    offline_guard()
    os.environ['ALFWORLD_DATA'] = data_dir
    from agent.replay import ReplaySlotEnv
    STATE.update(data_dir=Path(data_dir),input_dir=Path(input_dir),output_dir=Path(output_dir),
                 fingerprint=fingerprint,games=games,env=ReplaySlotEnv())


def score_one(item):
    from agent.plan import build_plan
    from agent.prompts import split_initial_observation
    from agent.replay import replay_trajectory
    dest = STATE['output_dir']/'episodes'/(item['episode_id']+'.json.gz')
    if dest.exists():
        with gzip.open(dest,'rt',encoding='utf-8') as stream:
            cached = json.load(stream)
        assert cached['source_log_sha256'] == item['sha256']
        assert cached['scorer_fingerprint'] == STATE['fingerprint']
        return {'episode_id':item['episode_id'],'status':'cached','steps':cached['steps']}
    source = STATE['input_dir']/item['local_path']
    assert digest(source) == item['sha256']
    game = STATE['games'][item['summary']['gamefile']]
    records, replay = replay_trajectory(source, STATE['data_dir'], env=STATE['env'],
                                      expected_game_sha256=game['gamefile_sha256'])
    if replay['status'] != 'matched':
        raise ValueError('Replay diverged: '+json.dumps(replay['first_mismatch']))
    initial = records[0]
    _, instruction = split_initial_observation(initial['feedback'])
    public_plan = build_plan(instruction)
    spec = ProgressSpec(**public_plan.task_spec.to_dict())
    assert asdict(spec) == game['spec'], 'Task instruction disagrees with pinned goal'
    assert len(public_plan.subgoals) == spec.denominator
    assert [g['kind'] for g in public_plan.subgoals] == list(spec.kinds) * (2 if spec.denominator == 6 else 1)
    tracker = ProgressTracker(spec, initial['truth'], initial['feedback'], initial['admissible_commands'])
    first = tracker.snapshot(initial['truth'])
    assert not first['goal_satisfied'], 'Unexpected initially solved task'
    snapshots = []
    for row in records[1:-1]:
        snapshot = tracker.advance(step=row['step'],command=row['command'],truth_before=row['truth_before'],
            truth_after=row['truth_after'],feedback=row['feedback'],admissible_commands=row['admissible_commands_after'],
            is_invalid_action=row['is_invalid_action'],matches_log=row['matches_log'])
        assert snapshot['goal_satisfied'] == row['won'], f'Goal/facts mismatch at step {row["step"]}'
        assert (snapshot['numerator'] == snapshot['denominator']) == row['won'], f'Full progress/won mismatch at step {row["step"]}'
        snapshots.append(dict(snapshot,command=row['command'],won=row['won'],is_invalid_action=row['is_invalid_action']))
    assert len(snapshots) == item['summary']['steps'] == replay['matched_steps']
    assert snapshots[-1]['won'] == item['summary']['won']
    at30 = snapshots[min(30,len(snapshots))-1]
    assert len(snapshots) >= 30 or at30['won'], 'No unobserved failure-state carry-forward'
    summary = item['summary']
    result = {k:summary[k] for k in ('run_key','config_id','group','phase','split','repeat_id','task_id','task_type','gamefile','steps','won')}
    result.update(schema_version=VERSION,episode_id=item['episode_id'],budget_tokens=item['budget_tokens'],
        max_steps=100,source_member=item['source_member'],source_log_sha256=item['sha256'],
        gamefile_sha256=game['gamefile_sha256'],scorer_fingerprint=STATE['fingerprint'],
        task_spec=asdict(spec),denominator=spec.denominator,initial=first,at30=at30,final=snapshots[-1],
        at30_carried_success=len(snapshots)<30,progress_decrease_steps=sum(
            b['numerator']<a['numerator'] for a,b in zip([first]+snapshots,snapshots)),
        goal_checks=len(snapshots),replay_matched=True,steps_detail=snapshots,model_api_requests=0)
    dest.parent.mkdir(parents=True,exist_ok=True)
    temporary=dest.with_suffix('.tmp')
    with gzip.open(temporary,'wt',encoding='utf-8',newline='\n') as stream:
        json.dump(result,stream,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    temporary.replace(dest)
    return {'episode_id':item['episode_id'],'status':'passed','steps':len(snapshots),
            'group':summary['group'],'won':summary['won'],'progress':result['final']['progress_rate']}


def worker(item):
    try:
        return score_one(item)
    except Exception as exc:
        return {'episode_id':item['episode_id'],'status':'error','steps':0,
                'error_type':type(exc).__name__,'error':str(exc),'traceback':traceback.format_exc()}


def choose_pilot(index):
    chosen={}
    for field in ('group','task_type'):
        for value in sorted({x['summary'][field] for x in index}):
            for won in (False,True):
                candidates=[x for x in index if x['summary'][field]==value and x['summary']['won']==won]
                if candidates:
                    item=max(candidates,key=lambda x:x['summary']['steps'])
                    chosen[item['episode_id']]=item
    return list(chosen.values())


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-dir',type=Path,required=True);p.add_argument('--input-dir',type=Path,required=True)
    p.add_argument('--output-dir',type=Path,required=True);p.add_argument('--workers',type=int,default=4)
    p.add_argument('--pilot',action='store_true');p.add_argument('--preflight-only',action='store_true')
    args=p.parse_args();offline_guard()
    args.data_dir=args.data_dir.resolve();args.input_dir=args.input_dir.resolve();args.output_dir=args.output_dir.resolve()
    index,games,receipt=preflight(args.data_dir,args.input_dir,args.output_dir)
    print(json.dumps(receipt),flush=True)
    if args.preflight_only:return 0
    selected=choose_pilot(index) if args.pilot else index
    start=time.monotonic();results=[]
    args.output_dir.mkdir(parents=True,exist_ok=True)
    initargs=(str(args.data_dir),str(args.input_dir),str(args.output_dir),receipt['scorer_fingerprint'],games)
    with (args.output_dir/'worker_progress.jsonl').open('a',encoding='utf-8') as log:
        with ProcessPoolExecutor(max_workers=args.workers,mp_context=multiprocessing.get_context('spawn'),
                                 initializer=initialize,initargs=initargs) as pool:
            futures=[pool.submit(worker,item) for item in selected]
            for future in as_completed(futures):
                result=future.result();results.append(result)
                log.write(json.dumps(result,ensure_ascii=False)+'\n');log.flush()
                if args.pilot or len(results)%100==0 or result['status']=='error':
                    print(json.dumps({'completed':len(results),'total':len(selected),
                        'errors':sum(r['status']=='error' for r in results),'last':result},ensure_ascii=False),flush=True)
    final=dict(receipt,expected_episodes=len(selected),expected_steps=sum(i['summary']['steps'] for i in selected),
        scored_episodes=sum(r['status']!='error' for r in results),verified_steps=sum(r['steps'] for r in results),
        failures=[r for r in results if r['status']=='error'],seconds=round(time.monotonic()-start,2),
        python=sys.version.split()[0],workers=args.workers,pilot=args.pilot,
        packages={name:version(name) for name in ('alfworld','textworld')})
    write_json(args.output_dir/'run_receipt.json',final)
    print(json.dumps(final),flush=True)
    return 1 if final['failures'] else 0


if __name__ == '__main__':raise SystemExit(main())
