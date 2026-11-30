"""独立离线合同回归：只转换结构，不替模型补事实或纠正Cup/Mug信念。"""
from copy import deepcopy
import importlib
import importlib.util
from types import SimpleNamespace

import pytest

from agent.memory_contract import validate_memory
from agent.memory_patch import apply_operations

UNSET = object()


def envelope(facts=(), goals=()):
    return {"schema_version": "memory-delta-draft-v1",
            "fact_delta": list(facts), "goal_delta": list(goals)}


def fact(record, path, value=UNSET, *, op="set", **selector):
    result = {"record": record, "path": path, "op": op, **selector}
    if value is not UNSET:
        result["value"] = value
    return result


def goal(field, value, *, id="find1", **extra):
    return {"id": id, "field": field, "value": value, **extra}


def obj(location=None, states=()):
    return {"location": location, "states": list(states),
            "last_seen": 2, "source": "feedback"}


def search(location, found=()):
    return {"location": location, "step": 2, "observed_inside": True,
            "opened": True, "found": list(found), "last_placed_step": 1}


@pytest.fixture
def memory():
    result = {
        "schema_version": "memory-v1", "at": "cabinet 1", "holding": None,
        "objects": {"cup 1": obj("cabinet 1"), "mug 1": obj("cabinet 9", ["hot"])},
        "searched": [search("cabinet 9", ["mug 1"]), search("cabinet 1", ["cup 1"])],
        # 刻意与阶段号及实体编号不同序，目标只能按id寻址。
        "subgoals": [
            {"id": "heat1", "kind": "heat", "name": "heat cup", "status": "todo", "object": None, "instance": None},
            {"id": "find1", "kind": "find", "name": "find cup", "status": "todo", "object": None, "instance": None},
            {"id": "place1", "kind": "place", "name": "place cup in sidetable", "status": "todo", "object": None, "instance": None},
            {"id": "take1", "kind": "take", "name": "take cup", "status": "todo", "object": None, "instance": None},
        ],
        "failures": [
            {"command": "open cabinet 1", "step": 1, "condition": "Nothing happens."},
            {"command": "open cabinet 9", "step": 2, "condition": "Nothing happens."},
        ],
        "note": {"keep": "根扩展"},
    }
    result["objects"]["cup 1"]["note"] = {"a/b~c": {"keep": 7}}
    result["searched"][1]["note"] = {"keep": "搜索扩展"}
    validate_memory(result)
    return result


@pytest.fixture
def convert():
    assert importlib.util.find_spec("analysis.memory_delta_draft") is not None, "缺少离线转换模块"
    return importlib.import_module("analysis.memory_delta_draft").convert_delta


@pytest.fixture(autouse=True)
def forbid_online_and_rules(monkeypatch):
    import socket
    from agent.llm_client import LLMClient
    import agent.memory as memory_module
    import agent.memory_rules as rules_module
    def forbidden(*args, **kwargs):
        pytest.fail("离线结构转换不得调用网络、付费客户端或M5规则")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(LLMClient, "__init__", forbidden)
    monkeypatch.setattr(LLMClient, "chat", forbidden)
    monkeypatch.setattr(memory_module, "apply_feedback", forbidden)
    monkeypatch.setattr(rules_module, "apply_feedback", forbidden)
    monkeypatch.setattr(rules_module, "_clear_wrong_type_bindings", forbidden)


def assert_replay_equal(before, result, *, step=8):
    """真实旧补丁处理器应重现转换器工作副本，另有手写值断言防止镜像测试。"""
    replay, rejected = apply_operations(before, result["operations"], step=step)
    assert replay == result["memory"]
    expected = [{"index": row["operation_index"], "operation": row["operation"],
                 "reason": row["reason"]} for row in result["patch_rejections"]]
    assert rejected == expected


def test_exact_record_keys_resolve_independently_of_indices(convert, memory):
    payload = envelope(
        [fact("searched", "/opened", False, key="cabinet 1")],
        [goal("status", "done"), goal("object", "cup 1")])
    result = convert(memory, payload, step=8)
    assert result["operations"] == [
        {"op": "set", "path": "/searched/1/opened", "value": False},
        {"op": "set", "path": "/subgoals/1/status", "value": "done"},
        {"op": "set", "path": "/subgoals/1/object", "value": "cup 1"},
    ]
    assert result["operation_sources"] == [
        {"section": "fact_delta", "index": 0},
        {"section": "goal_delta", "index": 0},
        {"section": "goal_delta", "index": 1},
    ]
    assert result["memory"]["searched"][0] == memory["searched"][0]
    assert result["memory"]["searched"][1]["opened"] is False
    assert result["memory"]["subgoals"][1]["object"] == "cup 1"
    assert not result["failed"] and not result["conversion_rejections"] and not result["patch_rejections"]
    assert_replay_equal(memory, result)


