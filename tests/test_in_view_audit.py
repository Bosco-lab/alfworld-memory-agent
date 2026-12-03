from analysis.in_view_audit import POLICIES, covered, evidence_flags, project, summarize_steps


def penalty(path='/memory/objects', visible=False):
    return {'rule': 'R2', 'penalty': 1, 'in_view': visible,
            'evidence': [{'path': path, 'in_view': visible}]}


def candidate(index, penalties):
    return {'candidate_index': index, 'command': f'action {index}', 'penalty': len(penalties), 'penalties': penalties}


def flags(candidates, *, truncated=True):
    return [[evidence_flags(p, [], truncated=truncated) for p in c['penalties']] for c in candidates]


def test_outside_penalty_is_not_necessarily_a_changed_decision():
    candidates = [candidate(0, [penalty(), penalty(visible=True)]), candidate(1, [])]
    result = project(candidates, flags(candidates), 'budget_memory_outside')
    assert result['status'] == 'unchanged' and result['command_keep_unknown'] == 'action 1'


def test_drop_outside_penalty_can_restore_the_first_admissible():
    candidates = [candidate(0, [penalty()]), candidate(1, [])]
    assert project(candidates, flags(candidates), 'budget_memory_outside')['status'] == 'changed'


def test_history_outside_is_not_budget_truncation():
    p = penalty('/history')
    for truncated in (False, True):
        f = evidence_flags(p, ['/memory'], truncated=truncated)
        assert f['all_declared_outside'] is True and f['history_scope_outside'] is True
        assert f['budget_memory_outside'] is False


def test_omitted_memory_field_does_not_prove_budget_causation():
    f = evidence_flags(penalty('/memory/failures'), [], truncated=True, omitted_fields=['failures'])
    assert f['budget_memory_outside'] is None


def test_unknown_visibility_yields_decision_bounds():
    candidates = [candidate(0, [penalty(visible=None)]), candidate(1, [])]
    result = project(candidates, flags(candidates), 'budget_memory_outside')
    assert result['status'] == 'unknown' and set(result['possible_commands']) == {'action 0', 'action 1'}
    rows = [{'soft_changed': True, 'context_truncated': True, 'projections': {p: result for p in POLICIES}}]
    m = summarize_steps(rows)['all_eligible_steps']['budget_memory_outside']
    assert m['steps'] == 1 and m['unknown'] == 1 and m['decision_coverage'] == 0
    assert m['lower_bound'] == 0 and m['upper_bound'] == 1
    assert m['rate_among_judgeable'] is None


def test_nonpivotal_unknown_penalty_can_still_have_a_known_choice():
    candidates = [candidate(0, []), candidate(1, [penalty(visible=None)])]
    assert project(candidates, flags(candidates), 'budget_memory_outside')['status'] == 'unchanged'


def test_counterfactual_change_can_occur_without_original_soft_change():
    candidates = [candidate(0, [penalty(visible=True)]), candidate(1, [penalty(), penalty()])]
    result = project(candidates, flags(candidates), 'budget_memory_outside')
    assert result['status'] == 'changed' and result['command_keep_unknown'] == 'action 1'
    rows = [{'soft_changed': False, 'context_truncated': True, 'projections': {p: result for p in POLICIES}}]
    s = summarize_steps(rows)
    assert s['all_eligible_steps']['budget_memory_outside']['changed'] == 1
    assert s['soft_changed_steps']['budget_memory_outside']['steps'] == 0
    assert s['soft_changed_steps']['budget_memory_outside']['upper_bound'] is None


def test_parent_visibility_covers_children_but_not_reverse():
    assert covered('/memory/objects/mug 1/states', ['/memory']) is True
    assert covered('/memory/objects', ['/memory/objects/mug 1']) is False
    assert covered('/memory/objects2', ['/memory/objects']) is False
    assert covered('/memory/objects', None) is None


def test_unknown_memory_visibility_does_not_make_history_unknown():
    f = evidence_flags(penalty(visible=None), None, truncated=True)
    assert f['budget_memory_outside'] is None
    assert f['history_scope_outside'] is False
