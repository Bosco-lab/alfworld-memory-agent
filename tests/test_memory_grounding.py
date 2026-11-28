"""memory-p5 的提示边界与可执行示例回归；脚本回复不证明真实模型遵循提示。"""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

import agent.memory as memory_module
from agent.memory import ModelMemory, build_memory_messages
from agent.memory_contract import empty_memory
from agent.memory_patch import apply_operations
from agent.memory_ports import checked_update
from agent.plan import build_plan

TASK = "put a hot cup in countertop."
FEEDBACK = "You arrive at countertop 9. On the countertop 9, you see a mug 7."


class ScriptedClient:
    """只替代外部模型请求，真实后端、补丁和诊断链路仍执行。"""
    def __init__(self, parsed, *, truncated=False):
        self.parsed = parsed
        self.truncated = truncated
        self.requests = []

    def chat(self, messages, **kwargs):
        self.requests.append((deepcopy(messages), kwargs))
        return SimpleNamespace(parsed=self.parsed, parse_error=None,
                               truncated=self.truncated,
                               log={"purpose": "memory_update"})


def send(client, memory, plan, *, task=TASK, command="inventory",
         feedback="You are not carrying anything.", step=7):
    backend = ModelMemory(client, prompt_version="memory-p5")
    return checked_update(
        backend, memory, task=task, plan=plan, command=command, feedback=feedback,
        step=step, task_id="PRIVATE_GAMEFILE_SEED_ONLY", repeat_id=3)


def parse_p5_payload(content):
    """独立拆解前置任务约束与旧标签段，JSON 中的标签文本不得截断字段。"""
    prefix = "Task constraints (JSON):\n"
    assert content.startswith(prefix)
    decoder = json.JSONDecoder()
    spec, end = decoder.raw_decode(content[len(prefix):])
    rest = content[len(prefix) + end:]
    assert rest.startswith("\nTask: ")
    task, rest = rest[len("\nTask: "):].split("\nPlan: ", 1)
    plan, rest = rest.split("\nPrevious full memory:\n", 1)
    memory, end = decoder.raw_decode(rest)
    rest = rest[end:]
    label = "\nCurrent path index (derived only from the memory above):\n"
    assert rest.startswith(label)
    path_index, end = decoder.raw_decode(rest[len(label):])
    rest = rest[len(label) + end:]
    assert rest.startswith("\nStep ")
    step, rest = rest[len("\nStep "):].split("\nCommand: ", 1)
    command, rest = rest.split("\nFeedback: ", 1)
    ending = "\nReturn JSON operations."
    assert rest.endswith(ending)
    return {"task_spec": spec, "task": task, "plan": plan, "memory": memory,
            "path_index": path_index, "step": int(step), "command": command,
            "feedback": rest[:-len(ending)]}


def p5_system():
    plan = build_plan(TASK)
    return build_memory_messages(TASK, plan, empty_memory(plan.subgoals), 3,
                                 "go to countertop 9", FEEDBACK,
                                 prompt_version="memory-p5")[0]["content"]


def embedded_example(marker):
    text = p5_system()
    start = text.index('{"operations":[', text.index(marker))
    return json.JSONDecoder().raw_decode(text[start:])[0]["operations"]


@pytest.mark.parametrize("version,expected", [
    ("memory-p3", "650e561ea92ed93eb7d40595b68e0d0d0afd0491b8f7b6d757c1a04c1a53f538"),
    ("memory-p4", "790251ed8ba2611b14a8bf828d801850e58324abfaad772b256764979f5fa5aa"),
])
def test_legacy_complete_messages_remain_byte_compatible(version, expected):
    # 在 p5 实现前保存的完整消息散列；保护旧请求缓存及实验复现。
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["failures"] = [{"command": "look", "step": 1, "condition": "中文历史"}]
    messages = build_memory_messages(TASK, plan, memory, 3, "go to countertop 9",
                                     FEEDBACK, prompt_version=version)
    payload = json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
    assert hashlib.sha256(payload.encode()).hexdigest() == expected
    assert memory_module.MEMORY_PROMPT_VERSION == "memory-p3"


