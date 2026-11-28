"""Offline-only memory claims vs replayed facts; unknown claims are not errors."""
from collections import Counter
from agent.memory_contract import TASK_OPERATIONS, entity_type, validate_memory

STATE_KEYS = {"clean":"clean_objects", "hot":"hot_objects", "cool":"cool_objects", "on":"toggled_objects"}


def evaluate_memory(memory, truth, task, *, observed_targets=None, replay_steps=None,
                    semantic_observed_targets=None):
    """旧 recall 保持原观察口径；新语义可单独传入完整的公开观察集合。"""
    validate_memory(memory)
    observed_targets = None if observed_targets is None else tuple(observed_targets)
    counts = Counter()
    errors = []
    def check(kind, correct, path, value, expected, critical=False):
        counts[kind + "_claims"] += 1
        counts[kind + "_correct"] += bool(correct)
        if not correct:
            errors.append({"path":path,"claim":value,"truth":expected,"critical":critical})
    target = lambda name: entity_type(name) == task.object_type
    for name, item in memory["objects"].items():
        location = item["location"]
        if location is not None:
            correct_places = truth["object_locations"].get(name, [])
            check("location",location in correct_places,f"/objects/{name}/location",location,correct_places,target(name))
        for state in item["states"]:
            check("state",name in truth[STATE_KEYS[state]],f"/objects/{name}/states",state,
                  name in truth[STATE_KEYS[state]],target(name))
    held = memory["holding"]
    actual_held = truth["held_objects"]
    check("holding",(held in actual_held) if held else not actual_held,"/holding",held,actual_held,True)
    at = memory["at"]
    if at and at != "middle of room":
        check("agent_location",at in truth["at_receptacles"],"/at",at,truth["at_receptacles"])
    for i, search in enumerate(memory["searched"]):
        if search["opened"] is not None:
            opened = search["location"] in truth["opened_receptacles"]
            check("opened",search["opened"]==opened,f"/searched/{i}/opened",search["opened"],opened)
    required_state = {"clean":"clean","heat":"hot","cool":"cool"}.get(TASK_OPERATIONS[task.task_type])
    # Denominator: current truth about target instances encountered in visible
    # feedback so far, plus hand occupancy. Never include unseen targets.
    key_truth = [("holding", None, actual_held)]
    for name in sorted(set(observed_targets or ())):
        if not target(name): continue
        places = truth["object_locations"].get(name, [])
        if places: key_truth.append(("location",name,places))
        if required_state and name in truth[STATE_KEYS[required_state]]:
            key_truth.append(("state",name,required_state))
    recovered=0
    for kind,name,value in key_truth:
        item=memory["objects"].get(name,{})
        recovered += ((held in value if held else not value) if kind=="holding" else
                      item.get("location") in value if kind=="location" else value in item.get("states",[]))
    counts.update(key_recall_denominator=len(key_truth),key_recall_recovered=recovered)
    return {"counts":dict(counts),"errors":errors,"critical_error":any(e["critical"] for e in errors),
            "semantic": _evaluate_semantics(
                memory, truth, task,
                observed_targets if semantic_observed_targets is None else tuple(semantic_observed_targets),
                replay_steps)}


def summarize_memory_checks(checks):
    checks = list(checks)
    counts=Counter()
    for check in checks: counts.update(check["counts"])
    return {"counts":dict(counts),"precision":{
        kind: counts[kind+"_correct"] / counts[kind+"_claims"] if counts[kind+"_claims"] else None
        for kind in ["location","state","holding","agent_location","opened"]},
        "observed_key_recall":counts["key_recall_recovered"]/counts["key_recall_denominator"] if counts["key_recall_denominator"] else None,
        "critical_error_steps":sum(c["critical_error"] for c in checks),
        "semantic": _summarize_semantics(checks)}

SEMANTIC_VERSION = "memory-semantics-v1"
SEMANTIC_KINDS = ("found", "subgoal_binding", "subgoal_completion")
# 来自锁定 ALFWorld 0.4.2 的 gen.constants.MOVABLE_RECEPTACLES；
# 当前 D 的位置投影不含这些容器的 inreceptacleobject 关系。
MOVABLE_RECEPTACLE_TYPES = frozenset({"bowl", "box", "cup", "mug", "plate", "pan", "pot"})


def _verified_history(replay_steps, truth):
    """只有完整且匹配当前评分时点的回放前缀才提供负面历史证据。"""
    if replay_steps is None:
        return None
    rows = list(replay_steps)
    if not rows:
        return None
    required = {"held_objects", "object_locations", "clean_objects", "hot_objects",
                "cool_objects", "toggled_objects"}
    previous = None
    for number, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or row.get("event") != "step"
                or row.get("step") != number or row.get("matches_log") is not True
                or row.get("offline_ground_truth") is not True
                or type(row.get("is_invalid_action")) is not bool
                or not isinstance(row.get("command"), str)):
            return None
        before, after = row.get("truth_before"), row.get("truth_after")
        if (not isinstance(before, dict) or not isinstance(after, dict)
                or not required <= before.keys() or not required <= after.keys()
                or (previous is not None and before != previous)):
            return None
        previous = after
    return rows if previous == truth else None


