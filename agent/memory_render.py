"""Budgeted JSON/NL rendering of identical complete memory; no model calls."""
from copy import deepcopy
import json
from agent.context import RenderedMemory
from agent.memory_contract import validate_memory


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


def render_memory(memory, budget_tokens=None, fmt="json", count=len, *, omit=()):
    """Truncate the prompt view, never the persisted memory. Unknown stays unknown.

    Ablations omit searched or failures in BOTH formats. View provenance uses
    original indices, even when a retained list is compacted for presentation.
    """
    validate_memory(memory)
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
    info = {"renderer": "memory-render-v1", "format": fmt, "omitted_fields": list(omit),
            "full_json_tokens": full_json_tokens, "full_nl_tokens": full_nl_tokens,
            "nl_json_token_ratio": full_nl_tokens / full_json_tokens if full_json_tokens else None}
    if budget_tokens is None or count(text) <= budget_tokens:
        # Unknown extension fields are emitted in JSON but not claimed by NL.
        core = ["schema_version", "at", "holding", "objects", "searched", "subgoals", "failures"]
        info["visible_paths"] = (["/memory"] if not omit and (fmt == "json" or set(memory) == set(core)) else
                                 [f"/memory/{key}" for key in core if key not in omit])
        return RenderedMemory(text, False, info)
    kept, paths = [], []
    for atom in _atoms(memory):
        if atom[0] in omit:
            continue
        candidate = render(_view(kept + [atom]))
        if count(candidate) <= budget_tokens:
            kept.append(atom)
            paths.append(atom[3])
    text = render(_view(kept))
    if count(text) > budget_tokens:
        raise ValueError("Budget too small for an empty memory view")
    info.update(visible_paths=paths, retained_records=len(kept))
    return RenderedMemory(text, True, info)
