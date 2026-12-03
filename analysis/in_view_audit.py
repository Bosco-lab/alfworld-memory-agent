"""Fixed-pool visibility sensitivity; flags refer to declared evidence scopes.

Budget-truncated memory, the verifier's nonshared history, and field omissions
are distinct. Removing a penalty is a diagnostic intervention, not a rollout
with a new prompt or a verifier that can only read visible state.
"""
from copy import deepcopy

POLICIES = ('all_declared_outside', 'budget_memory_outside', 'history_scope_outside')


def covered(path, visible_paths):
    if visible_paths is None:
        return None
    return any(path == p or path.startswith(p.rstrip('/') + '/') for p in visible_paths)


def evidence_flags(penalty, visible_paths, *, truncated, omitted_fields=(), fmt='json'):
    """Three-valued predicates: True=drop, False=retain, None=uncertain."""
    evidence = penalty.get('evidence', [])
    if not evidence:
        return {p: None for p in POLICIES}
    visibility = [e.get('in_view') for e in evidence]
    outside = any(v is False for v in visibility)
    unknown = any(v is None for v in visibility)
    history = [e.get('in_view') for e in evidence if e.get('path', '').startswith('/history')]
    memory = [e.get('in_view') for e in evidence if e.get('path', '').startswith('/memory')]
    memory_out = any(v is False for v in memory)
    memory_unknown = any(v is None for v in memory)
    # Budget attribution requires the observed JSON renderer with no field ablation.
    # Otherwise an absent field is not established to be absent due to token budget.
    if not memory:
        budget = False
    elif omitted_fields or fmt != 'json' or truncated is None:
        budget = None if memory_out or memory_unknown else False
    elif truncated is False:
        budget = False
    else:
        budget = True if memory_out else None if memory_unknown else False
    return {
        'all_declared_outside': True if outside else None if unknown else False,
        'budget_memory_outside': budget,
        'history_scope_outside': True if any(v is False for v in history)
            else None if any(v is None for v in history) else False,
    }


def choose(candidates):
    if not candidates:
        return None
    return min(candidates, key=lambda c: (c['penalty'], -c.get('votes', 0),
                                          c.get('first_sample_idx', c['candidate_index'])))['command']


def project(candidates, flags, policy, *, only_rule=None):
    """Keep unknown penalties for one reproducible choice; bound all unknown choices.

    Score intervals permit each unknown penalty to be removed independently.
    This is a conservative envelope if unknown events share evidence.
    """
    low, high, kept_unknown = [], [], []
    for c, flag_list in zip(candidates, flags):
        lo = hi = 0
        for p, flag in zip(c['penalties'], flag_list):
            drop = flag[policy] if only_rule is None or only_rule == p['rule'] else False
            if drop is not True:
                hi += p['penalty']
            if drop is False:
                lo += p['penalty']
        low.append(dict(c, penalty=lo))
        high.append(dict(c, penalty=hi))
        kept_unknown.append(dict(c, penalty=hi))
    possible = []
    for i, c in enumerate(low):
        trial = [c if j == i else high[j] for j in range(len(high))]
        if choose(trial) == c['command']:
            possible.append(c['command'])
    original = choose(candidates)
    status = ('changed' if original not in possible else 'unchanged' if possible == [original] else 'unknown')
    return {'command_keep_unknown': choose(kept_unknown), 'possible_commands': possible, 'status': status}


def metric(rows, policy):
    n = len(rows)
    changed = sum(r['projections'][policy]['status'] == 'changed' for r in rows)
    unknown = sum(r['projections'][policy]['status'] == 'unknown' for r in rows)
    known = n - unknown
    return {'steps': n, 'changed': changed, 'unchanged': known - changed, 'unknown': unknown,
            'decision_coverage': known / n if n else None,
            'rate_among_judgeable': changed / known if known else None,
            'lower_bound': changed / n if n else None,
            'upper_bound': (changed + unknown) / n if n else None}


def summarize_steps(rows):
    subsets = {
        'all_eligible_steps': rows,
        'soft_changed_steps': [r for r in rows if r['soft_changed']],
        'truncated_steps': [r for r in rows if r['context_truncated'] is True],
    }
    return {name: {policy: metric(subset, policy) for policy in POLICIES}
            for name, subset in subsets.items()}