@pytest.mark.parametrize("task,object_type,destination,lamp", [
    ("put some cup on countertop.", "cup", "countertop", None),
    ("put a clean bowl in microwave.", "bowl", "microwave", None),
    ("heat some cup and put it in sidetable.", "cup", "sidetable", None),
    ("put a cool pan in countertop.", "pan", "countertop", None),
    ("put two pencil in drawer.", "pencil", "drawer", None),
    ("examine the pen with the desklamp.", "pen", None, "desklamp"),
])
def test_p5_frontloads_public_task_spec_and_preserves_raw_inputs(
        task, object_type, destination, lamp):
    plan = build_plan(task)
    memory = empty_memory(plan.subgoals)
    memory["failures"] = [{"command": "look", "step": 0, "condition": "已观察，无变化"}]
    before = deepcopy(memory)
    client = ScriptedClient({"operations": []})
    result = send(client, memory, plan, task=task, feedback="Raw FEEDBACK: []\n第二行")
    assert result.memory == before and memory == before and not result.failed
    assert len(client.requests) == 1
    messages, request = client.requests[0]
    payload = parse_p5_payload(messages[1]["content"])
    assert messages[1]["content"].startswith("Task constraints (JSON):\n")
    assert set(payload) == {"task_spec", "task", "plan", "memory", "path_index",
                            "step", "command", "feedback"}
    assert payload["task_spec"] == {
        "task_type": plan.task_spec.task_type, "object_type": object_type,
        "receptacle_type": destination, "lamp_type": lamp}
    assert payload["task"] == task and payload["plan"] == plan.plan_line
    assert payload["memory"] == before
    assert payload["feedback"] == "Raw FEEDBACK: []\n第二行"
    legacy = build_memory_messages(task, plan, before, 7, "inventory",
                                   "Raw FEEDBACK: []\n第二行", prompt_version="memory-p3")
    header = "Task constraints (JSON):\n" + json.dumps(plan.task_spec.to_dict(), ensure_ascii=False) + "\n"
    assert messages[1]["content"] == header + legacy[1]["content"]
    assert payload["command"] == "inventory" and payload["step"] == 7
    assert payload["path_index"]["subgoals"]["find1"] == {
        "path": "/subgoals/0", "kind": "find"}
    assert "PRIVATE_GAMEFILE_SEED_ONLY" not in str(messages)
    assert request["purpose"] == "memory_update"
    assert result.diagnostics["prompt_version"] == "memory-p5"


def test_p5_non_target_take_example_edits_existing_search_without_refreshing_it():
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["at"] = "cabinet 9"
    memory["objects"]["mug 7"] = {
        "location": "cabinet 9", "states": ["clean"], "last_seen": 2, "source": "feedback"}
    memory["searched"] = [{
        "location": "cabinet 9", "step": 2, "observed_inside": True, "opened": True,
        "found": ["mug 7", "plate 4"], "last_placed_step": 1}]
    before = deepcopy(memory)
    operations = embedded_example("NON-TARGET TAKE EXAMPLE")
    result = send(ScriptedClient({"operations": operations}), memory, plan,
                  command="take mug 7 from cabinet 9",
                  feedback="You pick up the mug 7 from the cabinet 9.", step=3)
    assert not result.failed and not result.illegal_operations
    assert result.memory["holding"] == "mug 7"
    assert result.memory["objects"]["mug 7"] == {
        "location": "hand", "states": ["clean"], "last_seen": 3, "source": "feedback"}
    expected_search = deepcopy(before["searched"])
    expected_search[0]["found"] = ["plate 4"]
    assert result.memory["searched"] == expected_search
    assert result.memory["subgoals"] == before["subgoals"]


def test_p5_non_target_processing_example_is_not_a_contents_observation():
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["at"] = "microwave 6"
    memory["holding"] = "mug 7"
    memory["objects"]["mug 7"] = {
        "location": "hand", "states": ["cool"], "last_seen": 4, "source": "feedback"}
    memory["searched"] = [{
        "location": "microwave 6", "step": 4, "observed_inside": True, "opened": True,
        "found": [], "last_placed_step": 2}]
    before = deepcopy(memory)
    result = send(ScriptedClient({"operations": embedded_example("NON-TARGET HEAT EXAMPLE")}),
                  memory, plan, command="heat mug 7 with microwave 6",
                  feedback="You heat the mug 7 using the microwave 6.", step=5)
    assert not result.failed and not result.illegal_operations
    assert result.memory["objects"]["mug 7"] == {
        "location": "hand", "states": ["hot"], "last_seen": 5, "source": "feedback"}
    assert result.memory["holding"] == "mug 7"
    assert result.memory["searched"] == before["searched"]
    assert result.memory["subgoals"] == before["subgoals"]


def test_p5_non_target_placement_example_keeps_world_effects_and_resets_every_wrong_goal():
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["at"] = "countertop 9"
    memory["holding"] = "mug 7"
    memory["objects"] = {
        "mug 7": {"location": "hand", "states": ["hot"], "last_seen": 7, "source": "feedback"},
        "plate 4": {"location": "countertop 9", "states": [], "last_seen": 6, "source": "feedback"},
        "cup 5": {"location": "countertop 8", "states": ["hot"], "last_seen": 6, "source": "feedback"}}
    memory["searched"] = [{
        "location": "countertop 9", "step": 6, "observed_inside": True, "opened": None,
        "found": ["plate 4"], "last_placed_step": 2}]
    for goal in memory["subgoals"]:
        goal.update(status="todo" if goal["kind"] == "place" else "done", object="mug 7",
                    instance={"find": None, "take": None, "heat": "microwave 6",
                              "place": "countertop 9"}[goal["kind"]])
    before = deepcopy(memory)
    operations = embedded_example("NON-TARGET PLACEMENT AND RECOVERY EXAMPLE")
    paths = [operation["path"] for operation in operations]
    assert len(paths) == len(set(paths)), "示例同一路径只写一次最终值，避免 done/null 中间结果"
    result = send(ScriptedClient({"operations": operations}), memory, plan,
                  command="move mug 7 to countertop 9",
                  feedback="You move the mug 7 to the countertop 9.", step=8)
    assert not result.failed and not result.illegal_operations
    assert result.memory["holding"] is None
    assert result.memory["objects"]["mug 7"] == {
        "location": "countertop 9", "states": ["hot"], "last_seen": 8, "source": "feedback"}
    assert result.memory["objects"]["plate 4"] == before["objects"]["plate 4"]
    assert result.memory["objects"]["cup 5"] == before["objects"]["cup 5"]
    assert result.memory["searched"] == [{
        "location": "countertop 9", "step": 6, "observed_inside": True, "opened": None,
        "found": ["plate 4", "mug 7"], "last_placed_step": 8}]
    assert result.memory["subgoals"] == plan.subgoals
    assert result.memory["at"] == "countertop 9" and memory == before
    assert result.diagnostics["consistency"]["issues"] == []


