"""Independently verify delivered JSON exports; stdlib only, no project imports.

This checks identities, windows, all step arithmetic and every aggregate. It
does not replace the scorer's environment replay. --core adds a comparison to
A's original summary, whose archive hash is pinned below.
"""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import gzip
import hashlib
import json
from pathlib import Path
import zipfile


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def ratio(snapshot):
    n, d = snapshot['numerator'], snapshot['denominator']
    assert type(n) is int and type(d) is int and d in (3, 4, 6) and 0 <= n <= d
    value = Fraction(n, d)
    assert float(value) == snapshot['progress_rate']
    assert n == sum(sum(a['milestones'].values()) for a in snapshot['assignment'])
    assert len({a['object'] for a in snapshot['assignment']}) == len(snapshot['assignment'])
    for obj in snapshot['assignment']:
        assert all(type(v) is bool for v in obj['milestones'].values())
        for key in ('first_seen', 'first_taken'):
            if obj[key] is not None:
                assert 0 <= obj[key]['step'] <= snapshot['step']
    assert (value == 1) == snapshot['goal_satisfied']
    if 'won' in snapshot:
        assert (value == 1) == snapshot['won']
    return value


def stats(rows, endpoint):
    values = [Fraction(r[endpoint]['numerator'], r[endpoint]['denominator']) for r in rows]
    total = sum(values, Fraction())
    den = sum(r[endpoint]['denominator'] for r in rows)
    num = sum(r[endpoint]['numerator'] for r in rows)
    return dict(n_episodes=len(rows), mean_progress=float(total/len(rows)) if rows else None,
        sum_episode_fractions=dict(numerator=total.numerator, denominator=total.denominator),
        macro_denominator_episodes=len(rows), milestones_completed=num, milestones_possible=den,
        micro_fraction_not_primary=num/den if den else None,
        full_progress_episodes=sum(v == 1 for v in values), zero_progress_episodes=values.count(0),
        denominator_histogram=dict(Counter(str(r[endpoint]['denominator']) for r in rows)))


