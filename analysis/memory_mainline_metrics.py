"""C 主线离线评分 v2；公开证据与离线真值分离，不参与在线更新。"""
from collections import Counter
from copy import deepcopy
import json
import re

from agent.memory_contract import TASK_OPERATIONS, TaskSpec, entity_type, validate_memory
from analysis.memory_accuracy import (
    MOVABLE_RECEPTACLE_TYPES, STATE_KEYS, _completed_in_history,
    evaluate_memory, summarize_memory_checks,
)

VERSION = "c-memory-metrics-v2"
KINDS = ("fact_precision", "binding_type", "binding_instance", "binding_constraints",
         "binding_completeness", "completion_evidence", "key_recall", "history_preservation")
ENTITY = r"[a-z][a-z0-9_]* [1-9][0-9]*"
ITEM = rf"(?:(?:a|an|the) )?{ENTITY}"
ITEMS = rf"(?:nothing|{ITEM}(?:(?:, (?:and )?| and ){ITEM})*)"
MISSING = {"missing": True}
REQUIRED_TRUTH = {"held_objects", "object_locations", "at_receptacles", "opened_receptacles",
                  "clean_objects", "hot_objects", "cool_objects", "toggled_objects"}


def _names(text):
    return list(dict.fromkeys(re.findall(r"\b" + ENTITY + r"\b", text.lower())))


def _metric(checks, kind):
    selected = [c for c in checks if c["kind"] == kind]
    counts = dict(claims=len(selected), evaluated=sum(c["correct"] is not None for c in selected),
                  correct=sum(c["correct"] is True for c in selected),
                  incorrect=sum(c["correct"] is False for c in selected),
                  unevaluated=sum(c["correct"] is None for c in selected))
    counts["rate"] = counts["correct"] / counts["evaluated"] if counts["evaluated"] else None
    if kind == "history_preservation":
        counts["error_rate"] = counts["incorrect"] / counts["evaluated"] if counts["evaluated"] else None
    return counts


def _add(checks, kind, path, actual, expected, correct, *, reason=None, critical=False, source=None):
    assert correct is None or type(correct) is bool
    checks.append(dict(kind=kind, path=path, actual=deepcopy(actual), expected=deepcopy(expected),
                       correct=correct, reason=reason, critical=critical, source=deepcopy(source)))