def test_new_complete_object_then_edit_keeps_model_values(convert, memory):
    new = obj(None)
    result = convert(memory, envelope([
        fact("object", "", new, key="cup 7"),
        fact("object", "/location", "hand", key="cup 7"),
    ]), step=8)
    assert result["operations"] == [
        {"op": "set", "path": "/objects/cup 7", "value": new},
        {"op": "set", "path": "/objects/cup 7/location", "value": "hand"},
    ]
    assert result["memory"]["objects"]["cup 7"] == dict(new, location="hand")
    assert result["memory"]["holding"] is None  # 不替模型补写联动。
    assert_replay_equal(memory, result)


def test_new_search_then_edit_uses_successful_prefix(convert, memory):
    new = search("drawer 4")
    result = convert(memory, envelope([
        fact("searched_list", "", new, op="append"),
        fact("searched", "/opened", False, key="drawer 4"),
    ]), step=8)
    assert result["operations"][1] == {"op": "set", "path": "/searched/2/opened", "value": False}
    assert result["memory"]["searched"][2] == dict(new, opened=False)
    assert_replay_equal(memory, result)


def test_duplicate_append_is_not_upsert_and_later_edit_targets_existing_record(convert, memory):
    duplicate = dict(search("cabinet 1"), found=["mug 1"])
    result = convert(memory, envelope([
        fact("searched_list", "", duplicate, op="append"),
        fact("searched", "/opened", False, key="cabinet 1"),
    ]), step=8)
    assert len(result["patch_rejections"]) == 1
    assert result["patch_rejections"][0]["operation_index"] == 0
    assert len(result["memory"]["searched"]) == 2
    assert result["memory"]["searched"][1]["found"] == ["cup 1"]
    assert result["memory"]["searched"][1]["opened"] is False
    assert result["operations"][1]["path"] == "/searched/1/opened"
    assert_replay_equal(memory, result)


def test_rejected_future_append_cannot_create_addressable_record(convert, memory):
    bad = dict(search("drawer 4"), step=99)
    result = convert(memory, envelope([
        fact("searched_list", "", bad, op="append"),
        fact("searched", "/opened", False, key="drawer 4"),
        fact("root", "/holding", "cup 1"),
    ]), step=8)
    assert len(result["patch_rejections"]) == 1
    assert [x["index"] for x in result["conversion_rejections"]] == [1]
    assert result["memory"]["searched"] == memory["searched"]
    assert result["memory"]["holding"] == "cup 1"
    assert len(result["operations"]) == 2
    assert_replay_equal(memory, result)


def test_deleted_search_reindexes_later_exact_key(convert, memory):
    result = convert(memory, envelope([
        fact("searched", "", op="remove", key="cabinet 9"),
        fact("searched", "/opened", False, key="cabinet 1"),
    ]), step=8)
    assert result["operations"] == [
        {"op": "remove", "path": "/searched/0"},
        {"op": "set", "path": "/searched/0/opened", "value": False},
    ]
    assert result["memory"]["searched"] == [dict(memory["searched"][1], opened=False)]
    assert result["memory"]["objects"]["mug 1"] == memory["objects"]["mug 1"]
    assert_replay_equal(memory, result)


def test_successful_location_rename_changes_later_lookup_without_semantic_repair(convert, memory):
    result = convert(memory, envelope([
        fact("searched", "/location", "drawer 4", key="cabinet 1"),
        fact("searched", "/opened", False, key="cabinet 1"),
        fact("searched", "/opened", False, key="drawer 4"),
    ]), step=8)
    assert [x["index"] for x in result["conversion_rejections"]] == [1]
    assert result["memory"]["searched"][1]["location"] == "drawer 4"
    assert result["memory"]["searched"][1]["opened"] is False
    assert result["memory"]["objects"]["cup 1"]["location"] == "cabinet 1"
    assert_replay_equal(memory, result)


def test_relative_list_deletions_keep_current_index_order(convert, memory):
    memory["searched"][1]["found"] = ["cup 1", "cup 2", "cup 3"]
    result = convert(memory, envelope([
        fact("searched", "/found/0", op="remove", key="cabinet 1"),
        fact("searched", "/found/1", op="remove", key="cabinet 1"),
    ]), step=8)
    assert result["memory"]["searched"][1]["found"] == ["cup 2"]
    assert_replay_equal(memory, result)


