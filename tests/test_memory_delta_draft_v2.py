"""v2纯结构合同：显式三字段仍按旧patch逐条执行，不补事实或纠正信念。"""
from copy import deepcopy
import importlib
import importlib.util

import pytest

from agent.memory_contract import validate_memory
from agent.memory_patch import apply_operations


def envelope(facts=(), goals=()):
    return {"schema_version": "memory-delta-draft-v2",
            "fact_delta": list(facts), "goal_delta": list(goals)}


def fact(record, path, value, **selector):
    return {"record": record, "path": path, "value": value, **selector}


def goal(target="mug 1", tool=None, status="done", goal_id="find1", **extra):
    return {"goal_id": goal_id, "target_instance": target,
            "tool_or_destination_instance": tool, "status": status, **extra}


def obj(location=None):
    return {"location": location, "states": [], "last_seen": 2, "source": "feedback"}


def search(location, found=()):
    return {"location": location, "step": 2, "observed_inside": True,
            "opened": True, "found": list(found), "last_placed_step": 1}


@pytest.fixture
def memory():
    result = {
        "schema_version": "memory-v1", "at": "cabinet 1", "holding": None,
        "objects": {"cup 1": obj("cabinet 1"), "mug 1": obj("cabinet 9")},
        "searched": [search("cabinet 9", ["mug 1"]), search("cabinet 1", ["cup 1"])],
        "subgoals": [
            {"id": "heat1", "kind": "heat", "name": "heat cup", "status": "todo", "object": None, "instance": None},
            {"id": "find1", "kind": "find", "name": "find cup", "status": "todo", "object": None, "instance": None},
        ],
        "failures": [{"command": "open cabinet 9", "step": 1, "condition": "Nothing happens."}],
        "note": {"keep": "root extension"},
    }
    result["objects"]["cup 1"]["note"] = {"a/b~c": {"keep": 7}, "": "empty"}
    result["searched"][1]["note"] = {"keep": "search extension"}
    result["subgoals"][1]["note"] = {"keep": "goal extension"}
    validate_memory(result)
    return result


def convert(memory, payload, *, step=8):
    assert importlib.util.find_spec("analysis.memory_delta_draft_v2") is not None, "v2转换模块尚未实现"
    return importlib.import_module("analysis.memory_delta_draft_v2").convert_delta_v2(
        memory, payload, step=step)


def assert_replay(before, result, *, step=8):
    replay, rejected = apply_operations(before, result["operations"], step=step)
    assert replay == result["memory"]
    assert rejected == [
        {"index": r["operation_index"], "operation": r["operation"], "reason": r["reason"]}
        for r in result["patch_rejections"]]


def test_fact_first_then_three_goal_atoms_have_original_sources(memory):
    payload = envelope([fact("searched", "/opened", False, key="cabinet 1")],
                       [goal(tool="microwave 7")])
    payload = dict(reversed(list(payload.items())))
    result = convert(memory, payload)
    assert result["operations"] == [
        {"op": "set", "path": "/searched/1/opened", "value": False},
        {"op": "set", "path": "/subgoals/1/object", "value": "mug 1"},
        {"op": "set", "path": "/subgoals/1/instance", "value": "microwave 7"},
        {"op": "set", "path": "/subgoals/1/status", "value": "done"}]
    assert result["operation_sources"] == [
        {"section": "fact_delta", "index": 0, "source_field": "value", "operation_index": 0},
        {"section": "goal_delta", "index": 0, "source_field": "target_instance", "operation_index": 1},
        {"section": "goal_delta", "index": 0, "source_field": "tool_or_destination_instance", "operation_index": 2},
        {"section": "goal_delta", "index": 0, "source_field": "status", "operation_index": 3}]
    assert result["draft_version"] == "memory-delta-draft-v2"
    assert result["memory"]["subgoals"][1] == dict(memory["subgoals"][1], object="mug 1", instance="microwave 7", status="done")
    assert not result["failed"] and not result["patch_rejections"]
    assert_replay(memory, result)


