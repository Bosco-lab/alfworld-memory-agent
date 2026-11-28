"""Regression tests for the memory rendered as verifier evidence."""
from copy import deepcopy
import json

import pytest

from agent.memory_contract import TaskSpec, empty_memory
from agent.memory_render import render_memory
from agent.verifier import score_action


@pytest.fixture
def r2_memory():
    memory = empty_memory()
    memory["objects"]["mug 1"] = {
        "location": "cabinet 2", "states": [], "last_seen": 1, "source": "feedback",
    }
    memory["searched"] = [{
        "location": "cabinet 1", "step": 1, "observed_inside": True, "opened": True,
        "found": [], "last_placed_step": None,
    }]
    memory["failures"] = [{"command": "look", "step": 1, "condition": "detail " * 300}]
    return memory


def r2_penalty(memory, view):
    result = score_action(
        "go to cabinet 1",
        TaskSpec("pick_and_place_simple", "apple", "cabinet"),
        memory,
        enabled_rules=("R2",),
        visible_paths=view.info["visible_paths"],
    )
    penalty, = result["penalties"]
    return penalty


@pytest.mark.parametrize("complete", [True, False])
def test_r2_object_collection_visibility_in_truncated_view(r2_memory, complete):
    budget = len(render_memory(r2_memory, omit=("failures",)).text)
    memory = deepcopy(r2_memory)
    if not complete:
        memory["objects"]["mug 2"] = dict(memory["objects"]["mug 1"], last_seen=0)

    view = render_memory(memory, budget)
    assert view.truncated
    assert json.loads(view.text)["objects"] == r2_memory["objects"]
    assert ("/memory/objects" in view.info["visible_paths"]) is complete
    assert r2_penalty(memory, view)["in_view"] is complete


@pytest.mark.parametrize("truncated", [False, True])
def test_nl_record_with_extension_only_exposes_rendered_fields(r2_memory, truncated):
    memory = r2_memory
    memory["objects"]["mug 1"]["extension"] = "UNRENDERED"
    budget = len(render_memory(memory, fmt="nl", omit=("failures",)).text) if truncated else None

    view = render_memory(memory, budget, fmt="nl")
    paths = set(view.info["visible_paths"])
    assert view.truncated is truncated
    assert "UNRENDERED" not in view.text
    assert not paths.intersection({"/memory", "/memory/objects", "/memory/objects/mug 1"})
    assert {f"/memory/objects/mug 1/{field}"
            for field in ("location", "states", "last_seen", "source")} <= paths
    assert r2_penalty(memory, view)["in_view"] is False


def test_partially_rendered_search_collection_uses_original_indices(r2_memory):
    shorter = r2_memory["searched"][0]
    longer = dict(shorter, location="cabinet 2", step=0,
                  found=[f"mug {i}" for i in range(1, 100)])
    memory = dict(r2_memory, searched=[longer, shorter])
    budget = len(render_memory(r2_memory, omit=("failures",)).text)

    view = render_memory(memory, budget)
    paths = view.info["visible_paths"]
    assert json.loads(view.text)["searched"] == [shorter]
    assert "/memory/searched/1" in paths
    assert "/memory/searched/0" not in paths
    assert "/memory/searched" not in paths


def test_wide_json_reports_rendered_extensions_and_empty_collections():
    memory = empty_memory()
    memory["extra/field~"] = {"data": 1}

    view = render_memory(memory, omit=("failures",))
    paths = view.info["visible_paths"]
    assert json.loads(view.text)["objects"] == {}
    assert "/memory/objects" in paths
    assert "/memory/extra~1field~0" in paths
    assert "/memory/failures" not in paths
    assert "/memory" not in paths