class PublicEvidence:
    """独立的有限公开句式证据账本；不读取待评分memory或隐藏facts。"""

    def __init__(self):
        self.entities = set()
        self.facts = {}
        self.unsupported = []

    def put(self, kind, entity, field, value, step, sentence):
        self.facts[kind, entity, field] = dict(kind=kind, entity=entity, field=field,
            value=deepcopy(value), source_step=step, source=sentence)

    def contents(self, location, text, step, sentence):
        names = _names(text)
        self.entities.update([location, *names])
        # 完整集合取代此前的部分成员证据，不能重复计入同一found分母。
        for key in list(self.facts):
            if key[0] == "found_member" and key[1] == location:
                self.facts.pop(key)
        self.put("searched", location, "found", sorted(names), step, sentence)
        self.put("searched", location, "step", step, step, sentence)
        self.put("searched", location, "observed_inside", True, step, sentence)
        for name in names:
            self.put("object", name, "location", location, step, sentence)

    def move(self, name, destination, step, sentence):
        self.entities.add(name)
        if destination != "hand": self.entities.add(destination)
        self.put("object", name, "location", destination, step, sentence)
        self.put("root", None, "holding", name if destination == "hand" else None, step, sentence)
        for key, entry in list(self.facts.items()):
            if entry["kind"] == "found_member" and entry["field"] == name:
                self.facts.pop(key)
                continue
            if entry["kind"] != "searched" or entry["field"] != "found": continue
            contents = set(entry["value"])
            contents.discard(name)
            if entry["entity"] == destination: contents.add(name)
            if sorted(contents) != entry["value"]:
                self.put("searched", entry["entity"], "found", sorted(contents), step, sentence)
        if destination != "hand":
            self.put("searched", destination, "last_placed_step", step, step, sentence)
            if ("searched", destination, "found") not in self.facts:
                self.put("found_member", destination, name, True, step, sentence)

    def observe(self, text, step, *, initial=False):
        # 只剥离已知装饰，不把失败命令回显中的实例当作已经观察。
        text = text.strip().lower()
        text = re.sub(r"-= welcome to textworld, alfred! =-", "", text)
        text = re.sub(r"your task is to:[^\n]*", "", text)
        text = re.sub(r"\*+\s*(?:the end|you won!?|you lost!?)\s*\*+", "", text)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]
        context = None
        unsupported = []
        for sentence in sentences:
            if sentence in {"nothing happens.", "you won!", "you lost!"}: continue
            if initial and sentence == "you are in the middle of a room.":
                self.put("root", None, "at", "middle of room", step, sentence)
                # ALFWorld重置的公开协议：初始空手；不是从隐藏facts推断。
                self.put("root", None, "holding", None, step, sentence)
                continue
            match = re.fullmatch(rf"looking quickly around you, you see ({ITEMS})\.", sentence)
            if initial and match:
                self.entities.update(_names(match[1])); continue
            match = re.fullmatch(rf"you arrive at ({ENTITY})\.", sentence)
            if match:
                context = match[1]; self.entities.add(context)
                self.put("root", None, "at", context, step, sentence)
                continue
            match = re.fullmatch(rf"you (open|close) the ({ENTITY})\.", sentence)
            if match:
                context = match[2]; self.entities.add(context)
                self.put("searched", context, "opened", match[1] == "open", step, sentence)
                continue
            match = re.fullmatch(rf"the ({ENTITY}) is (open|closed)\.", sentence)
            if match:
                context = match[1]; self.entities.add(context)
                self.put("searched", context, "opened", match[2] == "open", step, sentence)
                continue
            match = re.fullmatch(rf"on the ({ENTITY}), you see ({ITEMS})\.", sentence)
            if match:
                context = match[1]; self.contents(context, match[2], step, sentence); continue
            match = re.fullmatch(rf"in it, you see ({ITEMS})\.", sentence)
            if match and context:
                self.contents(context, match[1], step, sentence); continue
            match = re.fullmatch(rf"you pick up the ({ENTITY}) from the ({ENTITY})\.", sentence)
            if match:
                self.entities.add(match[2]); self.move(match[1], "hand", step, sentence); continue
            match = re.fullmatch(rf"you move the ({ENTITY}) to the ({ENTITY})\.", sentence)
            if match:
                self.move(match[1], match[2], step, sentence); continue
            match = re.fullmatch(rf"you (clean|heat|cool) the ({ENTITY}) using the ({ENTITY})\.", sentence)
            if match:
                verb, name, tool = match.groups(); self.entities.update([name, tool])
                state = {"clean": "clean", "heat": "hot", "cool": "cool"}[verb]
                opposite = {"hot": "cool", "cool": "hot"}.get(state)
                if opposite: self.facts.pop(("state", name, opposite), None)
                self.put("state", name, state, True, step, sentence); continue
            match = re.fullmatch(rf"you turn (on|off) the ({ENTITY})\.", sentence)
            if match:
                self.entities.add(match[2])
                if match[1] == "on": self.put("state", match[2], "on", True, step, sentence)
                else: self.facts.pop(("state", match[2], "on"), None)
                continue
            match = re.fullmatch(rf"the ({ENTITY}) is (clean|hot|cool|cold)\.", sentence)
            if match:
                name, state = match.groups(); state = "cool" if state == "cold" else state
                self.entities.add(name)
                opposite = {"hot": "cool", "cool": "hot"}.get(state)
                if opposite: self.facts.pop(("state", name, opposite), None)
                self.put("state", name, state, True, step, sentence); continue
            unsupported.append(sentence)
        if unsupported: self.unsupported.append(dict(step=step, fragments=unsupported))


