"""Validated incremental set/append/remove operations for M4 memory-v1.

Path/type validation only. A plausible but false observation is NOT repaired
with M5 rules, admissible commands or offline ground truth.
"""
from copy import deepcopy
import re
from agent.memory_contract import validate_memory


def _parts(path):
    if not isinstance(path, str) or not path.startswith("/") or path == "/":
        raise ValueError("path must be a non-root JSON Pointer")
    if re.search(r"~(?![01])", path):
        raise ValueError("invalid JSON Pointer escape")
    return [s.replace("~1", "/").replace("~0", "~") for s in path[1:].split("/")]


def _index(part, array):
    if not re.fullmatch(r"0|[1-9][0-9]*", part) or int(part) >= len(array):
        raise ValueError("list index does not exist")
    return int(part)


def _get(node, part):
    return node[_index(part, node)] if isinstance(node, list) else node[part]


def apply_operations(memory, operations, *, step):
    """Apply each valid operation atomically; a bad operation does not abort peers."""
    if not isinstance(operations, list):
        raise ValueError("operations must be a list")
    current = deepcopy(memory)
    rejected = []
    for i, op in enumerate(operations):
        try:
            if not isinstance(op, dict) or set(op) not in ({"op", "path"}, {"op", "path", "value"}):
                raise ValueError("operation requires op/path and optional value only")
            verb = op["op"]
            if verb not in {"set", "append", "remove"}:
                raise ValueError("unknown operation")
            if verb != "remove" and "value" not in op:
                raise ValueError("value is required")
            if verb == "remove" and "value" in op:
                raise ValueError("remove identifies a path, not a value")
            parts = _parts(op["path"])
            top = parts[0]
            if top not in {"at", "holding", "objects", "searched", "subgoals", "failures"}:
                raise ValueError("path is not writable")
            if top in {"at", "holding"} and (len(parts) != 1 or verb != "set"):
                raise ValueError("at/holding can only be set")
            if top == "subgoals" and (len(parts) != 3 or parts[2] not in {"status", "object", "instance"} or verb != "set"):
                raise ValueError("subgoal identity/order/name are immutable")
            if top in {"objects", "searched", "failures"} and len(parts) == 1 and verb != "append":
                raise ValueError("whole collections cannot be replaced or removed")
            candidate = deepcopy(current)
            parent = candidate
            for part in parts[:-1]:
                parent = _get(parent, part)
            key = _index(parts[-1], parent) if isinstance(parent, list) else parts[-1]
            if verb == "set":
                if not isinstance(parent, (dict, list)):
                    raise ValueError("set parent is not a container")
                if isinstance(parent, dict) and key not in parent and not (top == "objects" and len(parts) == 2):
                    raise ValueError("only a new complete object record may add a key")
                parent[key] = deepcopy(op["value"])
            elif verb == "append":
                target = parent[key]
                if not isinstance(target, list):
                    raise ValueError("append target must be a list")
                target.append(deepcopy(op["value"]))
            else:
                del parent[key]
            validate_memory(candidate)
            times = [o["last_seen"] for o in candidate["objects"].values()]
            times += [s["step"] for s in candidate["searched"]]
            times += [s["last_placed_step"] for s in candidate["searched"] if s["last_placed_step"] is not None]
            times += [f["step"] for f in candidate["failures"]]
            if any(t > step for t in times):
                raise ValueError("future step timestamp")
            current = candidate
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            rejected.append({"index": i, "operation": deepcopy(op), "reason": str(exc)})
    return current, rejected