def check_group(actual, rows):
    assert actual['n_scored'] == len(rows)
    assert actual['n_unique_tasks'] == len({(r['split'], r['task_id']) for r in rows})
    assert actual['steps_replayed'] == sum(r['steps'] for r in rows)
    assert actual['regression_episodes'] == sum(r['progress_decrease_steps'] > 0 for r in rows)
    assert actual['regression_steps'] == sum(r['progress_decrease_steps'] for r in rows)
    for label, endpoint, selected in (
        ('all_final', 'final', rows), ('failed_final', 'final', [r for r in rows if not r['won']]),
        ('all_at30', 'at30', rows), ('failed_at30', 'at30', [r for r in rows if not r['at30']['won']])):
        assert actual[label] == stats(selected, endpoint), label


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-dir', type=Path, required=True)
    p.add_argument('--receipt', type=Path, required=True)
    p.add_argument('--core', type=Path)
    args = p.parse_args(); data = args.data_dir
    with gzip.open(data/'episode_progress.jsonl.gz', 'rt', encoding='utf-8') as stream:
        rows = [json.loads(line) for line in stream]
    by_id = {r['episode_id']: r for r in rows}
    assert len(rows) == len(by_id) == 4360
    assert len({(r['run_key'], r['task_id'], r['repeat_id']) for r in rows}) == 4360
    count = Counter(); regressions = Counter(); previous = {}
    for row in rows:
        assert row['replay_matched'] and row['model_api_requests'] == 0 and row['max_steps'] == 100
        for endpoint in ('initial', 'at30', 'final'):
            ratio(row[endpoint])
        previous[row['episode_id']] = row['initial']['numerator']
    with gzip.open(data/'step_progress.jsonl.gz', 'rt', encoding='utf-8') as stream:
        for line in stream:
            step = json.loads(line); identity = step.pop('episode_id'); row = by_id[identity]
            count[identity] += 1
            assert step['step'] == count[identity]
            ratio(step)
            regressions[identity] += step['numerator'] < previous[identity]
            previous[identity] = step['numerator']
            if step['step'] == min(row['steps'], 30):
                assert step == row['at30']
            if step['step'] == row['steps']:
                assert step == row['final'] and step['won'] == row['won']
    for row in rows:
        assert count[row['episode_id']] == row['steps'] == row['goal_checks']
        assert regressions[row['episode_id']] == row['progress_decrease_steps']
    assert sum(count.values()) == 132344
    assert sum(r['won'] for r in rows) == 3795
    assert sum(r['at30']['won'] for r in rows) == 3046
    scopes = {
        'all_formal': rows,
        'must_r0_all_budgets': [r for r in rows if r['phase'] == 'must' and r['repeat_id'] == 0],
        'repeat_should': [r for r in rows if r['phase'] == 'should' and r['repeat_id'] in (1, 2)],
        'main_mid_r0': [r for r in rows if r['phase'] == 'must' and r['repeat_id'] == 0 and r['budget_tokens'] == 1700],
    }
    assert {k:len(v) for k,v in scopes.items()} == dict(all_formal=4360, must_r0_all_budgets=3556,
        repeat_should=804, main_mid_r0=2192)
    summary = read(data/'summary.json')
    table = read(data/'table1_progress_mid_r0.json')
    assert table == summary['table1_main_mid_r0'] and len(table) == 8
    for name, selected in scopes.items():
        check_group(summary['scopes'][name], selected)
        assert summary['scopes'][name]['n_expected'] == len(selected) and summary['scopes'][name]['coverage'] == 1
    for condition in summary['by_condition']:
        selected = [r for r in rows if all(r[k] == condition[k] for k in ('group','budget_tokens','phase','repeat_id'))
            and (condition['split'] == 'all_available' or r['split'] == condition['split'])]
        check_group(condition, selected)
    for condition in summary['by_task_type_scope']:
        check_group(condition, [r for r in scopes[condition['scope']] if r['task_type'] == condition['task_type']])
    for entry in table:
        selected = [r for r in scopes['main_mid_r0'] if r['group'] == entry['group']]
        check_group(entry['details'], selected)
        assert len(selected) == 274 and len({(r['split'],r['task_id']) for r in selected}) == 274
        assert entry['n_scored'] == 274 and entry['coverage'] == 1
        for suffix, endpoint in (('', 'final'), ('_at30', 'at30')):
            fail = [r for r in selected if not r[endpoint]['won']]
            assert entry['progress_rate'+suffix] == stats(selected, endpoint)['mean_progress']
            assert entry['progress_rate_failed'+suffix] == stats(fail, endpoint)['mean_progress']
            assert entry['progress_rate_failed'+suffix+'_denominator' if suffix else 'progress_rate_failed_denominator'] == len(fail)
    core_hash = None
    if args.core:
        core_hash = sha(args.core)
        assert core_hash == '523cfdab097dc1b460dd34e6b2ce6e48c240bae4f52eb81c452ef4097af446c2'
        with zipfile.ZipFile(args.core) as archive:
            original = [json.loads(line) for line in archive.read('summary.jsonl').splitlines() if line.strip()]
            metadata = json.loads(archive.read('run_meta.json'))
        originals = {(r['run_key'],r['task_id'],r['repeat_id']):r for r in original}
        budgets = {j['config_id']:j['budget_tokens'] for j in metadata['config']['jobs']}
        assert len(originals) == 4360
        for row in rows:
            original = originals[(row['run_key'],row['task_id'],row['repeat_id'])]
            assert all(row[k] == original[k] for k in ('config_id','group','phase','split','task_type','gamefile','steps','won'))
            assert row['budget_tokens'] == budgets[row['config_id']]
            assert row['source_member'] == original['log_path'].removeprefix('logs/')
    result = dict(status='passed',verification='standalone export arithmetic and aggregate check; no scorer imports',
        episodes=len(rows), steps=sum(count.values()), original_core_sha256=core_hash,
        original_source_summary_checked=bool(args.core), per_step_assignments_and_windows_checked=True,
        all_aggregates_recomputed=True, table1_episodes=2192, table1_groups=8, model_api_requests=0,
        file_sha256={p.name:sha(p) for p in sorted(data.iterdir()) if p.is_file()},
        verifier_source_sha256=sha(Path(__file__)))
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_bytes((json.dumps(result, ensure_ascii=False, indent=2)+'\n').encode())
    print(json.dumps({k:v for k,v in result.items() if k != 'file_sha256'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