def _memory_value(memory, evidence):
    kind, entity, field = evidence["kind"], evidence["entity"], evidence["field"]
    if kind == "root": return memory.get(field, MISSING)
    if kind == "object": return memory["objects"].get(entity, {}).get(field, MISSING)
    if kind == "state":
        item = memory["objects"].get(entity)
        return field in item["states"] if item is not None else MISSING
    search = next((s for s in memory["searched"] if s["location"] == entity), None)
    if search is None: return MISSING
    if kind == "found_member": return field in search["found"]
    value = search[field]
    return sorted(value) if field == "found" else value


def _location_matches(entity, location, truth):
    if location == "hand":
        return entity in truth["held_objects"] if isinstance(truth.get("held_objects"), list) else None
    if entity_type(location) in MOVABLE_RECEPTACLE_TYPES: return None
    locations = truth.get("object_locations")
    if not isinstance(locations, dict) or entity not in locations or not locations[entity]: return None
    return location in locations[entity]


def _reference_matches(e, truth):
    kind, entity, field, value = (e[k] for k in ("kind", "entity", "field", "value"))
    if kind == "object": return _location_matches(entity, value, truth)
    if kind == "state":
        values = truth.get(STATE_KEYS[field])
        return entity in values if isinstance(values, list) else None
    if kind == "root":
        values = truth.get("held_objects" if field == "holding" else "at_receptacles")
        if not isinstance(values, list): return None
        return (not values if value in (None, "middle of room") else value in values)
    if kind == "found_member": return _location_matches(field, entity, truth)
    if field == "opened":
        values = truth.get("opened_receptacles")
        return value == (entity in values) if isinstance(values, list) else None
    if field == "found":
        locations = truth.get("object_locations")
        if not isinstance(locations, dict) or entity_type(entity) in MOVABLE_RECEPTACLE_TYPES: return None
        actual = sorted(name for name, places in locations.items() if entity in places)
        return actual == value
    # 历史字段仅由已匹配的公开事件证明，不与当前物理facts直接比较。
    return True


def _precision(memory, truth, task, checks):
    def claim(path, actual, expected, correct, critical=False):
        _add(checks, "fact_precision", path, actual, expected, correct, critical=critical,
             reason="缺少可靠事实投影" if correct is None else None)
    held = truth.get("held_objects")
    actual = memory["holding"]
    claim("/holding", actual, held, ((actual in held) if actual else not held)
          if isinstance(held, list) else None, True)
    at = memory["at"]
    if at not in (None, "middle of room"):
        places = truth.get("at_receptacles")
        claim("/at", at, places, at in places if isinstance(places, list) else None)
    for name, item in memory["objects"].items():
        if item["location"] is not None:
            claim(f"/objects/{name}/location", item["location"], truth.get("object_locations", {}).get(name),
                  _location_matches(name, item["location"], truth), entity_type(name) == task.object_type)
        for state in item["states"]:
            values = truth.get(STATE_KEYS[state])
            claim(f"/objects/{name}/states/{state}", True, values,
                  name in values if isinstance(values, list) else None, entity_type(name) == task.object_type)
    for entry in memory["searched"]:
        entity = entry["location"]
        if entry["opened"] is not None:
            values = truth.get("opened_receptacles")
            claim(f"/searched/{entity}/opened", entry["opened"], values,
                  entry["opened"] == (entity in values) if isinstance(values, list) else None, True)
        for name in entry["found"]:
            claim(f"/searched/{entity}/found/{name}", entity, truth.get("object_locations", {}).get(name),
                  _location_matches(name, entity, truth), entity_type(name) == task.object_type)


def _completion_with_projection(goal, history, task):
    """只对新版放置证据保守处理位置投影缺口；旧评分保持原样。"""
    completed = _completed_in_history(goal, history, task)
    if completed or goal["kind"] != "place":
        return completed
    from agent.verifier import parse_action
    obj, destination = goal["object"], goal["instance"]
    required_state = {"clean": "clean", "heat": "hot", "cool": "cool"}.get(
        TASK_OPERATIONS[task.task_type])
    unresolved_place = False
    for row in history:
        if row["is_invalid_action"]:
            continue
        action = parse_action(row["command"])
        before, after = row["truth_before"], row["truth_after"]
        if (action["verb"] == "take" and action["object"] == obj
                and obj not in before["held_objects"] and obj in after["held_objects"]):
            # 随后的重新拿取明确撤销放置，不能被早先的投影缺口掩盖。
            unresolved_place = False
        elif (action["verb"] == "move" and action["object"] == obj
                and action["destination"] == destination
                and obj in before["held_objects"] and obj not in after["held_objects"]):
            state_ok = required_state is None or obj in after[STATE_KEYS[required_state]]
            unresolved_place = state_ok and _location_matches(obj, destination, after) is None
    return None if unresolved_place else False


