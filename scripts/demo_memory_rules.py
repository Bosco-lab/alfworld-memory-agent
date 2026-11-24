"""Generate C/D contract examples and auditable synthetic rule demonstrations."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.memory_contract import TaskSpec, empty_memory, validate_memory
from agent.verifier import record_transition, score_action, select_action


def subgoal(identifier, kind, name, status="todo", obj=None, instance=None):
    return {"id": identifier, "kind": kind, "name": name, "status": status,
            "object": obj, "instance": instance}


def examples():
    clean = empty_memory([
        subgoal("find1", "find", "find a mug", "done", "mug 1"),
        subgoal("take1", "take", "take the mug", "done", "mug 1"),
        subgoal("clean1", "clean", "clean the mug", obj="mug 1"),
        subgoal("place1", "place", "put it on a diningtable", obj="mug 1"),
    ])
    clean.update(at="countertop 1", holding="mug 1")
    clean["objects"]["mug 1"] = {"location": "hand", "states": [], "last_seen": 4, "source": "feedback"}
    clean["searched"] = [{"location": "countertop 1", "step": 3, "observed_inside": True,
                           "opened": None, "found": [], "last_placed_step": None}]
    two = empty_memory([
        subgoal("find1", "find", "find the first toiletpaper", "done", "toiletpaper 1"),
        subgoal("place1", "place", "put the first toiletpaper in a cabinet", "done", "toiletpaper 1", "cabinet 1"),
        subgoal("find2", "find", "find the second toiletpaper"),
        subgoal("place2", "place", "put the second toiletpaper in the same cabinet", instance="cabinet 1"),
    ])
    two["at"] = "cabinet 1"
    two["objects"]["toiletpaper 1"] = {"location": "cabinet 1", "states": [], "last_seen": 8, "source": "feedback"}
    two["searched"] = [{"location": "cabinet 1", "step": 7, "observed_inside": True,
                         "opened": True, "found": ["toiletpaper 1"], "last_placed_step": 8}]
    search = empty_memory([subgoal("find1", "find", "find a mug"),
                           subgoal("place1", "place", "put it on a diningtable")])
    search["at"] = "cabinet 2"
    search["searched"] = [{"location": "cabinet 1", "step": 2, "observed_inside": True,
                            "opened": True, "found": ["knife 1"], "last_placed_step": 5}]
    return {
        "clean_before_processing.json": {"source": "synthetic_fixture",
            "task": TaskSpec("pick_clean_then_place_in_recep", "mug", "diningtable").to_dict(), "memory": clean},
        "two_objects_after_first_place.json": {"source": "synthetic_fixture",
            "task": TaskSpec("pick_two_obj_and_place", "toiletpaper", "cabinet").to_dict(), "memory": two},
        "search_after_new_placement.json": {"source": "synthetic_fixture",
            "task": TaskSpec("pick_and_place_simple", "mug", "diningtable").to_dict(), "memory": search},
    }


def demonstrations(fixtures):
    clean = fixtures["clean_before_processing.json"]
    task = TaskSpec(**clean["task"])
    memory = deepcopy(clean["memory"])
    demos = []
    def record(name, command, current, *, history=()):
        demos.append({"case": name, "source": "synthetic_fixture", "memory": deepcopy(current),
                      "score": score_action(command, task, current, history=history)})
    record("R1_unrelated_object", "take knife 1 from countertop 1", memory)
    target_free = deepcopy(memory)
    target_free["holding"] = None
    target_free["objects"] = {}
    record("R2_repeat_search", "go to countertop 1", target_free)
    processed = deepcopy(memory)
    processed["objects"]["mug 1"]["states"] = ["clean"]
    record("R3_already_clean", "clean mug 1 with sinkbasin 1", processed)
    record("R4_repeat_look", "look", memory, history=[record_transition("look", memory, memory, 5)])
    record("R5_place_too_early", "move mug 1 to diningtable 1", memory)
    candidates = ["go to diningtable 1", "go to sinkbasin 1"]
    demos.append({"case": "memory_changes_selection", "source": "synthetic_fixture",
                  "decision": select_action(candidates, candidates, task, memory)})
    allowed = ["clean mug 1 with sinkbasin 1", "look"]
    for attempt in (0, 1):
        demos.append({"case": f"no_valid_candidate_attempt_{attempt}", "source": "synthetic_fixture",
                      "decision": select_action(["fly"], allowed, task, memory, regeneration_attempt=attempt)})
    return demos


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-examples", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "logs/d_dev/memory_rules_demo.json")
    args = parser.parse_args()
    fixtures = examples()
    for name, fixture in fixtures.items():
        validate_memory(fixture["memory"])
        if args.write_examples:
            path = ROOT / "examples/memory" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
    demos = demonstrations(fixtures)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(demos, indent=2) + "\n", encoding="utf-8")
    for demo in demos:
        result = demo.get("score", demo.get("decision"))
        print(demo["case"], '=>', result.get("rules", result.get("status")), result.get("command"))
    print(f"Demo saved: {args.output}")
    print("No API calls. Examples are synthetic, not experimental results.")


if __name__ == "__main__":
    main()