def test_bare_type_rejects_only_object_atom_and_does_not_repair_goal(memory):
    result = convert(memory, envelope(goals=[goal("cup", "microwave 1")]))
    assert result["memory"]["subgoals"][1] == dict(memory["subgoals"][1], instance="microwave 1", status="done")
    assert result["conversion_rejections"] == []
    assert len(result["patch_rejections"]) == 1
    rejection = result["patch_rejections"][0]
    assert {k: rejection[k] for k in ("section", "index", "source_field", "operation_index")} == {
        "section": "goal_delta", "index": 0, "source_field": "target_instance", "operation_index": 0}
    assert rejection["operation"]["value"] == "cup"
    assert len(result["operations"]) == 3
    assert_replay(memory, result)


@pytest.mark.parametrize("values,field,want", [
    ({"tool": "microwave"}, "tool_or_destination_instance", {"object": "mug 1", "instance": None, "status": "done"}),
    ({"status": "finished"}, "status", {"object": "mug 1", "instance": None, "status": "todo"}),
    ({"target": ["cup 1"]}, "target_instance", {"object": None, "instance": None, "status": "done"}),
])
def test_each_invalid_goal_value_leaves_other_atoms_independent(memory, values, field, want):
    result = convert(memory, envelope(goals=[goal(**values)]))
    assert {k: result["memory"]["subgoals"][1][k] for k in want} == want
    assert result["patch_rejections"][0]["source_field"] == field
    assert not result["conversion_rejections"]
    assert_replay(memory, result)


def test_unseen_instance_and_false_goal_are_not_filtered_or_filled(memory):
    result = convert(memory, envelope(
        [fact("root", "/holding", "mug 83")],
        [goal("mug 83", "stoveburner 71", goal_id="heat1")]))
    assert result["memory"]["holding"] == "mug 83"
    assert result["memory"]["subgoals"][0] == dict(memory["subgoals"][0], object="mug 83", instance="stoveburner 71", status="done")
    assert result["memory"]["objects"] == memory["objects"]
    assert result["memory"]["searched"] == memory["searched"]
    assert not result["conversion_rejections"] and not result["patch_rejections"]
    assert_replay(memory, result)


@pytest.mark.parametrize("missing", ["goal_id", "target_instance", "tool_or_destination_instance", "status"])
def test_incomplete_goal_is_one_shape_rejection_without_old_value_fill(memory, missing):
    bad = goal()
    del bad[missing]
    result = convert(memory, envelope(goals=[bad, goal("cup 8", goal_id="heat1")]))
    assert len(result["conversion_rejections"]) == 1
    assert result["conversion_rejections"][0]["section"] == "goal_delta"
    assert result["conversion_rejections"][0]["index"] == 0
    assert result["memory"]["subgoals"][1] == memory["subgoals"][1]
    assert result["memory"]["subgoals"][0]["object"] == "cup 8"
    assert len(result["operations"]) == 3
    assert all(row["index"] == 1 for row in result["operation_sources"])
    assert len(result["evidence"]) == 2
    assert_replay(memory, result)


@pytest.mark.parametrize("bad", [
    goal(goal_id="unknown"), goal(goal_id=1), goal(extra=True), None,
])
def test_unaddressable_or_malformed_goal_is_local(memory, bad):
    result = convert(memory, envelope(goals=[bad, goal()]))
    assert len(result["conversion_rejections"]) == 1
    assert result["conversion_rejections"][0]["index"] == 0
    assert result["memory"]["subgoals"][1]["object"] == "mug 1"
    assert len(result["operations"]) == 3
    assert_replay(memory, result)


@pytest.mark.parametrize("bad", [
    fact("root", "/holding", None, op="set"),
    fact("root", "/holding", None, op="remove"),
    fact("root", "/subgoals/0/status", "done"),
    fact("searched_list", "/0", search("drawer 4")),
    fact("searched", "/bad~2escape", False, key="cabinet 1"),
    fact("searched", "/opened", False, key="Cabinet 1"),
    fact("failure", "/condition", "bad", index=True),
    {"record": "root", "path": "/holding"},
    fact("unknown", "", None),
    None,
])
def test_invalid_fact_shape_is_local_and_never_infers_operation(memory, bad):
    result = convert(memory, envelope([bad, fact("root", "/holding", "cup 1")]))
    assert len(result["conversion_rejections"]) == 1
    assert result["conversion_rejections"][0]["index"] == 0
    assert result["operations"] == [{"op": "set", "path": "/holding", "value": "cup 1"}]
    assert result["operation_sources"][0]["index"] == 1
    assert not result["patch_rejections"]
    assert_replay(memory, result)