def _bindings(memory, task, public, history, checks):
    needs = {"clean", "heat", "cool", "place", "inspect_light"}
    tools = {"clean": "sinkbasin", "heat": "microwave", "cool": "fridge",
             "place": task.receptacle_type, "inspect_light": task.lamp_type}
    for goal in memory["subgoals"]:
        path = f"/subgoals/{goal['id']}"
        required = ["object"] + (["instance"] if goal["kind"] in needs else [])
        types_ok = True
        for field in ["object", "instance"]:
            value = goal[field]
            if value is None: continue
            expected_type = task.object_type if field == "object" else tools.get(goal["kind"])
            correct = entity_type(value) == expected_type if expected_type is not None else None
            _add(checks, "binding_type", path + "/" + field, value, expected_type, correct,
                 reason="该子目标未规定instance角色" if correct is None else None, critical=True)
            if correct is False: types_ok = False
        if goal["status"] == "done":
            for field in required:
                _add(checks, "binding_completeness", path + "/" + field, goal[field], "非空",
                     goal[field] is not None, critical=True)
        declared = [goal[k] for k in required if goal[k] is not None]
        complete = all(goal[k] is not None for k in required)
        evidence = None
        reason = "没有足够公开实例证据"
        if not types_ok:
            evidence, reason = False, "绑定类型与公开任务不符"
        elif complete:
            if goal["status"] == "done" and goal["kind"] != "find":
                if REQUIRED_TRUTH <= history[-1]["truth_after"].keys() and all(
                    REQUIRED_TRUTH <= h["truth_before"].keys() and REQUIRED_TRUTH <= h["truth_after"].keys()
                    for h in history
                ):
                    evidence = _completion_with_projection(goal, history, task)
                    reason = ("放置位置缺少可靠事实投影" if evidence is None else
                              "完整回放中的成功事件、绑定对象与工具/目的地")
            elif all(name in public.entities for name in declared):
                evidence, reason = True, "任务类型匹配且具体实例已公开出现；todo不证明已经完成"
        elif declared and goal["status"] != "done":
            # todo允许部分未来绑定；只评价已声明部分，不补未知字段。
            if all(name in public.entities for name in declared):
                evidence, reason = True, "已声明实例有公开依据；未声明字段不作完成承诺"
        if declared:
            _add(checks, "binding_instance", path, {k: goal[k] for k in required},
                 reason, evidence, reason=reason, critical=True)
        if goal["status"] == "done":
            # 完成证据只问“绑定实例的该事件是否发生”，不与任务类型正确性混用。
            completion = None
            completion_reason = "完成目标缺少必要绑定或可验证历史"
            if complete:
                if goal["kind"] == "find":
                    completion = True if goal["object"] in public.entities else None
                    completion_reason = "绑定实例的公开发现证据，不代表符合任务类型"
                elif all(REQUIRED_TRUTH <= h["truth_before"].keys()
                         and REQUIRED_TRUTH <= h["truth_after"].keys() for h in history):
                    completion = _completion_with_projection(goal, history, task)
                    completion_reason = ("放置位置缺少可靠事实投影" if completion is None else
                                         "绑定实例的成功事件证据，不代表目标绑定正确")
            _add(checks, "completion_evidence", path + "/status", "done", completion_reason,
                 completion, reason=completion_reason, critical=True)

    # 精确阶段id才可推断阶段关系，不按数组位置猜自定义id。
    stages = {}
    for goal in memory["subgoals"]:
        match = re.fullmatch(re.escape(goal["kind"]) + r"([1-9][0-9]*)", goal["id"])
        if match and goal["object"] is not None:
            stages.setdefault(match[1], set()).add(goal["object"])
    for phase, objects in stages.items():
        _add(checks, "binding_constraints", f"/subgoals/phase{phase}", sorted(objects),
             "同阶段相同对象", len(objects) <= 1, critical=True)
    if task.task_type == "pick_two_obj_and_place":
        if stages.get("1") and stages.get("2"):
            _add(checks, "binding_constraints", "/subgoals/two_objects",
                 {k: sorted(v) for k, v in stages.items()}, "两个阶段的对象实例不同",
                 not bool(stages["1"] & stages["2"]), critical=True)
        places = [g["instance"] for g in memory["subgoals"]
                  if g["kind"] == "place" and g["instance"] is not None]
        if len(places) > 1:
            _add(checks, "binding_constraints", "/subgoals/two_destinations", places,
                 "同一目的地实例", len(set(places)) == 1, critical=True)


