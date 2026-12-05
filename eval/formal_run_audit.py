"""Read-only repeat-job adapter; frozen eval.run_audit and metadata stay intact."""
from __future__ import annotations

from copy import deepcopy
import json
from collections import defaultdict

from eval.run_audit import audit


SCHEDULE_FIELDS = {'phase', 'repeat_ids', 'repeats'}


def repeat_ids(job):
    values = job.get('repeat_ids')
    if values is None:
        count = job.get('repeats', 1)
        if type(count) is not int or count < 1:
            raise ValueError('Invalid repeat count in metadata job')
        values = list(range(count))
    if not isinstance(values, list) or not values or any(type(v) is not int or v < 0 for v in values):
        raise ValueError('Invalid explicit repeat IDs in metadata job')
    if len(set(values)) != len(values):
        raise ValueError('Duplicate repeat IDs in metadata job')
    return set(values)


def canonical_metadata(metadata):
    """Collapse only identical conditions scheduled for disjoint repeats.

    This is a derived parameter lookup view, never an execution config. Original
    jobs must still drive schedule/completeness and spending checks.
    """
    result = deepcopy(metadata)
    jobs = metadata.get('config', {}).get('jobs', [])
    grouped = defaultdict(list)
    for job in jobs:
        if not isinstance(job, dict) or not isinstance(job.get('config_id'), str):
            raise ValueError('Metadata jobs require a config_id')
        grouped[job['config_id']].append(job)
    normalized, accepted = [], []
    for config_id, matches in grouped.items():
        if len(matches) > 1:
            signatures = {json.dumps({k: v for k, v in j.items() if k not in SCHEDULE_FIELDS},
                                     sort_keys=True, allow_nan=False) for j in matches}
            if len(signatures) != 1:
                raise ValueError(f'Conflicting conditions for repeated config_id: {config_id}')
            seen = set()
            for job in matches:
                ids = repeat_ids(job)
                if seen & ids:
                    raise ValueError(f'Overlapping repeat IDs for config_id: {config_id}')
                seen.update(ids)
            accepted.append(dict(config_id=config_id, job_count=len(matches), repeat_ids=sorted(seen),
                                 phases=[j.get('phase', 'must') for j in matches]))
        normalized.append(deepcopy(matches[0]))
    if 'config' in result:
        result['config']['jobs'] = normalized
    return result, accepted


def audit_formal(rows, metadata, required_prompt='p3'):
    view, accepted = canonical_metadata(metadata)
    report = audit(rows, view, required_prompt)
    report.update(schema_version='e-formal-run-audit-v1', accepted_repeat_jobs=accepted,
                  metadata_policy='Derived parameter view only; original scheduling jobs and source bytes retained.')
    return report
