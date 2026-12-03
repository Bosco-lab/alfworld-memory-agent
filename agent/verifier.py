"""Auditable executable filtering, memory soft penalties, and bounded fallback.

Only observed commands and C's memory are read. No model calls, environment
facts or gamefile metadata are used. A's command normalization is reused.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
import re
from typing import Any

from agent.env import normalize_command
from agent.memory_contract import TASK_OPERATIONS, TaskSpec, entity_type, validate_memory


def _candidate_command(candidate: Any) -> str | None:
    raw = candidate.get("command") if isinstance(candidate, Mapping) else candidate
    return raw if isinstance(raw, str) else None


def filter_candidates(
    candidates: Sequence[str | Mapping[str, Any]],
    admissible_commands: Sequence[str],
) -> dict[str, Any]:
    """Normalize, deduplicate and filter, preserving original candidate order.

    Accept a sequence of command strings or B-style candidate dictionaries
    containing ``command``. The caller must pass the environment's command
    list from BEFORE the action, not the list in the resulting observation.

    All candidate indices are zero-based and refer to the original input.
    Duplicate commands are counted once, including duplicate invalid commands.
    Non-string/missing/empty commands are recorded as invalid_format; reason
    and subgoal fields do not influence this filtering stage.
    """
    if isinstance(candidates, (str, bytes, Mapping)):
        raise TypeError("candidates must be a sequence, not one command or a response object")
    if isinstance(admissible_commands, (str, bytes, Mapping)):
        raise TypeError("admissible_commands must be a sequence of command strings")
    allowed: list[str] = []
    allowed_set: set[str] = set()
    for command in admissible_commands:
        if not isinstance(command, str):
            raise TypeError("Each admissible command must be a string")
        normalized = normalize_command(command)
        if normalized and normalized != "help" and normalized not in allowed_set:
            allowed.append(normalized)
            allowed_set.add(normalized)

    audit: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for index, candidate in enumerate(candidates):
        raw = _candidate_command(candidate)
        command = normalize_command(raw) if raw is not None else ""
        row = {"candidate_index": index, "raw_command": raw,
               "command": command or None, "status": None, "duplicate_of": None}
        if not command:
            row["status"] = "invalid_format"
        elif command in seen:
            row["status"] = "duplicate"
            row["duplicate_of"] = seen[command]
        else:
            seen[command] = index
            if command not in allowed_set:
                row["status"] = "not_admissible"
            else:
                row["status"] = "kept"
                kept.append({"candidate_index": index, "command": command})
        audit.append(row)
    counts = {status: sum(row["status"] == status for row in audit)
              for status in ("kept", "not_admissible", "duplicate", "invalid_format")}
    return {"admissible_commands": allowed, "kept": kept, "audit": audit, "counts": counts}


def select_first_admissible(
    candidates: Sequence[str | Mapping[str, Any]],
    admissible_commands: Sequence[str],
) -> dict[str, Any]:
    """Select the first surviving candidate, without memory scoring.

    ``status`` is one of:
    - selected: execute ``command`` through A's environment interface;
    - format_error: no valid command field; B owns format repair;
    - no_admissible_candidate: well-formed commands all filtered; the caller
      handles its bounded regeneration/fallback policy;
    - no_admissible_commands: environment list empty after excluding help;
      the caller should check whether the episode is over.

    A missing decision is represented by command=None. It must never be sent
    to env.step or treated as an environment action/step. This function cannot
    itself implement a full M4-V agent or an experimental group.
    """
    result = filter_candidates(candidates, admissible_commands)
    selected = result["kept"][0] if result["kept"] else None
    first = result["audit"][0] if result["audit"] else None
    first_command = first["command"] if first is not None else None
    if not result["admissible_commands"]:
        status = "no_admissible_commands"
    elif selected is not None:
        status = "selected"
    elif not any(row["command"] for row in result["audit"]):
        status = "format_error"
    else:
        status = "no_admissible_candidate"
    result.update({
        "schema_version": "verifier-filter-v1",
        "status": status,
        "command": selected["command"] if selected else None,
        "selected_index": selected["candidate_index"] if selected else None,
        "first_candidate_admissible": (
            first_command in result["admissible_commands"] if first_command else None
        ),
        "changed_from_first": (
            selected["command"] != first_command if selected and first_command else None
        ),
    })
    return result


RULES = ("R1", "R2", "R3", "R4", "R5")
# v2 was an unmerged development variant; do not reuse its name for new rules.
VERIFIER_VERSIONS = ("verifier-v1", "verifier-v3")
OP_STATE = {"clean": "clean", "heat": "hot", "cool": "cool"}
OP_RECEPTACLE = {"clean": "sinkbasin", "heat": "microwave", "cool": "fridge"}
INSPECTION = {"look", "inventory", "examine"}


def parse_action(command: str) -> dict[str, str | None]:
    command = normalize_command(command)
    for pattern, verb, keys in (
        (r"go to (.+)", "go", ("destination",)),
        (r"take (.+) from (.+)", "take", ("object", "destination")),
        (r"move (.+) to (.+)", "move", ("object", "destination")),
        (r"(clean|heat|cool) (.+) with (.+)", None, ("verb", "object", "destination")),
        (r"(open|close|examine|use) (.+)", None, ("verb", "object")),
    ):
        match = re.fullmatch(pattern, command)
        if match:
            result = {"verb": verb, "object": None, "destination": None}
            result.update(zip(keys, match.groups()))
            return result
    return {"verb": command, "object": None, "destination": None}


def memory_signature(memory: dict[str, Any]) -> dict[str, Any]:
    """Progress signature for R4; ignore location of agent and time stamps.

    Object locations and known contents are included as a conservative
    extension: a real placement is progress even if holding later returns
    to its earlier value. Merely refreshing last_seen is not progress.
    """
    validate_memory(memory)
    return {"holding": memory["holding"], "objects": {
        name: {"location": obj["location"], "states": sorted(obj["states"])}
        for name, obj in sorted(memory["objects"].items())}, "searched": sorted([
            {"location": s["location"], "observed_inside": s["observed_inside"],
             "opened": s["opened"], "found": sorted(s["found"])}
            for s in memory["searched"]], key=lambda s: s["location"])}


def record_transition(command: str, before: dict, after: dict, step: int, *,
                      feedback=None, admissible_after=None) -> dict:
    """A/runner appends this AFTER env.step and C's memory update, keeping 5."""
    if type(step) is not int or step < 1:
        raise ValueError("Transition step must be a positive environment step")
    result = {"step": step, "command": normalize_command(command),
              "before_signature": memory_signature(before), "after_signature": memory_signature(after)}
    if feedback is not None:
        if not isinstance(feedback, str):
            raise TypeError("feedback must be public observation text")
        result["feedback"] = feedback
    if admissible_after is not None:
        result["admissible_after"] = filter_candidates([], admissible_after)["admissible_commands"]
    return result


