"""Budgeted JSON/NL rendering of identical complete memory; no model calls."""
from copy import deepcopy
import json
from agent.context import RenderedMemory
from agent.memory_contract import entity_type, validate_memory

RENDERER_VERSIONS = ("memory-render-v1", "memory-render-v2")

_NL_SCALAR_FIELDS = {"schema_version", "holding", "at"}
_NL_RECORD_FIELDS = {
    "objects": ("location", "states", "last_seen", "source"),
    "searched": ("location", "step", "observed_inside", "opened", "found", "last_placed_step"),
    "subgoals": ("id", "kind", "name", "status", "object", "instance"),
    "failures": ("command", "step", "condition"),
}


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _pointer(value):
    return value.replace("~", "~0").replace("/", "~1")


def _atoms(memory):
    """Priority: holding/location, current goals/objects, failures, searches, rest."""
    atoms = [("holding", None, memory["holding"], "/memory/holding"),
             ("at", None, memory["at"], "/memory/at")]
    held = memory["holding"]
    if held in memory["objects"]:
        atoms.append(("objects", held, memory["objects"][held], f"/memory/objects/{_pointer(held)}"))
    pending = next((i for i, g in enumerate(memory["subgoals"]) if g["status"] == "todo"), None)
    order = ([pending] if pending is not None else [])
    order += [i for i in range(len(memory["subgoals"])) if i != pending]
    related = {memory["holding"]}
    for i in order:
        goal = memory["subgoals"][i]
        atoms.append(("subgoals", i, goal, f"/memory/subgoals/{i}"))
        related.update([goal["object"], goal["instance"]])
    objects = memory["objects"]
    preferred = [n for n in objects if n in related]
    for name in preferred:
        if name != held:
            atoms.append(("objects", name, objects[name], f"/memory/objects/{_pointer(name)}"))
    for i in reversed(range(len(memory["failures"]))):
        atoms.append(("failures", i, memory["failures"][i], f"/memory/failures/{i}"))
    for i in sorted(range(len(memory["searched"])), key=lambda i: (-memory["searched"][i]["step"], i)):
        atoms.append(("searched", i, memory["searched"][i], f"/memory/searched/{i}"))
    for name in sorted((n for n in objects if n not in preferred), key=lambda n: (-objects[n]["last_seen"], n)):
        atoms.append(("objects", name, objects[name], f"/memory/objects/{_pointer(name)}"))
    return atoms


def _condition_object(pairs):
    """重复 JSON 键存在歧义，不能作为失败去重的依据。"""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Ambiguous repeated condition key")
        result[key] = value
    return result


