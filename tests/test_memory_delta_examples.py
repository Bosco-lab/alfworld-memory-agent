"""草案文档的六个手写示例必须精确转为已列出的旧操作和结果。"""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from analysis.memory_delta_draft import convert_delta
from agent.memory_contract import validate_memory
from agent.memory_patch import apply_operations

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT/"examples/memory_delta_draft/examples_v1.json").read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_handwritten_draft_examples(case, monkeypatch):
    import socket
    import agent.memory as memory_module
    import agent.memory_rules as rules_module
    from agent.llm_client import LLMClient
    def forbidden(*args, **kwargs):
        pytest.fail("手写离线示例不得进入网络、模型或M5")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(LLMClient, "__init__", forbidden)
    monkeypatch.setattr(memory_module, "apply_feedback", forbidden)
    monkeypatch.setattr(rules_module, "_clear_wrong_type_bindings", forbidden)
    original = deepcopy(case)
    validate_memory(case["memory"])
    validate_memory(case["expected_memory"])
    result = convert_delta(case["memory"], case["payload"], step=case["step"])
    assert not result["failed"]
    assert result["operations"] == case["expected_operations"]
    assert result["memory"] == case["expected_memory"]
    assert [{k: row[k] for k in ("section","index")} for row in result["conversion_rejections"]] == case["expected_conversion_rejections"]
    assert [row["operation_index"] for row in result["patch_rejections"]] == case["expected_patch_rejection_indices"]
    replay, rejected = apply_operations(case["memory"], result["operations"], step=case["step"])
    assert replay == case["expected_memory"]
    assert [row["index"] for row in rejected] == case["expected_patch_rejection_indices"]
    assert case == original
