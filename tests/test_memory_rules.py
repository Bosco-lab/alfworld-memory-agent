from copy import deepcopy
import json
from pathlib import Path
import unittest

from agent.memory_contract import MemoryContractError, TaskSpec, empty_memory, validate_memory
from agent.verifier import (choose_fallback, detect_inconsistency, memory_signature,
                            record_transition, score_action, select_action)


def goal(kind, *, status="todo", obj=None, instance=None, identifier="g1"):
    return {"id": identifier, "kind": kind, "name": f"{kind} target", "status": status,
            "object": obj, "instance": instance}


def object_entry(location="hand", states=()):
    return {"location": location, "states": list(states), "last_seen": 1, "source": "feedback"}


def search_entry(location="cabinet 1", *, found=(), observed=True, opened=True, step=2, placed=None):
    return {"location": location, "step": step, "observed_inside": observed,
            "opened": opened, "found": list(found), "last_placed_step": placed}


def clean_memory():
    memory = empty_memory([goal("clean"), goal("place", identifier="g2")])
    memory["at"] = "countertop 1"
    memory["holding"] = "mug 1"
    memory["objects"]["mug 1"] = object_entry()
    return memory


def two_memory():
    memory = empty_memory([
        goal("place", status="done", obj="toiletpaper 1", instance="cabinet 1", identifier="place1"),
        goal("place", instance="cabinet 1", identifier="place2"),
    ])
    memory["objects"]["toiletpaper 1"] = object_entry("cabinet 1")
    return memory


PLAIN = TaskSpec("pick_and_place_simple", "mug", "diningtable")
CLEAN = TaskSpec("pick_clean_then_place_in_recep", "mug", "diningtable")
TWO = TaskSpec("pick_two_obj_and_place", "toiletpaper", "cabinet")


class TestMemoryContract(unittest.TestCase):
    def test_versioned_examples_validate(self):
        examples = Path(__file__).resolve().parent.parent / "examples/memory"
        paths = list(examples.glob("*.json"))
        self.assertGreaterEqual(len(paths), 3)
        for path in paths:
            with self.subTest(path=path.name):
                fixture = json.loads(path.read_text())
                TaskSpec(**fixture["task"])
                validate_memory(fixture["memory"])

    def test_old_draft_requires_explicit_migration(self):
        memory = empty_memory()
        del memory["schema_version"]
        with self.assertRaises(MemoryContractError):
            validate_memory(memory)

    def test_temporal_and_semantic_field_types(self):
        mutations = [
            lambda m: m.update(holding="mug"),
            lambda m: m["objects"]["mug 1"].update(last_seen=True),
            lambda m: m["objects"]["mug 1"].update(states=["hot", "cool"]),
            lambda m: m["subgoals"][0].update(kind="free form text"),
            lambda m: m.update(searched=[search_entry(), search_entry()]),
        ]
        for mutate in mutations:
            memory = clean_memory()
            mutate(memory)
            with self.assertRaises(MemoryContractError):
                validate_memory(memory)

    def test_false_but_well_formed_belief_is_not_repaired(self):
        memory = clean_memory()
        memory["objects"]["mug 1"]["location"] = "cabinet 3"
        before = deepcopy(memory)
        validate_memory(memory)
        self.assertEqual(memory, before)

    def test_task_requires_exact_types(self):
        with self.assertRaises(ValueError):
            TaskSpec("pick_and_place_simple", "mug 1", "diningtable")
        with self.assertRaises(ValueError):
            TaskSpec("look_at_obj_in_light", "mug", "desk")


