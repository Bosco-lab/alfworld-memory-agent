import pytest

from agent.memory import RuleMemory
from agent.memory_contract import empty_memory
from agent.plan import build_plan
from agent.verifier import score_action


def _memory_after(task, turns):
    plan = build_plan(task)
    memory = empty_memory(plan.subgoals)
    backend = RuleMemory()
    for step, (command, feedback) in enumerate(turns, 1):
        memory = backend.update(
            memory, task=task, plan=plan, command=command, feedback=feedback,
            step=step, task_id="fixture", repeat_id=0,
        ).memory
    return memory


def _goals_after(task, turns):
    return {goal["id"]: goal for goal in _memory_after(task, turns)["subgoals"]}


def test_similarly_named_object_does_not_complete_find():
    goals = _goals_after("put a hot cup in countertop.", [
        ("go to countertop 1", "You arrive at countertop 1. On the countertop 1, you see a mug 1."),
    ])
    assert goals["find1"]["status"] == "todo"
    assert goals["find1"]["object"] is None


def test_new_sighting_does_not_replace_target_already_taken():
    goals = _goals_after("put a hot cup in countertop.", [
        ("take cup 1 from countertop 1", "You pick up the cup 1 from the countertop 1."),
        ("go to microwave 1", "You arrive at microwave 1. The microwave 1 is open. In it, you see a cup 2."),
        ("heat cup 1 with microwave 1", "You heat the cup 1 using the microwave 1."),
    ])
    assert [goals[goal]["object"] for goal in ("find1", "take1", "heat1")] == ["cup 1"] * 3
    assert goals["heat1"]["instance"] == "microwave 1"


def test_successful_take_can_explicitly_change_target():
    goals = _goals_after("put a hot cup in countertop.", [
        ("take cup 1 from countertop 1", "You pick up the cup 1 from the countertop 1."),
        ("move cup 1 to microwave 1", "You move the cup 1 to the microwave 1."),
        ("take cup 2 from microwave 1", "You pick up the cup 2 from the microwave 1."),
    ])
    assert goals["find1"]["object"] == goals["take1"]["object"] == "cup 2"


def test_first_take_does_not_prevent_finding_second_target():
    goals = _goals_after("put two cup in cabinet.", [
        ("take cup 1 from countertop 1", "You pick up the cup 1 from the countertop 1."),
        ("move cup 1 to cabinet 1", "You move the cup 1 to the cabinet 1."),
        ("go to countertop 1", "You arrive at countertop 1. On the countertop 1, you see a cup 2."),
    ])
    assert goals["find1"]["object"] == "cup 1"
    assert goals["find2"]["status"] == "done"
    assert goals["find2"]["object"] == "cup 2"
    assert goals["take2"]["status"] == "todo"


@pytest.mark.parametrize(
    "operation, processed_state, tool",
    [
        ("clean", "clean", "sinkbasin 1"),
        ("heat", "hot", "microwave 1"),
        ("cool", "cool", "fridge 1"),
    ],
)
def test_switching_targets_restores_pending_processing(operation, processed_state, tool):
    task = f"put a {processed_state} cup in countertop."
    memory = _memory_after(task, [
        ("take cup 1 from countertop 1", "You pick up the cup 1 from the countertop 1."),
        (
            f"{operation} cup 1 with {tool}",
            f"You {operation} the cup 1 using the {tool}.",
        ),
        (f"move cup 1 to {tool}", f"You move the cup 1 to the {tool}."),
        (f"take cup 2 from {tool}", f"You pick up the cup 2 from the {tool}."),
    ])
    goal = next(goal for goal in memory["subgoals"] if goal["kind"] == operation)
    assert (goal["status"], goal["object"], goal["instance"]) == ("todo", "cup 2", None)
    assert memory["objects"]["cup 1"]["states"] == [processed_state]
    assert memory["objects"]["cup 1"]["location"] == tool
    assert memory["objects"]["cup 2"]["states"] == []
    assert score_action("go to countertop 1", build_plan(task).task_spec, memory)["rules"] == ["R5"]


def test_retrieving_the_same_target_preserves_completed_processing():
    goals = _goals_after("put a hot cup in countertop.", [
        ("take cup 1 from countertop 1", "You pick up the cup 1 from the countertop 1."),
        ("heat cup 1 with microwave 1", "You heat the cup 1 using the microwave 1."),
        ("move cup 1 to microwave 1", "You move the cup 1 to the microwave 1."),
        ("take cup 1 from microwave 1", "You pick up the cup 1 from the microwave 1."),
    ])
    goal = goals["heat1"]
    assert (goal["status"], goal["object"], goal["instance"]) == ("done", "cup 1", "microwave 1")
