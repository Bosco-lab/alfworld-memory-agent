"""Accept D's offline progress exports and join E tables; never score facts here."""
from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
import gzip
import hashlib
import json
import math
from pathlib import Path
import tarfile

VERSION = 'e-d-progress-import-v1'
METRIC = 'task-progress-facts-v1'
WINDOW = 'recorded episode termination; max_steps=100'
SCOPES = {'main_mid_r0': 2192, 'must_r0_all_budgets': 3556,
          'repeat_should': 804, 'all_formal': 4360}


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_snapshot(snapshot):
    n, d = snapshot['numerator'], snapshot['denominator']
    require(type(n) is int and type(d) is int and d in (3, 4, 6) and 0 <= n <= d,
            'Invalid milestone numerator or denominator')
    require(snapshot['progress_rate'] == n / d and snapshot['goal_satisfied'] == (n == d),
            'Progress fraction or goal flag mismatch')
    assignments = snapshot['assignment']
    require(len({a['object'] for a in assignments}) == len(assignments), 'Duplicate object assignment')
    require(sum(sum(a['milestones'].values()) for a in assignments) == n,
            'Milestones do not sum to the numerator')
    for obj in assignments:
        require(all(type(v) is bool for v in obj['milestones'].values()), 'Nonboolean milestone')
        for key in ('first_seen', 'first_taken'):
            evidence = obj[key]
            require(evidence is None or 0 <= evidence['step'] <= snapshot['step'], 'Future evidence')
    if 'won' in snapshot:
        require(snapshot['won'] == (n == d), 'Progress 100% differs from success')


def endpoint(rows, key):
    fractions = [Fraction(r[key]['numerator'], r[key]['denominator']) for r in rows]
    total = sum(fractions, Fraction())
    return float(total / len(rows)) if rows else None


def validate_condition(condition, rows):
    require(condition['n_scored'] == len(rows), 'Condition coverage mismatch')
    for label, key, selected in (
        ('all_final', 'final', rows),
        ('all_at30', 'at30', rows),
        ('failed_final', 'final', [r for r in rows if not r['won']]),
        ('failed_at30', 'at30', [r for r in rows if not r['at30']['won']])):
        actual = condition[label]
        require(actual['n_episodes'] == len(selected) and actual['mean_progress'] == endpoint(selected, key),
                'Condition endpoint mean or failed denominator mismatch')
    require(condition['steps_replayed'] == sum(r['steps'] for r in rows), 'Condition step count mismatch')


def validate_provenance(progress, summary_sha256):
    require(progress.get('schema_version') == VERSION and progress.get('metric_version') == METRIC,
            'Unsupported progress import version')
    require(progress.get('episodes') == 4360 and progress.get('steps') == 132344,
            'Complete formal progress coverage required')
    require(progress.get('summary_sha256') == summary_sha256, 'Progress native summary hash mismatch')
    require(progress.get('acceptance_status') == 'passed' and progress.get('metric_is_post_hoc') is True,
            'Accepted post-hoc progress receipt required')
    require(progress.get('model_api_requests') == 0, 'Unexpected model requests')
    for scope, expected in SCOPES.items():
        value = progress['scopes'][scope]
        require(value['n_scored'] == expected and value['coverage'] == 1,
                'Incomplete progress scope coverage')
    keys = [(c['group'], c['budget_tokens'], c['repeat_id'], c['split']) for c in progress['conditions']]
    require(len(keys) == len(set(keys)), 'Duplicate progress conditions')