class TestMemoryRules(unittest.TestCase):
    def rules(self, command, task=PLAIN, memory=None, **kwargs):
        return score_action(command, task, memory or empty_memory(), **kwargs)["rules"]

    def test_R1_exact_type_and_destination(self):
        task = TaskSpec("pick_and_place_simple", "pen", "desk")
        self.assertEqual(self.rules("take pencil 1 from desk 1", task), ["R1"])
        self.assertEqual(self.rules("take pen 1 from desk 1", task), [])
        self.assertEqual(self.rules("move pen 1 to shelf 1", task), ["R1"])
        self.assertEqual(self.rules("move pen 1 to desk 2", task), [])

    def test_R1_two_objects_same_instance_and_protect_first(self):
        memory = two_memory()
        self.assertEqual(self.rules("move toiletpaper 2 to cabinet 2", TWO, memory), ["R1"])
        self.assertEqual(self.rules("move toiletpaper 2 to cabinet 1", TWO, memory), [])
        self.assertEqual(self.rules("take toiletpaper 1 from cabinet 1", TWO, memory), ["R1"])
        self.assertEqual(self.rules("take toiletpaper 2 from cabinet 1", TWO, memory), [])

    def test_R1_todo_or_wrong_entity_instance_does_not_bind(self):
        memory = two_memory()
        memory["subgoals"][0]["status"] = "todo"
        self.assertEqual(self.rules("move toiletpaper 2 to cabinet 2", TWO, memory), [])
        memory["subgoals"][0].update(status="done", instance="toiletpaper 1")
        self.assertEqual(self.rules("move toiletpaper 2 to cabinet 1", TWO, memory), [])

    def test_R2_seen_empty_and_no_later_change(self):
        memory = empty_memory()
        memory["searched"] = [search_entry()]
        self.assertEqual(self.rules("go to cabinet 1", memory=memory), ["R2"])

    def test_R2_exceptions_are_not_penalized(self):
        mutations = [
            lambda m: m["searched"][0].update(observed_inside=False, opened=False),
            lambda m: m["searched"][0].update(found=["mug 1"]),
            lambda m: m["searched"][0].update(last_placed_step=3),
            lambda m: m["objects"].update({"mug 1": object_entry("cabinet 1")}),
            lambda m: m.update(holding="mug 1"),
        ]
        for mutate in mutations:
            memory = empty_memory()
            memory["searched"] = [search_entry()]
            mutate(memory)
            self.assertEqual(self.rules("go to cabinet 1", memory=memory), [])

    def test_R3_each_operation_and_unknown_state(self):
        for verb, state in (("clean", "clean"), ("heat", "hot"), ("cool", "cool")):
            memory = clean_memory()
            memory["objects"]["mug 1"]["states"] = [state]
            self.assertEqual(self.rules(f"{verb} mug 1 with sinkbasin 1", CLEAN, memory), ["R3"])
            memory["objects"]["mug 1"]["states"] = []
            self.assertEqual(self.rules(f"{verb} mug 1 with sinkbasin 1", CLEAN, memory), [])

    def test_R4_immediate_repeat_and_inspection(self):
        memory = empty_memory()
        h = [record_transition("look", memory, memory, 1)]
        self.assertEqual(self.rules("look", history=h), ["R4"])
        self.assertEqual(self.rules("examine cabinet 1", history=h), ["R4"])

    def test_R4_no_progress_cycle_and_real_intervening_progress(self):
        before = empty_memory()
        h = [record_transition("go to cabinet 1", before, before, 1),
             record_transition("go to cabinet 2", before, before, 2)]
        self.assertEqual(self.rules("go to cabinet 1", history=h), ["R4"])
        changed = deepcopy(before)
        changed["holding"] = "mug 1"
        h = [record_transition("go to cabinet 1", before, changed, 1),
             record_transition("go to cabinet 2", changed, before, 2)]
        self.assertEqual(self.rules("go to cabinet 1", history=h), [])

    def test_R4_timestamps_do_not_fake_progress_and_history_is_bounded(self):
        memory = clean_memory()
        newer = deepcopy(memory)
        newer["objects"]["mug 1"]["last_seen"] = 99
        self.assertEqual(memory_signature(memory), memory_signature(newer))
        h = [record_transition(f"go to cabinet {i}", memory, memory, i) for i in range(1, 7)]
        self.assertEqual(self.rules("go to cabinet 1", CLEAN, memory, history=h), [])

    def test_R5_search_phase_is_allowed(self):
        memory = clean_memory()
        memory["holding"] = None
        self.assertEqual(self.rules("go to diningtable 1", CLEAN, memory), [])

    def test_R5_pending_processing_and_done_exceptions(self):
        memory = clean_memory()
        self.assertEqual(self.rules("go to diningtable 1", CLEAN, memory), ["R5"])
        self.assertEqual(self.rules("move mug 1 to diningtable 1", CLEAN, memory), ["R5"])
        self.assertEqual(self.rules("go to sinkbasin 1", CLEAN, memory), [])
        memory["objects"]["mug 1"]["states"] = ["clean"]
        self.assertEqual(self.rules("go to diningtable 1", CLEAN, memory), [])
        memory["objects"]["mug 1"]["states"] = []
        memory["subgoals"][0]["status"] = "done"
        self.assertEqual(self.rules("go to diningtable 1", CLEAN, memory), [])

    def test_R5_required_appliance_equals_final_receptacle(self):
        task = TaskSpec("pick_cool_then_place_in_recep", "mug", "fridge")
        memory = clean_memory()
        memory["subgoals"][0]["kind"] = "cool"
        self.assertEqual(self.rules("go to fridge 1", task, memory), [])
        self.assertEqual(self.rules("move mug 1 to fridge 1", task, memory), ["R5"])

    def test_opposite_temperature_overrides_stale_completion(self):
        task = TaskSpec("pick_heat_then_place_in_recep", "mug", "diningtable")
        memory = clean_memory()
        memory["subgoals"][0].update(kind="heat", status="done")
        memory["objects"]["mug 1"]["states"] = ["cool"]
        self.assertEqual(self.rules("go to diningtable 1", task, memory), ["R5"])

    def test_rules_add_once_each_and_visibility_is_not_assumed(self):
        memory = empty_memory()
        memory["searched"] = [search_entry()]
        history = [record_transition("go to cabinet 1", memory, memory, 1)]
        result = score_action("go to cabinet 1", PLAIN, memory, history=history, visible_paths=set())
        self.assertEqual(result["rules"], ["R2", "R4"])
        self.assertEqual(result["penalty"], 2)
        self.assertTrue(all(p["in_view"] is False for p in result["penalties"]))
        result = score_action("go to cabinet 1", PLAIN, memory)
        self.assertIsNone(result["penalties"][0]["in_view"])


