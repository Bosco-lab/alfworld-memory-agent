"""任务相关预算视图的行为回归；每条断言针对选择或可见性契约。"""
from copy import deepcopy
import json

import pytest

from agent.context import get_counter
from agent.memory_contract import TaskSpec, empty_memory
from agent.memory_render import render_memory


def search(location, step=1, found=()):
    return {"location": location, "step": step, "observed_inside": True,
            "opened": True, "found": list(found), "last_placed_step": None}


def obj(location=None, step=1):
    return {"location": location, "states": [], "last_seen": step, "source": "feedback"}


def goal(kind="heat", object="apple 1", instance=None):
    return {"id": kind + "1", "kind": kind, "name": kind + " apple",
            "status": "todo", "object": object, "instance": instance}


def condition(**changes):
    data = {"at": "microwave 1", "holding": "apple 1", "feedback": "Nothing happens."}
    data.update(changes)
    return json.dumps(data)


def crowded_memory():
    memory = empty_memory([goal()])
    memory["holding"] = "apple 1"
    memory["objects"]["apple 1"] = obj("hand")
    memory["searched"] = [search("cabinet 2", 99, [f"mug {i}" for i in range(1, 31)]),
                          search("microwave 1", 1)]
    memory["failures"] = [{"command": "heat apple 1 with microwave 1", "step": i,
                           "condition": condition()} for i in range(24)]
    return memory


@pytest.mark.parametrize("fmt,budget", [("json", 620), ("nl", 900)])
def test_relevant_old_search_survives_repeated_failures(fmt, budget):
    memory = crowded_memory()
    before = deepcopy(memory)
    view = render_memory(memory, budget, fmt, renderer_version="memory-render-v2",
                         task_spec=TaskSpec("pick_heat_then_place_in_recep", "apple", "countertop"))
    paths = view.info["visible_paths"]
    assert view.truncated and len(view.text) <= budget
    assert "/memory/searched/1" in paths
    assert "/memory/holding" in paths and "/memory/objects" in paths
    assert "/memory/subgoals" in paths
    assert memory == before


@pytest.mark.parametrize("fmt", ["json", "nl"])
@pytest.mark.parametrize("budget", [80, 160, 300])
def test_pinned_tokenizer_budget_is_obeyed(fmt, budget):
    count = get_counter()
    memory = crowded_memory()
    view = render_memory(memory, budget, fmt, count, renderer_version="memory-render-v2",
                         task_spec=TaskSpec("pick_heat_then_place_in_recep", "apple", "countertop"))
    assert count(view.text) <= budget
    assert view.info["renderer"] == "memory-render-v2"
    if budget == 300:
        assert "/memory/searched/1" in view.info["visible_paths"]


@pytest.mark.parametrize("fmt", ["json", "nl"])
@pytest.mark.parametrize("finite", [False, True])
def test_full_view_preserves_every_fact_and_duplicate(fmt, finite):
    memory = crowded_memory()
    legacy = render_memory(memory, fmt=fmt)
    budget = len(legacy.text) if finite else None
    view = render_memory(memory, budget, fmt, renderer_version="memory-render-v2")
    assert not view.truncated
    assert view.text == legacy.text
    assert view.info["visible_paths"] == ["/memory"]


@pytest.mark.parametrize("fmt", ["json", "nl"])
@pytest.mark.parametrize("budget", [100, 620, None])
def test_explicit_v1_keeps_default_selection_and_ignores_task_hint(fmt, budget):
    memory = crowded_memory()
    default = render_memory(memory, budget, fmt)
    explicit = render_memory(memory, budget, fmt, renderer_version="memory-render-v1",
                             task_spec=TaskSpec("pick_and_place_simple", "mug", "cabinet"))
    assert explicit == default


def test_invalid_renderer_version_is_rejected():
    with pytest.raises(ValueError, match="renderer"):
        render_memory(empty_memory(), renderer_version="memory-render-v99")


