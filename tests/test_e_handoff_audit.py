"""E version segregation and C/D accounting; fixtures contain no game truth."""
from copy import deepcopy

import pytest

from eval.run_audit import audit as run_audit, metadata_defaults
from eval.memory_audit import audit as memory_audit


def config_row(**changes):
    row = dict(split="train", config_id="M2-wide", group="M2", task_id="t", repeat_id=0,
               prompt_version="p3", model="qwen-snapshot", thought=True, k=1,
               max_steps=50, budget_tokens=None, temperature=0)
    row.update(changes)
    return row


def memory_row(**changes):
    call = dict(purpose="generate", cached=True, input_tokens=10, output_tokens=2,
                cost_yuan=0, cost_yuan_nominal=.1)
    row = dict(schema_version="loop-memory-v1", split="train", config_id="M4-V", group="M4-V",
               task_id="t", repeat_id=0, step=1, prompt_version="p3", command="look", feedback="room",
               won=True, done=True, memory_before={"at":"desk 1"}, memory_after={"at":"desk 1"},
               memory_update=dict(failed=False, reason=None, illegal_operations=[], diagnostics={"skipped":"episode_over"}),
               decision=dict(regeneration_used=False, selection_rounds=[], generations=[{"llm_calls":[call]}]),
               llm_calls=[call], is_invalid_action=False)
    row.update(changes)
    return row


def test_explicit_wide_null_is_known_but_absent_budget_is_unknown():
    assert run_audit([config_row()])["configuration_complete"]
    row = config_row()
    del row["budget_tokens"]
    assert not run_audit([row])["configuration_complete"]


@pytest.mark.parametrize("changes", [{"prompt_version":"p1"},{"max_steps":75},{"thought":False},{"temperature":.7}])
def test_same_config_with_changed_conditions_cannot_be_pooled(changes):
    result = run_audit([config_row(),config_row(**changes)])
    assert any("mixed configuration" in i["error"] for i in result["issues"])


def test_main_runner_metadata_and_conflict_are_checked_without_exporting_secrets():
    meta = dict(secret="SHOULD_NOT_APPEAR", llm_metadata={"model":"qwen-snapshot", "api_key":"PRIVATE"},
                prompt_version="p3", config={"jobs":[dict(config_id="M2-wide",thought=True,k=1,max_steps=50,budget_tokens=None,temperature=0)]})
    assert "api_key" not in metadata_defaults(meta,"M2-wide")
    row = config_row()
    del row["model"]
    result = run_audit([row],meta)
    assert result["configuration_complete"]
    assert "PRIVATE" not in str(result)
    assert run_audit([config_row(max_steps=75)],meta)["issues"]


def test_required_prompt_and_memory_versions():
    assert run_audit([config_row(prompt_version="p1")], required_prompt="p3")["issues"]
    missing = run_audit([config_row(group="M4")])["missing_fields"]
    assert {x["field"] for x in missing} == {"memory_prompt_version","memory_render_version"}


def test_sc_secondary_temperature_is_not_confused_with_base_temperature():
    calls = [dict(purpose="generate", sample_idx=i, params={"temperature":0 if i==0 else .7}) for i in range(3)]
    assert not run_audit([config_row(llm_calls=calls)])["issues"]


def test_terminal_skipped_update_not_scored_and_nested_calls_not_double_counted():
    result = memory_audit([memory_row()])
    assert not result["issues"]
    group = result["groups"][0]
    assert group["counts"]["logical_calls"] == 1
    assert group["counts"]["skipped_update_steps"] == 1
    assert group["update_failure_rate"] is None
    assert group["actual_cost_yuan"] == 0
    assert group["memory_accuracy"] is None


def test_partial_illegal_updates_are_not_entire_update_failures():
    update = dict(failed=False,reason=None,illegal_operations=[{"reason":"bad path"}],diagnostics={})
    result = memory_audit([memory_row(memory_update=update)])
    group = result["groups"][0]
    assert group["counts"]["illegal_operations"] == 1
    assert group["update_failure_rate"] == 0


def test_rule_update_does_not_require_memory_api_calls():
    update = dict(failed=False,reason=None,illegal_operations=[],diagnostics={})
    group = memory_audit([memory_row(group="M5", memory_update=update)])["groups"][0]
    assert group["counts"]["update_attempts"] == 1
    assert group["counts"]["memory_calls"] == 0


def test_usage_unknown_is_not_zero_cost():
    row = memory_row()
    row["llm_calls"][0]["usage_unknown"] = True
    assert memory_audit([row])["groups"][0]["actual_cost_yuan"] is None


def test_inconsistent_skip_and_duplicate_steps_are_rejected():
    row = memory_row(memory_after={"at":"cabinet 1"})
    assert memory_audit([row])["issues"]
    row = memory_row(won=False,done=False)
    assert memory_audit([row,deepcopy(row)])["issues"]


def test_missing_old_fields_are_not_synthesized():
    row = memory_row()
    del row["memory_update"]
    result = memory_audit([row])
    assert result["issues"] and not result["groups"]


def test_audits_preserve_input():
    row = memory_row()
    original = deepcopy(row)
    memory_audit([row])
    assert row == original


def test_scripted_and_real_roles_remain_separate():
    a = memory_row(evaluation_role="scripted_interface_test_only")
    b = memory_row(task_id="other",evaluation_role="model_development")
    result = memory_audit([a,b])
    assert len(result["groups"]) == 2


def test_malformed_decision_is_reported():
    result = memory_audit([memory_row(decision={"selection_rounds": ["invalid"]})])
    assert result["issues"] and not result["groups"]
