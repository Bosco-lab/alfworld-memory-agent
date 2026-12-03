"""Validate an explicit final verifier freeze before any model client is created."""
from hashlib import sha256
import json
from pathlib import Path

from agent.verifier import RULES
from agent.verifier_settings import VERIFIER_GROUPS, normalize_enabled_rules

REQUIRED_SOURCES = {'agent/verifier.py', 'agent/decision.py', 'agent/memory_loop.py',
                    'agent/experiment.py', 'agent/verifier_profile.py', 'scripts/run_cd_experiment.py'}


def load_verifier_profile(path, repo_root):
    path, root = Path(path), Path(repo_root).resolve()
    data = json.loads(path.read_text(encoding='utf-8'))
    if (data.get('schema_version') not in ('verifier-freeze-v1', 'verifier-freeze-v2')
            or data.get('verifier_version') != 'verifier-v3'
            or data.get('rule_weights') != {r: 1 for r in RULES}
            or data.get('max_steps') != 100):
        raise ValueError('Invalid final verifier profile')
    if data['schema_version'] == 'verifier-freeze-v1':
        if data.get('enabled_rules') != list(RULES):
            raise ValueError('Invalid legacy verifier profile')
        data['enabled_rules_by_group'] = {g: list(RULES) for g in VERIFIER_GROUPS}
    else:
        per_group = data.get('enabled_rules_by_group')
        if (not isinstance(per_group, dict) or not {'M4-V', 'M5-V'} <= set(per_group)
                or not set(per_group) <= set(VERIFIER_GROUPS)):
            raise ValueError('Frozen per-group rule lists are required')
        for group, rules in per_group.items():
            if normalize_enabled_rules(rules, group=group) is None:
                raise ValueError('Frozen enabled_rules cannot be null')
        if data.get('release_id') != 'v3-r2':
            raise ValueError('Unknown verifier integration release')
    sources = data.get('source_sha256', {})
    required = REQUIRED_SOURCES | ({'agent/verifier_settings.py', 'agent/loop.py', 'runner/run.py'}
                                  if data['schema_version'] == 'verifier-freeze-v2' else set())
    if not required <= set(sources):
        raise ValueError('Final verifier profile is missing required source hashes')
    for relative, expected in sources.items():
        source = (root / relative).resolve()
        if not source.is_relative_to(root) or not source.is_file():
            raise ValueError(f'Invalid source in verifier freeze: {relative}')
        if sha256(source.read_bytes()).hexdigest() != expected:
            raise ValueError(f'Verifier freeze source hash mismatch: {relative}')
    return data, sha256(path.read_bytes()).hexdigest()
