"""v2独立候选的公开输入、逐原子拒绝与单次调用测试。"""
from copy import deepcopy
import importlib
import importlib.util
import json
from types import SimpleNamespace

import pytest

from agent.llm_client import AccountError, ContentFilterError, InfraFailure
from agent.memory import ModelMemory, build_memory_messages, create_memory_backend
from agent.memory_contract import empty_memory
from agent.memory_ports import MemoryUpdate
from agent.plan import build_plan

TASK = "put a hot cup in countertop."
COMMAND = "close cabinet 91"
FEEDBACK = "You close the cabinet 91."
SUPPLEMENT_MARKER = "\n\nPUBLIC TASK SPEC AND MEMORY ENTITY DIRECTORY\n"


class ScriptedClient:
    """仅替代外部传输，真实转换器与原patch照常执行。"""
    def __init__(self, payload, *, content=None, truncated=False, parse_error=None, error=None):
        self.requests = []
        self.error = error
        self.response = SimpleNamespace(
            content=json.dumps(payload) if content is None else content,
            parsed=payload, truncated=truncated, parse_error=parse_error,
            log={"purpose": "memory_update", "finish_reason": "stop", "cache_hit": False},
        )

    def chat(self, messages, **kwargs):
        self.requests.append((deepcopy(messages), deepcopy(kwargs)))
        if self.error:
            raise self.error
        return self.response


def candidate():
    name = "scripts.c_memory_delta_candidate_v2"
    assert importlib.util.find_spec(name) is not None, "尚未实现v2独立候选"
    return importlib.import_module(name)


def envelope(facts=None, goals=None):
    return {"schema_version": "memory-delta-draft-v2",
            "fact_delta": facts or [], "goal_delta": goals or []}


def goal(target="mug 83", tool=None, status="done", **extra):
    return {"goal_id": "find1", "target_instance": target,
            "tool_or_destination_instance": tool, "status": status, **extra}


def input_memory():
    plan = build_plan(TASK)
    memory = empty_memory(plan.subgoals)
    memory["at"] = "cabinet 91"
    memory["objects"] = {
        "mug 83": {"location": "cabinet 91", "states": ["clean"],
                   "last_seen": 3, "source": "feedback"},
        "plate 82": {"location": "cabinet 91", "states": [],
                     "last_seen": 3, "source": "feedback"},
    }
    memory["searched"] = [{
        "location": "cabinet 91", "step": 3, "observed_inside": True,
        "opened": True, "found": ["mug 83", "plate 82"], "last_placed_step": 2,
    }]
    return plan, memory


def update(client, memory, plan, **kwargs):
    arguments = dict(task=TASK, plan=plan, command=COMMAND, feedback=FEEDBACK,
                     step=7, task_id="PRIVATE_TASK_ID_NOT_MODEL_INPUT", repeat_id=2)
    arguments.update(kwargs)
    return candidate().update_candidate(client, memory, **arguments)


def test_close_updates_once_and_preserves_history_with_original_client_parameters():
    plan, memory = input_memory()
    before = deepcopy(memory)
    client = ScriptedClient(envelope([{
        "record": "searched", "key": "cabinet 91", "path": "/opened", "value": False}]))
    result = update(client, memory, plan)
    expected = deepcopy(before)
    expected["searched"][0]["opened"] = False
    assert isinstance(result, MemoryUpdate)
    assert result.memory == expected and memory == before
    assert not result.failed and result.illegal_operations == []
    assert len(client.requests) == 1
    assert client.requests[0][1] == {
        "purpose": "memory_update", "task_id": "PRIVATE_TASK_ID_NOT_MODEL_INPUT",
        "repeat_id": 2, "step": 7,
    }


@pytest.mark.parametrize("task", [
    TASK, "put two pencil in drawer.", "examine the pen with the desklamp.",
])
def test_public_input_preserves_exact_p6_prefix_without_private_annotations(task):
    plan = build_plan(task)
    memory = empty_memory(plan.subgoals)
    plan = SimpleNamespace(task_spec=plan.task_spec, plan_line=plan.plan_line,
                           private_source="GOLD_SENTINEL", assertions=["HIDDEN_SENTINEL"])
    before = deepcopy(memory)
    messages = candidate().build_candidate_messages(task, plan, memory, 7, COMMAND, FEEDBACK)
    original = build_memory_messages(task, plan, memory, 7, COMMAND, FEEDBACK,
                                     prompt_version="memory-p6")
    prefix, extra = messages[1]["content"].split(SUPPLEMENT_MARKER)
    assert prefix == original[1]["content"]
    public = json.loads(extra)
    assert public["task_spec"] == plan.task_spec.to_dict()
    assert public["entity_directory"] == []
    assert set(public) == {"task_spec", "entity_directory"}
    assert len(messages) == 2 and memory == before
    for marker in ("GOLD_SENTINEL", "HIDDEN_SENTINEL", "PRIVATE_TASK_ID_NOT_MODEL_INPUT"):
        assert marker not in json.dumps(messages)


