"""C: derive six task plans exclusively from the visible task instruction."""
from agent.memory_contract import TaskSpec, empty_memory, validate_memory
from agent.memory_ports import PlanResult
from agent.prompts import classify_task, make_plan_line

TASK_TYPES = {"place": "pick_and_place_simple", "look": "look_at_obj_in_light",
              "clean": "pick_clean_then_place_in_recep", "heat": "pick_heat_then_place_in_recep",
              "cool": "pick_cool_then_place_in_recep", "two": "pick_two_obj_and_place"}


def build_plan(task: str) -> PlanResult:
    kind, obj, dest = classify_task(task)
    spec = (TaskSpec(TASK_TYPES[kind], obj, lamp_type=dest) if kind == "look"
            else TaskSpec(TASK_TYPES[kind], obj, receptacle_type=dest))
    goals = []
    for cycle in range(1, 3 if kind == "two" else 2):
        operations = ["find", "take"]
        if kind in {"clean", "heat", "cool"}:
            operations.append(kind)
        operations.append("inspect_light" if kind == "look" else "place")
        for operation in operations:
            name = (f"examine {obj} with {dest}" if operation == "inspect_light" else
                    f"place {obj} in/on {dest}" if operation == "place" else f"{operation} {obj}")
            goals.append({"id": f"{operation}{cycle}", "kind": operation,
                          "name": f"Object {cycle}: {name}", "status": "todo", "object": None, "instance": None})
    validate_memory(empty_memory(goals))
    return PlanResult(spec, make_plan_line(task), goals)
