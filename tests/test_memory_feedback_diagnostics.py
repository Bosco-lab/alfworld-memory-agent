"""开关反馈诊断的离线回放及支持边界。"""
from copy import deepcopy
from dataclasses import replace
import json

import pytest

from agent import memory_ports
from agent.memory_contract import empty_memory
from agent.memory_ports import MemoryUpdate, checked_update
from agent.plan import build_plan
from agent.verifier import select_action
from test_memory_open_state_regression import CASE_IDS, load_case, replay


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_recorded_cabinet_conflict_keeps_model_result(case_id):
    case = load_case(case_id)
    result = replay(case, case["model_reply"])
    diagnostic = result.diagnostics["feedback_consistency"]
    assert diagnostic["version"] == "memory-feedback-v1"
    assert diagnostic["status"] == "issues"
    assert diagnostic["evidence_count"] == diagnostic["evaluated_count"] == diagnostic["issue_count"] == 1
    evidence = diagnostic["evidence"][0]
    assert evidence["entity"] == "cabinet 1"
    assert evidence["expected_opened"] is False and evidence["after_opened"] is True
    assert evidence["status"] == "conflict"
    cabinet_index = next(i for i, row in enumerate(case["memory_after"]["searched"])
                         if row["location"] == "cabinet 1")
    assert evidence["paths"] == [f"/memory/searched/{cabinet_index}/opened"]
    assert result.memory == case["memory_after"]
    assert result.calls == [{"purpose": "memory_update"}]
    assert {
        "failed": result.failed,
        "reason": result.reason,
        "illegal_operations": result.illegal_operations,
    } == case["memory_update"]
    plan = build_plan(case["task"])
    arguments = (["open cabinet 1", "look"], ["open cabinet 1", "look"], plan.task_spec)
    assert select_action(*arguments, result.memory) == select_action(*arguments, case["memory_after"])


def test_synthetic_close_patch_matches_same_feedback_without_other_memory_changes():
    case = load_case("p3-v1-step7")
    expected = deepcopy(case["memory_before"])
    index = next(i for i, row in enumerate(expected["searched"]) if row["location"] == "cabinet 1")
    expected["searched"][index]["opened"] = False
    reply = {
        **case["model_reply"],
        "content": json.dumps({"operations": [
            {"op": "set", "path": f"/searched/{index}/opened", "value": False},
        ]}),
    }

    result = replay(case, reply)

    assert result.memory == expected
    diagnostic = result.diagnostics["feedback_consistency"]
    assert diagnostic["status"] == "consistent" and diagnostic["issues"] == []
    assert diagnostic["evidence"][0]["status"] == "matched"
    assert diagnostic["evidence"][0]["before_opened"] is True
    assert diagnostic["evidence"][0]["after_opened"] is False


def diagnose(before, after, feedback, *, command="open cabinet 12", update_failed=False):
    return memory_ports.diagnose_feedback(
        before, after, command=command, feedback=feedback, update_failed=update_failed
    )


def search_record(location, opened):
    return {
        "location": location, "step": 2, "observed_inside": True,
        "opened": opened, "found": ["mug 2"], "last_placed_step": 1,
    }


@pytest.mark.parametrize(("feedback", "opened"), [
    ("You open the cabinet 12.", True),
    ("You open the cabinet 12. In it, you see a mug 2.", True),
    ("You open the cabinet 12. The cabinet 12 is open. In it, you see nothing.", True),
    ("You arrive at cabinet 12. The cabinet 12 is open. In it, you see a mug 2 and an apple 1.", True),
    ("The cabinet 12 is closed.", False),
])
def test_explicit_observation_matches_actual_index_and_preserves_history(feedback, opened):
    before = empty_memory()
    before["searched"] = [search_record("cabinet 1", True), search_record("cabinet 12", None)]
    after = deepcopy(before)
    after["searched"][1]["opened"] = opened
    untouched = deepcopy((before, after))

    result = diagnose(before, after, feedback)

    assert result["status"] == "consistent" and not result["issues"]
    assert result["evidence_count"] == result["evaluated_count"] == 1
    assert result["evidence"][0]["status"] == "matched"
    assert result["evidence"][0]["after_opened"] is opened
    assert result["evidence"][0]["paths"] == ["/memory/searched/1/opened"]
    assert (before, after) == untouched


@pytest.mark.parametrize("searched", [[], [search_record("cabinet 12", None)]])
def test_first_closed_observation_flags_missing_or_unknown_opened(searched):
    after = empty_memory()
    after["searched"] = searched
    result = diagnose(empty_memory(), after, "You arrive at cabinet 12. The cabinet 12 is closed.")
    assert result["status"] == "issues"
    assert result["issue_count"] == result["evaluated_count"] == 1
    assert result["evidence"][0]["status"] == "missing_or_unknown"
    assert result["evidence"][0]["after_opened"] is None
    assert result["evidence"][0]["paths"] == [
        "/memory/searched/0/opened" if searched else "/memory/searched"
    ]


@pytest.mark.parametrize("feedback", [
    None, "", ["You open the cabinet 12."], "Nothing happens.", "You cannot open the cabinet 12.",
    "The cabinet 12 is not open.", '"The cabinet 12 is open."',
    'The sign says "The cabinet 12 is open."', "If the cabinet 12 is open, look inside.",
    "The cabinet 12 is open. This was only a suggestion.",
    "You open the cabinet 12. In it, you see a mug 2 if the door is open.",
    "You arrive at cabinet 1. The cabinet 12 is closed.", "The cabinet 0 is open.",
    "The cabinet 12 is open. The cabinet 12 is closed.",
    "You open the cabinet 12. The cabinet 12 is closed.",
])
def test_unsupported_or_conflicting_feedback_is_not_assessed(feedback):
    result = diagnose(empty_memory(), empty_memory(), feedback)
    assert result["status"] == "not_assessed"
    assert result["evaluated_count"] == result["issue_count"] == 0
    assert result["issues"] == []


def test_no_feedback_or_failed_update_preserves_backend_metadata():
    raw = MemoryUpdate(empty_memory(), [{"purpose": "memory_update"}], failed=True, reason="parse_error")

    class Backend:
        mode = "M4"

        def update(self, memory, **kwargs):
            return raw

    result = checked_update(Backend(), raw.memory, command="open cabinet 12",
                            feedback="You open the cabinet 12.")
    diagnostic = result.diagnostics["feedback_consistency"]
    assert diagnostic["status"] == "not_assessed" and diagnostic["reason"] == "update_failed"
    assert diagnostic["evidence_count"] == diagnostic["evaluated_count"] == 0
    assert result.calls == raw.calls and result.reason == raw.reason
    assert raw.diagnostics == {}
    for kwargs in ({}, {"feedback": "You open the cabinet 12."}, {"command": "open cabinet 12"}):
        raw = replace(raw, failed=False, reason=None)
        diagnostic = checked_update(Backend(), raw.memory, **kwargs).diagnostics["feedback_consistency"]
        assert diagnostic["status"] == "not_assessed" and diagnostic["evidence_count"] == 0
