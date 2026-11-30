"""验证路径输入无损、旧提示兼容以及 M4 补丁边界。"""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

import agent.memory as memory_module
from agent.llm_client import ContentFilterError, InfraFailure
from agent.memory import ModelMemory, build_memory_messages
from agent.memory_contract import empty_memory, validate_memory
from agent.memory_ports import checked_update
from agent.plan import build_plan

TASK = "put a hot cup in countertop."
COMMAND = "go to countertop 9"
FEEDBACK = "You arrive at countertop 9. On the countertop 9, you see a mug 7."
INTRO = (
    "Full previous memory is encoded losslessly below as JSON Pointer-addressed records. "
    "Keys are the current path index in the original memory; never prefix output paths with "
    "/memory_by_path. Array indices refer to this snapshot and shift after removals.\n"
)


def decode_records(records):
    """独立还原路径值，要求同一列表按其原始连续索引出现。"""
    recovered = {}
    for pointer, value in records.items():
        parts = [part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/")]
        if len(parts) == 1:
            recovered[parts[0]] = value
        elif parts[0] == "objects":
            recovered.setdefault(parts[0], {})[parts[1]] = value
        else:
            container = recovered.setdefault(parts[0], [])
            assert len(container) == int(parts[1])
            container.append(value)
    return recovered


@pytest.mark.parametrize("with_records", [False, True])
def test_lossless_order_and_copy(with_records):
    from agent.memory_input import build_path_records

    memory = empty_memory()
    memory["~/扩展"] = {"": [{"a~/b": ["原值"]}]}
    memory[""] = None
    collection_paths = ["/objects", "/searched", "/subgoals", "/failures"]
    if with_records:
        memory["objects"] = {
            "cup 9": {"location": None, "states": [], "last_seen": 0, "source": "feedback",
                      "extra": {"~": ["对象"]}},
            "cup 1": {"location": "drawer 8", "states": ["cool"], "last_seen": 0,
                      "source": "feedback"},
        }
        memory["searched"] = [
            {"location": "drawer 8", "step": 0, "opened": None, "observed_inside": False,
             "found": [], "last_placed_step": None, "extra": []},
            {"location": "drawer 2", "step": 1, "opened": True, "observed_inside": True,
             "found": [], "last_placed_step": 0},
        ]
        memory["subgoals"] = deepcopy(build_plan("put two cup in drawer.").subgoals)
        memory["subgoals"][2].update(object="cup 9", instance="drawer 8")
        memory["subgoals"][5].update(object="cup 1", instance="drawer 8", extra=[{}])
        memory["failures"] = [
            {"command": "look", "step": 1, "condition": "历史", "extra": {"~": [True]}},
        ]
        collection_paths = [
            "/objects/cup 9", "/objects/cup 1", "/searched/0", "/searched/1",
            "/subgoals/0", "/subgoals/1", "/subgoals/2", "/subgoals/3", "/subgoals/4",
            "/subgoals/5", "/failures/0",
        ]
    validate_memory(memory)
    before = deepcopy(memory)
    records = build_path_records(memory)
    assert list(records) == [
        "/schema_version", "/at", "/holding", *collection_paths, "/~0~1扩展", "/",
    ]
    assert decode_records(records) == before
    assert memory == before
    records["/~0~1扩展"][""][0]["a~/b"].append("修改输出")
    if with_records:
        assert records["/subgoals/2"]["object"] == "cup 9"
        assert records["/subgoals/5"]["object"] == "cup 1"
        for path in ["/objects/cup 9", "/searched/0", "/subgoals/5", "/failures/0"]:
            records[path]["extra"] = None
            records[path]["independent"] = True
    else:
        records["/objects"]["cup 9"] = {}
        records["/searched"].append({})
    assert memory == before


@pytest.mark.parametrize("version,expected", [
    ("memory-p3", "650e561ea92ed93eb7d40595b68e0d0d0afd0491b8f7b6d757c1a04c1a53f538"),
    ("memory-p4", "790251ed8ba2611b14a8bf828d801850e58324abfaad772b256764979f5fa5aa"),
    ("memory-p5", "6e30d88dfc880d84cd46816643b5adea09dca4882a0ea2320a6fc55b050f8e10"),
])
def test_prior_prompt_bytes(version, expected):
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["failures"] = [{"command": "look", "step": 1, "condition": "中文历史"}]
    messages = build_memory_messages(TASK, plan, memory, 3, COMMAND, FEEDBACK, prompt_version=version)
    payload = json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
    assert hashlib.sha256(payload.encode()).hexdigest() == expected
    assert memory_module.MEMORY_PROMPT_VERSION == "memory-p3"


@pytest.mark.parametrize("task", [
    "put some cup on countertop.",
    "put a clean bowl in microwave.",
    "heat some cup and put it in sidetable.",
    "put a cool pan in countertop.",
    "put two pencil in drawer.",
    "examine the pen with the desklamp.",
])
def test_exact_user_payload_for_each_task(task):
    plan = build_plan(task)
    memory = empty_memory(plan.subgoals)
    feedback = 'Raw "Feedback": []\n第二行'
    messages = build_memory_messages(task, plan, memory, 7, COMMAND, feedback, prompt_version="memory-p6")
    original = build_memory_messages(task, plan, memory, 7, COMMAND, feedback)
    assert messages[0] == original[0]
    assert messages[1]["role"] == "user"
    content = messages[1]["content"]
    assert content.startswith(INTRO)
    wire = content[len(INTRO):]
    payload = json.loads(wire)
    assert list(payload) == ["input_format", "task", "plan", "memory_by_path", "step", "command", "feedback"]
    assert payload == {
        "input_format": "memory-path-records-v1", "task": task, "plan": plan.plan_line,
        "memory_by_path": payload["memory_by_path"], "step": 7, "command": COMMAND, "feedback": feedback,
    }
    assert decode_records(payload["memory_by_path"]) == memory
    assert json.dumps(payload, ensure_ascii=False, separators=(",", ":")) == wire


class ScriptedClient:
    def __init__(self, parsed=None, *, truncated=False, parse_error=None, error=None):
        self.requests = []
        self.error = error
        self.reply = SimpleNamespace(parsed=parsed, truncated=truncated, parse_error=parse_error,
                                     log={"purpose": "memory_update"})

    def chat(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        if self.error:
            raise self.error
        return self.reply


def send(client, memory, plan):
    result = checked_update(
        ModelMemory(client, prompt_version="memory-p6"), memory, task=TASK, plan=plan,
        command=COMMAND, feedback=FEEDBACK, step=7, task_id="PRIVATE_GAME_ID", repeat_id=3,
    )
    assert len(client.requests) == 1
    messages, metadata = client.requests[0]
    assert metadata == {"purpose": "memory_update", "task_id": "PRIVATE_GAME_ID", "repeat_id": 3, "step": 7}
    assert "PRIVATE_GAME_ID" not in str(messages)
    payload = json.loads(messages[1]["content"][len(INTRO):])
    assert decode_records(payload["memory_by_path"]) == memory
    assert result.diagnostics["prompt_version"] == "memory-p6"
    return result


def test_checked_update_rejects_independently_and_keeps_legal_wrong_beliefs(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("M4 不得调用规则更新器")

    monkeypatch.setattr(memory_module, "apply_feedback", forbidden)
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    before = deepcopy(memory)
    record = {"location": "countertop 9", "states": [], "last_seen": 7, "source": "feedback"}
    client = ScriptedClient({"operations": [
        {"op": "set", "path": "/objects/mug 7/states", "value": ["cool"]},
        {"op": "set", "path": "/objects/mug 7", "value": record},
        {"op": "set", "path": "/objects/mug 7/last_seen", "value": 8},
        {"op": "set", "path": "/objects/mug 7/states", "value": ["hot"]},
        {"op": "set", "path": "/subgoals/0/status", "value": "done"},
        {"op": "set", "path": "/subgoals/0/object", "value": "mug 7"},
    ]})
    result = send(client, memory, plan)
    assert not result.failed
    assert [item["index"] for item in result.illegal_operations] == [0, 2]
    assert result.memory["objects"] == {"mug 7": {**record, "states": ["hot"]}}
    assert result.memory["subgoals"][0] == {**before["subgoals"][0], "object": "mug 7", "status": "done"}
    assert result.memory["at"] == "middle of room"
    assert result.diagnostics["consistency"]["issue_count"] == 1
    assert memory == before


@pytest.mark.parametrize("kwargs,reason", [
    ({"parsed": {"operations": []}}, None),
    ({"parsed": {"operations": []}, "truncated": True}, "length"),
    ({"parsed": {"operations": []}, "parse_error": "invalid JSON"}, "invalid_operations_envelope"),
    ({"parsed": {"operations": [], "extra": True}}, "invalid_operations_envelope"),
    ({"error": InfraFailure("offline test", {})}, "infra"),
    ({"error": ContentFilterError("offline test", {})}, "content_filter"),
])
def test_no_operations_or_model_failure_preserves_previous_memory(kwargs, reason):
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["extensions"] = {"~": [1]}
    before = deepcopy(memory)
    result = send(ScriptedClient(**kwargs), memory, plan)
    assert result.memory == before and memory == before
    assert not result.illegal_operations
    assert (result.failed, result.reason) == (reason is not None, reason)
    result.memory["extensions"]["~"].append(2)
    assert memory == before



def test_patch_paths_use_original_memory_and_shift_after_removal():
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["searched"] = [
        {"location": f"cabinet {number}", "step": 1, "observed_inside": True,
         "opened": True, "found": [], "last_placed_step": None}
        for number in (9, 2, 6)
    ]
    client = ScriptedClient({"operations": [
        {"op": "set", "path": "/memory_by_path/searched/0/opened", "value": False},
        {"op": "remove", "path": "/searched/1"},
        {"op": "set", "path": "/searched/1/opened", "value": False},
    ]})
    result = send(client, memory, plan)
    assert not result.failed
    assert [item["index"] for item in result.illegal_operations] == [0]
    assert result.memory["searched"] == [
        memory["searched"][0], {**memory["searched"][2], "opened": False},
    ]


def test_pointer_escapes_object_key_segments():
    from agent.memory_input import build_path_records

    records = build_path_records({"objects": {"object~/name": {"extension": [True]}}})
    assert records == {"/objects/object~0~1name": {"extension": [True]}}