def test_duplicate_and_future_append_preserve_dynamic_location_resolution(memory):
    result = convert(memory, envelope([
        fact("searched_list", "", dict(search("cabinet 1"), found=["mug 1"])),
        fact("searched", "/opened", False, key="cabinet 1"),
        fact("searched_list", "", dict(search("drawer 4"), step=99)),
        fact("searched", "/opened", False, key="drawer 4"),
        fact("searched_list", "", search("drawer 4")),
        fact("searched", "/opened", False, key="drawer 4"),
    ]))
    assert [r["index"] for r in result["patch_rejections"]] == [0, 2]
    assert [r["operation_index"] for r in result["patch_rejections"]] == [0, 2]
    assert [r["index"] for r in result["conversion_rejections"]] == [3]
    assert result["operations"][-1]["path"] == "/searched/2/opened"
    assert result["operation_sources"][-1]["index"] == 5
    assert result["memory"]["searched"][1] == dict(memory["searched"][1], opened=False)
    assert result["memory"]["searched"][2] == dict(search("drawer 4"), opened=False)
    assert len(result["memory"]["searched"]) == 3
    assert_replay(memory, result)


def test_rename_lookup_tracks_only_accepted_prefix_without_world_link_updates(memory):
    result = convert(memory, envelope([
        fact("searched", "/location", "drawer 4", key="cabinet 1"),
        fact("searched", "/opened", False, key="cabinet 1"),
        fact("searched", "/opened", False, key="drawer 4")]))
    assert [r["index"] for r in result["conversion_rejections"]] == [1]
    assert result["memory"]["searched"][1]["location"] == "drawer 4"
    assert result["memory"]["searched"][1]["opened"] is False
    assert result["memory"]["objects"]["cup 1"]["location"] == "cabinet 1"
    assert_replay(memory, result)


def test_final_found_lists_are_not_deduplicated_or_completed(memory):
    result = convert(memory, envelope([
        fact("searched", "/found", ["cup 1", "cup 1"], key="cabinet 1"),
        fact("searched", "/found", ["mug 97"], key="cabinet 9")]))
    assert len(result["patch_rejections"]) == 1
    assert result["memory"]["searched"][1]["found"] == ["cup 1"]
    assert result["memory"]["searched"][0]["found"] == ["mug 97"]
    assert result["memory"]["objects"] == memory["objects"]
    assert_replay(memory, result)


def test_nested_and_array_set_paths_keep_original_patch_scope_and_extensions(memory):
    result = convert(memory, envelope([
        fact("object", "/note/a~1b~0c/keep", 9, key="cup 1"),
        fact("object", "/note/", "changed", key="cup 1"),
        fact("searched", "/found/0", "mug 2", key="cabinet 1"),
        fact("object", "/states", ["clean"], key="cup 1")]))
    assert result["memory"]["objects"]["cup 1"]["note"] == {"a/b~c": {"keep": 9}, "": "changed"}
    assert result["memory"]["searched"][1]["note"] == {"keep": "search extension"}
    assert result["memory"]["searched"][1]["found"] == ["mug 2"]
    assert result["memory"]["note"] == memory["note"]
    assert_replay(memory, result)


def test_new_object_and_failure_append_expand_without_synthesized_values(memory):
    record = dict(obj(None), extra={"keep": 3})
    result = convert(memory, envelope([
        fact("object", "", record, key="cup 8"),
        fact("object", "/location", "hand", key="cup 8"),
        fact("failures_list", "", {"command": "look", "step": 8, "condition": "unknown"}),
        fact("failure", "/condition", "changed", index=1)]))
    assert result["memory"]["objects"]["cup 8"] == dict(record, location="hand")
    assert result["memory"]["holding"] is None
    assert result["memory"]["failures"][1] == {"command": "look", "step": 8, "condition": "changed"}
    assert [r["op"] for r in result["operations"]] == ["set", "set", "append", "set"]
    assert_replay(memory, result)