def test_failure_indices_follow_current_array_after_remove(convert, memory):
    result = convert(memory, envelope([
        fact("failure", "", op="remove", index=0),
        fact("failure", "/condition", "保留第二条并修改", index=0),
        fact("failures_list", "", {"command": "look", "step": 8, "condition": "未知"}, op="append"),
    ]), step=8)
    assert result["memory"]["failures"] == [
        {"command": "open cabinet 9", "step": 2, "condition": "保留第二条并修改"},
        {"command": "look", "step": 8, "condition": "未知"},
    ]
    assert_replay_equal(memory, result)


def test_nested_extension_pointer_escaping_preserves_unmentioned_history(convert, memory):
    before = deepcopy(memory)
    result = convert(memory, envelope([
        fact("object", "/note/a~1b~0c/keep", 9, key="cup 1"),
        fact("searched", "/opened", False, key="cabinet 1"),
    ]), step=8)
    assert result["operations"][0]["path"] == "/objects/cup 1/note/a~1b~0c/keep"
    assert result["memory"]["objects"]["cup 1"]["note"]["a/b~c"]["keep"] == 9
    assert result["memory"]["searched"][1] == dict(before["searched"][1], opened=False)
    assert result["memory"]["note"] == before["note"]
    assert memory == before
    assert_replay_equal(memory, result)


def test_invalid_patch_does_not_rollback_good_peers_or_change_lookup_state(convert, memory):
    payload = envelope([
        fact("root", "/holding", "cup 1"),
        fact("searched", "/opened", "not boolean", key="cabinet 1"),
        fact("root", "/at", "drawer 4"),
    ])
    result = convert(memory, payload, step=8)
    assert not result["failed"] and not result["conversion_rejections"]
    assert len(result["operations"]) == 3
    assert result["patch_rejections"][0]["operation_index"] == 1
    assert result["memory"]["holding"] == "cup 1"
    assert result["memory"]["at"] == "drawer 4"
    assert result["memory"]["searched"] == memory["searched"]
    assert_replay_equal(memory, result)


@pytest.mark.parametrize("bad", [
    fact("searched", "/opened", False, key="Cabinet 1"),
    fact("searched", "/opened", False, key="cabinet 100"),
    fact("root", "/subgoals/1/object", "mug 1"),
    fact("searched", "/bad~2path", 1, key="cabinet 1"),
    {"record": "root", "path": "/holding", "op": "set"},
    fact("root", "/holding", None, op="remove"),
    fact("object", "/states", [], key="cup 1", guessed=True),
    fact("failure", "/condition", "bad", index=True),
])
def test_bad_fact_conversion_is_local_and_never_guesses_identity(convert, memory, bad):
    result = convert(memory, envelope([bad, fact("root", "/holding", "cup 1")]), step=8)
    assert not result["failed"]
    assert len(result["conversion_rejections"]) == 1
    assert result["conversion_rejections"][0]["section"] == "fact_delta"
    assert result["conversion_rejections"][0]["index"] == 0
    assert result["memory"]["holding"] == "cup 1"
    assert result["operations"] == [{"op": "set", "path": "/holding", "value": "cup 1"}]


@pytest.mark.parametrize("bad_goal", [
    goal("status", "done", id="unknown1"),
    goal("id", "wrong1"),
    {"id": "find1", "field": "status"},
    goal("status", "done", unexpected=True),
])
def test_bad_goal_conversion_does_not_stop_following_valid_goal(convert, memory, bad_goal):
    result = convert(memory, envelope(goals=[bad_goal, goal("object", "mug 1")]), step=8)
    assert len(result["conversion_rejections"]) == 1
    assert result["conversion_rejections"][0]["section"] == "goal_delta"
    assert result["memory"]["subgoals"][1]["object"] == "mug 1"
    assert not result["failed"]


def test_whole_collection_replacement_is_rejected_by_original_patch(convert, memory):
    result = convert(memory, envelope([
        fact("searched_list", "", [], op="set"),
        fact("root", "/holding", "cup 1"),
    ]), step=8)
    assert not result["conversion_rejections"]
    assert len(result["patch_rejections"]) == 1
    assert result["patch_rejections"][0]["operation_index"] == 0
    assert result["memory"]["searched"] == memory["searched"]
    assert result["memory"]["holding"] == "cup 1"
    assert_replay_equal(memory, result)


