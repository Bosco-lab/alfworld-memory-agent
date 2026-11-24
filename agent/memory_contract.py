"""Shared C/D memory-v1 contract. No updater, model call or hidden state access."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any

VERSION = "memory-v1"
TASK_OPERATIONS = {
    "pick_and_place_simple": None,
    "look_at_obj_in_light": None,
    "pick_clean_then_place_in_recep": "clean",
    "pick_heat_then_place_in_recep": "heat",
    "pick_cool_then_place_in_recep": "cool",
    "pick_two_obj_and_place": None,
}
STATES = {"clean", "hot", "cool", "on"}
KINDS = {"find", "take", "clean", "heat", "cool", "place", "inspect_light"}
INSTANCE = re.compile(r"[a-z][a-z0-9_]* [1-9][0-9]*")


class MemoryContractError(ValueError):
    pass


def entity_type(instance: str | None) -> str | None:
    """Exact type, never a substring comparison (pen != pencil)."""
    if not isinstance(instance, str) or INSTANCE.fullmatch(instance) is None:
        return None
    return instance.rsplit(" ", 1)[0]


@dataclass(frozen=True)
class TaskSpec:
    """C derives this from the task instruction, never from gamefile metadata."""
    task_type: str
    object_type: str
    receptacle_type: str | None = None
    lamp_type: str | None = None

    def __post_init__(self):
        if self.task_type not in TASK_OPERATIONS:
            raise ValueError(f"Unsupported task type: {self.task_type}")
        for name in ("object_type", "receptacle_type", "lamp_type"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", value)):
                raise ValueError(f"{name} must be an exact lowercase entity type")
        if not self.object_type:
            raise ValueError("object_type is required")
        if self.task_type == "look_at_obj_in_light":
            if self.lamp_type not in {"desklamp", "floorlamp"} or self.receptacle_type is not None:
                raise ValueError("Light task requires lamp_type and no receptacle_type")
        elif not self.receptacle_type or self.lamp_type is not None:
            raise ValueError("Placement task requires receptacle_type and no lamp_type")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def empty_memory(subgoals: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from copy import deepcopy
    return {"schema_version": VERSION, "at": "middle of room", "holding": None,
            "objects": {}, "searched": [], "subgoals": deepcopy(subgoals or []), "failures": []}


def validate_memory(memory: dict[str, Any]) -> None:
    """Validate structure, not factual truth. Unknown values remain unknown.

    False but well-formed memories are allowed: measuring them is part of the
    experiment. This validator must not secretly repair model-written memory.
    Extra fields are allowed for extension, but the core fields are required.
    """
    def require(condition, path, message):
        if not condition:
            raise MemoryContractError(f"{path}: {message}")

    def record(value, keys, path):
        require(isinstance(value, dict), path, "must be an object")
        require(set(keys) <= value.keys(), path, f"required keys: {', '.join(keys)}")

    def step(value, path, nullable=False):
        require((nullable and value is None) or (type(value) is int and value >= 0),
                path, "must be a nonnegative integer" + (" or null" if nullable else ""))

    def instance(value, path, nullable=False, special=()):
        require((nullable and value is None) or (isinstance(value, str) and
                (value in special or entity_type(value) is not None)), path, "invalid entity instance")

    record(memory, ("schema_version", "at", "holding", "objects", "searched", "subgoals", "failures"), "memory")
    require(memory["schema_version"] == VERSION, "schema_version", f"must be {VERSION}")
    instance(memory["at"], "at", True, ("middle of room",))
    instance(memory["holding"], "holding", True)
    require(isinstance(memory["objects"], dict), "objects", "must be an object")
    for name, obj in memory["objects"].items():
        instance(name, "objects key")
        path = f"objects.{name}"
        record(obj, ("location", "states", "last_seen", "source"), path)
        instance(obj["location"], path + ".location", True, ("hand",))
        states = obj["states"]
        require(isinstance(states, list) and all(isinstance(s, str) and s in STATES for s in states),
                path + ".states", "must be a list of clean/hot/cool/on")
        require(len(states) == len(set(states)), path + ".states", "duplicate states")
        require(not ({"hot", "cool"} <= set(states)), path + ".states", "hot and cool are mutually exclusive")
        step(obj["last_seen"], path + ".last_seen")
        require(obj["source"] in ("initial_observation", "feedback"), path + ".source", "invalid source")
    for key in ("searched", "subgoals", "failures"):
        require(isinstance(memory[key], list), key, "must be a list")
    locations = set()
    for index, entry in enumerate(memory["searched"]):
        path = f"searched[{index}]"
        record(entry, ("location", "step", "observed_inside", "opened", "found", "last_placed_step"), path)
        instance(entry["location"], path + ".location")
        require(entry["location"] not in locations, path, "duplicate location")
        locations.add(entry["location"])
        step(entry["step"], path + ".step")
        step(entry["last_placed_step"], path + ".last_placed_step", True)
        require(type(entry["observed_inside"]) is bool, path, "observed_inside must be boolean")
        require(entry["opened"] is None or type(entry["opened"]) is bool, path, "opened must be boolean or null")
        require(isinstance(entry["found"], list), path + ".found", "must be a list")
        for name in entry["found"]:
            instance(name, path + ".found")
        require(len(entry["found"]) == len(set(entry["found"])), path, "duplicate found object")
    ids = set()
    for index, goal in enumerate(memory["subgoals"]):
        path = f"subgoals[{index}]"
        record(goal, ("id", "kind", "name", "status", "object", "instance"), path)
        require(isinstance(goal["id"], str) and bool(goal["id"]) and goal["id"] not in ids, path, "id must be nonempty and unique")
        ids.add(goal["id"])
        require(isinstance(goal["kind"], str) and goal["kind"] in KINDS, path, "invalid kind")
        require(isinstance(goal["name"], str) and bool(goal["name"]), path, "name must be nonempty")
        require(goal["status"] in ("todo", "done"), path, "status must be todo or done")
        instance(goal["object"], path + ".object", True)
        instance(goal["instance"], path + ".instance", True)
    for index, failure in enumerate(memory["failures"]):
        path = f"failures[{index}]"
        record(failure, ("command", "step", "condition"), path)
        require(isinstance(failure["command"], str) and bool(failure["command"]), path, "command must be nonempty")
        require(isinstance(failure["condition"], str), path, "condition must be text")
        step(failure["step"], path + ".step")
