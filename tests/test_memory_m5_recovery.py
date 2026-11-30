"""M5只撤销公开任务可证明的类型错绑；M4不得共享该纠错路径。"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

import agent.memory as memory_module
import agent.memory_rules as rules_module
from agent.memory import ModelMemory, RuleMemory
from agent.memory_contract import empty_memory, validate_memory
from agent.memory_ports import checked_update
from agent.plan import build_plan

HEAT_TASK = "put a hot cup in sidetable."
TWO_TASK = "put two toiletpaper in cabinet."


def entry(location, states=()):
    return {"location": location, "states": list(states),
            "last_seen": 4, "source": "feedback"}


def searched(location, found=(), *, placed=None):
    return {"location": location, "step": 4, "observed_inside": True,
            "opened": True, "found": list(found), "last_placed_step": placed}


def goals_by_id(memory):
    return {goal["id"]: goal for goal in memory["subgoals"]}


def polluted_heat_memory():
    """前态与期望手写；已加工Mug是事实，Cup目标完成是错误信念。"""
    plan = build_plan(HEAT_TASK)
    memory = empty_memory(plan.subgoals)
    memory.update(at="sidetable 1", holding=None)
    memory["objects"] = {"mug 1": entry("sidetable 1", ["hot"])}
    memory["searched"] = [searched("sidetable 1", ["mug 1"], placed=5)]
    memory["failures"] = [{"command": "open cabinet 1", "step": 2,
                           "condition": "Nothing happens."}]
    memory["note"] = {"source_note": "合法扩展保持"}
    for goal in memory["subgoals"]:
        goal.update(status="done", object="mug 1",
                    instance={"heat": "microwave 1", "place": "sidetable 1"}.get(goal["kind"]))
        goal["note"] = {"keep": goal["id"]}
    validate_memory(memory)
    return plan, memory


def run_rule(memory, *, task=HEAT_TASK, command="look",
             feedback="No new observation.", step=7):
    return checked_update(RuleMemory(), memory, task=task, plan=build_plan(task),
                          command=command, feedback=feedback, step=step,
                          task_id="m5-recovery-unit", repeat_id=0)


@pytest.fixture(autouse=True)
def no_remote_calls(monkeypatch):
    """所有规则和脚本模型测试均禁止真实网络及付费客户端。"""
    import socket
    from agent.llm_client import LLMClient
    def forbidden(*args, **kwargs):
        pytest.fail("零API回归不得发起网络请求或构造付费客户端")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(LLMClient, "__init__", forbidden)


@pytest.mark.parametrize("status", ["todo", "done"])
@pytest.mark.parametrize("command,feedback,adds_failure", [
    ("look", "No new observation.", False),
    ("heat cup 1 with microwave 1", "Nothing happens.", True),
    ("help", "Available commands:\nlook: look around.", False),
])
def test_wrong_type_recovery_also_runs_without_successful_action(command, feedback, adds_failure, status):
    """提前返回的失败/help及未知反馈不能让可证明的错绑残留。"""
    _, memory = polluted_heat_memory()
    for goal in memory["subgoals"]:
        goal["status"] = status
    before = deepcopy(memory)
    update = run_rule(memory, command=command, feedback=feedback)
    for original, actual in zip(before["subgoals"], update.memory["subgoals"]):
        expected = dict(original, status="todo", object=None, instance=None)
        assert actual == expected
    for key in ("at", "holding", "objects", "searched", "note"):
        assert update.memory[key] == before[key]
    assert update.memory["failures"][:len(before["failures"])] == before["failures"]
    assert len(update.memory["failures"]) == len(before["failures"]) + int(adds_failure)
    if adds_failure:
        assert update.memory["failures"][-1]["command"] == command
        assert "Nothing happens." in update.memory["failures"][-1]["condition"]
    assert memory == before and not update.calls and not update.failed
    if not adds_failure:
        again = run_rule(update.memory, command=command, feedback=feedback)
        assert again.memory == update.memory  # 重复清理不产生进一步变化。


@pytest.mark.parametrize("target", ["cup 1", "cup 2"])
def test_valid_same_type_binding_and_completed_progress_are_not_cleared(target):
    """不能凭杯子编号或当前缺少观察就撤销合法同类型进度。"""
    _, memory = polluted_heat_memory()
    for goal in memory["subgoals"]:
        goal["object"] = target
    memory["objects"][target] = entry("sidetable 1", ["hot"])
    before = deepcopy(memory)
    update = run_rule(memory)
    assert update.memory == before
    assert memory == before


def test_unknown_binding_is_not_reconstructed_from_non_target_world_facts():
    """空绑定不会根据Mug热状态生成Cup实体或加工目标。"""
    plan = build_plan(HEAT_TASK)
    memory = empty_memory(plan.subgoals)
    memory["objects"]["mug 1"] = entry("sidetable 1", ["hot"])
    before = deepcopy(memory)
    update = run_rule(memory)
    assert update.memory == before
    assert not update.calls


def test_only_wrong_goal_is_reset_and_passive_observation_preserves_taken_target():
    """修复错误place时保留正确Cup1进度，看到Cup2不能抢占已take的绑定。"""
    _, memory = polluted_heat_memory()
    for goal in memory["subgoals"][:3]:
        goal["object"] = "cup 1"
    memory["objects"]["cup 1"] = entry("hand", ["hot"])
    memory["holding"] = "cup 1"
    before = deepcopy(memory)
    update = run_rule(memory, command="examine countertop 1",
        feedback="On the countertop 1, you see a cup 2.")
    assert update.memory["subgoals"][:3] == before["subgoals"][:3]
    assert update.memory["subgoals"][3] == dict(before["subgoals"][3],
                                               status="todo", object=None, instance=None)
    assert update.memory["objects"]["mug 1"] == before["objects"]["mug 1"]
    assert update.memory["objects"]["cup 1"] == before["objects"]["cup 1"]
    assert update.memory["objects"]["cup 2"]["location"] == "countertop 1"
    assert update.memory["holding"] == "cup 1"
    assert memory == before


def test_correct_take_recovers_targets_without_copying_mug_heat():
    """成功take只证明Cup拿取，不会把Mug热状态或放置完成迁移到Cup。"""
    _, memory = polluted_heat_memory()
    memory["objects"]["cup 1"] = entry("countertop 1")
    memory["searched"].append(searched("countertop 1", ["cup 1"]))
    before = deepcopy(memory)
    update = run_rule(memory, command="take cup 1 from countertop 1",
                      feedback="You pick up the cup 1 from the countertop 1.")
    actual = goals_by_id(update.memory)
    for name in ("find1", "take1"):
        assert (actual[name]["status"], actual[name]["object"], actual[name]["instance"]) == ("done", "cup 1", None)
    assert (actual["heat1"]["status"], actual["heat1"]["object"], actual["heat1"]["instance"]) == ("todo", "cup 1", None)
    assert actual["place1"]["status"] == "todo"
    assert actual["place1"]["object"] in (None, "cup 1")
    assert update.memory["holding"] == "cup 1"
    assert update.memory["objects"]["cup 1"]["states"] == []
    assert update.memory["objects"]["mug 1"] == before["objects"]["mug 1"]
    assert update.memory["searched"][0] == before["searched"][0]
    assert update.memory["searched"][1]["found"] == []
    assert update.memory["searched"][1]["step"] == 4
    assert memory == before


def two_memory():
    """双目标前态由公开任务与手工完成事实构造。"""
    plan = build_plan(TWO_TASK)
    memory = empty_memory(plan.subgoals)
    memory["at"] = "drawer 1"
    memory["objects"] = {
        "toiletpaper 1": entry("cabinet 1"),
        "toiletpaper 2": entry("drawer 1"),
        "mug 1": entry("cabinet 1", ["hot"]),
    }
    memory["searched"] = [
        searched("cabinet 1", ["toiletpaper 1", "mug 1"], placed=5),
        searched("drawer 1", ["toiletpaper 2"]),
    ]
    for goal in memory["subgoals"][:3]:
        goal.update(status="done", object="toiletpaper 1",
                    instance="cabinet 1" if goal["kind"] == "place" else None)
    return memory


def test_second_goal_recovery_preserves_first_placed_object_and_phase():
    """撤销第二目标的Mug错绑不应破坏第一个已完成的真实物体。"""
    memory = two_memory()
    for goal in memory["subgoals"][3:]:
        goal.update(status="done", object="mug 1",
                    instance="cabinet 1" if goal["kind"] == "place" else None)
    before = deepcopy(memory)
    update = run_rule(memory, task=TWO_TASK, command="take toiletpaper 2 from drawer 1",
                      feedback="You pick up the toiletpaper 2 from the drawer 1.")
    actual = goals_by_id(update.memory)
    assert update.memory["subgoals"][:3] == before["subgoals"][:3]
    assert (actual["find2"]["status"], actual["find2"]["object"]) == ("done", "toiletpaper 2")
    assert (actual["take2"]["status"], actual["take2"]["object"]) == ("done", "toiletpaper 2")
    assert (actual["place2"]["status"], actual["place2"]["object"]) == ("todo", None)
    assert update.memory["objects"]["toiletpaper 1"] == before["objects"]["toiletpaper 1"]
    assert update.memory["searched"][0] == before["searched"][0]
    assert memory == before


def test_wrong_first_place_is_removed_before_selecting_two_object_phase():
    """错误place1完成不能让新拿取直接写进第二轮。"""
    memory = two_memory()
    for goal in memory["subgoals"][:3]:
        goal["object"] = "mug 1"
    for goal in memory["subgoals"][3:]:
        goal["instance"] = "cabinet 1" if goal["kind"] == "place" else None
    memory["objects"]["toiletpaper 1"]["location"] = "drawer 1"
    memory["searched"][0]["found"] = ["mug 1"]
    memory["searched"][1]["found"] = ["toiletpaper 1", "toiletpaper 2"]
    before = deepcopy(memory)
    update = run_rule(memory, task=TWO_TASK, command="take toiletpaper 1 from drawer 1",
                      feedback="You pick up the toiletpaper 1 from the drawer 1.")
    actual = goals_by_id(update.memory)
    assert (actual["find1"]["status"], actual["find1"]["object"]) == ("done", "toiletpaper 1")
    assert (actual["take1"]["status"], actual["take1"]["object"]) == ("done", "toiletpaper 1")
    assert (actual["place1"]["status"], actual["place1"]["object"]) == ("todo", None)
    assert update.memory["subgoals"][3:] == before["subgoals"][3:]
    assert memory == before


class EmptyOperationsClient:
    """只替代外部响应，真实ModelMemory和补丁/诊断仍执行。"""
    def chat(self, messages, **kwargs):
        return SimpleNamespace(parsed={"operations": []}, parse_error=None,
                               truncated=False, log={"purpose": "memory_update"})


@pytest.mark.parametrize("version", ["memory-p3", "memory-p4", "memory-p5", "memory-p6"])
def test_m4_empty_patch_keeps_wrong_belief_without_entering_m5(version, monkeypatch):
    """同样污染前态在M4合法空补丁下必须保留，不能借用M5修复。"""
    plan, memory = polluted_heat_memory()
    before = deepcopy(memory)
    def no_m5(*args, **kwargs):
        pytest.fail("M4更新不得进入M5规则路径")
    monkeypatch.setattr(memory_module, "apply_feedback", no_m5)
    monkeypatch.setattr(rules_module, "apply_feedback", no_m5)
    monkeypatch.setattr(RuleMemory, "update", no_m5)
    monkeypatch.setattr(rules_module, "_clear_wrong_type_bindings", no_m5, raising=False)
    update = checked_update(ModelMemory(EmptyOperationsClient(), prompt_version=version),
        memory, task=HEAT_TASK, plan=plan, command="look", feedback="No new observation.",
        step=7, task_id="m4-recovery-isolation", repeat_id=0)
    assert update.memory == before
    assert memory == before
    assert not update.failed and not update.illegal_operations
    assert len(update.calls) == 1

def test_m4_initialization_does_not_enter_post_update_recovery(monkeypatch):
    """共享初始观察解析保留原行为，不调用新增M5污染恢复。"""
    def no_recovery(*args, **kwargs):
        pytest.fail("M4初始化不得调用M5污染恢复")
    monkeypatch.setattr(rules_module, "_clear_wrong_type_bindings", no_recovery, raising=False)
    plan = build_plan(HEAT_TASK)
    memory = ModelMemory(EmptyOperationsClient()).initialize(task=HEAT_TASK, plan=plan,
        initial_observation="You are in the middle of a room. Looking quickly around you, you see a cabinet 1.")
    assert memory["at"] == "middle of room"
    assert memory["holding"] is None and not memory["objects"]
    assert all(g["status"] == "todo" and g["object"] is None for g in memory["subgoals"])