def _public_checks(before, after, prior, public, truth_before, truth_after, task, checks):
    for key, e in sorted(public.facts.items(), key=lambda pair: str(pair[0])):
        # 目标物体位置/正状态＋手持/位置＋全部明确搜索记录；不把未见目标补入。
        if e["kind"] in {"object", "state"} and entity_type(e["entity"]) != task.object_type:
            continue
        actual = _memory_value(after, e)
        reference = _reference_matches(e, truth_after)
        path = "/" + "/".join(str(x) for x in key if x is not None)
        _add(checks, "key_recall", path, actual, e["value"],
             actual == e["value"] if reference is True else None,
             reason=None if reference is True else "公开证据已过时或当前投影不足，不能评价召回",
             critical=True, source=e)
        old = prior.get(key)
        # 只查有正确前态和仍有效公开参照的保留机会。合法纠正旧污染不受罚。
        if old is None or old["value"] != e["value"]: continue
        if e["kind"] not in {"state", "searched"}: continue
        if e["kind"] == "searched" and e["field"] not in {
            "step", "observed_inside", "last_placed_step", "found"
        }: continue
        if _memory_value(before, old) != old["value"]: continue
        if _reference_matches(old, truth_before) is not True or reference is not True: continue
        _add(checks, "history_preservation", path, actual, old["value"],
             actual == old["value"], critical=True, source=old)


def _validate_inputs(rows, replay, report):
    json.dumps([rows, replay, report], allow_nan=False)
    if not rows or report.get("status") != "matched" or report.get("replay_matched") is not True:
        raise ValueError("要求非空且精确匹配的完整回放")
    if report.get("matched_steps") != len(rows) or report.get("expected_steps") != len(rows):
        raise ValueError("回放步数与日志不一致")
    initial = [r for r in replay if r.get("event") == "initial"]
    steps = [r for r in replay if r.get("event") == "step"]
    if len(initial) != 1 or len(steps) != len(rows) or initial[0].get("offline_ground_truth") is not True:
        raise ValueError("缺少唯一初始回放或完整逐步回放")
    if initial[0].get("step") != 0 or initial[0].get("feedback") != rows[0].get("observation"):
        raise ValueError("初始观察与回放不匹配")
    previous_truth = initial[0]["truth"]
    previous_memory = None
    previous_feedback = initial[0]["feedback"]
    for number, (row, record) in enumerate(zip(rows, steps), 1):
        if row.get("step") != number or record.get("step") != number:
            raise ValueError("步骤必须从1开始连续")
        if record.get("offline_ground_truth") is not True or record.get("matches_log") is not True:
            raise ValueError("回放步骤未经精确匹配")
        if type(row.get("is_invalid_action")) is not bool:
            raise ValueError("动作有效性必须显式记录为布尔值")
        for field, replay_field in [("command", "command"), ("observation", "observation_before"),
                                    ("feedback", "feedback"), ("is_invalid_action", "is_invalid_action")]:
            if row.get(field) != record.get(replay_field):
                raise ValueError(f"回放{field}与日志不一致")
        if row["observation"] != previous_feedback or record["truth_before"] != previous_truth:
            raise ValueError("回放观察或真值链不连续")
        for key in ["task_spec", "run_key", "group", "task_id", "config_id"]:
            if row.get(key) != rows[0].get(key):
                raise ValueError(f"同一日志混入不同{key}")
        validate_memory(row["memory_before"]); validate_memory(row["memory_after"])
        if previous_memory is not None and row["memory_before"] != previous_memory:
            raise ValueError("记忆前后链不连续")
        update = row.get("memory_update")
        if not isinstance(update, dict) or type(update.get("failed")) is not bool:
            raise ValueError("缺少显式memory_update.failed；不能猜测旧格式的失败分母")
        if not isinstance(update.get("diagnostics"), dict) or not isinstance(update.get("illegal_operations"), list):
            raise ValueError("更新诊断或非法操作列表缺失")
        if update["failed"] and row["memory_after"] != row["memory_before"]:
            raise ValueError("失败更新违反保持原记忆合同")
        if "skipped" in update["diagnostics"]:
            if (update["diagnostics"]["skipped"] != "episode_over" or number != len(rows)
                    or update["failed"] or update["illegal_operations"]
                    or row["memory_before"] != row["memory_after"]):
                raise ValueError("仅允许末步episode_over跳过，且必须保持原记忆、无失败或非法条目")
        previous_truth, previous_memory, previous_feedback = record["truth_after"], row["memory_after"], row["feedback"]
    return steps