def test_entity_directory_is_complete_literal_and_never_a_target_filter():
    plan, memory = input_memory()
    memory["holding"] = "spoon 6"
    memory["at"] = "countertop 8"
    memory["objects"]["mug 83"]["location"] = "drawer 5"
    memory["objects"]["plate 82"]["location"] = "hand"
    memory["searched"][0]["found"] += ["egg 4", "mug 83"]
    memory["subgoals"][0].update(object="pencil 2", instance="microwave 7")
    memory["subgoals"][1].update(object="mug 83", instance=None)
    memory["opaque"] = {"not_an_entity_source": "cup 888"}
    before = deepcopy(memory)
    messages = candidate().build_candidate_messages(
        TASK, plan, memory, 7, COMMAND, "You see cup 999.")
    public = json.loads(messages[1]["content"].split(SUPPLEMENT_MARKER)[1])
    assert public["entity_directory"] == [
        {"instance": "cabinet 91", "entity_type": "cabinet"},
        {"instance": "countertop 8", "entity_type": "countertop"},
        {"instance": "drawer 5", "entity_type": "drawer"},
        {"instance": "egg 4", "entity_type": "egg"},
        {"instance": "microwave 7", "entity_type": "microwave"},
        {"instance": "mug 83", "entity_type": "mug"},
        {"instance": "pencil 2", "entity_type": "pencil"},
        {"instance": "plate 82", "entity_type": "plate"},
        {"instance": "spoon 6", "entity_type": "spoon"},
    ]
    assert public["task_spec"]["object_type"] == "cup"
    assert memory == before
    # 目录去重不改原found，原memory扩展仍在无损输入中。
    assert memory["searched"][0]["found"] == ["mug 83", "plate 82", "egg 4", "mug 83"]
    prefix = messages[1]["content"].split(SUPPLEMENT_MARKER)[0]
    assert "cup 888" in prefix and "cup 999" in prefix


def test_raw_diagnostics_and_conversion_are_independent_snapshots():
    plan, memory = input_memory()
    payload = envelope(goals=[goal(evidence=[{
        "source": "feedback", "quote": "unverified short quote"}])])
    raw = " \n" + json.dumps(payload) + "\n"
    client = ScriptedClient(payload, content=raw)
    result = update(client, memory, plan)
    diagnostic = result.diagnostics
    assert diagnostic["prompt_version"] == "memory-delta-candidate-v2"
    assert diagnostic["raw_content"] == raw and diagnostic["raw_delta"] == payload
    report = diagnostic["conversion"]
    assert report["draft_version"] == "memory-delta-draft-v2"
    assert report["operations"] == [
        {"op": "set", "path": "/subgoals/0/object", "value": "mug 83"},
        {"op": "set", "path": "/subgoals/0/instance", "value": None},
        {"op": "set", "path": "/subgoals/0/status", "value": "done"},
    ]
    assert report["operation_sources"] == [
        {"section": "goal_delta", "index": 0, "source_field": field, "operation_index": i}
        for i, field in enumerate(("target_instance", "tool_or_destination_instance", "status"))
    ]
    assert len(report["evidence"]) == 1
    payload["goal_delta"][0]["target_instance"] = "cup 88"
    result.memory["subgoals"][0]["object"] = "cup 89"
    client.response.log["mutated"] = True
    assert diagnostic["raw_delta"]["goal_delta"][0]["target_instance"] == "mug 83"
    assert report["memory"]["subgoals"][0]["object"] == "mug 83"
    assert "mutated" not in result.calls[0]