@pytest.mark.parametrize("fmt,budget", [("json", 180), ("nl", 240)])
def test_task_target_type_is_exact_and_precedes_recent_unrelated_object(fmt, budget):
    memory = empty_memory()
    memory["objects"] = {"pencil 1": obj("desk 1", 99), "pen 1": obj("desk 2", 1)}
    view = render_memory(memory, budget, fmt, renderer_version="memory-render-v2",
                         task_spec=TaskSpec("pick_and_place_simple", "pen", "cabinet"))
    assert "/memory/objects/pen 1" in view.info["visible_paths"]
    assert "/memory/objects/pencil 1" not in view.info["visible_paths"]


@pytest.mark.parametrize("fmt", ["json", "nl"])
def test_deduplication_keeps_latest_original_entry_and_all_distinct_or_unknown_conditions(fmt):
    memory = empty_memory()
    shared = condition()
    reordered = json.dumps(json.loads(shared), sort_keys=True)
    conditions = [
        (9, shared), (1, reordered), (5, condition(holding=None)),
        (6, condition(states=["hot"])), (7, condition(states=["cool"])),
        (2, "unparsed"), (3, "unparsed"), (4, "{}"), (10, "{}"),
        (11, "very long unknown condition " * 1000),
    ]
    memory["failures"] = [{"command": "heat apple 1 with microwave 1", "step": step,
                           "condition": value} for step, value in conditions]
    before = deepcopy(memory)
    view = render_memory(memory, 2400, fmt, renderer_version="memory-render-v2")
    paths = view.info["visible_paths"]
    assert view.truncated and len(view.text) <= 2400
    assert "/memory/failures/0" in paths
    assert "/memory/failures/1" not in paths
    assert {f"/memory/failures/{i}" for i in range(2, 9)} <= set(paths)
    assert "/memory/failures" not in paths and "/memory" not in paths
    assert memory == before


@pytest.mark.parametrize("fmt", ["json", "nl"])
def test_different_command_or_failure_extension_is_never_deduplicated(fmt):
    memory = empty_memory()
    memory["failures"] = [
        {"command": "look", "step": 1, "condition": condition(), "extra_state": "hot"},
        {"command": "look", "step": 2, "condition": condition(), "extra_state": "cool"},
        {"command": "inventory", "step": 3, "condition": condition()},
        {"command": "look", "step": 4, "condition": "padding " * 1000},
    ]
    view = render_memory(memory, 1200, fmt, renderer_version="memory-render-v2")
    if fmt == "json":
        assert [f["step"] for f in json.loads(view.text)["failures"]] == [1, 2, 3]
    else:
        assert all(f"Failure at step {i}:" in view.text for i in (1, 2, 3))
        assert "/memory/failures/0/condition" in view.info["visible_paths"]
        assert "/memory/failures/0" not in view.info["visible_paths"]


@pytest.mark.parametrize("fmt", ["json", "nl"])
@pytest.mark.parametrize("omitted", ["searched", "failures"])
def test_omitted_facts_cannot_change_selection(fmt, omitted):
    first = empty_memory([goal("find", object=None)])
    first["objects"] = {"apple 1": obj("cabinet 1"), "apple 2": obj("cabinet 2")}
    first["searched"] = [search("cabinet 1", 90, ["apple 1"]), search("cabinet 2", 1)]
    first["failures"] = [{"command": "take apple 2 from cabinet 2", "step": 2,
                          "condition": condition(holding=None)}]
    second = deepcopy(first)
    if omitted == "searched":
        second["searched"] = [search("cabinet 2", 999, ["apple 2"])]
    else:
        second["failures"] = [{"command": "take apple 1 from cabinet 1", "step": 900,
                               "condition": condition(holding="apple 2")}]
    options = dict(renderer_version="memory-render-v2", omit=(omitted,),
                   task_spec=TaskSpec("pick_and_place_simple", "apple", "countertop"))
    one = render_memory(first, 420, fmt, **options)
    two = render_memory(second, 420, fmt, **options)
    assert one == two
    assert all(not p.startswith("/memory/" + omitted) for p in one.info["visible_paths"])