def _finish_updates(counter, reasons):
    data = dict(counter)
    data["failure_reasons"] = dict(sorted(reasons.items()))
    data["failure_rate"] = data["failed"] / data["expected"] if data["expected"] else None
    data["updates_with_illegal_rate"] = (data["updates_with_illegal"] / data["model_updates"]
                                        if data["model_updates"] else None)
    denominator = data["operations_proposed"]
    data["illegal_operation_rate"] = (data["illegal_operations"] / denominator
        if denominator and data["unknown_operation_denominator_updates"] == 0 else None)
    data["operation_rate_status"] = (
        "not_applicable" if data["model_updates"] == 0 else
        "unknown_denominator" if data["unknown_operation_denominator_updates"] else
        "empty_denominator" if not denominator else "evaluated")
    return data


def evaluate_episode(rows, replay_records, replay_report):
    """只读完整memory-loop日志及已经匹配的回放；结果不反馈给Agent。"""
    records = _validate_inputs(rows, replay_records, replay_report)
    task = TaskSpec(**rows[0]["task_spec"])
    public = PublicEvidence()
    public.observe(rows[0]["observation"], 0, initial=True)
    all_checks, steps, old_checks = [], [], []
    # 旧展示分支显式复用原工具的名称抽取策略，仅保留历史可比结果。
    from agent.memory_rules import instances as legacy_instances
    old_observed = set()
    old_semantic_observed = {n for n in legacy_instances(rows[0]["observation"])
                             if entity_type(n) == task.object_type}
    counts = Counter({name: 0 for name in (
        "logged_steps", "skipped", "expected", "failed", "model_updates",
        "updates_with_illegal", "illegal_operations", "operations_proposed",
        "unknown_operation_denominator_updates")})
    reasons = Counter()
    critical_steps = []
    for row, record in zip(rows, records):
        number = row["step"]
        prior = deepcopy(public.facts)
        public.observe(row["feedback"], number)
        old_observed.update(n for n in legacy_instances(row["feedback"])
                            if entity_type(n) == task.object_type)
        old_semantic_observed.update(old_observed)
        update, checks = row["memory_update"], []
        counts["logged_steps"] += 1
        skipped = update["diagnostics"].get("skipped")
        if skipped:
            counts["skipped"] += 1
        else:
            counts["expected"] += 1
            counts["failed"] += update["failed"]
            if update["failed"]: reasons[str(update.get("reason") or "未记录原因")] += 1
            if str(row.get("group", "")).startswith("M4"):
                counts["model_updates"] += 1
                rejected = len(update["illegal_operations"])
                counts["illegal_operations"] += rejected
                counts["updates_with_illegal"] += bool(rejected)
                proposed = update["diagnostics"].get("operations_proposed")
                if type(proposed) is int and proposed >= 0:
                    if rejected > proposed: raise ValueError("非法条目多于模型提出操作数")
                    counts["operations_proposed"] += proposed
                else:
                    counts["unknown_operation_denominator_updates"] += 1
            before, after, truth = row["memory_before"], row["memory_after"], record["truth_after"]
            _precision(after, truth, task, checks)
            _bindings(after, task, public, records[:number], checks)
            _public_checks(before, after, prior, public, record["truth_before"], truth, task, checks)
            # 旧指标只保留原算法，不用新增分母回写旧版本。
            if REQUIRED_TRUTH <= truth.keys():
                old_checks.append(evaluate_memory(after, truth, task, observed_targets=old_observed,
                                  replay_steps=records[:number],
                                  semantic_observed_targets=old_semantic_observed))
            if any(c["critical"] and c["correct"] is False for c in checks): critical_steps.append(number)
            all_checks.extend(checks)
        steps.append(dict(step=number, skipped=skipped or None, checks=checks,
                          public_entities=sorted(public.entities),
                          public_evidence=sorted(deepcopy(list(public.facts.values())),
                                                 key=lambda e: (e["kind"], str(e["entity"]), e["field"]))))
    longest = current = previous = 0
    for step in critical_steps:
        current = current + 1 if step == previous + 1 else 1
        previous = step; longest = max(longest, current)
    result = dict(
        schema_version=VERSION, run_key=rows[0]["run_key"], group=rows[0].get("group"),
        config_id=rows[0].get("config_id"), task_id=rows[0].get("task_id"), split=rows[0].get("split"),
        source_log_sha256=replay_report.get("source_log_sha256"),
        gamefile_sha256=replay_report.get("gamefile_sha256"),
        scored_steps=counts["expected"], updates=_finish_updates(counts, reasons),
        metrics={kind: _metric(all_checks, kind) for kind in KINDS},
        critical_errors=dict(first_step=critical_steps[0] if critical_steps else None,
                             step_numbers=critical_steps, affected_steps=len(critical_steps),
                             longest_consecutive_steps=longest,
                             interpretation="已核对的关键事实/召回/目标/保持问题；连续步数不是因果影响"),
        public_evidence_coverage=dict(
            unsupported_steps=[x["step"] for x in public.unsupported],
            unsupported_fragments=public.unsupported,
            scope="有限明确公开句式；未覆盖反馈及过时/缺失投影不得冒充完整召回"),
        legacy_v1=dict(evaluated_steps=len(old_checks),
                       summary=summarize_memory_checks(old_checks) if old_checks else None),
        steps=steps, api_requests=0)
    json.dumps(result, allow_nan=False)
    return result


