"""Regression checks for B08 failures and current C/D version evidence."""
from copy import deepcopy

import pytest

from eval.accounting import call_counts
from eval.cli import aggregate, trajectory_summary, validate
from eval.memory_audit import audit as memory_audit
from eval.run_audit import audit as version_audit
from tests.test_eval import episode, trace
from tests.test_e_handoff_audit import config_row, memory_row


def failure():
    return dict(purpose="summary", failed=True, usage_unknown=True, cached=False,
                error_category="infra_failure", attempts=5, input_tokens=None,
                output_tokens=None, cost_yuan=None, cost_yuan_nominal=None)


def failed_trace():
    row = trace()[0]
    row["llm_calls"] = deepcopy(row["generation"]["llm_calls"]) + [failure()]
    row.update(cost_unknown=True, unknown_cost_calls=1, failed_calls=1, repaired=False)
    return [row]


def test_failure_is_not_a_completed_api_call_or_parse_failure():
    rows = failed_trace()
    assert not validate(rows, "trajectory")
    result = trajectory_summary(rows, max_steps=1)[0]
    assert result["llm_calls"] == 2
    assert result["api_calls"] == 1
    assert result["cache_hits"] == 1
    assert result["failed_calls"] == 1
    assert result["call_records"] == 3
    assert result["cost_yuan_actual"] is None
    assert result["cost_yuan_actual_lower_bound"] == .002
    assert result["cost_unknown"]
    assert not validate([result], "summary")


def test_retry_attempts_and_cache_are_not_extra_logical_calls():
    good = dict(cached=False, attempts=2, cost_yuan=.1, cost_yuan_nominal=.1)
    cached = dict(cached=True, cost_yuan=0, cost_yuan_nominal=.1)
    result = call_counts([good, cached, failure()])
    assert result == dict(call_records=3, llm_calls=2, api_calls=1, cache_hits=1,
                          failed_calls=1, request_attempts=7, unknown_cost_calls=1)
    assert call_counts([dict(cached=False)])["request_attempts"] is None


def test_runner_numeric_floor_is_not_published_as_complete_cost():
    row = episode(cost_unknown=True, unknown_cost_calls=1, failed_calls=1,
                  request_attempts=7, cost_yuan_actual=.01)
    assert not validate([row], "summary")
    group = aggregate([row])[0]
    assert group["total_cost_yuan_actual"] is None
    assert group["avg_cost_yuan_actual"] is None
    assert group["total_cost_yuan_actual_lower_bound"] == .01
    assert group["recorded_attempt_unknown_cost_calls"] == 1
    assert group["total_total_tokens"] is None
    assert group["total_total_tokens_lower_bound"] == 120


def test_unknown_failed_attempt_remains_visible_after_successful_rerun():
    rows = [episode(status="infra_failure", cost_unknown=True, cost_yuan_actual=.01), episode()]
    group = aggregate(rows)[0]
    assert group["episodes"] == 1 and group["success_rate"] == 1
    assert group["total_cost_yuan_actual"] == 0
    assert group["recorded_attempt_cost_yuan_actual"] is None
    assert group["recorded_attempt_cost_yuan_actual_lower_bound"] == .01
    assert group["cost_unknown"]


@pytest.mark.parametrize("changes", [dict(cost_unknown=False), dict(unknown_cost_calls=0), dict(failed_calls=0)])
def test_conflicting_failure_counters_are_rejected(changes):
    rows = failed_trace()
    rows[0].update(changes)
    assert validate(rows, "trajectory")


def test_unknown_fee_does_not_hide_negative_or_non_numeric_values():
    for bad in (-1, "unknown"):
        rows = failed_trace()
        rows[0]["llm_calls"][-1]["cost_yuan"] = bad
        assert validate(rows, "trajectory")


def test_unknown_fee_does_not_hide_a_lost_known_cost_floor():
    rows = failed_trace()
    rows[0]["cost_yuan_actual"] = 0
    assert any("loses known" in i["error"] for i in validate(rows, "trajectory"))


def test_memory_unknown_call_retains_partial_recorded_cost_floor():
    row = memory_row()
    call = failure()
    call.update(cost_yuan=.02, cost_yuan_nominal=.03)
    row["llm_calls"].append(call)
    group = memory_audit([row])["groups"][0]
    assert group["actual_cost_yuan"] is None
    assert group["actual_cost_yuan_lower_bound"] == .02
    assert group["nominal_cost_yuan_lower_bound"] == .13


def test_memory_audit_does_not_bill_nested_failure_or_call_it_successful():
    row = memory_row()
    row["llm_calls"] += [failure()]
    group = memory_audit([row])["groups"][0]
    assert group["counts"]["logical_calls"] == 1
    assert group["counts"]["call_records"] == 2
    assert group["counts"]["failed_calls"] == 1
    assert group["counts"]["api_calls"] == 0
    assert group["actual_cost_yuan"] is None
    assert group["actual_cost_yuan_lower_bound"] == 0
    assert group["nominal_cost_yuan_lower_bound"] == .1


@pytest.mark.parametrize("group,prompt", [("M4-V", "memory-p3"), ("M5-V", None)])
def test_actual_cd_diagnostics_supply_recorded_versions(group, prompt):
    row = config_row(group=group, memory_update=dict(diagnostics=dict(
        prompt_version=prompt, renderer_version="memory-render-v1")))
    result = version_audit([row])
    assert result["configuration_complete"]
    assert result["groups"][0]["observed"]["prompt_version"] == ["p3"]


def test_renderer_alias_and_conflicting_recorded_versions():
    row = config_row(group="M4-V", memory_prompt_version="memory-p3",
                     memory_renderer_version="memory-render-v1")
    assert version_audit([row])["configuration_complete"]
    row["memory_update"] = dict(diagnostics=dict(renderer_version="memory-render-v2"))
    assert version_audit([row])["issues"]


def test_metadata_renderer_alias_and_reconstruction_warning_survive():
    row = config_row(group="M4-V")
    meta = dict(memory_prompt_version="memory-p3", memory_renderer_version="memory-render-v1",
                metadata_kind="retrospective_documented_reconstruction",
                original_run_meta_available=False, git_commit=None, api_key="DO_NOT_EXPORT")
    result = version_audit([row], meta)
    assert result["configuration_complete"]
    assert result["provenance"]["original_run_meta_available"] is False
    assert result["provenance"]["git_commit"] is None
    assert "DO_NOT_EXPORT" not in str(result)
    meta["memory_render_version"] = "conflicting"
    assert version_audit([row], meta)["issues"]


def test_m5_missing_prompt_version_is_still_unknown():
    row = config_row(group="M5-V", memory_renderer_version="memory-render-v1")
    assert not version_audit([row])["configuration_complete"]