def _history(history):
    recent = list(history)[-5:]
    previous = 0
    for entry in recent:
        if (not isinstance(entry, dict) or type(entry.get("step")) is not int
                or entry["step"] <= previous or not isinstance(entry.get("command"), str)
                or not isinstance(entry.get("before_signature"), dict)
                or not isinstance(entry.get("after_signature"), dict)):
            raise ValueError("history must contain chronological record_transition results")
        previous = entry["step"]
    return recent


def _target(name, task):
    return entity_type(name) == task.object_type


def _states(name, memory):
    return memory["objects"].get(name, {}).get("states", [])


def _operation_done(obj, task, memory):
    operation = TASK_OPERATIONS[task.task_type]
    if operation is None:
        return True
    opposite = {"heat": "cool", "cool": "hot"}.get(operation)
    if opposite is not None and opposite in _states(obj, memory):
        return False
    if OP_STATE[operation] in _states(obj, memory):
        return True
    return any(g["kind"] == operation and g["status"] == "done"
               and g["object"] in (None, obj) for g in memory["subgoals"])


def _pending_operation(obj, task, memory):
    operation = TASK_OPERATIONS[task.task_type]
    if operation in ("heat", "cool") and {"heat": "cool", "cool": "hot"}[operation] in _states(obj, memory):
        return operation
    if operation and not _operation_done(obj, task, memory) and any(
        g["kind"] == operation and g["status"] == "todo" and g["object"] in (None, obj)
        for g in memory["subgoals"]
    ):
        return operation
    return None