@pytest.mark.parametrize("evidence,status", [(None, "invalid"), ([], "missing"), ("bad", "invalid")])
def test_evidence_diagnosed_once_and_never_filters_three_atoms(memory, evidence, status):
    result = convert(memory, envelope(goals=[goal(evidence=evidence)]))
    assert len(result["evidence"]) == 1
    assert result["evidence"][0]["goal_index"] == 0
    assert result["evidence"][0]["status"] == status
    assert result["memory"]["subgoals"][1]["object"] == "mug 1"
    assert result["memory"]["subgoals"][1]["status"] == "done"
    assert not result["conversion_rejections"] and not result["patch_rejections"]
    assert_replay(memory, result)


def test_evidence_reads_original_memory_and_keeps_original_goal_indices(memory):
    result = convert(memory, envelope(
        [fact("object", "", obj("hand"), key="cup 8")],
        [goal(goal_id="unknown"), goal("cup 8", evidence=[
            {"source": "memory", "path": "/objects/cup 8/location"},
            {"source": "memory", "path": "/objects/cup 1/location"},
            {"source": "feedback", "quote": "unsupported but well formed"},
            {"source": "task", "quote": ""},
        ])]))
    assert len(result["evidence"]) == 2
    assert result["evidence"][1]["goal_index"] == 1
    assert [r["status"] for r in result["evidence"][1]["references"]] == [
        "memory_path_missing", "memory_path_present", "well_formed_not_verified", "invalid"]
    assert result["memory"]["subgoals"][1]["object"] == "cup 8"
    assert_replay(memory, result)


@pytest.mark.parametrize("payload", [
    None, {"operations": []},
    {"schema_version": "memory-delta-draft-v1", "fact_delta": [], "goal_delta": []},
    dict(envelope(), extra=None),
    dict(envelope(), fact_delta={}),
    dict(envelope(), goal_delta=()),
    envelope([fact("root", "/holding", float("nan"))]),
    envelope(goals=[goal(evidence={"bad": float("inf")})]),
    envelope(goals=[dict(goal(), ignored=({"nested": "tuple"},))]),
    envelope([dict(fact("root", "/holding", None), ignored={1: "non-string key"})]),
])
def test_strict_json_invalid_envelope_has_no_partial_application(memory, payload):
    before = deepcopy(memory)
    result = convert(memory, payload)
    assert result["failed"] and result["reason"] == "invalid_envelope"
    assert result["operations"] == [] and result["memory"] == before
    assert result["operation_sources"] == []
    assert memory == before


@pytest.mark.parametrize("step", [-1, True, 1.0, "8", None])
def test_invalid_step_is_caller_error(memory, step):
    with pytest.raises(ValueError):
        convert(memory, envelope(), step=step)


@pytest.mark.parametrize("mutation", ["missing", "tuple_extension", "nan_extension", "cycle"])
def test_invalid_input_memory_is_caller_error(memory, mutation):
    if mutation == "missing":
        del memory["holding"]
    elif mutation == "tuple_extension":
        memory["note"]["bad"] = (1,)
    elif mutation == "nan_extension":
        memory["note"]["bad"] = float("nan")
    else:
        memory["note"]["bad"] = memory
    with pytest.raises(ValueError):
        convert(memory, envelope())


def test_recursive_payload_is_invalid_envelope(memory):
    payload = envelope()
    payload["fact_delta"].append(payload)
    result = convert(memory, payload)
    assert result["failed"] and result["memory"] == memory


def test_zero_step_and_empty_deltas_remain_valid():
    memory = {"schema_version": "memory-v1", "at": None, "holding": None,
              "objects": {}, "searched": [], "subgoals": [], "failures": []}
    result = convert(memory, envelope(), step=0)
    assert result["memory"] == memory and result["operations"] == []
    assert not result["failed"]


def test_inputs_and_diagnostic_values_are_not_aliased(memory):
    payload = envelope(
        [fact("object", "/states", ["hot"], key="cup 1")],
        [goal("cup", evidence=[{"source": "memory", "path": "/holding"}])])
    original_memory, original_payload = deepcopy(memory), deepcopy(payload)
    result = convert(memory, payload)
    assert memory == original_memory and payload == original_payload
    result["operations"][0]["value"].append("clean")
    result["memory"]["objects"]["cup 1"]["states"].append("on")
    result["patch_rejections"][0]["operation"]["value"] = "cup 99"
    result["evidence"][0]["references"][0]["reference"]["path"] = "/new"
    if "expanded_delta_v1" in result:
        result["expanded_delta_v1"]["fact_delta"][0]["value"].append("cool")
    assert memory == original_memory and payload == original_payload
