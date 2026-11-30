"""独立候选的隔离边界与结构转换测试；假模型不构成语义效果证据。"""
from copy import deepcopy
import importlib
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


class ScriptedClient:
    """仅替代真实请求；转换器和原补丁处理器照常执行。"""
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
    return importlib.import_module("scripts.c_memory_delta_candidate")


def envelope(facts=None, goals=None):
    return {"schema_version": "memory-delta-draft-v1",
            "fact_delta": facts or [], "goal_delta": goals or []}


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


def test_candidate_updates_facts_once_with_original_client_defaults():
    plan, memory = input_memory()
    before = deepcopy(memory)
    payload = envelope([{"record": "searched", "key": "cabinet 91",
                         "path": "/opened", "op": "set", "value": False}])
    client = ScriptedClient(payload)
    result = update(client, memory, plan)
    assert isinstance(result, MemoryUpdate)
    expected = deepcopy(before)
    expected["searched"][0]["opened"] = False
    assert result.memory == expected and memory == before
    assert not result.failed and result.reason is None and result.illegal_operations == []
    assert len(client.requests) == 1
    assert client.requests[0][1] == {
        "purpose": "memory_update", "task_id": "PRIVATE_TASK_ID_NOT_MODEL_INPUT",
        "repeat_id": 2, "step": 7,
    }
    assert result.calls == [client.response.log]


@pytest.mark.parametrize("task", [
    TASK, "put two pencil in drawer.", "examine the pen with the desklamp.",
])
def test_candidate_user_is_exact_p6_without_private_annotations(task):
    plan = build_plan(task)
    memory = empty_memory(plan.subgoals)
    plan_with_private_data = SimpleNamespace(
        plan_line=plan.plan_line, subgoals=plan.subgoals, task_spec=plan.task_spec,
        assertions="GOLD_SENTINEL", hidden_facts="HIDDEN_SENTINEL",
    )
    original = deepcopy(memory)
    feedback = "Visible line\n中文 [quoted] facts only"
    actual = candidate().build_candidate_messages(
        task, plan_with_private_data, memory, 7, "look", feedback)
    baseline = build_memory_messages(
        task, plan, memory, 7, "look", feedback, prompt_version="memory-p6")
    assert actual[1] == baseline[1]
    assert actual[0]["role"] == "system" and actual[0] != baseline[0]
    assert len(actual) == 2 and memory == original
    for marker in ("GOLD_SENTINEL", "HIDDEN_SENTINEL", "PRIVATE_TASK_ID_NOT_MODEL_INPUT"):
        assert marker not in json.dumps(actual)


def test_raw_reply_full_conversion_and_version_are_independent_snapshots():
    plan, memory = input_memory()
    payload = envelope(goals=[{
        "id": "find1", "field": "object", "value": "mug 83",
        "evidence": [{"source": "feedback", "quote": "unverified short quote"}],
    }])
    raw = " \n" + json.dumps(payload) + "\n"
    client = ScriptedClient(payload, content=raw)
    result = update(client, memory, plan)
    diagnostic = result.diagnostics
    assert diagnostic["prompt_version"] == candidate().VERSION == "memory-delta-candidate-v1"
    assert diagnostic["raw_content"] == raw and diagnostic["raw_delta"] == payload
    report = diagnostic["conversion"]
    assert set(report) == {
        "draft_version", "failed", "reason", "memory", "operations", "operation_sources",
        "conversion_rejections", "patch_rejections", "evidence",
    }
    assert report["operations"] == [
        {"op": "set", "path": "/subgoals/0/object", "value": "mug 83"}]
    assert report["operation_sources"] == [{"section": "goal_delta", "index": 0}]
    assert report["evidence"][0]["references"][0]["status"] == "well_formed_not_verified"
    payload["goal_delta"][0]["value"] = "cup 88"
    result.memory["subgoals"][0]["object"] = "cup 89"
    client.response.log["mutated"] = True
    assert diagnostic["raw_delta"]["goal_delta"][0]["value"] == "mug 83"
    assert report["memory"]["subgoals"][0]["object"] == "mug 83"
    assert "mutated" not in result.calls[0]


def test_legal_wrong_mug_belief_and_empty_facts_are_not_corrected(monkeypatch):
    import agent.memory as memory_module
    import agent.memory_ports as ports_module
    import agent.memory_rules as rules_module

    def forbidden(*args, **kwargs):
        pytest.fail("候选不得调用 M5 或 checked_update")
    monkeypatch.setattr(memory_module, "apply_feedback", forbidden)
    monkeypatch.setattr(rules_module, "apply_feedback", forbidden)
    monkeypatch.setattr(ports_module, "checked_update", forbidden)
    plan, memory = input_memory()
    payload = envelope(goals=[
        {"id": "find1", "field": "status", "value": "done"},
        {"id": "find1", "field": "object", "value": "mug 83"},
    ])
    result = update(ScriptedClient(payload), memory, plan)
    assert not result.failed and result.illegal_operations == []
    assert result.memory["subgoals"][0]["status"] == "done"
    assert result.memory["subgoals"][0]["object"] == "mug 83"
    assert result.memory["searched"] == memory["searched"]
    assert result.memory["objects"] == memory["objects"]
    assert "consistency" not in result.diagnostics


def test_empty_delta_does_not_fill_observable_close_fact():
    plan, memory = input_memory()
    result = update(ScriptedClient(envelope()), memory, plan)
    assert result.memory == memory and result.memory is not memory
    assert not result.failed and result.illegal_operations == []


