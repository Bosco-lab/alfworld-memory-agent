"""跨字段诊断只记录矛盾，不修复记忆或改变更新结果。"""
from copy import deepcopy
from types import SimpleNamespace
import pytest

from agent import memory_ports
from agent.memory import ModelMemory
from agent.memory_contract import empty_memory
from agent.memory_ports import MemoryUpdate, checked_update
from agent.plan import build_plan
from agent.verifier import select_action


def diagnose(memory, task=None):
    function = getattr(memory_ports, "diagnose_memory", None)
    assert callable(function), "checked_update 尚未接入只读跨字段诊断"
    return function(memory, task)


def obj(location=None):
    return {"location": location, "states": [], "last_seen": 1, "source": "feedback"}


def done(memory, kind, target, instance=None, cycle=1):
    goal = next(g for g in memory["subgoals"] if g["id"] == f"{kind}{cycle}")
    goal.update(status="done", object=target, instance=instance)


def codes(memory, task=None):
    return {issue["code"] for issue in diagnose(memory, task)["issues"]}


@pytest.mark.parametrize("held,objects,expected", [
    ("apple 1", {}, {"holding_object_missing"}),
    ("apple 1", {"apple 1": obj("cabinet 1")}, {"holding_location_conflict"}),
    (None, {"apple 1": obj("hand")}, {"hand_holding_conflict"}),
    ("apple 1", {"apple 1": obj(None)}, set()),
])
def test_holding_checks_distinguish_missing_unknown_and_contradictory(held, objects, expected):
    memory = empty_memory()
    memory.update(holding=held, objects=objects)
    before = deepcopy(memory)
    report = diagnose(memory)
    assert {i["code"] for i in report["issues"]} == expected
    assert report["version"] == "memory-consistency-v1"
    assert report["issue_count"] == len(expected)
    assert memory == before
    assert all(path.startswith("/memory/") for i in report["issues"] for path in i["paths"])


def test_found_positive_claim_conflicts_only_with_known_other_location():
    memory = empty_memory()
    memory["objects"] = {"apple 1": obj("hand"), "apple 2": obj(None)}
    memory["holding"] = "apple 1"
    memory["searched"] = [{"location": "cabinet 1", "step": 1, "observed_inside": True,
                          "opened": True, "found": ["apple 1", "apple 2", "apple 3"], "last_placed_step": None}]
    issues = diagnose(memory)["issues"]
    assert [i["code"] for i in issues] == ["found_location_conflict"]
    assert issues[0]["paths"] == ["/memory/searched/0/found/0", "/memory/objects/apple 1/location"]


@pytest.mark.parametrize("instruction,kind,target,instance,expected", [
    ("put a pen in cabinet.", "take", "pencil 1", None, "subgoal_object_type_mismatch"),
    ("put a hot apple in cabinet.", "heat", "apple 1", "fridge 1", "subgoal_instance_type_mismatch"),
    ("put a apple in cabinet.", "place", "apple 1", "countertop 1", "subgoal_instance_type_mismatch"),
    ("examine the apple with the desklamp.", "inspect_light", "apple 1", "floorlamp 1", "subgoal_instance_type_mismatch"),
    ("put a apple in cabinet.", "place", "apple 1", None, "subgoal_instance_missing"),
])
def test_completed_goal_binding_uses_exact_target_and_tool_types(instruction, kind, target, instance, expected):
    plan = build_plan(instruction)
    memory = empty_memory(plan.subgoals)
    done(memory, kind, target, instance)
    assert expected in codes(memory, plan.task_spec)