def _binding(task, memory):
    """Only a completed first placement establishes the two-object binding.

    Malformed semantic claims (e.g. instance='toiletpaper 1') are not used as
    a destination. A structurally valid but factually wrong cabinet remains
    a belief and may cause a penalty; offline evaluation must detect that.
    """
    if task.task_type != "pick_two_obj_and_place":
        return None, set(), []
    completed = [(i, g) for i, g in enumerate(memory["subgoals"])
                 if g["kind"] == "place" and g["status"] == "done"
                 and _target(g["object"], task)
                 and entity_type(g["instance"]) == task.receptacle_type]
    if not completed:
        return None, set(), []
    bound = completed[0][1]["instance"]
    protected = {g["object"] for _, g in completed if g["instance"] == bound}
    return bound, protected, [i for i, _ in completed]


def _destination_ok(destination, task, memory):
    if task.receptacle_type is None or entity_type(destination) != task.receptacle_type:
        return False
    bound, _, _ = _binding(task, memory)
    return bound is None or destination == bound


def _search(memory, destination):
    return next(((i, s) for i, s in enumerate(memory["searched"])
                 if s["location"] == destination), (None, None))


def _pointer_part(value):
    return str(value).replace("~", "~0").replace("/", "~1")


def _evidence(path, value, visible_paths):
    # /task is supplied in the shared task/Plan section. Other visibility is
    # unknown unless B passes the exact complete paths included in its prompt.
    visible = True if path.startswith("/task") else (None if visible_paths is None else any(
        path == parent or path.startswith(parent.rstrip("/") + "/") for parent in visible_paths))
    return {"path": path, "value": deepcopy(value), "in_view": visible}


def _visibility_paths(paths):
    if paths is None:
        return None
    if isinstance(paths, str):
        raise ValueError("visible_paths must be a collection of complete JSON-pointer paths")
    paths = tuple(paths)
    if any(not isinstance(path, str) or not path.startswith("/") for path in paths):
        raise ValueError("Each visible path must start with /")
    return paths


def memory_warnings(task, memory):
    """Flag unusable placement bindings without repairing or vetoing beliefs."""
    warnings = []
    for i, goal in enumerate(memory["subgoals"]):
        if goal["kind"] != "place":
            continue
        if goal["instance"] is not None and entity_type(goal["instance"]) != task.receptacle_type:
            warnings.append({"path": f"/memory/subgoals/{i}/instance", "reason": "destination_type_mismatch"})
        if (task.task_type == "pick_two_obj_and_place" and goal["status"] == "done"
                and (goal["instance"] is None or not _target(goal["object"], task))):
            warnings.append({"path": f"/memory/subgoals/{i}", "reason": "completed_placement_missing_binding"})
    bound, _, indices = _binding(task, memory)
    if bound and any(memory["subgoals"][i]["instance"] != bound for i in indices):
        warnings.append({"path": "/memory/subgoals", "reason": "conflicting_completed_placement_instances"})
    return warnings


