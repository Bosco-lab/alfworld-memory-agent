"""memory-v1 跨字段一致性诊断；只读取公开记忆，不修复事实。"""
from collections import defaultdict
import re

from agent.memory_contract import entity_type, validate_memory

DIAGNOSTICS_VERSION = "memory-consistency-v1"
TOOLS = {"clean": "sinkbasin", "heat": "microwave", "cool": "fridge"}


def diagnose_memory(memory, task=None):
    """返回可审计的问题列表；未知位置与历史拿取不视为矛盾。"""
    validate_memory(memory)
    issues = []

    def add(code, paths, message):
        issues.append({"code": code, "paths": paths, "message": message})

    held = memory["holding"]
    objects = memory["objects"]
    if held is not None:
        if held not in objects:
            add("holding_object_missing", ["/memory/holding", f"/memory/objects/{held}"],
                "手持对象缺少对象记录；此项仅表示记录不完整。")
        elif objects[held]["location"] not in (None, "hand"):
            add("holding_location_conflict", ["/memory/holding", f"/memory/objects/{held}/location"],
                "手持对象的已知位置不是 hand。")
    for name, item in objects.items():
        if item["location"] == "hand" and held != name:
            add("hand_holding_conflict", [f"/memory/objects/{name}/location", "/memory/holding"],
                "对象位置为 hand，但 holding 未绑定该对象。")
    for i, entry in enumerate(memory["searched"]):
        for j, name in enumerate(entry["found"]):
            known = objects.get(name, {}).get("location")
            if known is not None and known != entry["location"]:
                add("found_location_conflict",
                    [f"/memory/searched/{i}/found/{j}", f"/memory/objects/{name}/location"],
                    "搜索记录的正断言与对象的已知位置冲突。")

    stages = defaultdict(list)
    for i, goal in enumerate(memory["subgoals"]):
        path = f"/memory/subgoals/{i}"
        # 只使用规划器已有的明确阶段编号；自定义 id 不按顺序猜测阶段。
        match = re.fullmatch(re.escape(goal["kind"]) + r"([1-9][0-9]*)", goal["id"])
        if match and goal["object"] is not None:
            stages[match.group(1)].append((i, goal))
        if goal["status"] != "done":
            continue
        if goal["object"] is None:
            add("subgoal_object_missing", [path + "/object", path + "/status"],
                "已完成子目标缺少对象绑定；不能据此判断历史动作真假。")
        elif task is not None and entity_type(goal["object"]) != task.object_type:
            add("subgoal_object_type_mismatch", [path + "/object"],
                "已完成子目标绑定的对象类型与任务目标类型不一致。")
        required_type = TOOLS.get(goal["kind"])
        if task is not None:
            if goal["kind"] == "place":
                required_type = task.receptacle_type
            elif goal["kind"] == "inspect_light":
                required_type = task.lamp_type
        needs_instance = goal["kind"] in {*TOOLS, "place", "inspect_light"}
        if needs_instance and goal["instance"] is None:
            add("subgoal_instance_missing", [path + "/instance", path + "/status"],
                "已完成加工、放置或灯光检查子目标缺少工具或目的地绑定。")
        elif required_type is not None and entity_type(goal["instance"]) != required_type:
            add("subgoal_instance_type_mismatch", [path + "/instance"],
                "已完成子目标绑定的工具或目的地类型不符合任务要求。")

    for goals in stages.values():
        if len({g["object"] for _, g in goals}) > 1:
            add("stage_object_conflict", [f"/memory/subgoals/{i}/object" for i, _ in goals],
                "同一明确阶段的子目标绑定了不同对象。")
    if task is not None and task.task_type == "pick_two_obj_and_place":
        places = [(i, g) for i, g in enumerate(memory["subgoals"]) if g["kind"] == "place"]
        complete = [(i, g) for i, g in places if g["status"] == "done" and g["object"] is not None]
        duplicate_indices = set()
        if len({g["object"] for _, g in complete}) < len(complete):
            duplicate_indices.update(i for i, _ in complete)
        # 标准第一阶段仍完成放置时，第二阶段不能把同一物体当作另一件。
        first = next(((i, g) for i, g in complete if g["id"] == "place1"), None)
        if first is not None:
            reused = [i for i, g in enumerate(memory["subgoals"])
                      if g["id"] == f'{g["kind"]}2' and g["status"] == "done"
                      and g["object"] == first[1]["object"]]
            if reused:
                duplicate_indices.update([first[0], *reused])
        if duplicate_indices:
            add("two_object_duplicate",
                [f"/memory/subgoals/{i}/object" for i in sorted(duplicate_indices)],
                "双物体任务的已完成阶段重复绑定仍已放置的第一件对象。")
        bound = [(i, g) for i, g in places if g["instance"] is not None]
        if len({g["instance"] for _, g in bound}) > 1:
            add("two_object_destination_conflict", [f"/memory/subgoals/{i}/instance" for i, _ in bound],
                "双物体任务的放置目的地绑定不一致。")
    return {"version": DIAGNOSTICS_VERSION, "issues": issues, "issue_count": len(issues)}