def test_p5_valid_completed_history_is_preserved_when_inventory_is_empty():
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["objects"]["cup 5"] = {
        "location": "countertop 8", "states": ["hot"], "last_seen": 6, "source": "feedback"}
    for goal in memory["subgoals"]:
        goal.update(status="done", object="cup 5", instance={
            "find": None, "take": None, "heat": "microwave 6", "place": "countertop 8"}[goal["kind"]])
    before = deepcopy(memory)
    result = send(ScriptedClient({"operations": []}), memory, plan)
    assert result.memory == before and memory == before
    assert result.diagnostics["consistency"]["issues"] == []


def test_p5_two_object_stage_update_preserves_completed_first_stage():
    task = "put two cup in countertop."
    plan = build_plan(task)
    memory = empty_memory(plan.subgoals)
    memory["objects"] = {
        "cup 3": {"location": "countertop 8", "states": [], "last_seen": 5,
                  "source": "feedback"},
        "cup 5": {"location": "cabinet 9", "states": [], "last_seen": 6,
                  "source": "feedback"}}
    for goal in memory["subgoals"][:3]:
        goal.update(status="done", object="cup 3",
                    instance="countertop 8" if goal["kind"] == "place" else None)
    memory["subgoals"][5]["instance"] = "countertop 8"
    before = deepcopy(memory)
    client = ScriptedClient({"operations": [
        {"op": "set", "path": "/holding", "value": "cup 5"},
        {"op": "set", "path": "/objects/cup 5/location", "value": "hand"},
        {"op": "set", "path": "/objects/cup 5/last_seen", "value": 7},
        {"op": "set", "path": "/subgoals/3/status", "value": "done"},
        {"op": "set", "path": "/subgoals/3/object", "value": "cup 5"},
        {"op": "set", "path": "/subgoals/4/status", "value": "done"},
        {"op": "set", "path": "/subgoals/4/object", "value": "cup 5"},
    ]})
    result = send(client, memory, plan, task=task,
                  command="take cup 5 from cabinet 9",
                  feedback="You pick up the cup 5 from the cabinet 9.")
    payload = parse_p5_payload(client.requests[0][0][1]["content"])
    assert len(payload["memory"]["subgoals"]) == 6
    assert result.memory["subgoals"][:3] == before["subgoals"][:3]
    assert [g["object"] for g in result.memory["subgoals"][3:5]] == ["cup 5", "cup 5"]
    assert result.memory["subgoals"][5] == before["subgoals"][5]
    assert not result.illegal_operations


def test_p5_keeps_legal_but_false_model_beliefs_without_rule_or_diagnostic_injection(monkeypatch):
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    client = ScriptedClient({"operations": [
        {"op": "set", "path": "/subgoals/0/status", "value": "done"},
        {"op": "set", "path": "/subgoals/0/object", "value": "mug 7"},
    ]})
    def forbidden(*args, **kwargs):
        raise AssertionError("M4 不得调用规则更新器")
    monkeypatch.setattr(memory_module, "apply_feedback", forbidden)
    result = send(client, memory, plan)
    assert result.memory["subgoals"][0]["object"] == "mug 7"
    assert result.memory["subgoals"][0]["status"] == "done"
    assert not result.failed and not result.illegal_operations
    assert result.diagnostics["consistency"]["issue_count"] == 1
    payload = parse_p5_payload(client.requests[0][0][1]["content"])
    assert payload["memory"] == memory
    assert "consistency" not in payload and "diagnostics" not in payload
    assert len(client.requests) == 1


@pytest.mark.parametrize("parsed,truncated,reason", [
    ({"bad": []}, False, "invalid_operations_envelope"),
    ({"operations": []}, True, "length"),
])
def test_p5_malformed_or_truncated_reply_retains_memory_in_one_call(parsed, truncated, reason):
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    client = ScriptedClient(parsed, truncated=truncated)
    result = send(client, memory, plan)
    assert result.failed and result.reason == reason and result.memory == memory
    assert result.diagnostics["prompt_version"] == "memory-p5"
    assert len(client.requests) == 1


def test_p5_system_stays_within_p4_system_token_cost():
    from agent.context import get_counter
    counter = get_counter()
    assert counter(p5_system()) <= counter(memory_module.MEMORY_SYSTEM_P4)
