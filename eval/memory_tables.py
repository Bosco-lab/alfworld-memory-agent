"""Validate C's public formal aggregates and produce E-owned descriptive tables.

This accepts reported aggregates; it neither reruns C's semantic scorer nor
certifies a human M3 review. No raw shard package is required for this join.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import subprocess

KINDS = ('fact_precision', 'binding_type', 'binding_instance', 'binding_constraints',
         'binding_completeness', 'completion_evidence', 'key_recall', 'history_preservation')
COUNTS = ('claims', 'correct', 'evaluated', 'incorrect', 'unevaluated')
GROUPS = ('M4', 'M5', 'M4-V', 'M5-V', 'M4-SC')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_metric(metric):
    require(all(type(metric[k]) is int and metric[k] >= 0 for k in COUNTS), 'Invalid metric count')
    require(metric['claims'] == metric['evaluated'] + metric['unevaluated']
            and metric['evaluated'] == metric['correct'] + metric['incorrect'], 'Metric counts do not reconcile')
    expected = metric['correct'] / metric['evaluated'] if metric['evaluated'] else None
    require(metric['rate'] == expected, 'Metric rate must use the evaluated denominator')
    if 'error_rate' in metric:
        require(metric['error_rate'] == (metric['incorrect'] / metric['evaluated'] if metric['evaluated'] else None),
                'History error rate mismatch')


def validate_group(group):
    require(group['schema_version'] == 'c-memory-metrics-v2' and set(group['metrics']) == set(KINDS),
            'Unsupported metric version or kinds')
    for metric in group['metrics'].values():
        validate_metric(metric)
    updates = group['updates']; n = updates['expected']
    require(updates['logged_steps'] == n + updates['skipped'] and 0 <= updates['failed'] <= n,
            'Update coverage mismatch')
    require(updates['failure_rate'] == (updates['failed'] / n if n else None), 'Update failure rate mismatch')
    require(sum(updates['failure_reasons'].values()) == updates['failed'], 'Update failure reasons mismatch')
    model = updates['model_updates']
    require(updates['updates_with_illegal_rate'] == (updates['updates_with_illegal'] / model if model else None),
            'Illegal-update denominator mismatch')
    if group['conditions']['group'].startswith('M5'):
        require(model == 0 and updates['operation_rate_status'] == 'not_applicable'
                and updates['illegal_operation_rate'] is None, 'M5 model operations are not applicable')
    elif updates['unknown_operation_denominator_updates']:
        require(updates['operation_rate_status'] == 'unknown_denominator'
                and updates['illegal_operation_rate'] is None, 'Unknown operation denominator must stay null')
    require(sum(group['first_error_step_counts'].values()) == group['episodes_with_critical_error'],
            'First-error histogram mismatch')
    require(0 <= group['episodes_with_critical_error'] <= group['episodes']
            and group['critical_error_steps'] <= n, 'Critical error coverage mismatch')


def validate_pool(pool, originals):
    conditions = dict(pool['conditions']); conditions.pop('split')
    parts = [g for g in originals if {k:v for k,v in g['conditions'].items() if k != 'split'} == conditions]
    require(len(parts) == 2 and {g['conditions']['split'] for g in parts} == {'valid_seen', 'valid_unseen'},
            'Pool needs exactly matching seen and unseen conditions')
    require(pool['episodes'] == sum(g['episodes'] for g in parts), 'Pooled episode count mismatch')
    for kind in KINDS:
        for key in COUNTS:
            require(pool['metrics'][kind][key] == sum(g['metrics'][kind][key] for g in parts),
                    'Pool must sum raw counts, not average rates')
    for key in ('expected', 'failed', 'illegal_operations', 'logged_steps', 'model_updates',
                'operations_proposed', 'skipped', 'unknown_operation_denominator_updates', 'updates_with_illegal'):
        require(pool['updates'][key] == sum(g['updates'][key] for g in parts), 'Pooled update count mismatch')
    hist = Counter()
    for part in parts:
        hist.update(part['first_error_step_counts'])
    require(dict(hist) == pool['first_error_step_counts'], 'Pooled first-error histogram mismatch')
    require(pool['critical_error_steps'] == sum(g['critical_error_steps'] for g in parts), 'Pooled error-step mismatch')


def validate_assessment(summary):
    def check(value):
        c = value['counts']; require(set(c) == {'correct','incorrect','not_stated','unevaluable'}, 'M3 labels mismatch')
        require(all(type(n) is int and n >= 0 for n in c.values()) and sum(c.values()) == value['total_questions'],
                'M3 question denominator mismatch')
        answered = c['correct'] + c['incorrect']; total = value['total_questions']
        require(value['accuracy_numerator'] == c['correct'] and value['accuracy_denominator'] == answered
                and value['accuracy'] == (c['correct']/answered if answered else None), 'M3 stated-answer accuracy mismatch')
        require(value['answered_fraction_numerator'] == answered and value['answered_fraction_denominator'] == total
                and value['answered_fraction'] == (answered/total if total else None), 'M3 answer coverage mismatch')
        if 'by_question' in value:
            require(set(value['by_question']) == {'holding','target_location','target_state'}, 'M3 questions missing')
            for item in value['by_question'].values(): check(item)
            require(all(sum(x['counts'][k] for x in value['by_question'].values()) == c[k] for k in c), 'M3 question sums mismatch')
        if 'by_split' in value:
            for item in value['by_split'].values(): check(item)
            require(sum(x['sample_count'] for x in value['by_split'].values()) == value['sample_count'], 'M3 split sample mismatch')
            require(all(sum(x['counts'][k] for x in value['by_split'].values()) == c[k] for k in c), 'M3 split counts mismatch')
    require(summary['schema_version'] == 'c-m3-assessment-summary-v1'
            and summary['sample_count'] == 30 and summary['total_questions'] == 90, 'Fixed M3 sample incomplete')
    require(set(summary['by_split']) == {'valid_seen','valid_unseen'}
            and all(x['sample_count'] == 15 for x in summary['by_split'].values()), 'M3 needs 15 samples per split')
    for value in (summary, summary['initial_placeholders'], summary['sensitivity_without_initial_placeholders']): check(value)
    for key in summary['counts']:
        require(summary['counts'][key] == summary['initial_placeholders']['counts'][key]
                + summary['sensitivity_without_initial_placeholders']['counts'][key], 'M3 sensitivity counts mismatch')


def check_csv(path, expected):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    require(len(rows) == len(expected), 'Public CSV row coverage mismatch: ' + path.name)
    keys=('condition_id','metric') if expected and 'metric' in expected[0] else ('condition_id',)
    indexed={tuple(row[k] for k in keys):row for row in rows}
    require(len(indexed)==len(rows), 'Duplicate public CSV key: '+path.name)
    require(set(indexed)=={tuple(row[k] for k in keys) for row in expected}, 'Public CSV condition set mismatch')
    for target in expected:
        row=indexed[tuple(target[k] for k in keys)]
        for key, value in target.items():
            text = canonical(value) if value is None or isinstance(value, (dict,list,bool)) else str(value)
            require(row[key] == text, 'Public CSV/aggregate mismatch: ' + path.name + ':' + key)
    return len(rows)


def csv_write(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fields); writer.writeheader()
        writer.writerows({k:canonical(v) if v is None or isinstance(v,(dict,list,bool)) else v
                         for k,v in row.items()} for row in rows)


def accept(source, native, metadata, repo, out):
    require(not out.exists(), 'Output directory already exists')
    aggregate = read(source/'aggregate.json'); checks = read(source/'delivery_checks.json')
    receipt = aggregate['input_receipt']; exported = read(source/'export_receipt.json')
    require(receipt['summary_sha256'] == sha(native) == checks['summary_sha256']
            and receipt['metadata_sha256'] == sha(metadata), 'C source summary/metadata mismatch')
    require(aggregate['schema_version'] == 'c-formal-memory-v1' and aggregate['metric_version'] == 'c-memory-metrics-v2'
            and aggregate['api_requests'] == 0 and receipt['api_requests'] == 0, 'C provenance/version mismatch')
    require(exported == aggregate['export_receipt'] and exported['verified_shards'] == 2454
            and exported['aggregate_recomputed_exactly'] and exported['shard_payloads_verified'], 'C export receipt mismatch')
    require(len(aggregate['groups']) == 18 and len(aggregate['pooled_groups']) == 7, 'C condition coverage mismatch')
    for relative, digest in {**receipt['source_sha256'], 'scripts/report_c_formal.py':exported['exporter_sha256']}.items():
        blob = subprocess.check_output(['D:/Git/cmd/git.exe' if __import__('os').name == 'nt' else 'git',
                                        '-C', str(repo), 'show', 'HEAD:'+relative])
        require(hashlib.sha256(blob).hexdigest() == digest, 'C producing source hash mismatch: '+relative)
    from eval.formal_run_audit import canonical_metadata
    from eval.run_audit import metadata_defaults
    meta = read(metadata); view,_ = canonical_metadata(meta)
    rows = [json.loads(line) for line in native.read_text(encoding='utf8').splitlines() if line]
    require(len(rows) == 4360 and len({r['run_key'] for r in rows}) == 4360, 'Original formal inventory mismatch')
    batches = defaultdict(list)
    for row in rows:
        if row['group'] in GROUPS:
            defaults = metadata_defaults(view,row['config_id'])
            key = (row['group'], defaults['budget_tokens'], row['repeat_id'], row['split'])
            batches[key].append((row, defaults))
    groups = aggregate['groups']; require(len(batches) == len(groups), 'Structured native condition count mismatch')
    keys=[]
    for group in groups:
        validate_group(group); c = group['conditions']; key = tuple(c[k] for k in ('group','budget_tokens','repeat_id','split'))
        keys.append(key); require(key in batches, 'Condition not in original formal run')
        batch=batches[key]
        require(group['episodes'] == len(batch) and group['updates']['logged_steps'] == sum(r['steps'] for r,_ in batch),
                'Native condition episode/step coverage mismatch')
        for row, defaults in batch:
            for field in ('model','prompt_version','memory_prompt_version','memory_render_version','max_steps','thought','k','budget_tokens'):
                require(c[field] == defaults[field], 'Native condition mismatch: '+field)
        require(c['evaluation_role'] is None and c['evaluation_role_status']=='not_recorded', 'Unknown evaluation role must stay unknown')
    require(len(set(keys)) == len(keys), 'Duplicate original C condition')
    require(sum(g['episodes'] for g in groups)==2454 and sum(g['updates']['logged_steps'] for g in groups)==77617
            and sum(g['updates']['expected'] for g in groups)==75711
            and sum(g['updates']['skipped'] for g in groups)==1906, 'Structured scoring inventory mismatch')
    all_groups = groups + aggregate['pooled_groups']
    for group in aggregate['pooled_groups']:
        validate_group(group); validate_pool(group, groups)
    require(len({canonical(g['conditions']) for g in all_groups}) == 25, 'Duplicate condition views')
    metric_rows=[]; update_rows=[]
    for group in all_groups:
        c=group['conditions']; common=dict(condition_id=fingerprint(c)[:16],
            aggregation_scope='all_available' if c['split']=='all_available' else 'original_split',**c,episodes=group['episodes'])
        metric_rows.extend(dict(common,metric=kind,**values) for kind,values in group['metrics'].items())
        update_rows.append(dict(common,**group['updates'],**{k:group[k] for k in (
            'episodes_with_failed_update','episodes_with_illegal_operation','episodes_with_critical_error','critical_error_steps')}))
    check_csv(source/'metrics_by_condition.csv',metric_rows);check_csv(source/'updates_by_condition.csv',update_rows)
    with (source/'fact_precision_by_category.csv').open(encoding='utf-8-sig',newline='') as stream: facts=list(csv.DictReader(stream))
    require(len(facts)==150 and len({(r['condition_id'],r['category']) for r in facts})==150, 'Fact-category coverage mismatch')
    for group in all_groups:
        items=[r for r in facts if r['condition_id']==fingerprint(group['conditions'])[:16]]
        require({r['category'] for r in items}=={'holding','at','object_location','object_state','searched_found','searched_opened'}, 'Fact categories mismatch')
        for key in COUNTS:
            require(sum(int(r[key]) for r in items)==group['metrics']['fact_precision'][key], 'Fact categories do not reconcile')
    m3=read(source/'m3_assessment_summary.json');validate_assessment(m3)
    main=[g for g in aggregate['pooled_groups'] if g['conditions']['budget_tokens']==1700 and g['conditions']['repeat_id']==0]
    require({g['conditions']['group'] for g in main}==set(GROUPS) and all(g['episodes']==274 for g in main), 'Main memory table coverage mismatch')
    out.mkdir(parents=True)
    csv_write(out/'table3_main_mid_r0_metrics.csv',[r for r in metric_rows if r['split']=='all_available'
        and r['budget_tokens']==1700 and r['repeat_id']==0])
    csv_write(out/'table3_main_mid_r0_updates.csv',[r for r in update_rows if r['split']=='all_available'
        and r['budget_tokens']==1700 and r['repeat_id']==0])
    csv_write(out/'first_critical_error_histograms.csv',[
        dict(**g['conditions'],episodes=g['episodes'],first_error_step=int(step),episodes_first_error=count,
             interpretation='descriptive; not a task-failure causal label')
        for g in all_groups for step,count in sorted(g['first_error_step_counts'].items(),key=lambda x:int(x[0]))])
    result=dict(schema_version='e-c-memory-acceptance-v1',status='accepted_public_aggregates',
                source_summary_sha256=sha(native),source_metadata_sha256=sha(metadata),
                source_payload_sha256={p.name:sha(p) for p in sorted(source.iterdir()) if p.suffix in ('.json','.csv')},
                episodes=2454,logged_steps=77617,scored_steps=75711,skipped_steps=1906,
                original_conditions=18,pooled_views=7,main_groups=5,main_metric_rows=40,
                source_Git_blob_hashes_checked=len(receipt['source_sha256'])+1,
                public_metric_rows_checked=200,public_update_rows_checked=25,public_fact_rows_checked=150,
                physical_replay_by_E=False,private_score_shards_received=False,
                per_episode_semantic_rescoring_by_E=False,model_api_requests=0,
                m3_content_assessment='received; 30 samples / 90 questions, reported judgments only',
                m3_human_completion='not_confirmed_by_received_materials',
                optional_private_package='not required for this aggregate join; needed for independent shard or per-case checking')
    (out/'acceptance_receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ('source','summary','metadata','repo','out'):parser.add_argument('--'+field,type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(accept(args.source,args.summary,args.metadata,args.repo,args.out),ensure_ascii=False))


if __name__=='__main__':main()