def test_legal_wrong_mug_and_missing_close_fact_are_not_corrected(monkeypatch):
    import agent.memory as memory_module
    import agent.memory_ports as ports_module
    import agent.memory_rules as rules_module

    def forbidden(*args, **kwargs):
        pytest.fail("候选不得调用M5或checked_update")
    monkeypatch.setattr(memory_module, "apply_feedback", forbidden)
    monkeypatch.setattr(rules_module, "apply_feedback", forbidden)
    monkeypatch.setattr(ports_module, "checked_update", forbidden)
    plan, memory = input_memory()
    result = update(ScriptedClient(envelope(goals=[goal()])), memory, plan)
    assert not result.failed and result.illegal_operations == []
    assert result.memory["subgoals"][0]["object"] == "mug 83"
    assert result.memory["subgoals"][0]["status"] == "done"
    assert result.memory["searched"] == memory["searched"]
    assert result.memory["objects"] == memory["objects"]
    assert "consistency" not in result.diagnostics


def test_bare_type_rejects_only_target_atom_and_keeps_valid_status_and_tool():
    plan, memory = input_memory()
    result = update(ScriptedClient(envelope(goals=[goal("cup", "microwave 9")])), memory, plan)
    actual = result.memory["subgoals"][0]
    assert actual["object"] is None and actual["instance"] == "microwave 9"
    assert actual["status"] == "done" and not result.failed
    assert len(result.illegal_operations) == 1
    rejection = result.illegal_operations[0]
    assert rejection["stage"] == "patch" and rejection["source_field"] == "target_instance"
    assert rejection["operation_index"] == 0


def test_missing_goal_field_rejects_entry_without_inheriting_old_value():
    plan, memory = input_memory()
    payload = envelope(goals=[{"goal_id": "find1", "target_instance": "mug 83", "status": "done"}])
    result = update(ScriptedClient(payload), memory, plan)
    assert result.memory == memory and not result.failed
    assert result.illegal_operations[0]["stage"] == "conversion"
    assert result.diagnostics["conversion"]["operations"] == []


def test_new_feedback_instance_absent_from_directory_is_still_allowed():
    plan, memory = input_memory()
    payload = envelope([{"record": "object", "key": "cup 999", "path": "", "value": {
        "location": "cabinet 91", "states": [], "last_seen": 7, "source": "feedback"}}],
        [goal("cup 999")])
    result = update(ScriptedClient(payload), memory, plan, feedback="You see cup 999.")
    assert result.illegal_operations == [] and not result.failed
    assert result.memory["objects"]["cup 999"]["location"] == "cabinet 91"
    assert result.memory["subgoals"][0]["object"] == "cup 999"


@pytest.mark.parametrize("evidence", [None, [], [{"source": "memory", "path": "/objects/absent 9"}],
                                       [{"source": "feedback", "quote": "wrong support"}], "bad shape"])
def test_evidence_diagnostics_never_filter_legal_wrong_goal(evidence):
    plan, memory = input_memory()
    result = update(ScriptedClient(envelope(goals=[goal(evidence=evidence)])), memory, plan)
    assert result.memory["subgoals"][0]["object"] == "mug 83"
    assert result.memory["subgoals"][0]["status"] == "done"
    assert not result.failed and result.illegal_operations == []
    assert len(result.diagnostics["conversion"]["evidence"]) == 1


def test_empty_delta_and_holding_edit_do_not_implicitly_rewrite_found():
    plan, memory = input_memory()
    empty = update(ScriptedClient(envelope()), memory, plan)
    assert empty.memory == memory and empty.memory is not memory
    result = update(ScriptedClient(envelope([{
        "record": "root", "path": "/holding", "value": "mug 83"}])), memory, plan)
    assert result.memory["holding"] == "mug 83"
    assert result.memory["searched"] == memory["searched"]
    assert result.memory["objects"] == memory["objects"]


def test_explicit_found_list_is_used_as_model_supplied_without_merging():
    plan, memory = input_memory()
    result = update(ScriptedClient(envelope([{
        "record": "searched", "key": "cabinet 91", "path": "/found", "value": []}])), memory, plan)
    assert result.memory["searched"][0]["found"] == []
    assert result.memory["objects"] == memory["objects"]


def test_conversion_and_patch_rejections_are_both_counted_with_later_valid_fact():
    plan, memory = input_memory()
    payload = envelope([
        {"record": "searched", "key": "cabinet 91", "path": "/opened", "op": "set", "value": False},
        {"record": "searched", "key": "cabinet 91", "path": "/opened", "value": "false"},
        {"record": "searched", "key": "cabinet 91", "path": "/opened", "value": False},
    ])
    result = update(ScriptedClient(payload), memory, plan)
    assert result.memory["searched"][0]["opened"] is False
    assert not result.failed and result.reason is None
    assert [(r["stage"], r["section"], r["index"]) for r in result.illegal_operations] == [
        ("conversion", "fact_delta", 0), ("patch", "fact_delta", 1)]