def test_out_of_range_failure_index_is_patch_error_not_guessed_index(convert, memory):
    result = convert(memory, envelope([
        fact("failure", "/condition", "bad", index=99),
        fact("failure", "/condition", "ok", index=1),
    ]), step=8)
    assert not result["conversion_rejections"]
    assert len(result["patch_rejections"]) == 1
    assert result["memory"]["failures"][0] == memory["failures"][0]
    assert result["memory"]["failures"][1]["condition"] == "ok"
    assert_replay_equal(memory, result)


def test_empty_extension_key_is_distinct_from_whole_record_path(convert, memory):
    memory["objects"]["cup 1"][""] = "旧扩展"
    result = convert(memory, envelope([fact("object", "/", "新扩展", key="cup 1")]), step=8)
    assert result["operations"] == [{"op": "set", "path": "/objects/cup 1/", "value": "新扩展"}]
    assert result["memory"]["objects"]["cup 1"][""] == "新扩展"
    assert result["memory"]["objects"]["cup 1"]["location"] == "cabinet 1"
    assert_replay_equal(memory, result)


def test_goal_invalid_status_is_rejected_by_legacy_patch_and_object_still_applies(convert, memory):
    result = convert(memory, envelope(goals=[goal("status", "find"), goal("object", "mug 1")]), step=8)
    assert not result["conversion_rejections"]
    assert len(result["patch_rejections"]) == 1
    assert result["memory"]["subgoals"][1]["status"] == "todo"
    assert result["memory"]["subgoals"][1]["object"] == "mug 1"
    assert_replay_equal(memory, result)


def test_wrong_but_well_formed_goal_belief_is_not_corrected(convert, memory):
    result = convert(memory, envelope(goals=[
        goal("object", "mug 1"),
        goal("status", "done", evidence=[{"source": "feedback", "quote": "A mug proves the cup goal."}]),
    ]), step=8)
    assert result["memory"]["subgoals"][1]["object"] == "mug 1"
    assert result["memory"]["subgoals"][1]["status"] == "done"
    assert not result["patch_rejections"] and not result["conversion_rejections"]
    assert result["evidence"][0]["status"] == "missing"
    assert result["evidence"][1]["references"][0]["status"] == "well_formed_not_verified"


def test_holding_change_does_not_fill_omitted_object_and_found_effects(convert, memory):
    result = convert(memory, envelope([fact("root", "/holding", "cup 1")]), step=8)
    assert result["memory"]["holding"] == "cup 1"
    assert result["memory"]["objects"] == memory["objects"]
    assert result["memory"]["searched"] == memory["searched"]
    assert result["memory"]["subgoals"] == memory["subgoals"]


@pytest.mark.parametrize("evidence,expected_status", [(None, "invalid"), ([], "missing"), ("bad", "invalid")])
def test_bad_or_empty_evidence_never_suppresses_structurally_valid_goal(convert, memory, evidence, expected_status):
    result = convert(memory, envelope(goals=[goal("object", "mug 1", evidence=evidence)]), step=8)
    assert result["memory"]["subgoals"][1]["object"] == "mug 1"
    assert not result["patch_rejections"] and not result["conversion_rejections"]
    assert result["evidence"][0]["status"] == expected_status


def test_evidence_memory_paths_use_original_input_not_same_reply_writes(convert, memory):
    result = convert(memory, envelope(
        [fact("object", "", obj("hand"), key="cup 7")],
        [goal("object", "cup 7", evidence=[
            {"source": "memory", "path": "/objects/cup 7/location"},
            {"source": "memory", "path": "/objects/cup 1/location"},
            {"source": "memory", "path": "/holding"},
            {"source": "task", "quote": "put a hot cup in sidetable."},
            {"source": "feedback", "quote": ""},
        ])]), step=8)
    assert result["memory"]["subgoals"][1]["object"] == "cup 7"
    evidence = result["evidence"][0]
    assert evidence["goal_index"] == 0 and evidence["status"] == "recorded"
    assert [r["status"] for r in evidence["references"]] == [
        "memory_path_missing", "memory_path_present", "memory_path_present",
        "well_formed_not_verified", "invalid"]
    assert not result["patch_rejections"] and not result["conversion_rejections"]


def test_fact_then_goal_order_is_independent_of_envelope_key_order(convert, memory):
    payload = {"goal_delta": [goal("object", "mug 1")],
               "schema_version": "memory-delta-draft-v1",
               "fact_delta": [fact("root", "/holding", "cup 1")]}
    result = convert(memory, payload, step=8)
    assert result["operations"] == [
        {"op": "set", "path": "/holding", "value": "cup 1"},
        {"op": "set", "path": "/subgoals/1/object", "value": "mug 1"},
    ]
    assert_replay_equal(memory, result)