def _score(command, task, memory, history, enabled, visible_paths):
    action = parse_action(command)
    verb, obj, dest = action["verb"], action["object"], action["destination"]
    penalties = []

    def add(rule, reason, refs):
        if rule not in enabled:
            return
        evidence = [_evidence(path, value, visible_paths) for path, value in refs]
        visibility = [e["in_view"] for e in evidence]
        in_view = False if False in visibility else (None if None in visibility else True)
        penalties.append({"rule": rule, "penalty": 1, "reason": reason,
                          "evidence": evidence, "in_view": in_view})

    bound, protected, binding_indices = _binding(task, memory)
    task_ref = ("/task", task.to_dict())
    binding_refs = [(f"/memory/subgoals/{i}", memory["subgoals"][i]) for i in binding_indices]
    if verb == "take" and not _target(obj, task):
        add("R1", "Taking an object of an unrelated type.", [task_ref])
    elif verb == "take" and obj in protected and dest == bound:
        add("R1", "Taking back an object already placed for the two-object goal.", [task_ref, *binding_refs])
    elif verb == "move" and _target(obj, task) and task.receptacle_type is not None:
        if entity_type(dest) != task.receptacle_type:
            add("R1", "Placing the target in the wrong receptacle type.", [task_ref])
        elif bound and dest != bound:
            add("R1", "The second object must use the first object's receptacle instance.", [task_ref, *binding_refs])

    index, search = _search(memory, dest)
    if verb == "go" and not _target(memory["holding"], task) and search is not None:
        no_later_placement = search["last_placed_step"] is None or search["last_placed_step"] <= search["step"]
        no_known_target = not any(_target(name, task) and item["location"] == dest
                                  for name, item in memory["objects"].items())
        if (search["observed_inside"] and not any(_target(name, task) for name in search["found"])
                and no_later_placement and no_known_target):
            add("R2", "Searching again in an observed target-free receptacle with no later placement.",
                [task_ref, ("/memory/holding", memory["holding"]),
                 (f"/memory/searched/{index}", search), ("/memory/objects", memory["objects"])])

    if verb in OP_STATE and _target(obj, task) and OP_STATE[verb] in _states(obj, memory):
        add("R3", "Repeating a processing operation whose resulting state is already known.",
            [task_ref, (f"/memory/objects/{_pointer_part(obj)}/states", _states(obj, memory))])

    if history:
        previous = normalize_command(history[-1]["command"])
        reason = None
        if command == previous:
            reason = "Repeating the immediately previous command."
        elif verb in INSPECTION and parse_action(previous)["verb"] in INSPECTION:
            reason = "Consecutive inspection-only commands."
        else:
            current_signature = memory_signature(memory)
            for index, entry in enumerate(history):
                if normalize_command(entry["command"]) == command and all(
                    item["before_signature"] == current_signature and item["after_signature"] == current_signature
                    for item in history[index:]
                ):
                    reason = "Repeating a recent command without intervening memory progress."
                    break
        if reason:
            add("R4", reason, [("/history", history), ("/memory", memory)])

    held = memory["holding"]
    operation = _pending_operation(held, task, memory) if _target(held, task) else None
    if operation and task.receptacle_type and entity_type(dest) == task.receptacle_type:
        premature_go = verb == "go" and entity_type(dest) != OP_RECEPTACLE[operation]
        premature_move = verb == "move" and obj == held
        if premature_go or premature_move:
            add("R5", "Going to final placement before the held object's required processing is complete.",
                [task_ref, ("/memory/holding", held), ("/memory/subgoals", memory["subgoals"]),
                 (f"/memory/objects/{_pointer_part(held)}", memory["objects"].get(held))])
    return {"command": command, "penalty": len(penalties), "rules": [p["rule"] for p in penalties],
            "penalties": penalties}


def _navigation_purpose(destination, task, memory, history):
    """Exempt plausible task preparation, using C memory and <=5 public steps.

    This is an exemption, not a new positive score or a hidden geometry map.
    Public open/examine commands establish local access to a closed neighbor.
    The field only covers neighbors observed within the existing history window.
    """
    if memory["holding"] is not None:
        return "Navigation while carrying an object may support placement or freeing the hand."
    operation = TASK_OPERATIONS[task.task_type]
    if entity_type(destination) in {task.receptacle_type, OP_RECEPTACLE.get(operation)}:
        return "Navigation may prepare the task's destination or processing station."
    if task.lamp_type and any(entity_type(name) == task.lamp_type and obj["location"] == destination
                              for name, obj in memory["objects"].items()):
        return "The destination contains a known task lamp."
    for entry in history:
        allowed = entry.get("admissible_after", [])
        if f"examine {destination}" not in allowed:
            continue
        for command in allowed:
            action = parse_action(command)
            if action["verb"] != "open" or action["object"] == destination:
                continue
            _, neighbor = _search(memory, action["object"])
            if neighbor is None or not neighbor["observed_inside"]:
                return "A recent public command list shows access to an unsearched closed neighbor."
    return None