@pytest.mark.parametrize("kind,task_type,tool,dest", [
    ("heat", "pick_heat_then_place_in_recep", "microwave 1", "countertop"),
    ("cool", "pick_cool_then_place_in_recep", "fridge 1", "countertop"),
    ("clean", "pick_clean_then_place_in_recep", "sinkbasin 1", "countertop"),
    ("place", "pick_and_place_simple", "cabinet 1", "cabinet"),
    ("inspect_light", "look_at_obj_in_light", "desklamp 1", None),
])
@pytest.mark.parametrize("fmt,budget", [("json", 380), ("nl", 500)])
def test_current_tool_or_destination_search_precedes_other_goals_and_failures(kind, task_type, tool, dest, fmt, budget):
    pending = goal(kind, object=None)
    old = dict(goal("take"), id="take0", status="done", name="past goal " * 30)
    memory = empty_memory([old, pending])
    memory["searched"] = [search("drawer 1", 999), search(tool, 1)]
    memory["failures"] = [{"command": "look", "step": i, "condition": "unknown"} for i in range(10)]
    spec = (TaskSpec(task_type, "apple", lamp_type="desklamp") if dest is None
            else TaskSpec(task_type, "apple", dest))
    view = render_memory(memory, budget, fmt, renderer_version="memory-render-v2", task_spec=spec)
    assert "/memory/subgoals/1" in view.info["visible_paths"]
    assert "/memory/searched/1" in view.info["visible_paths"]
    assert "/memory/searched" not in view.info["visible_paths"]


def test_explicit_current_binding_works_without_task_spec():
    memory = empty_memory([goal("place", instance="cabinet 2")])
    memory["searched"] = [search("cabinet 1", 99), search("cabinet 2", 1)]
    memory["failures"] = [{"command": "look", "step": i, "condition": "unknown"} for i in range(10)]
    view = render_memory(memory, 380, renderer_version="memory-render-v2")
    assert "/memory/searched/1" in view.info["visible_paths"]


@pytest.mark.parametrize("fmt", ["json", "nl"])
def test_second_object_phase_prioritizes_unplaced_instance_under_real_token_budget(fmt):
    from agent.plan import build_plan

    plan = build_plan("put two apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    for previous in memory["subgoals"][:3]:
        previous.update(status="done", object="apple 1",
                        instance="cabinet 1" if previous["kind"] == "place" else None)
    memory["objects"] = {"apple 1": obj("cabinet 1", 3), "apple 2": obj("drawer 2", 1)}
    memory["searched"] = [search("cabinet 1", 3, ["apple 1"]), search("drawer 2", 1, ["apple 2"])]
    before = deepcopy(memory)
    count = get_counter()

    view = render_memory(memory, 90, fmt, count, renderer_version="memory-render-v2",
                         task_spec=plan.task_spec)

    assert count(view.text) <= 90
    assert "/memory/objects/apple 2" in view.info["visible_paths"]
    assert "/memory/objects/apple 1" not in view.info["visible_paths"]
    assert memory == before


@pytest.mark.parametrize("kind,task_type,tool,dest", [
    ("heat", "pick_heat_then_place_in_recep", "microwave 1", "countertop"),
    ("cool", "pick_cool_then_place_in_recep", "fridge 1", "countertop"),
    ("clean", "pick_clean_then_place_in_recep", "sinkbasin 1", "countertop"),
    ("place", "pick_and_place_simple", "cabinet 1", "cabinet"),
])
@pytest.mark.parametrize("fmt", ["json", "nl"])
def test_passive_same_type_objects_do_not_displace_held_target_tool_search(kind, task_type, tool, dest, fmt):
    memory = empty_memory([goal(kind, object="apple 1")])
    memory["holding"] = "apple 1"
    memory["objects"] = {"apple 1": obj("hand")}
    memory["objects"].update({f"apple {i}": obj("drawer 1", i) for i in range(2, 12)})
    memory["searched"] = [
        search("drawer 1", 99, [f"apple {i}" for i in range(2, 12)]),
        search(tool, 1),
    ]
    before = deepcopy(memory)
    count = get_counter()

    view = render_memory(memory, 180, fmt, count, renderer_version="memory-render-v2",
                         task_spec=TaskSpec(task_type, "apple", dest))

    assert count(view.text) <= 180
    paths = view.info["visible_paths"]
    assert "/memory/objects/apple 1" in paths
    assert "/memory/searched/1" in paths or "/memory/searched" in paths
    assert memory == before