def test_completed_take_is_historical_and_does_not_require_current_holding():
    plan = build_plan("put a apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    done(memory, "take", "apple 1", "countertop 1")
    memory["objects"]["apple 1"] = obj("cabinet 1")
    assert diagnose(memory, plan.task_spec)["issues"] == []


def test_known_same_stage_bindings_cannot_point_to_different_targets():
    plan = build_plan("put a hot apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    done(memory, "take", "apple 1", "countertop 1")
    done(memory, "heat", "apple 2", "microwave 1")
    assert "stage_object_conflict" in codes(memory, plan.task_spec)


def test_two_object_stages_allow_distinct_targets_and_reject_same_object_or_destinations():
    plan = build_plan("put two apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    done(memory, "place", "apple 1", "cabinet 1")
    done(memory, "place", "apple 2", "cabinet 1", cycle=2)
    assert diagnose(memory, plan.task_spec)["issues"] == []
    done(memory, "place", "apple 1", "cabinet 2", cycle=2)
    assert {"two_object_duplicate", "two_object_destination_conflict"} <= codes(memory, plan.task_spec)


def test_unrecognized_goal_ids_do_not_guess_stage_from_list_order():
    plan = build_plan("put two apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    done(memory, "take", "apple 1")
    done(memory, "find", "apple 2", cycle=2)
    memory["subgoals"][1]["id"] = "custom"
    assert "stage_object_conflict" not in codes(memory, plan.task_spec)


class PatchClient:
    def chat(self, messages, **kwargs):
        return SimpleNamespace(
            parsed={"operations": [
                {"op": "set", "path": "/holding", "value": "apple 9"},
                {"op": "set", "path": "/subgoals/0/id", "value": "invalid"},
                {"op": "set", "path": "/at", "value": "cabinet 1"},
            ]},
            parse_error=None, truncated=False,
            log={"purpose": "memory_update", "input_tokens": 1, "output_tokens": 1},
        )


def test_checked_update_reports_partial_patch_without_repair_or_decision_change():
    plan = build_plan("put a apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    kwargs = dict(task="put a apple in cabinet.", plan=plan, command="look",
                  feedback="Nothing happens.", step=1, task_id="fixture", repeat_id=0)
    backend = ModelMemory(PatchClient())
    raw = backend.update(deepcopy(memory), **kwargs)
    result = checked_update(backend, memory, **kwargs)
    assert result.diagnostics.get("consistency", {}).get("issue_count") == 1
    assert result.memory == raw.memory and result.calls == raw.calls
    assert not result.failed and result.illegal_operations == raw.illegal_operations
    assert result.memory["holding"] == "apple 9" and result.memory["at"] == "cabinet 1"
    assert len(result.illegal_operations) == 1 and memory["holding"] is None
    arguments = (["go to cabinet 1", "look"], ["go to cabinet 1", "look"], plan.task_spec)
    assert select_action(*arguments, result.memory) == select_action(*arguments, raw.memory)


def test_failed_update_diagnostics_preserve_original_result_and_failure():
    plan = build_plan("put a apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    memory["holding"] = "apple 1"
    raw = MemoryUpdate(deepcopy(memory), [{"purpose": "memory_update"}], True, "fixture",
                       diagnostics={"existing": {"value": 3}})
    class Backend:
        mode = "M4"
        def update(self, memory, **kwargs):
            return raw
    before = deepcopy(raw)
    result = checked_update(Backend(), memory, plan=plan)
    assert result.diagnostics.get("consistency", {}).get("issue_count") == 1
    assert raw == before and result.failed and result.memory == memory
    assert result.calls == raw.calls and result.reason == "fixture"
    assert result.diagnostics["existing"] == {"value": 3}


@pytest.mark.parametrize("kind", ["find", "take"])
def test_second_completed_stage_cannot_reuse_still_placed_first_object(kind):
    plan = build_plan("put two apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    done(memory, "place", "apple 1", "cabinet 1")
    done(memory, kind, "apple 1", cycle=2)
    next(g for g in memory["subgoals"] if g["id"] == "place2")["instance"] = "cabinet 1"
    report = diagnose(memory, plan.task_spec)
    issue = next((item for item in report["issues"] if item["code"] == "two_object_duplicate"), None)
    assert issue is not None
    index = next(i for i, g in enumerate(memory["subgoals"]) if g["id"] == f"{kind}2")
    assert f"/memory/subgoals/{index}/object" in issue["paths"]


@pytest.mark.parametrize("change", ["first_pending", "first_custom", "second_custom", "second_unknown"])
def test_second_stage_duplicate_diagnosis_does_not_guess_unknown_progress(change):
    plan = build_plan("put two apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    done(memory, "place", "apple 1", "cabinet 1")
    done(memory, "find", "apple 1", cycle=2)
    first = next(g for g in memory["subgoals"] if g["id"] == "place1")
    second = next(g for g in memory["subgoals"] if g["id"] == "find2")
    if change == "first_pending":
        first["status"] = "todo"
    elif change == "first_custom":
        first["id"] = "custom-first"
    elif change == "second_custom":
        second["id"] = "custom-second"
    else:
        second["object"] = None
    assert "two_object_duplicate" not in codes(memory, plan.task_spec)