def summarize_episodes(episodes):
    """按原始计数微平均，另列受影响局数；空分母保持null。"""
    episodes = list(episodes)
    metrics = {}
    for kind in KINDS:
        sums = {key: sum(ep["metrics"][kind][key] for ep in episodes)
                for key in ("claims", "evaluated", "correct", "incorrect", "unevaluated")}
        sums["rate"] = sums["correct"] / sums["evaluated"] if sums["evaluated"] else None
        if kind == "history_preservation":
            sums["error_rate"] = sums["incorrect"] / sums["evaluated"] if sums["evaluated"] else None
        metrics[kind] = sums
    counter = Counter()
    reasons = Counter()
    for ep in episodes:
        counter.update({k: v for k, v in ep["updates"].items() if type(v) is int})
        reasons.update(ep["updates"]["failure_reasons"])
    if not episodes:
        counter.update({key: 0 for key in ("logged_steps", "skipped", "expected", "failed",
            "model_updates", "updates_with_illegal", "illegal_operations", "operations_proposed",
            "unknown_operation_denominator_updates")})
    return dict(schema_version=VERSION, episodes=len(episodes), metrics=metrics,
                updates=_finish_updates(counter, reasons),
                episodes_with_failed_update=sum(ep["updates"]["failed"] > 0 for ep in episodes),
                episodes_with_illegal_operation=sum(ep["updates"]["illegal_operations"] > 0 for ep in episodes),
                episodes_with_critical_error=sum(ep["critical_errors"]["first_step"] is not None for ep in episodes))
