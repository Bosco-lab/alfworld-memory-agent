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


def _clear_wrong_type_bindings(m, plan):
    """仅撤销公开任务已能否定的目标绑定，保留独立的物体事实与合法进度。"""
    cleared = set()
    for goal in m["subgoals"]:
        if goal["object"] is not None and entity_type(goal["object"]) != plan.task_spec.object_type:
            goal.update(status="todo", object=None, instance=None)
            cleared.add(goal["id"])
    return cleared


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
    # A successful take binds this phase until a later take changes the target.
    if any(g["id"] == f"take{phase}" and g["status"] == "done" for g in m["subgoals"]):
        return
    protected = {g["object"] for g in m["subgoals"] if g["kind"] == "place" and g["status"] == "done"}
    for name in names:
        if entity_type(name) == plan.task_spec.object_type and name not in protected:
            _mark(m, "find", phase, name)
            break


def update_subgoals(m, plan, event, obj=None, dest=None, *, cleared_bindings=()):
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
    operation = TASK_OPERATIONS[spec.task_type]
    if event == "take":
        _mark(m, "find", phase, obj)
        _mark(m, "take", phase, obj)
        if operation is not None:
            for goal in m["subgoals"]:
                if goal["id"] == f"{operation}{phase}" and (
                        goal["object"] not in (None, obj) or goal["id"] in cleared_bindings):
                    # 成功拿取可绑定本次已清理的加工目标，但不能证明加工完成。
                    goal.update(status="todo", object=obj, instance=None)
    if event in {"clean", "heat", "cool"}:
        if event == operation:
            _mark(m, event, phase, obj, dest)
        opposite = {"heat": "cool", "cool": "heat"}.get(event)
        for goal in m["subgoals"]:
            if goal["kind"] == opposite and goal["object"] == obj:
                goal["status"] = "todo"
    if event == "move" and entity_type(dest) == spec.receptacle_type:
        required = {"clean": "clean", "heat": "hot", "cool": "cool"}.get(operation)
        if required and required not in m["objects"][obj]["states"]:
            return
        if spec.task_type == "pick_two_obj_and_place":
            first = next(g for g in m["subgoals"] if g["id"] == "place1")
            if phase == 2 and (dest != first["instance"] or obj == first["object"]):
                return
        _mark(m, "place", phase, obj, dest)
        if spec.task_type == "pick_two_obj_and_place" and phase == 1:
            next(g for g in m["subgoals"] if g["id"] == "place2")["instance"] = dest


def _cover_match(spans, match, *, list_groups=(), state_group=None):
    """只标记已理解的文本；宽泛模板中的未知列表或状态词保留为残文。"""
    if match is None:
        return
    unknown = []
    item = rf"(?:(?:a|an|the)\s+)?{ENTITY}"
    entity_list = rf"(?:nothing|\[\s*\]|{item}(?:(?:,\s*(?:and\s+)?|\s+and\s+){item})*)"
    for group in list_groups:
        if re.fullmatch(entity_list, match[group].strip()) is None:
            unknown.append(match.span(group))
    if state_group is not None:
        words = match[state_group].split()
        if not set(words) <= {"normal", "hot", "cool", "cold", "clean", "sliced", "and"}:
            unknown.append(match.span(state_group))
    cursor = match.start()
    for start, end in sorted(unknown):
        spans.append((cursor, start))
        cursor = end
    spans.append((cursor, match.end()))


def _feedback_coverage(text, spans, events):
    """返回只读的覆盖诊断；重叠匹配按区间合并，不增加事件或记忆事实。"""
    spans = list(spans)
    decoration_patterns = [
        r"\b(?:pickupobjectfromreceptacleobject|pickupemptyreceptacleobject|"
        r"pickupfullreceptacleobject|putobjectinreceptacleobject|"
        r"putemptyreceptacleobjectinreceptacle|putfullreceptacleobjectinreceptacle):",
        r"\*+\s*(?:the end|you won!?|you lost!?)\s*\*+",
        r"\byou (?:won|lost)!",
        r"\byour task is to:[^\n.!?]*(?:[.!?]|\n|$)",
    ]
    for pattern in decoration_patterns:
        spans.extend(match.span() for match in re.finditer(pattern, text))
    fragments = []
    cursor = 0
    for start, end in sorted(spans) + [(len(text), len(text))]:
        if start > cursor:
            for fragment in re.split(r"(?<=[.!?])\s+|\n+", text[cursor:start]):
                fragment = re.sub(r"\s+", " ", fragment).strip()
                if re.search(r"\w", fragment):
                    fragments.append(fragment)
        cursor = max(cursor, end)
    return {
        "version": "feedback-coverage-v1",
        "status": "full" if not fragments else "partial" if events else "unrecognized",
        "unrecognized_fragments": fragments,
    }