def test_holding_edit_does_not_implicitly_rewrite_found():
    plan, memory = input_memory()
    payload = envelope([{"record": "root", "path": "/holding",
                         "op": "set", "value": "mug 83"}])
    result = update(ScriptedClient(payload), memory, plan)
    assert result.memory["holding"] == "mug 83"
    assert result.memory["searched"] == memory["searched"]
    assert result.memory["objects"] == memory["objects"]


def test_rejections_keep_stages_and_later_valid_edit_still_runs():
    plan, memory = input_memory()
    payload = envelope([
        {"record": "searched", "key": "missing 84", "path": "/opened",
         "op": "set", "value": False},
        {"record": "searched", "key": "cabinet 91", "path": "/opened",
         "op": "set", "value": "false"},
        {"record": "searched", "key": "cabinet 91", "path": "/opened",
         "op": "set", "value": False},
    ], [{"id": "unknown_goal", "field": "status", "value": "done"}])
    result = update(ScriptedClient(payload), memory, plan)
    assert result.memory["searched"][0]["opened"] is False
    # 条目拒绝与封套失败分开；调用者必须用 illegal_operations 判用例失败。
    assert not result.failed and result.reason is None
    assert len(result.illegal_operations) == 3
    assert [(r["stage"], r["section"], r["index"]) for r in result.illegal_operations] == [
        ("conversion", "fact_delta", 0), ("conversion", "goal_delta", 0),
        ("patch", "fact_delta", 1),
    ]
    patch_rejection = result.illegal_operations[2]
    assert patch_rejection["operation_index"] == 0
    assert patch_rejection["operation"]["value"] == "false"
    assert result.diagnostics["conversion"]["memory"] == result.memory


@pytest.mark.parametrize("payload", [
    None, [], {"operations": []},
    {"schema_version": "other", "fact_delta": [], "goal_delta": []},
    {"schema_version": "memory-delta-draft-v1", "fact_delta": [], "goal_delta": {}},
])
def test_invalid_envelope_retains_previous_memory(payload):
    plan, memory = input_memory()
    client = ScriptedClient(payload)
    result = update(client, memory, plan)
    assert result.failed and result.reason == "invalid_envelope"
    assert result.memory == memory and result.memory is not memory
    assert len(client.requests) == 1
    assert result.diagnostics["raw_delta"] == payload
    assert result.diagnostics["conversion"]["reason"] == "invalid_envelope"


@pytest.mark.parametrize("truncated,parse_error,reason", [
    (True, None, "length"), (False, "invalid JSON", "parse_error"),
    (True, "invalid JSON", "length"),
])
def test_incomplete_reply_retains_raw_but_does_not_apply_partial_payload(
        truncated, parse_error, reason):
    plan, memory = input_memory()
    payload = envelope([{"record": "root", "path": "/holding",
                         "op": "set", "value": "mug 83"}])
    client = ScriptedClient(payload, content="raw incomplete reply",
                            truncated=truncated, parse_error=parse_error)
    result = update(client, memory, plan)
    assert result.failed and result.reason == reason
    assert result.memory == memory and len(client.requests) == 1
    assert result.diagnostics["raw_content"] == "raw incomplete reply"
    assert result.diagnostics["raw_delta"] == payload
    assert result.diagnostics["conversion"] is None


@pytest.mark.parametrize("error_type,reason", [
    (InfraFailure, "infra"), (ContentFilterError, "content_filter"),
])
def test_transport_or_filter_failure_keeps_memory_without_extra_retry(error_type, reason):
    plan, memory = input_memory()
    client = ScriptedClient(None, error=error_type("failure", log={"attempts": 5}))
    result = update(client, memory, plan)
    assert result.failed and result.reason == reason and result.memory == memory
    assert len(client.requests) == 1
    assert result.calls == [{"attempts": 5, "purpose": "memory_update", "usage_unknown": True}]
    assert result.diagnostics["raw_content"] is None
    assert result.diagnostics["raw_delta"] is None
    assert result.diagnostics["conversion"] is None


def test_account_error_propagates_to_experiment_stop():
    plan, memory = input_memory()
    client = ScriptedClient(None, error=AccountError("stop"))
    with pytest.raises(AccountError):
        update(client, memory, plan)
    assert len(client.requests) == 1


@pytest.mark.parametrize("step", [-1, True, 1.5])
def test_invalid_step_is_rejected_before_any_request(step):
    plan, memory = input_memory()
    client = ScriptedClient(envelope())
    with pytest.raises(ValueError):
        update(client, memory, plan, step=step)
    assert client.requests == []


def test_invalid_memory_is_rejected_before_any_request():
    plan, memory = input_memory()
    del memory["holding"]
    client = ScriptedClient(envelope())
    with pytest.raises(ValueError):
        update(client, memory, plan)
    assert client.requests == []


def test_original_m4_still_rejects_draft_and_candidate_is_not_a_registered_backend():
    plan, memory = input_memory()
    client = ScriptedClient(envelope())
    result = ModelMemory(client, prompt_version="memory-p6").update(
        memory, task=TASK, plan=plan, command=COMMAND, feedback=FEEDBACK,
        step=7, task_id="private", repeat_id=2)
    assert result.failed and result.reason == "invalid_operations_envelope"
    assert result.memory == memory
    with pytest.raises(ValueError, match="Unknown memory prompt"):
        create_memory_backend("M4", client, prompt_version=candidate().VERSION)
