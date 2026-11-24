"""C M5 parser for ALFWorld alfred.twl2 feedback; no facts/command-list input."""
from copy import deepcopy
import json
import re

from agent.env import normalize_command
from agent.memory_contract import TASK_OPERATIONS, entity_type, validate_memory

ENTITY = r"[a-z][a-z0-9_]* [1-9][0-9]*"


def instances(text):
    return list(dict.fromkeys(re.findall(r"\b" + ENTITY + r"\b", text.lower())))


def _obj(m, name, step, source="feedback", location=None):
    if name not in m["objects"]:
        m["objects"][name] = {"location": location, "states": [], "last_seen": step, "source": source}
    item = m["objects"][name]
    item.update(last_seen=step, source=source)
    return item


def _search(m, location, step):
    entry = next((s for s in m["searched"] if s["location"] == location), None)
    if entry is None:
        entry = {"location": location, "step": step, "observed_inside": False,
                 "opened": None, "found": [], "last_placed_step": None}
        m["searched"].append(entry)
    return entry


def _relocate(m, obj, location, step, source="feedback"):
    for entry in m["searched"]:
        if entry["location"] != location and obj in entry["found"]:
            entry["found"].remove(obj)
    _obj(m, obj, step, source)["location"] = location


def _phase(m, plan):
    if plan.task_spec.task_type == "pick_two_obj_and_place":
        first = next(g for g in m["subgoals"] if g["id"] == "place1")
        return 2 if first["status"] == "done" else 1
    return 1


def _mark(m, kind, phase, obj, instance=None):
    goal = next((g for g in m["subgoals"] if g["id"] == f"{kind}{phase}"), None)
    if goal:
        goal.update(status="done", object=obj, instance=instance)


def _seen_target(m, plan, names):
    phase = _phase(m, plan)
    protected = {g["object"] for g in m["subgoals"] if g["kind"] == "place" and g["status"] == "done"}
    for name in names:
        if entity_type(name) == plan.task_spec.object_type and name not in protected:
            _mark(m, "find", phase, name)
            break


def update_subgoals(m, plan, event, obj=None, dest=None):
    spec = plan.task_spec
    if event == "use" and entity_type(obj) == spec.lamp_type and entity_type(m["holding"]) == spec.object_type:
        if "on" in m["objects"].get(obj, {}).get("states", []):
            _mark(m, "inspect_light", 1, m["holding"], obj)
        return
    if entity_type(obj) != spec.object_type:
        return
    if event == "take":
        for g in m["subgoals"]:
            if g["kind"] == "place" and g["object"] == obj and g["status"] == "done":
                g["status"] = "todo"
    phase = _phase(m, plan)
    if event == "take":
        _mark(m, "find", phase, obj)
        _mark(m, "take", phase, obj)
    if event in {"clean", "heat", "cool"}:
        if event == TASK_OPERATIONS[spec.task_type]:
            _mark(m, event, phase, obj, dest)
        opposite = {"heat": "cool", "cool": "heat"}.get(event)
        for goal in m["subgoals"]:
            if goal["kind"] == opposite and goal["object"] == obj:
                goal["status"] = "todo"
    if event == "move" and entity_type(dest) == spec.receptacle_type:
        required = {"clean": "clean", "heat": "hot", "cool": "cool"}.get(TASK_OPERATIONS[spec.task_type])
        if required and required not in m["objects"][obj]["states"]:
            return
        if spec.task_type == "pick_two_obj_and_place":
            first = next(g for g in m["subgoals"] if g["id"] == "place1")
            if phase == 2 and (dest != first["instance"] or obj == first["object"]):
                return
        _mark(m, "place", phase, obj, dest)
        if spec.task_type == "pick_two_obj_and_place" and phase == 1:
            next(g for g in m["subgoals"] if g["id"] == "place2")["instance"] = dest