def add_progress(descriptors, progress):
    """Strict condition join, preserving every existing E statistic/behavior field."""
    results = []
    for descriptor in descriptors:
        row = deepcopy(descriptor)
        matches = [c for c in progress['conditions'] if c['group'] == row['group']
                   and c['budget_tokens'] == row['budget_tokens'] and c['repeat_id'] == 0
                   and c['phase'] == 'must' and c['split'] == row['split']]
        require(len(matches) == 1, 'Missing or duplicate matching r0 progress condition')
        match = matches[0]
        require(match['n_scored'] == row['n_tasks'] and match['n_unique_tasks'] == row['n_tasks'],
                'Progress task denominator mismatch')
        final, at30 = match['all_final'], match['all_at30']
        require(final['full_progress_episodes'] == row['wins100']
                and at30['full_progress_episodes'] == row['wins30'], 'Progress success counts mismatch')
        for label in ('all_final', 'all_at30', 'failed_final', 'failed_at30'):
            value = match[label]
            mean, n = value['mean_progress'], value['n_episodes']
            require((n == 0 and mean is None) or (type(mean) in (int, float)
                    and math.isfinite(mean) and 0 <= mean <= 1 and n > 0),
                    'Invalid progress mean or empty-subset handling')
        require(match['failed_final']['n_episodes'] == row['n_tasks'] - row['wins100']
                and match['failed_at30']['n_episodes'] == row['n_tasks'] - row['wins30'],
                'Progress failed-subset denominator mismatch')
        row.update(progress_rate=final['mean_progress'], progress_rate_window=WINDOW,
                   progress_rate_failed=match['failed_final']['mean_progress'],
                   progress_rate_failed_denominator=match['failed_final']['n_episodes'],
                   progress_rate_at30=at30['mean_progress'],
                   progress_rate_failed_at30=match['failed_at30']['mean_progress'],
                   progress_rate_failed_at30_denominator=match['failed_at30']['n_episodes'],
                   progress_scored_episodes=match['n_scored'], progress_coverage=1.0,
                   progress_metric_version=METRIC, progress_metric_post_hoc=True,
                   progress_status='accepted_D_task_progress_facts_v1')
        results.append(row)
    return results