@pytest.mark.parametrize("payload", [None, [], {"operations": []},
    {"schema_version": "memory-delta-draft-v1", "fact_delta": [], "goal_delta": []},
    {"schema_version": "memory-delta-draft-v2", "fact_delta": [], "goal_delta": {}},
])
def test_invalid_envelope_retains_previous_memory_with_one_call(payload):
    plan, memory = input_memory()
    client = ScriptedClient(payload)
    result = update(client, memory, plan)
    assert result.failed and result.reason == "invalid_envelope"
    assert result.memory == memory and result.memory is not memory
    assert len(client.requests) == 1
    assert result.diagnostics["raw_delta"] == payload


@pytest.mark.parametrize("truncated,parse_error,reason", [
    (True, None, "length"), (False, "invalid JSON", "parse_error"),
    (True, "invalid JSON", "length"),
])
def test_incomplete_reply_retains_raw_without_applying_partial_delta(truncated, parse_error, reason):
    plan, memory = input_memory()
    payload = envelope(goals=[goal()])
    client = ScriptedClient(payload, content="raw incomplete reply", truncated=truncated, parse_error=parse_error)
    result = update(client, memory, plan)
    assert result.failed and result.reason == reason and result.memory == memory
    assert len(client.requests) == 1
    assert result.diagnostics["raw_content"] == "raw incomplete reply"
    assert result.diagnostics["raw_delta"] == payload
    assert result.diagnostics["conversion"] is None


@pytest.mark.parametrize("error_type,reason", [(InfraFailure, "infra"), (ContentFilterError, "content_filter")])
def test_transport_or_filter_failure_keeps_memory_without_extra_retry(error_type, reason):
    plan, memory = input_memory()
    client = ScriptedClient(None, error=error_type("failure", log={"attempts": 5}))
    result = update(client, memory, plan)
    assert result.failed and result.reason == reason and result.memory == memory
    assert len(client.requests) == 1
    assert result.calls == [{"attempts": 5, "purpose": "memory_update", "usage_unknown": True}]
    assert result.diagnostics["conversion"] is None


def test_account_error_propagates_to_experiment_stop():
    plan, memory = input_memory()
    client = ScriptedClient(None, error=AccountError("stop"))
    with pytest.raises(AccountError):
        update(client, memory, plan)
    assert len(client.requests) == 1


@pytest.mark.parametrize("step", [-1, True, 1.5])
def test_invalid_step_stops_before_request(step):
    plan, memory = input_memory()
    client = ScriptedClient(envelope())
    with pytest.raises(ValueError):
        update(client, memory, plan, step=step)
    assert client.requests == []


def test_invalid_memory_stops_before_request():
    plan, memory = input_memory()
    del memory["holding"]
    client = ScriptedClient(envelope())
    with pytest.raises(ValueError):
        update(client, memory, plan)
    assert client.requests == []


def test_v1_messages_and_official_backend_contract_remain_separate():
    from scripts import c_memory_delta_candidate as v1
    plan, memory = input_memory()
    before = v1.build_candidate_messages(TASK, plan, memory, 7, COMMAND, FEEDBACK)
    update(ScriptedClient(envelope()), memory, plan)
    assert v1.build_candidate_messages(TASK, plan, memory, 7, COMMAND, FEEDBACK) == before
    client = ScriptedClient(envelope())
    result = ModelMemory(client, prompt_version="memory-p6").update(
        memory, task=TASK, plan=plan, command=COMMAND, feedback=FEEDBACK,
        step=7, task_id="private", repeat_id=2)
    assert result.failed and result.reason == "invalid_operations_envelope"
    assert result.memory == memory
    with pytest.raises(ValueError, match="Unknown memory prompt"):
        create_memory_backend("M4", client, prompt_version=candidate().VERSION)


def test_world_fact_and_goal_progress_instructions_remain_identical_to_v1():
    from scripts import c_memory_delta_candidate as v1
    def semantic_body(system):
        return system.split("WORLD FACTS: COVERAGE AND HISTORY\n", 1)[1].split("SYNTAX EXAMPLE", 1)[0]
    assert semantic_body(candidate().SYSTEM) == semantic_body(v1.SYSTEM)
