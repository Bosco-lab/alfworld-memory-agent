"""新语义指标与历史关键错误口径分开统计。"""
from copy import deepcopy
import pytest
from agent.memory_contract import empty_memory, TaskSpec
from agent.plan import build_plan
from analysis.memory_accuracy import evaluate_memory, summarize_memory_checks


def truth():
    return {"held_objects": [], "object_locations": {"apple 1": ["cabinet 1"]},
            "clean_objects": [], "hot_objects": [], "cool_objects": [], "toggled_objects": [],
            "at_receptacles": [], "opened_receptacles": []}


def semantic(result):
    assert "semantic" in result, "尚未提供独立的新语义评分"
    return result["semantic"]


def goal_memory(kind="take", target="apple 1", instance="countertop 1"):
    plan = build_plan("put a apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    goal = next(g for g in memory["subgoals"] if g["kind"] == kind)
    goal.update(status="done", object=target, instance=instance)
    return memory, plan.task_spec


def step(number, command, before, after, invalid=False, matched=True):
    return {"event": "step", "step": number, "command": command, "matches_log": matched,
            "offline_ground_truth": True, "is_invalid_action": invalid,
            "truth_before": before, "truth_after": after}


def test_found_scores_positive_assertions_without_changing_old_critical_errors():
    memory = empty_memory()
    memory["searched"] = [{"location": "cabinet 1", "step": 1, "observed_inside": True,
                          "opened": None, "found": ["apple 1", "apple 2"], "last_placed_step": None}]
    before = deepcopy(memory)
    result = evaluate_memory(memory, truth(), TaskSpec("pick_and_place_simple", "apple", "cabinet"))
    extension = semantic(result)
    assert extension["version"] == "memory-semantics-v1"
    assert extension["counts"]["found_claims"] == extension["counts"]["found_evaluated"] == 2
    assert extension["counts"]["found_correct"] == 1
    assert extension["errors"][0]["path"] == "/searched/0/found/1"
    assert not result["critical_error"] and result["errors"] == []
    assert "found_claims" not in result["counts"] and memory == before


@pytest.mark.parametrize("held", [[], ["apple 1"]])
def test_take_completion_without_action_history_is_unevaluated_even_if_currently_held(held):
    memory, task = goal_memory()
    actual = truth()
    actual["held_objects"] = held
    extension = semantic(evaluate_memory(memory, actual, task))
    assert extension["counts"]["subgoal_completion_claims"] == 1
    assert extension["counts"]["subgoal_completion_evaluated"] == 0
    assert extension["counts"]["subgoal_completion_unevaluated"] == 1


def test_past_successful_take_remains_correct_after_placement():
    memory, task = goal_memory()
    held = truth()
    held["held_objects"] = ["apple 1"]
    held["object_locations"]["apple 1"] = ["hand"]
    history = [step(1, "take apple 1 from countertop 1", truth(), held),
               step(2, "move apple 1 to cabinet 1", held, truth())]
    extension = semantic(evaluate_memory(memory, truth(), task, replay_steps=history))
    assert extension["counts"]["subgoal_completion_correct"] == 1
    assert extension["counts"]["subgoal_completion_evaluated"] == 1


def test_complete_replay_with_failed_take_does_not_prove_completion():
    memory, task = goal_memory()
    history = [step(1, "take apple 1 from countertop 1", truth(), truth(), invalid=True)]
    extension = semantic(evaluate_memory(memory, truth(), task, replay_steps=history))
    assert extension["counts"]["subgoal_completion_evaluated"] == 1
    assert extension["counts"]["subgoal_completion_correct"] == 0


@pytest.mark.parametrize("history", [
    [step(2, "look", truth(), truth())],
    [step(1, "look", truth(), truth(), matched=False)],
    [{"step": 1, "command": "take apple 1 from countertop 1"}],
])
def test_incomplete_or_unverified_history_is_not_negative_evidence(history):
    memory, task = goal_memory()
    extension = semantic(evaluate_memory(memory, truth(), task, replay_steps=history))
    assert extension["counts"]["subgoal_completion_evaluated"] == 0
    assert extension["counts"]["subgoal_completion_unevaluated"] == 1


def test_wrong_goal_binding_is_separate_from_unassessed_historical_action():
    memory, task = goal_memory("place", "apple 1", "microwave 1")
    extension = semantic(evaluate_memory(memory, truth(), task))
    assert extension["counts"]["subgoal_binding_evaluated"] == 1
    assert extension["counts"]["subgoal_binding_correct"] == 0
    assert extension["counts"]["subgoal_completion_evaluated"] == 0


def test_summary_keeps_versioned_denominators_and_accepts_legacy_checks():
    memory, task = goal_memory()
    check = evaluate_memory(memory, truth(), task)
    summary = summarize_memory_checks([check, {"counts": {}, "errors": [], "critical_error": False}])
    extension = semantic(summary)
    assert extension["precision"]["subgoal_completion"] is None
    assert extension["counts"]["subgoal_completion_unevaluated"] == 1
    assert extension["counts"]["subgoal_binding_evaluated"] == 1
    assert summary["critical_error_steps"] == 0


@pytest.mark.parametrize("processed", [False, True])
def test_place_completion_requires_processing_at_successful_placement(processed):
    plan = build_plan("put a hot apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    goal = next(g for g in memory["subgoals"] if g["kind"] == "place")
    goal.update(status="done", object="apple 1", instance="cabinet 1")
    before, after = truth(), truth()
    before["held_objects"] = ["apple 1"]
    before["object_locations"]["apple 1"] = ["hand"]
    if processed:
        before["hot_objects"] = after["hot_objects"] = ["apple 1"]
    history = [step(1, "move apple 1 to cabinet 1", before, after)]
    result = semantic(evaluate_memory(memory, after, plan.task_spec, replay_steps=history))
    assert result["counts"]["subgoal_completion_correct"] == int(processed)


@pytest.mark.parametrize("operation,state_key,tool", [
    ("clean", "clean_objects", "sinkbasin 1"),
    ("heat", "hot_objects", "microwave 1"),
    ("cool", "cool_objects", "fridge 1"),
])
def test_processing_requires_matching_successful_action_not_preexisting_current_state(operation, state_key, tool):
    adjective = {"clean": "clean", "heat": "hot", "cool": "cool"}[operation]
    plan = build_plan(f"put a {adjective} apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    goal = next(g for g in memory["subgoals"] if g["kind"] == operation)
    goal.update(status="done", object="apple 1", instance=tool)
    before, after = truth(), truth()
    before["held_objects"] = after["held_objects"] = ["apple 1"]
    before["object_locations"]["apple 1"] = after["object_locations"]["apple 1"] = ["hand"]
    after[state_key] = ["apple 1"]
    history = [step(1, f"{operation} apple 1 with {tool}", before, after)]
    result = semantic(evaluate_memory(memory, after, plan.task_spec, replay_steps=history))
    assert result["counts"]["subgoal_completion_correct"] == 1
    idle = [step(1, "look", after, after)]
    result = semantic(evaluate_memory(memory, after, plan.task_spec, replay_steps=idle))
    assert result["counts"]["subgoal_completion_correct"] == 0


def test_light_completion_needs_bound_lamp_use_with_target_in_hand():
    plan = build_plan("examine the apple with the desklamp.")
    memory = empty_memory(plan.subgoals)
    goal = next(g for g in memory["subgoals"] if g["kind"] == "inspect_light")
    goal.update(status="done", object="apple 1", instance="desklamp 1")
    before, after = truth(), truth()
    before["held_objects"] = after["held_objects"] = ["apple 1"]
    after["toggled_objects"] = ["desklamp 1"]
    history = [step(1, "use desklamp 1", before, after)]
    result = semantic(evaluate_memory(memory, after, plan.task_spec, replay_steps=history))
    assert result["counts"]["subgoal_completion_correct"] == 1
    history[0]["command"] = "use floorlamp 1"
    result = semantic(evaluate_memory(memory, after, plan.task_spec, replay_steps=history))
    assert result["counts"]["subgoal_completion_correct"] == 0


def test_future_or_discontinuous_truth_cannot_be_used_as_current_action_history():
    memory, task = goal_memory()
    held = truth()
    held["held_objects"] = ["apple 1"]
    history = [step(1, "take apple 1 from countertop 1", truth(), held)]
    result = semantic(evaluate_memory(memory, truth(), task, replay_steps=history))
    assert result["counts"]["subgoal_completion_evaluated"] == 0
    history.append(step(2, "look", truth(), truth()))
    result = semantic(evaluate_memory(memory, truth(), task, replay_steps=history))
    assert result["counts"]["subgoal_completion_evaluated"] == 0


def test_initial_visible_observation_can_support_find_without_changing_legacy_recall():
    memory, task = goal_memory("find", instance=None)
    history = [step(1, "look", truth(), truth())]
    history[0].update(observation_before="On the cabinet 1, you see an apple 1.",
                      feedback="You are facing cabinet 1.")
    result = evaluate_memory(memory, truth(), task, observed_targets=[], replay_steps=history)
    assert semantic(result)["counts"]["subgoal_completion_correct"] == 1
    assert result["counts"]["key_recall_denominator"] == 1


def test_unbound_completed_goal_does_not_become_false_action_claim():
    memory, task = goal_memory(target=None, instance=None)
    history = [step(1, "look", truth(), truth())]
    result = semantic(evaluate_memory(memory, truth(), task, replay_steps=history))
    assert result["counts"]["subgoal_binding_correct"] == 0
    assert result["counts"]["subgoal_completion_unevaluated"] == 1


def test_successful_cooling_invalidates_earlier_heat_completion():
    plan = build_plan("put a hot apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    goal = next(g for g in memory["subgoals"] if g["kind"] == "heat")
    goal.update(status="done", object="apple 1", instance="microwave 1")
    initial, hot, cool = truth(), truth(), truth()
    for state in (initial, hot, cool):
        state["held_objects"] = ["apple 1"]
        state["object_locations"]["apple 1"] = ["hand"]
    hot["hot_objects"] = ["apple 1"]
    cool["cool_objects"] = ["apple 1"]
    history = [step(1, "heat apple 1 with microwave 1", initial, hot),
               step(2, "cool apple 1 with fridge 1", hot, cool)]
    result = semantic(evaluate_memory(memory, cool, plan.task_spec, replay_steps=history))
    assert result["counts"]["subgoal_completion_evaluated"] == 1
    assert result["counts"]["subgoal_completion_correct"] == 0
    history.append(step(3, "heat apple 1 with microwave 1", cool, hot))
    result = semantic(evaluate_memory(memory, hot, plan.task_spec, replay_steps=history))
    assert result["counts"]["subgoal_completion_correct"] == 1


def test_retrieving_placed_object_invalidates_place_but_preserves_take_history():
    memory, task = goal_memory("place", instance="cabinet 1")
    take = next(g for g in memory["subgoals"] if g["kind"] == "take")
    take.update(status="done", object="apple 1", instance=None)
    held = truth()
    held["held_objects"] = ["apple 1"]
    held["object_locations"]["apple 1"] = ["hand"]
    history = [step(1, "take apple 1 from cabinet 1", truth(), held),
               step(2, "move apple 1 to cabinet 1", held, truth()),
               step(3, "take apple 1 from cabinet 1", truth(), held)]
    result = semantic(evaluate_memory(memory, held, task, replay_steps=history))
    assert result["counts"]["subgoal_completion_evaluated"] == 2
    assert result["counts"]["subgoal_completion_correct"] == 1
    assert [item["path"] for item in result["errors"] if item["kind"] == "subgoal_completion"] == [
        "/subgoals/2/status"]
    history.append(step(4, "move apple 1 to cabinet 1", held, truth()))
    result = semantic(evaluate_memory(memory, truth(), task, replay_steps=history))
    assert result["counts"]["subgoal_completion_correct"] == 2


@pytest.mark.parametrize("public_text, explicit_targets, evaluated, correct", [
    ({"feedback": "You see a cabinet 1."}, None, 0, 0),
    ({"feedback": "You see an apple 1."}, None, 1, 1),
    ({"observation_before": "You see a cabinet 1.", "feedback": "Nothing happens."}, None, 1, 0),
    ({"feedback": "You see a cabinet 1."}, [], 1, 0),
])
def test_find_negative_evidence_requires_complete_observations(public_text, explicit_targets, evaluated, correct):
    memory, task = goal_memory("find", instance=None)
    history = [step(1, "look", truth(), truth())]
    history[0].update(public_text)
    result = semantic(evaluate_memory(memory, truth(), task, observed_targets=explicit_targets,
                                      replay_steps=history))
    assert result["counts"]["subgoal_completion_evaluated"] == evaluated
    assert result["counts"]["subgoal_completion_correct"] == correct
    assert result["counts"]["subgoal_completion_unevaluated"] == 1 - evaluated


def test_find_discontinuous_public_observation_chain_is_not_negative_evidence():
    memory, task = goal_memory("find", instance=None)
    history = [step(1, "look", truth(), truth()), step(2, "look", truth(), truth())]
    history[0].update(observation_before="You see a cabinet 1.", feedback="You see a cabinet 2.")
    history[1].update(observation_before="You see a cabinet 3.", feedback="You see a cabinet 4.")
    result = semantic(evaluate_memory(memory, truth(), task, replay_steps=history))
    assert result["counts"]["subgoal_completion_unevaluated"] == 1


@pytest.mark.parametrize("container", ["bowl 1", "box 1", "cup 1", "mug 1", "plate 1", "pan 2", "pot 1"])
def test_found_in_movable_container_is_unevaluated_despite_nonempty_outer_location(container):
    memory = empty_memory()
    memory["searched"] = [{"location": container, "step": 3, "observed_inside": True,
                          "opened": None, "found": ["fork 1"], "last_placed_step": None}]
    actual = truth()
    actual["object_locations"].update({"fork 1": ["countertop 2"], container: ["hand"]})
    actual["held_objects"] = [container]
    actual["receptacle_locations"] = {"countertop 2": ["room 1"]}
    result = semantic(evaluate_memory(memory, actual, TaskSpec("pick_and_place_simple", "fork", "cabinet")))
    assert result["counts"]["found_claims"] == 1
    assert result["counts"]["found_evaluated"] == 0
    assert result["counts"]["found_unevaluated"] == 1
    assert not result["errors"]
    assert result["unevaluated"][0]["path"] == "/searched/0/found/0"
    assert "inreceptacleobject" in result["unevaluated"][0]["reason"]


def test_found_nested_projection_gap_remains_unknown_with_legacy_minimal_truth():
    memory = empty_memory()
    memory["searched"] = [{"location": "pan 2", "step": 3, "observed_inside": True,
                          "opened": None, "found": ["fork 1"], "last_placed_step": None}]
    result = semantic(evaluate_memory(memory, truth(), TaskSpec("pick_and_place_simple", "fork", "cabinet")))
    assert result["counts"]["found_unevaluated"] == 1
    assert result["counts"]["found_evaluated"] == 0


def test_second_stage_duplicate_binding_is_counted_before_second_placement():
    plan = build_plan("put two apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    first = next(g for g in memory["subgoals"] if g["id"] == "place1")
    second = next(g for g in memory["subgoals"] if g["id"] == "find2")
    first.update(status="done", object="apple 1", instance="cabinet 1")
    second.update(status="done", object="apple 1")
    result = semantic(evaluate_memory(memory, truth(), plan.task_spec))
    assert any(item["kind"] == "subgoal_binding" and item["path"] == "/subgoals/3"
               for item in result["errors"])