def apply_feedback(memory, *, plan, command, feedback, step, initial=False):
    """Return (copy, diagnostic); unrecognized feedback never fabricates effects.

    Successful action effects are recognized from feedback text, not inferred
    merely from the command. Multiple reachable drawers are not contents.
    """
    m = deepcopy(memory)
    source = "initial_observation" if initial else "feedback"
    text = feedback.strip().lower()
    if initial:
        text = text.split("your task is to:", 1)[0]
    text = re.sub(r"-=.*?=-", "", text).strip()
    events = []
    if text.startswith("available commands:"):
        return m, {"recognized": True, "events": ["help_no_effect"]}
    if "nothing happens" in text or re.search(r"you (?:can't|cannot|don't see any switch)", text):
        m["failures"].append({"command": normalize_command(command), "step": step,
                              "condition": json.dumps({"at": m["at"], "holding": m["holding"],
                                                       "feedback": feedback}, ensure_ascii=False)})
        return m, {"recognized": True, "events": ["failure"]}
    if "you are in the middle of a room" in text:
        m["at"] = "middle of room"
        events.append("initial_room")
    facing = re.search(r"you are facing the (.*?)\. next to it, you see (.*?)\.", text)
    if facing:
        places = instances(facing[1])
        if places and m["at"] not in places:
            m["at"] = places[0]
        # Floor objects have an observed but unrepresentable physical location.
        for obj in instances(facing[2]):
            _obj(m, obj, step, source)
        _seen_target(m, plan, instances(facing[2]))
        events.append("look")
    arrive = re.search(rf"you arrive at ({ENTITY})\.", text)
    if arrive:
        m["at"] = arrive[1]
        _search(m, arrive[1], step)
        events.append("arrive")
    for opened, pattern in [(True, rf"you open the ({ENTITY})\."), (False, rf"you close the ({ENTITY})\.")]:
        match = re.search(pattern, text)
        if match:
            _search(m, match[1], step)["opened"] = opened
            events.append("open" if opened else "close")
    for match in re.finditer(rf"the ({ENTITY}) is closed\.", text):
        _search(m, match[1], step)["opened"] = False
        events.append("closed_receptacle")
    patterns = [rf"the ({ENTITY}) is open\. in it, you see (.*?)\.",
                rf"on the ({ENTITY}), you see (.*?)\.",
                rf"this is a normal ({ENTITY})\. in it, you see (.*?)\."]
    for index, pattern in enumerate(patterns):
        for match in re.finditer(pattern, text):
            loc, found = match[1], instances(match[2])
            entry = _search(m, loc, step)
            entry.update(step=step, observed_inside=True, found=found)
            if index == 0:
                entry["opened"] = True
            for obj, item in m["objects"].items():
                if item["location"] == loc and obj not in found:
                    item["location"] = None
            for obj in found:
                _relocate(m, obj, loc, step, source)
            _seen_target(m, plan, found)
            events.append("contents")
    take = re.search(rf"you pick up the ({ENTITY})(?: from the ({ENTITY}))?\.", text)
    if take:
        obj = take[1]
        _relocate(m, obj, "hand", step, source)
        m["holding"] = obj
        update_subgoals(m, plan, "take", obj)
        events.append("take")
    move = re.search(rf"you (?:move|put) the ({ENTITY}) (?:to|in) the ({ENTITY})\.", text)
    if move:
        obj, dest = move[1], move[2]
        _relocate(m, obj, dest, step, source)
        m["holding"] = None
        entry = _search(m, dest, step)
        if obj not in entry["found"]:
            entry["found"].append(obj)
        entry["last_placed_step"] = step
        update_subgoals(m, plan, "move", obj, dest)
        events.append("move")
    process = re.search(rf"you (clean|heat|cool) the ({ENTITY}) using the ({ENTITY})\.", text)
    if process:
        operation, obj, dest = process.groups()
        item = _obj(m, obj, step, source)
        state = {"clean": "clean", "heat": "hot", "cool": "cool"}[operation]
        opposite = {"hot": "cool", "cool": "hot"}.get(state)
        item["states"] = sorted((set(item["states"]) - {opposite}) | {state})
        update_subgoals(m, plan, operation, obj, dest)
        events.append(operation)
    sliced = re.search(rf"you sliced the ({ENTITY}) with the ({ENTITY})\.", text)
    if sliced:
        _obj(m, sliced[1], step, source)
        events.append("slice")  # sliced is not a memory-v1 tracked state
    toggle = re.search(rf"(?:you turn (on|off) the ({ENTITY})|this ({ENTITY}) is (on|off))\.", text)
    if toggle:
        mode, obj = (toggle[1], toggle[2]) if toggle[1] else (toggle[4], toggle[3])
        item = _obj(m, obj, step, source)
        item["states"] = sorted((set(item["states"]) - {"on"}) | ({"on"} if mode == "on" else set()))
        update_subgoals(m, plan, "use", obj)
        events.append("toggle")
    inventory = re.search(r"you are carrying: (.*?)\.", text)
    if inventory or "you are not carrying anything." in text:
        held = instances(inventory[1]) if inventory else []
        if len(held) <= 1:
            m["holding"] = held[0] if held else None
            for obj, item in m["objects"].items():
                if item["location"] == "hand" and obj not in held:
                    item["location"] = None
            for obj in held:
                _relocate(m, obj, "hand", step, source)
            events.append("inventory")
    examine = re.search(rf"this is a (.*?)({ENTITY})\.", text)
    if examine:
        words, obj = examine.groups()
        states = {s for s in ("clean", "hot", "cool") if s in words.split()}
        if "cold" in words.split():
            states.add("cool")
        item = _obj(m, obj, step, source)
        # The receptacle-object "normal" template takes precedence over all
        # state templates, so normal is NOT evidence of dirty/room temperature.
        if "normal" not in words.split():
            item["states"] = sorted((set(item["states"]) - {"clean", "hot", "cool"}) | states)
        events.append("examine")
    ordinary = re.search(rf"there's nothing special about ({ENTITY})\.", text)
    if ordinary:
        item = _obj(m, ordinary[1], step, source)
        item["states"] = []
        events.append("examine")
    if "you won!" in text:
        events.append("terminal")  # no unobserved action effects inferred
    validate_memory(m)
    return m, {"recognized": bool(events), "events": events,
               "unrecognized_feedback": None if events else feedback}