def _r4_v3_reason(command, task, memory, history, admissible):
    """Require repeated evidence and no progress; different inspections are allowed."""
    if not history:
        return None
    action = parse_action(command)
    verb, dest = action["verb"], action["destination"]
    signature = memory_signature(memory)
    matches = [i for i, entry in enumerate(history) if entry["command"] == command]
    if not matches:
        return None

    def stagnant(entries):
        return all(entry["before_signature"] == signature == entry["after_signature"]
                   and isinstance(entry.get("feedback"), str) and entry["feedback"].strip()
                   and (parse_action(entry["command"])["verb"] in INSPECTION | {"go"}
                        or entry["feedback"].strip().lower() == "nothing happens.")
                   for entry in entries)

    def same_access(entry):
        return "admissible_after" in entry and set(entry["admissible_after"]) == set(admissible)

    if verb in INSPECTION:
        # A stale belief is not proof that asking again is redundant.
        if any(v is True for v in detect_inconsistency(memory, admissible).values()):
            return None
        start = matches[-1]
        if stagnant(history[start:]) and same_access(history[start]):
            return "Repeating the same inspection with unchanged memory and public access, without intervening progress."
    elif verb == "go":
        _, searched = _search(memory, dest)
        if searched is None or not searched["observed_inside"]:
            return None
        if _navigation_purpose(dest, task, memory, history):
            return None
        if len(matches) >= 2:
            first, last = history[matches[-2]], history[matches[-1]]
            if (stagnant(history[matches[-2]:])
                    and first["feedback"].strip() == last["feedback"].strip()
                    and "admissible_after" in first and "admissible_after" in last
                    and set(first["admissible_after"]) == set(last["admissible_after"])):
                return "Returning after two identical public visits to a searched location with no intervening progress."
    elif matches[-1] == len(history) - 1:
        last = history[-1]
        if (stagnant([last]) and last["feedback"].strip().lower() == "nothing happens."
                and same_access(last)):
            return "Repeating an explicitly ineffective command with unchanged memory and public access."
    return None


def _score_versioned(command, task, memory, history, enabled, visible_paths, version, admissible):
    # v3 only narrows v1 triggers: old annotated candidates remain comparable.
    # Future model trajectories may of course propose different candidates.
    result = _score(command, task, memory, history, enabled, visible_paths)
    if version == "verifier-v1":
        return result
    action = parse_action(command)
    retained, suppressed = [], []
    for penalty in result["penalties"]:
        rule, exemption = penalty["rule"], None
        if rule == "R2":
            exemption = _navigation_purpose(action["destination"], task, memory, history)
        elif rule == "R4":
            reason = _r4_v3_reason(command, task, memory, history, admissible)
            if reason is None:
                exemption = "Repeated public evidence without progress is not established, or preparation/search remains justified."
            else:
                penalty["reason"] = reason
                matches = [entry["step"] for entry in history if entry["command"] == command]
                penalty["trigger_version"] = "verifier-v3"
                penalty["interval_start"] = matches[-2] if action["verb"] == "go" else matches[-1]
                # The generator may not see the whole five-step history.
                # Keep its visibility distinct from the current admissible list.
                penalty["evidence"].append({"path": "/admissible_commands_before",
                                            "value": list(admissible), "in_view": True})
        elif rule == "R5":
            if action["verb"] != "move":
                exemption = "Navigation is not premature final placement."
            else:
                penalty["reason"] = "Placing the held target in its final receptacle while required processing is still pending."
        if exemption is not None:
            suppressed.append({"rule": rule, "reason": exemption})
        else:
            retained.append(penalty)
    result.update(penalties=retained, rules=[p["rule"] for p in retained],
                  penalty=len(retained), suppressed_penalties=suppressed)
    return result


