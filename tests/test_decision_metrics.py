from copy import deepcopy
import pytest
from analysis.decision_metrics import summarize_decisions


def row():
    call = {"cached": True, "cost_yuan": 0., "cost_yuan_nominal": .01}
    return {"schema_version": "loop-memory-v1", "run_key": "a", "config_id": "M4-V", "step": 1,
            "llm_calls": [call], "is_format_error": False, "is_invalid_action": False,
            "memory_update": {"failed": False, "illegal_operations": []},
            "decision": {"regeneration_used": False, "fallback_rule": None, "regeneration_blocked": None,
                         "selection_rounds": [], "generations": [{"llm_calls": [call]}]}}


def test_nested_audit_calls_are_not_double_counted():
    g = summarize_decisions([row()])["groups"]["M4-V"]
    assert g["logical_calls"] == 1 and g["uncached_logical_calls"] == 0
    assert g["actual_cost_yuan"] == 0 and g["nominal_cost_yuan"] == .01
    assert g["initial_first_inadmissible_rate"] is None and g["false_penalty_rate"] is None


def test_duplicate_episode_inputs_fail_instead_of_inflating_statistics():
    r = row()
    with pytest.raises(ValueError, match="Duplicate"):
        summarize_decisions([r, deepcopy(r)])


def test_scripted_fixtures_are_identified_in_report():
    r = row()
    r["evaluation_role"] = "scripted_interface_test_only"
    assert summarize_decisions([r])["contains_scripted_fixtures"] is True


def test_first_pool_rate_excludes_regeneration_and_duplicate_candidates():
    r = row()
    r["decision"]["selection_rounds"] = [
        {"first_candidate_admissible": False, "counts": {"kept": 1, "not_admissible": 1, "duplicate": 1}},
        {"first_candidate_admissible": True, "counts": {"kept": 1}}]
    g = summarize_decisions([r])["groups"]["M4-V"]
    assert g["initial_first_inadmissible_rate"] == 1.
    assert g["initial_distinct_candidates"] == 2 and g["initial_filtered_distinct_candidates"] == 1
