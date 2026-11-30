"""离线重放柜门状态遗漏，固定逐条补丁合同。"""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.memory import ModelMemory
from agent.memory_ports import checked_update
from agent.plan import build_plan


FIXTURE = Path(__file__).resolve().parents[1] / "examples/memory_feedback/open_state_cases_v1.json"
CASE_IDS = (
    "p3-v1-step7", "p3-v1-step12", "p3-v1-step18", "p3-v1-step28",
    "p4-v1-step7", "p4-v2-step7",
)


class ScriptedClient:
    """仅替代模型服务，离线返回记录中的 JSON 回复。"""

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        return SimpleNamespace(
            parsed=json.loads(self.reply["content"]),
            parse_error=None,
            truncated=self.reply["finish_reason"] == "length",
            log={"purpose": kwargs["purpose"]},
        )


def load_case(case_id):
    assert FIXTURE.is_file(), "缺少真实柜门状态回归样例"
    return next(case for case in json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
                if case["id"] == case_id)


def replay(case, reply):
    plan = build_plan(case["task"])
    assert plan.task_spec.to_dict() == case["task_spec"]
    assert plan.plan_line == case["plan"]
    client = ScriptedClient(reply)
    backend = ModelMemory(
        client,
        prompt_version=case["memory_prompt_version"],
        renderer_version=case["memory_renderer_version"],
    )
    memory = case["memory_before"]
    original = deepcopy(memory)
    original_plan = deepcopy(plan)
    result = checked_update(
        backend, memory, task=case["task"], plan=plan, command=case["command"],
        feedback=case["feedback"], step=case["step"], task_id="offline-open-state", repeat_id=0,
    )
    assert memory == original
    assert plan == original_plan
    assert client.calls == 1
    assert len(result.calls) == 1
    return result


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_recorded_open_state_omission_replays_exactly(case_id):
    case = load_case(case_id)
    result = replay(case, case["model_reply"])

    assert result.memory == case["memory_after"]
    assert {
        "failed": result.failed,
        "reason": result.reason,
        "illegal_operations": result.illegal_operations,
    } == case["memory_update"]
    cabinet = next(row for row in result.memory["searched"] if row["location"] == "cabinet 1")
    assert cabinet["opened"] is True


def test_synthetic_close_patch_updates_only_the_opened_field():
    case = load_case("p3-v1-step7")
    expected = deepcopy(case["memory_before"])
    index = next(i for i, row in enumerate(expected["searched"]) if row["location"] == "cabinet 1")
    expected["searched"][index]["opened"] = False
    reply = {
        "content": json.dumps({"operations": [
            {"op": "set", "path": f"/searched/{index}/opened", "value": False},
        ]}),
        "finish_reason": "stop",
    }

    result = replay(case, reply)

    assert result.memory == expected
    assert not result.failed
    assert not result.illegal_operations


def test_synthetic_operations_can_edit_an_extension_in_a_new_record():
    case = load_case("p3-v1-step7")
    expected = deepcopy(case["memory_before"])
    assert "cup 999" not in expected["objects"]
    new_object = {
        "location": None, "states": [], "last_seen": case["step"], "source": "feedback",
        "extension": {"label": "initial"},
    }
    expected["objects"]["cup 999"] = {**new_object, "extension": {"label": "updated"}}
    reply = {
        "content": json.dumps({"operations": [
            {"op": "set", "path": "/objects/cup 999", "value": new_object},
            {"op": "set", "path": "/objects/cup 999/extension/label", "value": "updated"},
        ]}),
        "finish_reason": "stop",
    }

    result = replay(case, reply)

    assert result.memory == expected
    assert not result.failed
    assert not result.illegal_operations
