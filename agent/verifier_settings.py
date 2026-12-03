"""Shared validation of explicit soft-rule lists. Empty means hard filter only."""
RULE_NAMES = ('R1', 'R2', 'R3', 'R4', 'R5')
VERIFIER_GROUPS = ('M4-V', 'M5-V', 'M4-SC+V')


def normalize_enabled_rules(value, *, group=None):
    if value is None:
        return None
    if group is not None and group not in VERIFIER_GROUPS:
        raise ValueError(f'enabled_rules is not applicable to {group}')
    if not isinstance(value, (list, tuple)) or any(not isinstance(v, str) for v in value):
        raise ValueError('enabled_rules must be a list of rule names; [] means filter only')
    if len(value) != len(set(value)) or not set(value) <= set(RULE_NAMES):
        raise ValueError('enabled_rules contains duplicates or unknown rules')
    return tuple(r for r in RULE_NAMES if r in value)