def _completed_in_history(goal, history, task):
    """按成功事件推进及撤销进度；当前空手不否定历史拿取。"""
    from agent.verifier import parse_action
    obj, instance, kind = goal["object"], goal["instance"], goal["kind"]
    required_state = {"clean": "clean", "heat": "hot", "cool": "cool"}.get(TASK_OPERATIONS[task.task_type])
    completed = False
    for row in history:
        if row["is_invalid_action"]:
            continue
        action = parse_action(row["command"])
        before, after = row["truth_before"], row["truth_after"]
        verb = action["verb"]
        taken = (verb == "take" and action["object"] == obj
                 and obj not in before["held_objects"] and obj in after["held_objects"])
        if kind == "take" and taken:
            completed = True
        elif kind in ("clean", "heat", "cool"):
            state = {"clean": "clean", "heat": "hot", "cool": "cool"}[kind]
            if (verb == kind and action["object"] == obj and action["destination"] == instance
                    and obj in before["held_objects"] and obj in after[STATE_KEYS[state]]):
                completed = True
            opposite = {"heat": ("cool", "cool"), "cool": ("heat", "hot")}.get(kind)
            if (opposite is not None and verb == opposite[0] and action["object"] == obj
                    and obj in before["held_objects"] and obj in after[STATE_KEYS[opposite[1]]]):
                completed = False
        elif kind == "place":
            if taken:
                completed = False
            elif (verb == "move" and action["object"] == obj and action["destination"] == instance
                    and obj in before["held_objects"] and obj not in after["held_objects"]
                    and instance in after["object_locations"].get(obj, [])
                    and (required_state is None or obj in after[STATE_KEYS[required_state]])):
                completed = True
        elif kind == "inspect_light":
            if (verb == "use" and action["object"] == instance
                    and obj in before["held_objects"] and obj in after["held_objects"]
                    and instance in after["toggled_objects"]):
                completed = True
    return completed


def _evaluate_semantics(memory, truth, task, observed_targets, replay_steps):
    from agent.memory_diagnostics import diagnose_memory
    counts = Counter({kind + "_" + field: 0 for kind in SEMANTIC_KINDS
                      for field in ("claims", "evaluated", "correct", "unevaluated")})
    errors, unevaluated = [], []

    def check(kind, correct, path, claim, expected, reason=None):
        counts[kind + "_claims"] += 1
        if correct is None:
            counts[kind + "_unevaluated"] += 1
            unevaluated.append({"kind": kind, "path": path, "reason": reason})
            return
        counts[kind + "_evaluated"] += 1
        counts[kind + "_correct"] += bool(correct)
        if not correct:
            errors.append({"kind": kind, "path": path, "claim": claim, "truth": expected})

    for i, entry in enumerate(memory["searched"]):
        for j, name in enumerate(entry["found"]):
            places = truth["object_locations"].get(name, [])
            nested_projection_gap = entity_type(entry["location"]) in MOVABLE_RECEPTACLE_TYPES
            check("found", None if nested_projection_gap else entry["location"] in places,
                  f"/searched/{i}/found/{j}",
                  {"object": name, "location": entry["location"]}, places,
                  "离线位置投影不含可移动容器的 inreceptacleobject 关系")
    issues = diagnose_memory(memory, task)["issues"]
    history = _verified_history(replay_steps, truth)
    visible_targets = set(observed_targets or ())
    # 显式集合承诺覆盖截至本步的公开观察；部分文本只提供正证据。
    observations_complete = observed_targets is not None
    if history is not None:
        from agent.memory_rules import instances
        replay_observations_complete = all(
            isinstance(row.get(field), str)
            for row in history for field in ("observation_before", "feedback"))
        replay_observations_complete = replay_observations_complete and all(
            row["observation_before"] == previous["feedback"]
            for previous, row in zip(history, history[1:]))
        observations_complete = observations_complete or replay_observations_complete
        for row in history:
            for field in ("observation_before", "feedback"):
                if isinstance(row.get(field), str):
                    visible_targets.update(name for name in instances(row[field])
                                           if entity_type(name) == task.object_type)
    for i, goal in enumerate(memory["subgoals"]):
        if goal["status"] != "done":
            continue
        prefix = f"/memory/subgoals/{i}/"
        binding_issues = [issue["code"] for issue in issues
                          if any(path.startswith(prefix) for path in issue["paths"])]
        check("subgoal_binding", not binding_issues, f"/subgoals/{i}",
              {"object": goal["object"], "instance": goal["instance"]}, binding_issues)
        if goal["object"] is None:
            correct, expected, reason = None, None, "子目标缺少对象绑定，无法核对历史动作"
        elif goal["kind"] in ("clean", "heat", "cool", "place", "inspect_light") and goal["instance"] is None:
            correct, expected, reason = None, None, "子目标缺少工具或目的地绑定，无法核对历史动作"
        elif goal["kind"] == "find":
            correct = (True if goal["object"] in visible_targets else
                       False if observations_complete else None)
            expected = sorted(visible_targets)
            reason = "缺少完整可见观察链，未出现目标不构成反证"
        else:
            correct = _completed_in_history(goal, history, task) if history is not None else None
            expected = "绑定对象及工具或目的地的已验证成功动作"
            reason = "缺少完整、连续且匹配当前时点的已验证回放前缀"
        check("subgoal_completion", correct, f"/subgoals/{i}/status",
              goal["status"], expected, reason)
    return {"version": SEMANTIC_VERSION, "counts": dict(counts),
            "errors": errors, "unevaluated": unevaluated}


def _summarize_semantics(checks):
    counts = Counter({kind + "_" + field: 0 for kind in SEMANTIC_KINDS
                      for field in ("claims", "evaluated", "correct", "unevaluated")})
    for check in checks:
        extension = check.get("semantic")
        if extension is not None and extension.get("version") == SEMANTIC_VERSION:
            counts.update(extension["counts"])
    return {"version": SEMANTIC_VERSION, "counts": dict(counts), "precision": {
        kind: counts[kind + "_correct"] / counts[kind + "_evaluated"]
        if counts[kind + "_evaluated"] else None for kind in SEMANTIC_KINDS}}