def score_action(command, task: TaskSpec, memory, *, history=(), enabled_rules=RULES, visible_paths=None,
                 verifier_version="verifier-v1", admissible_commands=None):
    """Score one command (for diagnostics); does not assert it is executable."""
    validate_memory(memory)
    history = _history(history)
    enabled_rules = tuple(enabled_rules)
    visible_paths = _visibility_paths(visible_paths)
    if not set(enabled_rules) <= set(RULES):
        raise ValueError("Unknown enabled rule")
    if verifier_version not in VERIFIER_VERSIONS:
        raise ValueError("Unknown verifier version")
    if verifier_version == "verifier-v3" and admissible_commands is None:
        raise ValueError("verifier-v3 requires the current public admissible_commands")
    admissible = filter_candidates([], admissible_commands or [])["admissible_commands"]
    return _score_versioned(normalize_command(command), task, memory, history, enabled_rules,
                            visible_paths, verifier_version, admissible)


def detect_inconsistency(memory, admissible_commands):
    """Online indicators only, never hidden-state truth or extra hard vetoes."""
    validate_memory(memory)
    allowed = filter_candidates([], admissible_commands)["admissible_commands"]
    actions = [parse_action(command) for command in allowed]
    holding = any(a["verb"] in {"move", "clean", "heat", "cool"} and a["object"] != memory["holding"]
                  for a in actions) or (memory["holding"] is not None and any(a["verb"] == "take" for a in actions))
    at = memory["at"]
    location = None if at in (None, "middle of room") else f"examine {at}" not in allowed
    opened = False
    for entry in memory["searched"]:
        name = entry["location"]
        if (entry["opened"] is False and f"close {name}" in allowed
                or entry["opened"] is True and f"open {name}" in allowed):
            opened = True
    return {"holding": bool(holding), "location": location, "open": opened}


def choose_fallback(task: TaskSpec, memory, admissible_commands, *, initial_receptacles=(), history=()):
    """Deterministic F0-F5 selection. Every returned action is in the list."""
    validate_memory(memory)
    recent = _history(history)
    if isinstance(initial_receptacles, str):
        raise ValueError("initial_receptacles must be a list of instances, not observation text")
    initial_receptacles = tuple(initial_receptacles)
    if any(entity_type(name) is None for name in initial_receptacles):
        raise ValueError("initial_receptacles contains an invalid entity instance")
    allowed = filter_candidates([], admissible_commands)["admissible_commands"]
    actions = {command: parse_action(command) for command in allowed}
    _, protected, _ = _binding(task, memory)
    held = memory["holding"]

    def result(command, rule, reason):
        assert command in allowed
        return {"command": command, "fallback_rule": rule, "fallback_reason": reason}

    for command, action in actions.items():
        verb, obj, dest = action["verb"], action["object"], action["destination"]
        take = verb == "take" and _target(obj, task) and obj not in protected
        process = (verb in OP_STATE and _target(obj, task)
                   and verb == _pending_operation(obj, task, memory))
        place = (verb == "move" and _target(obj, task) and _destination_ok(dest, task, memory)
                 and _operation_done(obj, task, memory))
        inspect = (verb == "use" and task.task_type == "look_at_obj_in_light"
                   and _target(held, task) and entity_type(obj) == task.lamp_type)
        if take or process or place or inspect:
            return result(command, "F0", "Directly advance a task subgoal.")

    order = list(dict.fromkeys(initial_receptacles))
    for action in actions.values():
        location = action["destination"] if action["verb"] == "go" else (
            action["object"] if action["verb"] == "open" else None)
        if location is not None and location not in order:
            order.append(location)
    if _target(held, task):
        operation = _pending_operation(held, task, memory)
        desired = []
        if operation:
            desired = [name for name in order if entity_type(name) == OP_RECEPTACLE[operation]]
        elif task.task_type == "look_at_obj_in_light":
            known = {obj["location"] for name, obj in memory["objects"].items()
                     if entity_type(name) == task.lamp_type}
            desired = [name for name in order if name in known]
        elif _operation_done(held, task, memory):
            desired = [name for name in order if _destination_ok(name, task, memory)]
        for location in desired:
            # Opening an already reachable required container is more direct
            # than walking again; the environment list establishes reachability.
            for command in (f"go to {location}", f"open {location}"):
                if command in allowed:
                    return result(command, "F1", "Reach or open the next required receptacle.")
    else:
        known = {obj["location"] for name, obj in memory["objects"].items()
                 if _target(name, task) and name not in protected}
        for location in order:
            if location in known:
                for command in (f"go to {location}", f"open {location}"):
                    if command in allowed:
                        return result(command, "F2", "Reach a known unfinished target object.")

    def unsearched(location):
        _, entry = _search(memory, location)
        return entry is None or not entry["observed_inside"]

    for location in order:
        if unsearched(location) and f"open {location}" in allowed:
            return result(f"open {location}", "F3", "Open an accessible unsearched receptacle.")
    for location in order:
        if unsearched(location):
            for command in (f"open {location}", f"go to {location}"):
                if command in allowed:
                    return result(command, "F4", "Explore in initial observation order.")
    recent_commands = {normalize_command(entry["command"]) for entry in recent}
    for location in order:
        command = f"go to {location}"
        if command in allowed and command not in recent_commands:
            return result(command, "F5", "Navigate somewhere not visited in the last five actions.")
    if "look" in allowed:
        return result("look", "F5", "No preferred navigation remains; observe.")
    return {"command": None, "fallback_rule": None, "fallback_reason": "No specified fallback is executable."}