class TestSelectionAndFallback(unittest.TestCase):
    def test_ranking_and_filter_only_ablation(self):
        memory = clean_memory()
        candidates = ["go to diningtable 1", "go to sinkbasin 1"]
        selected = select_action(candidates, candidates, CLEAN, memory)
        self.assertEqual(selected["command"], candidates[1])
        self.assertTrue(selected["changed_from_first"])
        ablation = select_action(candidates, candidates, CLEAN, memory, enabled_rules=())
        self.assertEqual(ablation["command"], candidates[0])
        self.assertEqual(select_action(candidates[:1], candidates, CLEAN, memory)["command"], candidates[0])

    def test_equal_penalty_uses_model_order(self):
        commands = ["go to cabinet 2", "go to cabinet 1"]
        result = select_action(commands, commands, PLAIN, empty_memory())
        self.assertEqual(result["command"], commands[0])

    def test_bad_binding_is_reported_without_false_destination_penalty(self):
        memory = two_memory()
        memory["subgoals"][0]["instance"] = "toiletpaper 1"
        result = select_action(["move toiletpaper 2 to cabinet 1"],
                               ["move toiletpaper 2 to cabinet 1"], TWO, memory)
        self.assertEqual(result["scored_candidates"][0]["penalty"], 0)
        self.assertEqual(result["memory_warnings"][0]["reason"], "destination_type_mismatch")

    def test_visibility_input_is_explicit_and_iterators_are_stable(self):
        memory = clean_memory()
        with self.assertRaises(ValueError):
            score_action("go to diningtable 1", CLEAN, memory, visible_paths="/memory")
        result = score_action("go to diningtable 1", CLEAN, memory,
                              enabled_rules=iter(["R5"]), visible_paths=iter(["/memory"]))
        self.assertEqual(result["rules"], ["R5"])
        self.assertTrue(result["penalties"][0]["in_view"])

    def test_retry_is_bounded_and_does_not_call_model(self):
        allowed = ["take mug 1 from desk 1", "look"]
        first = select_action(["fly"], allowed, PLAIN, empty_memory())
        self.assertEqual(first["status"], "needs_regeneration")
        self.assertIsNone(first["command"])
        second = select_action(["fly"], allowed, PLAIN, empty_memory(), regeneration_attempt=1)
        self.assertEqual(second["status"], "fallback")
        self.assertEqual(second["fallback_rule"], "F0")
        self.assertIn(second["command"], allowed)
        with self.assertRaises(ValueError):
            select_action(["fly"], allowed, PLAIN, empty_memory(), regeneration_attempt=2)

    def test_format_errors_and_empty_environment_are_separate(self):
        self.assertEqual(select_action([{}], ["look"], PLAIN, empty_memory())["status"], "format_error")
        self.assertEqual(select_action(["look"], [], PLAIN, empty_memory())["status"], "no_admissible_commands")

    def test_F0_process_and_place_only_when_ready(self):
        memory = clean_memory()
        allowed = ["move mug 1 to diningtable 1", "clean mug 1 with sinkbasin 1", "look"]
        self.assertEqual(choose_fallback(CLEAN, memory, allowed)["command"], allowed[1])
        memory["objects"]["mug 1"]["states"] = ["clean"]
        self.assertEqual(choose_fallback(CLEAN, memory, allowed)["command"], allowed[0])

    def test_F0_never_takes_back_first_placed_object(self):
        memory = two_memory()
        allowed = ["take toiletpaper 1 from cabinet 1", "take toiletpaper 2 from cabinet 2", "look"]
        self.assertEqual(choose_fallback(TWO, memory, allowed)["command"], allowed[1])

    def test_F0_light_task_use(self):
        task = TaskSpec("look_at_obj_in_light", "mug", lamp_type="desklamp")
        memory = clean_memory()
        self.assertEqual(choose_fallback(task, memory, ["use desklamp 1"])["fallback_rule"], "F0")

    def test_F1_required_appliance_and_known_lamp_location(self):
        result = choose_fallback(CLEAN, clean_memory(), ["go to diningtable 1", "go to sinkbasin 1"])
        self.assertEqual((result["fallback_rule"], result["command"]), ("F1", "go to sinkbasin 1"))
        task = TaskSpec("look_at_obj_in_light", "mug", lamp_type="desklamp")
        memory = clean_memory()
        memory["objects"]["desklamp 1"] = object_entry("desk 1")
        result = choose_fallback(task, memory, ["go to shelf 1", "go to desk 1"])
        self.assertEqual((result["fallback_rule"], result["command"]), ("F1", "go to desk 1"))

    def test_F2_known_target_can_reopen_previously_searched_container(self):
        memory = empty_memory()
        memory["objects"]["mug 1"] = object_entry("cabinet 1")
        memory["searched"] = [search_entry(opened=False, found=["mug 1"])]
        result = choose_fallback(PLAIN, memory, ["open cabinet 1", "look"])
        self.assertEqual((result["fallback_rule"], result["command"]), ("F2", "open cabinet 1"))

    def test_F3_colocated_container_does_not_require_at_name_match(self):
        memory = empty_memory()
        memory["at"] = "drawer 2"
        result = choose_fallback(PLAIN, memory, ["open drawer 3", "go to desk 1"])
        self.assertEqual((result["fallback_rule"], result["command"]), ("F3", "open drawer 3"))

    def test_F4_initial_observation_order(self):
        result = choose_fallback(PLAIN, empty_memory(), ["go to cabinet 1", "go to cabinet 2"],
                                 initial_receptacles=["cabinet 2", "cabinet 1"])
        self.assertEqual((result["fallback_rule"], result["command"]), ("F4", "go to cabinet 2"))

    def test_fallback_rejects_raw_observation_as_order_list(self):
        with self.assertRaises(ValueError):
            choose_fallback(PLAIN, empty_memory(), ["look"], initial_receptacles="cabinet 1")

    def test_F5_recent_navigation_then_look_and_no_invention(self):
        memory = empty_memory()
        memory["searched"] = [search_entry("cabinet 1"), search_entry("cabinet 2")]
        history = [record_transition("go to cabinet 1", memory, memory, 1)]
        allowed = ["go to cabinet 1", "go to cabinet 2", "look"]
        result = choose_fallback(PLAIN, memory, allowed, history=history)
        self.assertEqual((result["fallback_rule"], result["command"]), ("F5", "go to cabinet 2"))
        history.append(record_transition("go to cabinet 2", memory, memory, 2))
        self.assertEqual(choose_fallback(PLAIN, memory, allowed, history=history)["command"], "look")
        self.assertIsNone(choose_fallback(PLAIN, memory, ["inventory"])["command"])

    def test_inputs_are_not_mutated_and_result_serializes(self):
        memory = clean_memory()
        before = deepcopy(memory)
        result = select_action(["go to diningtable 1"], ["go to diningtable 1"], CLEAN, memory)
        self.assertEqual(before, memory)
        self.assertEqual(result, json.loads(json.dumps(result)))

    def test_inconsistencies_are_indicators_not_hard_vetoes(self):
        memory = empty_memory()
        memory["at"] = "cabinet 1"
        memory["searched"] = [search_entry(opened=False)]
        allowed = ["clean mug 1 with sinkbasin 1", "close cabinet 1", "look"]
        self.assertEqual(detect_inconsistency(memory, allowed), {"holding": True, "location": True, "open": True})
        selected = select_action(allowed[:1], allowed, CLEAN, memory)
        self.assertEqual(selected["command"], allowed[0])
        self.assertIsNone(detect_inconsistency(empty_memory(), ["look"])["location"])


if __name__ == "__main__":
    unittest.main()