def apply_feedback(memory, *, plan, command, feedback, step, initial=False):
    """Return (copy, diagnostic); unrecognized feedback never fabricates effects.

    Successful action effects are recognized from feedback text, not inferred
    merely from the command. Multiple reachable drawers are not contents.
    非初始化更新会先撤销与公开任务类型冲突的目标绑定；这不表示当前动作成功。
    """
    m = deepcopy(memory)
    # 只用于M5后续更新，且先于阶段选择及failure/help等提前返回。
    # M4共享的initial=True初始化不进入恢复；M4.update不调用本解析器。
    cleared_bindings = _clear_wrong_type_bindings(m, plan) if not initial else set()
    source = "initial_observation" if initial else "feedback"
    text = feedback.strip().lower()
    task_separator = task_suffix = ""
    if initial:
        text, task_separator, task_suffix = text.partition("your task is to:")
    text = re.sub(r"-=.*?=-", "", text).strip()
    # 事实解析仍停在初始任务说明之前；诊断单独保留尾部，避免遮蔽未知句子。
    coverage_text = text + ("\n" + task_separator + task_suffix if task_separator else "")
    events = []
    covered_spans = []
    if text.startswith("available commands:"):
        help_pattern = (
            r"(?m)^[ \t]*(?:available commands:|"
            r"(?:look|inventory|go to \(receptacle\)|open \(receptacle\)|"
            r"close \(receptacle\)|take \(object\) from \(receptacle\)|"
            r"move \(object\) to \(receptacle\)|examine \(something\)|"
            r"use \(object\)|(?:heat|clean|cool) \(object\) with \(receptacle\)|"
            r"slice \(object\) with \(object\)):[^\n]*)"
        )
        covered_spans.extend(match.span() for match in re.finditer(help_pattern, text))
        return m, {"recognized": True, "events": ["help_no_effect"],
                   "coverage": _feedback_coverage(coverage_text, covered_spans, ["help_no_effect"])}
    if "nothing happens" in text or re.search(r"you (?:can't|cannot|don't see any switch)", text):
        m["failures"].append({"command": normalize_command(command), "step": step,
                              "condition": json.dumps({"at": m["at"], "holding": m["holding"],
                                                       "feedback": feedback}, ensure_ascii=False)})
        failure_pattern = r"(?:nothing happens|you (?:can't|cannot|don't see any switch))[^.!?\n]*[.!?]?"
        covered_spans.extend(match.span() for match in re.finditer(failure_pattern, text))
        return m, {"recognized": True, "events": ["failure"],
                   "coverage": _feedback_coverage(coverage_text, covered_spans, ["failure"])}
    if "you are in the middle of a room" in text:
        m["at"] = "middle of room"
        events.append("initial_room")
        _cover_match(covered_spans, re.search(r"you are in the middle of a room\.?", text))
        _cover_match(covered_spans, re.search(
            r"looking quickly around you, you see (.*?)\.", text), list_groups=(1,))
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
        _cover_match(covered_spans, facing, list_groups=(1, 2))
    arrive = re.search(rf"you arrive at ({ENTITY})\.", text)
    if arrive:
        m["at"] = arrive[1]
        _search(m, arrive[1], step)
        events.append("arrive")
        _cover_match(covered_spans, arrive)
    for opened, pattern in [(True, rf"you open the ({ENTITY})\."), (False, rf"you close the ({ENTITY})\.")]:
        match = re.search(pattern, text)
        if match:
            _search(m, match[1], step)["opened"] = opened
            events.append("open" if opened else "close")
            _cover_match(covered_spans, match)
    for match in re.finditer(rf"the ({ENTITY}) is closed\.", text):
        _search(m, match[1], step)["opened"] = False
        events.append("closed_receptacle")
        _cover_match(covered_spans, match)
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
            _cover_match(covered_spans, match, list_groups=(2,))
    take = re.search(rf"you pick up the ({ENTITY})(?: from the ({ENTITY}))?\.", text)
    if take:
        obj = take[1]
        _relocate(m, obj, "hand", step, source)
        m["holding"] = obj
        update_subgoals(m, plan, "take", obj, cleared_bindings=cleared_bindings)
        events.append("take")
        _cover_match(covered_spans, take)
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
        _cover_match(covered_spans, move)
    process = re.search(rf"you (clean|heat|cool) the ({ENTITY}) using the ({ENTITY})\.", text)
    if process:
        operation, obj, dest = process.groups()
        item = _obj(m, obj, step, source)
        state = {"clean": "clean", "heat": "hot", "cool": "cool"}[operation]
        opposite = {"hot": "cool", "cool": "hot"}.get(state)
        item["states"] = sorted((set(item["states"]) - {opposite}) | {state})
        update_subgoals(m, plan, operation, obj, dest)
        events.append(operation)
        _cover_match(covered_spans, process)
    sliced = re.search(rf"you sliced the ({ENTITY}) with the ({ENTITY})\.", text)
    if sliced:
        _obj(m, sliced[1], step, source)
        events.append("slice")  # sliced is not a memory-v1 tracked state
        _cover_match(covered_spans, sliced)
    toggle = re.search(rf"(?:you turn (on|off) the ({ENTITY})|this ({ENTITY}) is (on|off))\.", text)
    if toggle:
        mode, obj = (toggle[1], toggle[2]) if toggle[1] else (toggle[4], toggle[3])
        item = _obj(m, obj, step, source)
        item["states"] = sorted((set(item["states"]) - {"on"}) | ({"on"} if mode == "on" else set()))
        update_subgoals(m, plan, "use", obj)
        events.append("toggle")
        _cover_match(covered_spans, toggle)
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
            if inventory:
                _cover_match(covered_spans, inventory, list_groups=(1,))
            else:
                _cover_match(covered_spans, re.search(r"you are not carrying anything\.", text))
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
        _cover_match(covered_spans, examine, state_group=1)
    ordinary = re.search(rf"there's nothing special about ({ENTITY})\.", text)
    if ordinary:
        item = _obj(m, ordinary[1], step, source)
        item["states"] = []
        events.append("examine")
        _cover_match(covered_spans, ordinary)
    if "you won!" in text:
        events.append("terminal")  # no unobserved action effects inferred
    validate_memory(m)
    return m, {"recognized": bool(events), "events": events,
               "unrecognized_feedback": None if events else feedback,
               "coverage": _feedback_coverage(coverage_text, covered_spans, events)}