def _failure_key(failure):
    """仅合并完整可解释、全部字段相等的条件；保留所有扩展状态。"""
    try:
        condition = json.loads(failure["condition"], object_pairs_hook=_condition_object)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(condition, dict) or not {"at", "holding", "feedback"} <= condition.keys():
        return None
    at, held = condition["at"], condition["holding"]
    if (at not in (None, "middle of room") and entity_type(at) is None
            or held is not None and entity_type(held) is None
            or not isinstance(condition["feedback"], str)):
        return None
    # 不仅比较 at/holding：opened、states 等已记录的条件和扩展字段都参与。
    fields = {key: value for key, value in failure.items() if key != "step"}
    fields["condition"] = condition
    try:
        return json.dumps(fields, sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        return None


def _atoms_v2(memory, task_spec):
    """只使用消融后的可见字段；优先级与 JSON/NL 的计费方式无关。"""
    atoms, added = [], set()

    def add(field, index=None):
        if (field, index) in added:
            return
        value = memory[field] if index is None else memory[field][index]
        path = f"/memory/{field}" + ("" if index is None else f"/{_pointer(str(index))}")
        atoms.append((field, index, value, path))
        added.add((field, index))

    add("holding")
    add("at")
    objects, goals = memory["objects"], memory["subgoals"]
    held = memory["holding"]
    if held in objects:
        add("objects", held)
    pending = next((i for i, g in enumerate(goals) if g["status"] == "todo"), None)
    current = goals[pending] if pending is not None else None
    related = {held}
    if current is not None:
        add("subgoals", pending)
        for name in (current["object"], current["instance"]):
            related.add(name)
            if name in objects:
                add("objects", name)
    target_type = task_spec.object_type if task_spec else None
    placed = ({g["object"] for g in goals if g["kind"] == "place" and g["status"] == "done"}
              if task_spec and task_spec.task_type == "pick_two_obj_and_place" else set())
    has_target = (current is not None and current["object"] is not None
                  or target_type is not None and entity_type(held) == target_type and held not in placed)

    def target_candidate(name):
        # 已绑定目标时，同型旁观对象不挤占工具；第二件不能复用已放置的第一件。
        return (not has_target and target_type is not None and entity_type(name) == target_type
                and name not in placed)

    for name in objects:
        if target_candidate(name):
            related.add(name)
            add("objects", name)

    locations = {objects[name]["location"] for name in related if name in objects}
    tool_type = {"heat": "microwave", "cool": "fridge", "clean": "sinkbasin"}.get(
        current["kind"] if current else None)
    if current and current["kind"] == "inspect_light" and task_spec:
        tool_type = task_spec.lamp_type
    destination_type = task_spec.receptacle_type if task_spec else None
    bound = current["instance"] if current else None
    searches = memory.get("searched", [])

    def search_rank(index):
        entry = searches[index]
        location = entry["location"]
        if location == bound or tool_type is not None and entity_type(location) == tool_type:
            return 0
        if location in locations or any(
                name in related or target_candidate(name) for name in entry["found"]):
            return 1
        if destination_type is not None and entity_type(location) == destination_type:
            return 2
        return 3

    search_order = sorted(range(len(searches)), key=lambda i: (search_rank(i), -searches[i]["step"], i))
    for i in search_order:
        if search_rank(i) < 3:
            add("searched", i)
    for i in range(len(goals)):
        add("subgoals", i)

    failures, seen = memory.get("failures", []), set()
    for i in sorted(range(len(failures)), key=lambda i: (-failures[i]["step"], -i)):
        key = _failure_key(failures[i])
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        add("failures", i)
    for i in search_order:
        add("searched", i)
    for name in sorted(objects, key=lambda n: (-objects[n]["last_seen"], n)):
        add("objects", name)
    return atoms


def _view(atoms):
    view = {}
    for key, index, value, _ in atoms:
        if index is None:
            view[key] = value
        elif key == "objects":
            view.setdefault(key, {})[index] = value
        else:
            view.setdefault(key, []).append((index, value))
    for key in ("searched", "subgoals", "failures"):
        if key in view:
            view[key] = [v for _, v in sorted(view[key])]
    return view


def _nl(view):
    """Fixed declarative templates; values and unknowns are not omitted."""
    lines = []
    if "schema_version" in view:
        lines.append(f"Memory schema version is {view['schema_version']}.")
    if "holding" in view:
        lines.append(f"Held object is {_dump(view['holding'])} (null means empty hands).")
    if "at" in view:
        lines.append(f"Agent location is {_dump(view['at'])}.")
    for name, o in view.get("objects", {}).items():
        lines.append(f"Object {name}: location is {_dump(o['location'])}; states are {_dump(o['states'])}; "
                     f"last observed at step {o['last_seen']}; source is {o['source']}.")
    for s in view.get("searched", []):
        lines.append(f"Receptacle {s['location']}: content observation step is {s['step']}; "
                     f"interior observed is {_dump(s['observed_inside'])}; opened is {_dump(s['opened'])}; "
                     f"known contents are {_dump(s['found'])}; last placement step is {_dump(s['last_placed_step'])}.")
    for g in view.get("subgoals", []):
        lines.append(f"Subgoal {g['id']}: kind is {g['kind']}; description is {_dump(g['name'])}; "
                     f"status is {g['status']}; object is {_dump(g['object'])}; destination/tool is {_dump(g['instance'])}.")
    for f in view.get("failures", []):
        lines.append(f"Failure at step {f['step']}: command is {_dump(f['command'])}; condition is {_dump(f['condition'])}.")
    for key in ("objects", "searched", "subgoals", "failures"):
        if key in view and not view[key]:
            lines.append(f"No {key} records are stored.")
    return "\n".join(lines) or "No memory fields fit this view."


def _visible_paths(memory, view, fmt, atoms=()):
    """Report complete subtrees of the original memory shown in this view."""
    original_members = {}
    for field, index, _, path in atoms:
        if index is not None:
            original_members.setdefault(field, []).append((index, path))

    complete_fields, partial_fields = [], []
    for field, value in view.items():
        record_fields = _NL_RECORD_FIELDS.get(field)
        if fmt == "nl" and record_fields is None and field not in _NL_SCALAR_FIELDS:
            continue
        field_name = field if isinstance(field, str) else _dump(field)
        field_path = f"/memory/{_pointer(field_name)}"
        if record_fields is None:
            complete_fields.append(field_path)
            continue

        members = original_members.get(field)
        if members is None:
            keys = value if field == "objects" else range(len(value))
            members = [(key, f"{field_path}/{_pointer(str(key))}") for key in keys]

        collection_complete = value == memory[field]
        member_paths = []
        for key, member_path in members:
            if fmt == "nl" and memory[field][key].keys() - record_fields:
                collection_complete = False
                member_paths.extend(f"{member_path}/{name}" for name in record_fields)
            else:
                member_paths.append(member_path)
        if collection_complete:
            complete_fields.append(field_path)
        else:
            partial_fields.extend(member_paths)

    if len(complete_fields) == len(memory):
        return ["/memory"]
    return complete_fields + partial_fields


def render_memory(memory, budget_tokens=None, fmt="json", count=len, *, omit=(),
                  renderer_version="memory-render-v1", task_spec=None):
    """Truncate the prompt view, never the persisted memory. Unknown stays unknown.

    Ablations omit searched or failures in BOTH formats. View provenance uses
    original indices, even when a retained list is compacted for presentation.
    v2 changes only over-budget record selection, using public task hints and
    the fields remaining after ablation; full views and v1 keep their behavior.
    """
    validate_memory(memory)
    if renderer_version not in RENDERER_VERSIONS:
        raise ValueError(f"Unsupported memory renderer: {renderer_version}")
    if fmt not in {"json", "nl"}:
        raise ValueError("fmt must be json or nl")
    if not set(omit) <= {"searched", "failures"}:
        raise ValueError("Only searched/failures view ablations are supported")
    if budget_tokens is not None and (type(budget_tokens) is not int or budget_tokens <= 0):
        raise ValueError("budget_tokens must be a positive integer or None")
    full = deepcopy(memory)
    for key in omit:
        full.pop(key, None)
    render = _dump if fmt == "json" else _nl
    text = render(full)
    full_json_tokens, full_nl_tokens = count(_dump(full)), count(_nl(full))
    info = {"renderer": renderer_version, "format": fmt, "omitted_fields": list(omit),
            "full_json_tokens": full_json_tokens, "full_nl_tokens": full_nl_tokens,
            "nl_json_token_ratio": full_nl_tokens / full_json_tokens if full_json_tokens else None}
    if budget_tokens is None or count(text) <= budget_tokens:
        info["visible_paths"] = _visible_paths(memory, full, fmt)
        return RenderedMemory(text, False, info)
    kept = []
    atoms = _atoms(memory) if renderer_version == "memory-render-v1" else _atoms_v2(full, task_spec)
    for atom in atoms:
        if atom[0] in omit:
            continue
        candidate = render(_view(kept + [atom]))
        if count(candidate) <= budget_tokens:
            kept.append(atom)
    view = _view(kept)
    text = render(view)
    if count(text) > budget_tokens:
        raise ValueError("Budget too small for an empty memory view")
    info.update(visible_paths=_visible_paths(memory, view, fmt, kept), retained_records=len(kept))
    return RenderedMemory(text, True, info)