@pytest.mark.parametrize("payload", [
    None,
    {"operations": []},
    {"schema_version": "other", "fact_delta": [], "goal_delta": []},
    {"schema_version": "memory-delta-draft-v1", "fact_delta": [], "goal_delta": [], "extra": None},
    {"schema_version": "memory-delta-draft-v1", "fact_delta": {}, "goal_delta": []},
    {"schema_version": "memory-delta-draft-v1", "fact_delta": [], "goal_delta": ()},
    envelope([fact("root", "/holding", float("nan"))]),
    envelope([fact("root", "/holding", {1: "non-string key"})]),
])
def test_invalid_envelope_is_failed_without_partial_application(convert, memory, payload):
    before = deepcopy(memory)
    result = convert(memory, payload, step=8)
    assert result["failed"] and result["reason"]
    assert result["memory"] == before and result["operations"] == []
    assert memory == before


def test_step_zero_is_allowed_for_valid_zero_step_memory(convert):
    memory = {"schema_version": "memory-v1", "at": None, "holding": None,
              "objects": {}, "searched": [], "subgoals": [], "failures": []}
    result = convert(memory, envelope([fact("root", "/holding", "cup 1")]), step=0)
    assert not result["failed"] and not result["patch_rejections"]
    assert result["memory"]["holding"] == "cup 1"


@pytest.mark.parametrize("step", [-1, True, 1.0, "8"])
def test_invalid_step_is_caller_error(convert, memory, step):
    with pytest.raises(ValueError):
        convert(memory, envelope(), step=step)


def test_invalid_memory_is_caller_error(convert, memory):
    del memory["holding"]
    with pytest.raises(ValueError):
        convert(memory, envelope(), step=8)


def test_empty_delta_retains_memory_and_does_not_alias_inputs(convert, memory):
    payload = envelope()
    before = deepcopy(memory)
    result = convert(memory, payload, step=8)
    assert not result["failed"] and result["operations"] == []
    assert result["memory"] == before
    result["memory"]["objects"]["cup 1"]["states"].append("hot")
    assert memory == before and payload == envelope()


def test_returned_operations_and_rejections_do_not_alias_model_payload(convert, memory):
    value = ["hot"]
    payload = envelope([
        fact("object", "/states", value, key="cup 1"),
        fact("searched", "/opened", {"bad": []}, key="cabinet 1"),
    ])
    before = deepcopy(payload)
    result = convert(memory, payload, step=8)
    result["operations"][0]["value"].append("clean")
    result["patch_rejections"][0]["operation"]["value"]["bad"].append(1)
    assert payload == before
    assert result["memory"]["objects"]["cup 1"]["states"] == ["hot"]


class ScriptedClient:
    """仅替代外部回复，真实M4封套与补丁处理继续执行。"""
    def __init__(self, parsed):
        self.parsed = parsed

    def chat(self, messages, **kwargs):
        return SimpleNamespace(parsed=deepcopy(self.parsed), parse_error=None,
                               truncated=False, log={"purpose": "memory_update"})


@pytest.mark.parametrize("version", ["memory-p3", "memory-p4", "memory-p5", "memory-p6"])
def test_online_m4_rejects_draft_and_old_empty_patch_preserves_wrong_belief(memory, version, monkeypatch):
    from agent.memory import ModelMemory
    from agent.memory_ports import checked_update
    from agent.plan import build_plan
    memory["subgoals"][1].update(status="done", object="mug 1")
    before = deepcopy(memory)
    task = "put a hot cup in sidetable."
    kwargs = dict(task=task, plan=build_plan(task), command="look",
                  feedback="No new observation.", step=8, task_id="draft-isolation", repeat_id=0)
    # 新模块即使可用，也不能由现有在线M4隐式调用。
    if importlib.util.find_spec("analysis.memory_delta_draft") is not None:
        module = importlib.import_module("analysis.memory_delta_draft")
        def forbidden_converter(*args, **kwargs):
            pytest.fail("在线M4不得自动接入离线草案转换器")
        monkeypatch.setattr(module, "convert_delta", forbidden_converter)
    rejected = checked_update(ModelMemory(ScriptedClient(envelope()), prompt_version=version), memory, **kwargs)
    assert rejected.failed and rejected.reason == "invalid_operations_envelope"
    assert rejected.memory == before
    old = checked_update(ModelMemory(ScriptedClient({"operations": []}), prompt_version=version), memory, **kwargs)
    assert not old.failed and not old.illegal_operations
    assert old.memory == before and memory == before