def select_action(candidates, admissible_commands, task: TaskSpec, memory, *, history=(),
                  initial_receptacles=(), enabled_rules=RULES, visible_paths=None,
                  regeneration_attempt=0, verifier_version="verifier-v1"):
    """Filter, score, and select. On empty candidate pool request ONE retry.

    Pass regeneration_attempt=1 only for the regenerated response. A second
    all-infeasible response uses F0-F5; this function never calls the API.
    A format error remains B's responsibility and is not a regeneration.
    enabled_rules=() provides the executable-filter-only ablation with the
    SAME regeneration/fallback policy. A's env.step and runner own step counts.
    """
    if type(regeneration_attempt) is not int or regeneration_attempt not in (0, 1):
        raise ValueError("regeneration_attempt must be 0 or 1")
    validate_memory(memory)
    recent = _history(history)
    enabled = tuple(enabled_rules)
    visible_paths = _visibility_paths(visible_paths)
    if not set(enabled) <= set(RULES):
        raise ValueError("Unknown enabled rule")
    if verifier_version not in VERIFIER_VERSIONS:
        raise ValueError("Unknown verifier version")
    result = select_first_admissible(candidates, admissible_commands)
    result.update({"schema_version": verifier_version, "scored_candidates": [],
                   "inconsistency": detect_inconsistency(memory, admissible_commands),
                   "memory_warnings": memory_warnings(task, memory),
                   "regeneration_attempt": regeneration_attempt, "regeneration_requested": False,
                   "fallback_rule": None, "fallback_reason": None, "enabled_rules": list(enabled)})
    for candidate in result["kept"]:
        score = _score_versioned(candidate["command"], task, memory, recent, enabled,
                                visible_paths, verifier_version, result["admissible_commands"])
        score["candidate_index"] = candidate["candidate_index"]
        result["scored_candidates"].append(score)
    if result["scored_candidates"]:
        selected = min(result["scored_candidates"], key=lambda row: (row["penalty"], row["candidate_index"]))
        result["command"] = selected["command"]
        result["selected_index"] = selected["candidate_index"]
    elif result["status"] == "no_admissible_candidate":
        if regeneration_attempt == 0:
            result["status"] = "needs_regeneration"
            result["regeneration_requested"] = True
        else:
            fallback = choose_fallback(task, memory, admissible_commands,
                                       initial_receptacles=initial_receptacles, history=recent)
            result.update(fallback)
            result["status"] = "fallback" if fallback["command"] else "no_safe_fallback"
    first = result["audit"][0]["command"] if result["audit"] else None
    result["changed_from_first"] = (result["command"] != first if result["command"] and first else None)
    return result