def accept(handoff, native_summary, metadata, archive, out):
    """Check package, original episode identities/log hashes and step/aggregate arithmetic.

    This is an export/source acceptance check, not a fresh physical environment replay.
    D retains ownership of the milestone definition and facts-based scorer.
    """
    require(not out.exists(), 'Output directory already exists')
    manifest = read(handoff / 'SHA256SUMS.json')
    for name, expected in manifest['files'].items():
        path = (handoff / name).resolve()
        require(path.is_relative_to(handoff.resolve()) and path.is_file() and sha(path) == expected,
                'Unsafe, missing or mismatched package payload: ' + name)
    data = handoff / 'data'
    with gzip.open(data / 'episode_progress.jsonl.gz', 'rt', encoding='utf8') as stream:
        episodes = [json.loads(line) for line in stream]
    native = [json.loads(line) for line in native_summary.read_text(encoding='utf8').splitlines() if line]
    native_by_key = {r['run_key']: r for r in native}
    by_key = {r['run_key']: r for r in episodes}
    require(len(native) == len(native_by_key) == len(episodes) == len(by_key) == 4360
            and by_key.keys() == native_by_key.keys(), 'Missing or duplicate formal episodes')
    jobs = {j['config_id']: j for j in read(metadata)['config']['jobs']}
    logs = {r['source_member']: r['source_log_sha256'] for r in episodes}
    require(len(logs) == 4360, 'Duplicate source logs')
    with tarfile.open(archive, 'r:gz') as tar:
        for member in tar:
            if member.name in logs:
                require(hashlib.file_digest(tar.extractfile(member), 'sha256').hexdigest() == logs.pop(member.name),
                        'Original trajectory hash mismatch')
    require(not logs, 'Original trajectory missing from archive')
    for row in episodes:
        source = native_by_key[row['run_key']]
        for key in ('config_id', 'group', 'phase', 'split', 'repeat_id', 'task_id', 'task_type', 'gamefile', 'steps', 'won'):
            require(row[key] == source[key], 'Original episode identity/outcome mismatch: ' + key)
        require(row['budget_tokens'] == jobs[row['config_id']]['budget_tokens'], 'Original budget mismatch')
        require(source['log_path'] == 'logs/' + row['source_member'], 'Source log path mismatch')
        require(row['schema_version'] == METRIC and row['max_steps'] == 100
                and row['replay_matched'] is True and row['model_api_requests'] == 0, 'Invalid replay receipt')
        for key in ('initial', 'final', 'at30'):
            check_snapshot(row[key])
    by_id = {r['episode_id']: r for r in episodes}
    require(len(by_id) == len(episodes), 'Duplicate episode IDs')
    count, previous = defaultdict(int), {r['episode_id']: r['initial']['numerator'] for r in episodes}
    decreases = defaultdict(int)
    with gzip.open(data / 'step_progress.jsonl.gz', 'rt', encoding='utf8') as stream:
        for line in stream:
            step = json.loads(line)
            identity = step.pop('episode_id'); row = by_id[identity]; count[identity] += 1
            require(step['step'] == count[identity], 'Missing/duplicate progress steps')
            check_snapshot(step)
            decreases[identity] += step['numerator'] < previous[identity]
            previous[identity] = step['numerator']
            if step['step'] == min(row['steps'], 30):
                require(step == row['at30'], 'Step-30 snapshot mismatch')
            if step['step'] == row['steps']:
                require(step == row['final'] and step['won'] == row['won'], 'Final snapshot mismatch')
    require(sum(count.values()) == 132344, 'Incomplete step coverage')
    for identity, row in by_id.items():
        require(count[identity] == row['steps'] == row['goal_checks']
                and decreases[identity] == row['progress_decrease_steps'], 'Step or regression count mismatch')
    delivered = read(data / 'summary.json')
    for condition in delivered['by_condition']:
        selected = [r for r in episodes if all(r[k] == condition[k]
                    for k in ('group', 'budget_tokens', 'phase', 'repeat_id'))
                    and (condition['split'] == 'all_available' or r['split'] == condition['split'])]
        validate_condition(condition, selected)
    for scope, expected in SCOPES.items():
        selected = [r for r in episodes if scope == 'all_formal'
                    or (scope == 'repeat_should' and r['phase'] == 'should')
                    or (scope == 'must_r0_all_budgets' and r['phase'] == 'must' and r['repeat_id'] == 0)
                    or (scope == 'main_mid_r0' and r['phase'] == 'must' and r['repeat_id'] == 0 and r['budget_tokens'] == 1700)]
        require(len(selected) == expected and delivered['scopes'][scope]['coverage'] == 1, 'Scope mismatch')
        validate_condition(delivered['scopes'][scope], selected)
        for part in (g for g in delivered['by_task_type_scope'] if g['scope'] == scope):
            validate_condition(part, [r for r in selected if r['task_type'] == part['task_type']])
    result = dict(schema_version=VERSION, metric_version=METRIC, acceptance_status='passed',
                  metric_is_post_hoc=True, not_native_alfred_gcsr=True, episodes=4360, steps=132344,
                  summary_sha256=sha(native_summary), metadata_sha256=sha(metadata), model_api_requests=0,
                  conditions=delivered['by_condition'], scopes=delivered['scopes'],
                  by_task_type_scope=delivered['by_task_type_scope'],
                  source_payload_sha256={name: sha(data / name) for name in (
                      'summary.json', 'episode_progress.jsonl.gz', 'step_progress.jsonl.gz', 'table1_progress_mid_r0.json')},
                  raw_archive_sha256=sha(archive),
                  source_provenance=read(handoff / 'validation/source_provenance.json'))
    validate_provenance(result, sha(native_summary))
    out.mkdir(parents=True)
    (out / 'accepted_progress.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    receipt = dict(status='passed', metric_version=METRIC, episodes=4360, steps=132344,
                   source_trajectory_hashes_checked=4360, original_core_identity_checked=True,
                   all_step_arithmetic_checked=True, all_condition_scope_task_type_means_checked=True,
                   package_payload_hashes_checked=len(manifest['files']),
                   physical_replay='D supplied full replay receipts; E did not rerun the physical environment',
                   acceptance_scope='Package integrity, original source identity/hashes, export arithmetic and strict E table join',
                   accepted_progress_sha256=sha(out / 'accepted_progress.json'), model_api_requests=0)
    (out / 'acceptance_receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf8')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('handoff', 'summary', 'metadata', 'archive', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(accept(args.handoff, args.summary, args.metadata, args.archive, args.out)))


if __name__ == '__main__':
    main()
