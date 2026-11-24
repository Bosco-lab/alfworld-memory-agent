"""Offline-only memory claims vs replayed facts; unknown claims are not errors."""
from collections import Counter
from agent.memory_contract import TASK_OPERATIONS, entity_type, validate_memory

STATE_KEYS = {"clean":"clean_objects", "hot":"hot_objects", "cool":"cool_objects", "on":"toggled_objects"}


def evaluate_memory(memory, truth, task, *, observed_targets=()):
    validate_memory(memory)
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
    for name in sorted(set(observed_targets)):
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
    return {"counts":dict(counts),"errors":errors,"critical_error":any(e["critical"] for e in errors)}


def summarize_memory_checks(checks):
    counts=Counter()
    for check in checks: counts.update(check["counts"])
    return {"counts":dict(counts),"precision":{
        kind: counts[kind+"_correct"] / counts[kind+"_claims"] if counts[kind+"_claims"] else None
        for kind in ["location","state","holding","agent_location","opened"]},
        "observed_key_recall":counts["key_recall_recovered"]/counts["key_recall_denominator"] if counts["key_recall_denominator"] else None,
        "critical_error_steps":sum(c["critical_error"] for c in checks)}
