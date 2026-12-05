"""基于正式 4,360 局轨迹的零 API 反事实 Verifier 分析脚本。

功能说明（零线上 LLM 调用、不改任何冻结源码与原始日志）：
1. 启动时通过 agent.verifier_profile.load_verifier_profile 校验 51 个冻结源码与配置指纹；
2. 对 M4-V（542 局）与 M5-V（274 局）全部决策步精确复现线上 verifier-v3 原始打分与选择（100% 校验）；
3. 分两组开展反事实重打分（固定日志候选池，调用完全相同的 select_action(..., verifier_version='verifier-v3')）：
   - M4-V：用 C 的确定性规则记忆器 RuleMemory（M5）在 M4-V 自身历史动作与反馈上重建“无 LLM 写错的规则记忆”；
   - M5-V：用离线 ReplaySlotEnv 逐局精确重放获取 TextWorld PDDL 事实，构造“截至当前步已观测的真值记忆”；
4. 统计并输出：改选率、整体误罚率/漏罚率、记忆写错造成的误罚比例、记忆缺失造成的漏罚比例，以及分规则/分 Split 归因明细与代表性案例。
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

# 确保可直接以脚本方式运行并导入仓库内模块
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.env import normalize_command
from agent.memory import RuleMemory
from agent.memory_contract import TASK_OPERATIONS, TaskSpec, entity_type, validate_memory
from agent.memory_rules import instances
from agent.plan import build_plan
from agent.prompts import split_initial_observation
from agent.replay import ReplaySlotEnv, replay_trajectory
from agent.verifier import (
    RULES,
    _binding,
    _navigation_purpose,
    _pending_operation,
    _states,
    detect_inconsistency,
    memory_signature,
    parse_action,
    record_transition,
    select_action,
)
from agent.verifier_profile import load_verifier_profile

DEFAULT_LOG_DIR = (
    REPO_ROOT
    / "logs"
    / "formal_4360_s100_20261202-p3-memory-p3-memory-render-v1-verifier-v3-freeze-r2"
)
DEFAULT_PROFILE = REPO_ROOT / "configs" / "verifier_final_v3_r2.json"
DEFAULT_OUTPUT_JSON = (
    REPO_ROOT / "reports" / "a_counterfactual_v3_r2_20261205" / "counterfactual_v3_r2_20261205.json"
)
DEFAULT_OUTPUT_MD = (
    REPO_ROOT / "reports" / "a_counterfactual_v3_r2_20261205" / "counterfactual_v3_r2_20261205.md"
)

OP_STATE = {"clean": "clean", "heat": "hot", "cool": "cool"}
STATE_KEYS = {"clean": "clean_objects", "hot": "hot_objects", "cool": "cool_objects", "on": "toggled_objects"}
MOVABLE_RECEPTACLE_TYPES = {
    "bowl", "box", "plate", "pot", "pan", "mug", "cup", "vase", "basket",
}

# 每个 M5-V 工作进程持有一个复用的 ReplaySlotEnv 实例，避免重复启动 TextWorld 进程开销
_WORKER_ENV: ReplaySlotEnv | None = None
_WORKER_DATA_DIR: Path | None = None


def _init_replay_worker(data_dir_str: str) -> None:
    """在子进程启动时初始化可复用的 ReplaySlotEnv。"""
    global _WORKER_ENV, _WORKER_DATA_DIR
    _WORKER_DATA_DIR = Path(data_dir_str)
    _WORKER_ENV = ReplaySlotEnv()


def _extract_initial_receptacles(room_text: str) -> list[str]:
    """与 agent/memory_loop.py 保持一致，从初始房间描述抽取容器实例列表。"""
    return list(dict.fromkeys(re.findall(r"\b[a-z][a-z0-9_]* [1-9][0-9]*\b", room_text)))


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class ObservedTruthMemoryBuilder:
    """基于精确回放的 TextWorld PDDL 真值，构造仅含“截至当前步公开已观测信息”的 memory-v1 状态。

    严格原则：
    1. 绝不向当前步记忆泄漏未打开/未到达容器内的隐藏物体；
    2. 实体位置、手持物、物品状态（clean/hot/cool/on）均直接以回放真值 truth_before 为准；
    3. 容器搜索状态 searched 与子目标 subgoals 按已执行动作、公开观察及回放真值共同对齐，避免虚增差异。
    """

    def __init__(self, task_spec: TaskSpec, plan_subgoals: list[dict[str, Any]], initial_obs: str, init_truth: dict[str, Any]):
        self.task = task_spec
        self.subgoals = deepcopy(plan_subgoals)
        self.failures: list[dict[str, Any]] = []
        self.observed_objects: dict[str, tuple[int, str]] = {}  # obj -> (首次/最近观测步, 来源)
        self.observed_location_hints: dict[str, str] = {}  # obj -> 公开观测到的最近所在容器
        self.searched_meta: dict[str, dict[str, Any]] = {}
        self.at: str = "middle of room"
        self.nested_null_location_count: int = 0

        # 解析初始观测中出现的实体（只包含初始可见范围，不窥探未开抽屉）
        self._ingest_observation(initial_obs, step=0, source="initial_observation", truth=init_truth, command="look")

    def _mark_observed(self, name: str, step: int, source: str) -> None:
        if entity_type(name) is None:
            return
        self.observed_objects[name] = (step, source)

    def _ensure_search(self, loc: str, step: int) -> dict[str, Any]:
        if loc not in self.searched_meta:
            self.searched_meta[loc] = {
                "location": loc,
                "step": step,
                "observed_inside": False,
                "opened": None,
                "last_placed_step": None,
            }
        return self.searched_meta[loc]

    def _ingest_observation(self, text: str, *, step: int, source: str, truth: dict[str, Any], command: str) -> None:
        """从单步公开文本中提取新近可见的实体与容器检查状态（不依赖未公开事实）。"""
        lower = text.strip().lower()
        if source == "initial_observation":
            lower, _, _ = lower.partition("your task is to:")
        lower = re.sub(r"-=.*?=-", "", lower).strip()

        if "you are in the middle of a room" in lower:
            self.at = "middle of room"

        # 所有公开提到的带编号实体，凡在当前真值中属于物体/灯具/持有物或后续有实体归属的，纳入已观测集合
        truth_locs = truth.get("object_locations", {})
        truth_held = set(truth.get("held_objects", []))
        for name in instances(lower):
            if name in truth_locs or name in truth_held or name in self.observed_objects:
                self._mark_observed(name, step, source)
            else:
                # 可能是地面的可交互物、开关或可移动容器，若未见于 receptacle_locations 也记录为已知实体
                if name not in truth.get("receptacle_locations", {}):
                    self._mark_observed(name, step, source)

        facing = re.search(r"you are facing the (.*?)\. next to it, you see (.*?)\.", lower)
        if facing:
            for obj in instances(facing[2]):
                self._mark_observed(obj, step, source)

        arrive = re.search(r"you arrive at ([a-z][a-z0-9_]* [1-9][0-9]*)\.", lower)
        if arrive:
            self.at = arrive[1]
            self._ensure_search(arrive[1], step)

        for opened_val, pat in (
            (True, r"you open the ([a-z][a-z0-9_]* [1-9][0-9]*)\."),
            (False, r"you close the ([a-z][a-z0-9_]* [1-9][0-9]*)\."),
        ):
            m_open = re.search(pat, lower)
            if m_open:
                self._ensure_search(m_open[1], step)["opened"] = opened_val

        for m_closed in re.finditer(r"the ([a-z][a-z0-9_]* [1-9][0-9]*) is closed\.", lower):
            self._ensure_search(m_closed[1], step)["opened"] = False

        # 容器内部可见模板（与 agent/memory_rules.py 完全一致）
        for idx, pat in enumerate((
            r"the ([a-z][a-z0-9_]* [1-9][0-9]*) is open\. in it, you see (.*?)\.",
            r"on the ([a-z][a-z0-9_]* [1-9][0-9]*), you see (.*?)\.",
            r"this is a normal ([a-z][a-z0-9_]* [1-9][0-9]*)\. in it, you see (.*?)\.",
        )):
            for m_see in re.finditer(pat, lower):
                loc = m_see[1]
                entry = self._ensure_search(loc, step)
                entry["step"] = step
                entry["observed_inside"] = True
                if idx == 0:
                    entry["opened"] = True
                for obj in instances(m_see[2]):
                    self._mark_observed(obj, step, source)
                    self.observed_location_hints[obj] = loc

    def _update_subgoals_from_step(
        self,
        *,
        row: dict[str, Any],
        truth_before: dict[str, Any],
        truth_after: dict[str, Any],
    ) -> None:
        """基于本步已验证回放事实推进真值子目标状态。"""
        act = parse_action(row["command"])
        verb, obj, dest = act["verb"], act["object"], act["destination"]
        spec = self.task
        op_needed = TASK_OPERATIONS[spec.task_type]

        def phase() -> int:
            if spec.task_type == "pick_two_obj_and_place":
                p1 = next(g for g in self.subgoals if g["id"] == "place1")
                return 2 if p1["status"] == "done" else 1
            return 1

        def mark(kind: str, ph: int, target_obj: str | None, instance: str | None = None) -> None:
            goal = next((g for g in self.subgoals if g["id"] == f"{kind}{ph}"), None)
            if goal is not None:
                goal.update(status="done", object=target_obj, instance=instance)

        # 1. 处理开灯检视完成条件
        if verb == "use" and entity_type(obj) == spec.lamp_type:
            held_now = truth_after.get("held_objects", [])
            if held_now and entity_type(held_now[0]) == spec.object_type and obj in truth_after.get("toggled_objects", []):
                mark("inspect_light", 1, held_now[0], obj)

        # 2. 若本步成功拿取目标物
        if verb == "take" and entity_type(obj) == spec.object_type and obj in truth_after.get("held_objects", []):
            # 若原先在 pick_two_obj_and_place 中标记为已放置，重拿时回退为 todo
            for g in self.subgoals:
                if g["kind"] == "place" and g["object"] == obj and g["status"] == "done":
                    g["status"] = "todo"
            ph = phase()
            mark("find", ph, obj)
            mark("take", ph, obj)
            if op_needed is not None:
                req_state = OP_STATE[op_needed]
                if obj in truth_after.get(STATE_KEYS[req_state], []):
                    # 已知物体在真值上已具备目标加工态
                    existing_proc = next((g for g in self.subgoals if g["id"] == f"{op_needed}{ph}"), None)
                    if existing_proc is not None and existing_proc["status"] != "done":
                        existing_proc.update(status="done", object=obj, instance=existing_proc.get("instance"))
                else:
                    for g in self.subgoals:
                        if g["id"] == f"{op_needed}{ph}" and g["object"] not in (None, obj):
                            g.update(status="todo", object=obj, instance=None)

        # 3. 加工事件（以 PDDL 真值状态落盘为准）
        if verb in ("clean", "heat", "cool") and entity_type(obj) == spec.object_type:
            st = OP_STATE[verb]
            if obj in truth_after.get(STATE_KEYS[st], []):
                ph = phase()
                if verb == op_needed:
                    mark(verb, ph, obj, dest)
                opposite = {"heat": "cool", "cool": "heat"}.get(verb)
                for g in self.subgoals:
                    if g["kind"] == opposite and g["object"] == obj:
                        g["status"] = "todo"

        # 4. 放置事件（以动作前在手、动作后落在目标容器内为准）
        if (
            not row.get("is_invalid_action")
            and verb == "move"
            and entity_type(obj) == spec.object_type
            and obj in truth_before.get("held_objects", [])
            and dest in truth_after.get("object_locations", {}).get(obj, [])
        ):
            self.observed_location_hints[obj] = dest
            # 无论是否最终容器类型，都记录容器最近放置步数（与 R2 no_later_placement 口径一致）
            self._ensure_search(dest, row["step"])["last_placed_step"] = row["step"]
            if entity_type(dest) == spec.receptacle_type:
                req_state = OP_STATE.get(op_needed) if op_needed else None
                state_ok = req_state is None or obj in truth_after.get(STATE_KEYS[req_state], [])
                if state_ok:
                    ph = phase()
                    if spec.task_type == "pick_two_obj_and_place" and ph == 2:
                        p1 = next(g for g in self.subgoals if g["id"] == "place1")
                        if dest == p1["instance"] and obj != p1["object"]:
                            mark("place", 2, obj, dest)
                    else:
                        mark("place", ph, obj, dest)
                        if spec.task_type == "pick_two_obj_and_place" and ph == 1:
                            next(g for g in self.subgoals if g["id"] == "place2")["instance"] = dest

        # 5. 若公开观测已经看到了任意未保护的目标物体，更新当前阶段 find
        ph_now = phase()
        if not any(g["id"] == f"take{ph_now}" and g["status"] == "done" for g in self.subgoals):
            protected = {g["object"] for g in self.subgoals if g["kind"] == "place" and g["status"] == "done"}
            for name in sorted(self.observed_objects):
                if entity_type(name) == spec.object_type and name not in protected:
                    mark("find", ph_now, name)
                    break

    def build_memory(self, truth: dict[str, Any]) -> dict[str, Any]:
        """按给定时间点的 PDDL 真值与已观测集合，组装严格的 memory-v1 字典。"""
        held_list = list(truth.get("held_objects", []))
        holding = held_list[0] if held_list else None
        at_receps = list(truth.get("at_receptacles", []))
        if not at_receps:
            at_val = "middle of room"
        elif self.at in at_receps:
            at_val = self.at
        else:
            at_val = at_receps[0]

        # 只包含目前已通过公开交互观测到（或正在手里）的实体，杜绝上帝视角泄漏
        visible_entities = set(self.observed_objects) | set(held_list)
        truth_locs = truth.get("object_locations", {})
        clean_set = set(truth.get("clean_objects", []))
        hot_set = set(truth.get("hot_objects", []))
        cool_set = set(truth.get("cool_objects", []))
        on_set = set(truth.get("toggled_objects", []))
        opened_set = set(truth.get("opened_receptacles", []))

        objects_dict: dict[str, Any] = {}
        for name in sorted(visible_entities):
            # 容器本身不放在 objects 里（除非是台灯或兼作开关/可携带物等在 memory 中追踪的对象）
            if name in truth.get("receptacle_locations", {}) and name not in truth_locs and name not in on_set:
                continue
            step_seen, src = self.observed_objects.get(name, (0, "feedback"))
            if name in held_list:
                loc: str | None = "hand"
            else:
                locs = truth_locs.get(name, [])
                if locs:
                    # 若物品对应多个共置容器，优先选用公开观测一致的容器，不随意取字母序首项
                    hint = self.observed_location_hints.get(name)
                    loc = hint if hint in locs else locs[0]
                else:
                    loc = None
                    if name in self.observed_objects and entity_type(name) not in MOVABLE_RECEPTACLE_TYPES:
                        self.nested_null_location_count += 1
            states: list[str] = []
            if name in clean_set:
                states.append("clean")
            if name in hot_set:
                states.append("hot")
            elif name in cool_set:
                states.append("cool")
            if name in on_set:
                states.append("on")
            objects_dict[name] = {
                "location": loc,
                "states": states,
                "last_seen": step_seen,
                "source": src,
            }

        searched_list: list[dict[str, Any]] = []
        for loc in sorted(self.searched_meta):
            meta = self.searched_meta[loc]
            if meta["observed_inside"]:
                found = sorted(
                    obj for obj in visible_entities
                    if loc in truth_locs.get(obj, [])
                )
            else:
                found = []
            opened_val = meta["opened"]
            if opened_val is not None:
                opened_val = loc in opened_set
            searched_list.append({
                "location": loc,
                "step": meta["step"],
                "observed_inside": bool(meta["observed_inside"]),
                "opened": opened_val,
                "found": found,
                "last_placed_step": meta["last_placed_step"],
            })

        memory = {
            "schema_version": "memory-v1",
            "at": at_val,
            "holding": holding,
            "objects": objects_dict,
            "searched": searched_list,
            "subgoals": deepcopy(self.subgoals),
            "failures": deepcopy(self.failures),
        }
        validate_memory(memory)
        return memory

    def advance(self, *, row: dict[str, Any], truth_before: dict[str, Any], truth_after: dict[str, Any]) -> None:
        """应用单步真实动作结果并更新公开观测与真值子目标。"""
        step = row["step"]
        if row.get("is_invalid_action") or "nothing happens" in row.get("feedback", "").lower():
            self.failures.append({
                "command": normalize_command(row["command"]),
                "step": step,
                "condition": "invalid_action",
            })
        self._ingest_observation(
            row["feedback"],
            step=step,
            source="feedback",
            truth=truth_after,
            command=row["command"],
        )
        self._update_subgoals_from_step(row=row, truth_before=truth_before, truth_after=truth_after)


def _r2_snapshot(cmd: str, task: TaskSpec, mem: dict[str, Any], hist: list[dict[str, Any]], init_receps: list[str]) -> dict[str, Any]:
    """抽取决定 R2 触发与 _navigation_purpose 豁免的记忆快照。"""
    dest = parse_action(cmd)["destination"]
    search_entry = next((s for s in mem["searched"] if s["location"] == dest), None)
    searched_empty_ready = False
    if search_entry is not None:
        no_later_placement = (
            search_entry["last_placed_step"] is None or search_entry["last_placed_step"] <= search_entry["step"]
        )
        no_known_target = not any(
            entity_type(name) == task.object_type and item["location"] == dest
            for name, item in mem["objects"].items()
        )
        searched_empty_ready = bool(
            search_entry["observed_inside"]
            and not any(entity_type(name) == task.object_type for name in search_entry["found"])
            and no_later_placement
            and no_known_target
        )
    held_is_target = entity_type(mem["holding"]) == task.object_type
    exemption = _navigation_purpose(dest, task, mem, hist)
    lamp_at_dest = bool(
        task.lamp_type
        and any(
            entity_type(name) == task.lamp_type and item["location"] == dest
            for name, item in mem["objects"].items()
        )
    )
    return {
        "dest": dest,
        "searched_exists": search_entry is not None,
        "observed_inside": None if search_entry is None else search_entry["observed_inside"],
        "searched_empty_ready": searched_empty_ready,
        "holding": mem["holding"],
        "held_is_target": held_is_target,
        "lamp_at_dest": lamp_at_dest,
        "exemption": exemption,
        "searched_map": {s["location"]: s["observed_inside"] for s in mem["searched"]},
    }


def _classify_penalty_diff(
    *,
    kind: str,  # "orig_only"（误罚）或 "cf_only"（漏罚）
    rule: str,
    command: str,
    task: TaskSpec,
    mem_orig: dict[str, Any],
    mem_cf: dict[str, Any],
    hist_orig: list[dict[str, Any]],
    hist_cf: list[dict[str, Any]],
    admissible: list[str],
    initial_receptacles: list[str],
) -> tuple[str, str]:
    """对每起误罚（orig_only）或漏罚（cf_only）执行确定性规则归因。

    返回 (cause_category, cause_detail)：
      - memory_wrong：原始记忆写错了事实（如错误位置、错误状态、错误绑定、误标容器空搜、虚假不自洽）
      - memory_missing：原始记忆漏记了已观测或已发生的事实（如漏记状态、漏记搜索、漏记目标、漏记绑定）
      - both：写错与缺失在同一触发判断上并存
      - history_drift：当前步记忆一致，仅历史 5 步窗口签名在前面某步记忆差异下产生漂移
    """
    act = parse_action(command)
    verb, obj, dest = act["verb"], act["object"], act["destination"]

    if rule == "R1":
        bound_o, prot_o, _ = _binding(task, mem_orig)
        bound_c, prot_c, _ = _binding(task, mem_cf)
        if kind == "orig_only":
            wrong = bool(bound_o and bound_o != bound_c) or bool(prot_o - prot_c)
            missing = False
            if wrong:
                return "memory_wrong", "r1_false_two_obj_binding"
            return "memory_missing", "r1_binding_mismatch"
        else:
            missing = (bound_o is None and bound_c is not None) or bool(prot_c - prot_o)
            wrong = bool(bound_o is not None and bound_c is not None and bound_o != bound_c)
            if wrong and missing:
                return "both", "r1_wrong_and_missing_binding"
            if wrong:
                return "memory_wrong", "r1_wrong_binding_masked"
            if missing:
                return "memory_missing", "r1_missing_two_obj_binding"
            return "history_drift", "r1_other"

    if rule == "R2":
        so = _r2_snapshot(command, task, mem_orig, hist_orig, initial_receptacles)
        sc = _r2_snapshot(command, task, mem_cf, hist_cf, initial_receptacles)
        if kind == "orig_only":
            # 误罚可能来自两类原因：(A) 原始记忆错误认为容器已空搜或未携带/无灯/误标状态；(B) 原始记忆缺失手持/已知目标/灯具/邻居信息导致失去豁免
            wrong_flags = []
            missing_flags = []
            if so["searched_empty_ready"] and not sc["searched_empty_ready"]:
                if sc["searched_exists"] and sc["observed_inside"]:
                    # 原记忆和基准记忆都观察过该容器，但原记忆把容器里的目标/放置记录弄错成“空”
                    wrong_flags.append("r2_false_empty_or_stale_searched")
                else:
                    wrong_flags.append("r2_false_searched_inside")
            if not so["held_is_target"] and sc["held_is_target"]:
                if so["holding"] is not None:
                    wrong_flags.append("r2_wrong_holding")
                else:
                    missing_flags.append("r2_missing_holding_target")
            if so["exemption"] is None and sc["exemption"] is not None:
                if mem_orig["holding"] is None and mem_cf["holding"] is not None:
                    missing_flags.append("r2_missing_holding_exempt")
                if not so["lamp_at_dest"] and sc["lamp_at_dest"]:
                    missing_flags.append("r2_missing_lamp_location")
                if "closed neighbor" in sc["exemption"]:
                    # 基准判定有未搜邻居可豁免，说明原记忆错误把邻居标成了已搜
                    wrong_flags.append("r2_false_neighbor_searched")
            if wrong_flags and missing_flags:
                return "both", "+".join(sorted(set(wrong_flags + missing_flags)))
            if wrong_flags:
                return "memory_wrong", "+".join(sorted(set(wrong_flags)))
            if missing_flags:
                return "memory_missing", "+".join(sorted(set(missing_flags)))
            return "memory_wrong", "r2_false_trigger_other"
        else:
            # 漏罚：应该被 R2 罚却没罚
            wrong_flags = []
            missing_flags = []
            if not so["searched_empty_ready"] and sc["searched_empty_ready"]:
                if not so["searched_exists"] or not so["observed_inside"]:
                    missing_flags.append("r2_missing_searched")
                else:
                    # 原记忆已搜过，却错记了目标物体还在里面或错误绑定放置时间
                    wrong_flags.append("r2_false_target_or_placed_in_searched")
            if so["held_is_target"] and not sc["held_is_target"]:
                wrong_flags.append("r2_false_holding_target")
            if so["exemption"] is not None and sc["exemption"] is None:
                if mem_orig["holding"] is not None and mem_cf["holding"] is None:
                    wrong_flags.append("r2_phantom_holding_exempt")
                if so["lamp_at_dest"] and not sc["lamp_at_dest"]:
                    wrong_flags.append("r2_false_lamp_location")
                if "closed neighbor" in so["exemption"]:
                    missing_flags.append("r2_missing_neighbor_searched")
            if wrong_flags and missing_flags:
                return "both", "+".join(sorted(set(wrong_flags + missing_flags)))
            if missing_flags:
                return "memory_missing", "+".join(sorted(set(missing_flags)))
            if wrong_flags:
                return "memory_wrong", "+".join(sorted(set(wrong_flags)))
            return "memory_missing", "r2_missed_trigger_other"

    if rule == "R3":
        expected_state = OP_STATE[verb]
        in_orig = expected_state in _states(obj, mem_orig)
        in_cf = expected_state in _states(obj, mem_cf)
        if kind == "orig_only":
            if in_orig and not in_cf:
                return "memory_wrong", f"r3_false_{expected_state}_state"
            return "memory_wrong", "r3_other_false"
        else:
            if not in_orig and in_cf:
                return "memory_missing", f"r3_missing_{expected_state}_state"
            return "memory_missing", "r3_other_missing"

    if rule == "R4":
        sig_o = memory_signature(mem_orig)
        sig_c = memory_signature(mem_cf)
        inc_o = any(v is True for v in detect_inconsistency(mem_orig, admissible).values())
        inc_c = any(v is True for v in detect_inconsistency(mem_cf, admissible).values())
        mem_diff_wrong = False
        mem_diff_missing = False
        details = []

        if inc_o != inc_c:
            if kind == "cf_only" and inc_o and not inc_c:
                # 原记忆自身不自洽（写了错位置/错状态/漏更新手持），触发了 v3 对检查类 R4 的豁免
                mem_diff_wrong = True
                details.append("r4_false_inconsistency_exempt")
            elif kind == "orig_only" and not inc_o and inc_c:
                mem_diff_missing = True
                details.append("r4_missed_inconsistency_exempt")

        if verb == "go":
            s_o = next((s for s in mem_orig["searched"] if s["location"] == dest), None)
            s_c = next((s for s in mem_cf["searched"] if s["location"] == dest), None)
            obs_o = bool(s_o and s_o["observed_inside"])
            obs_c = bool(s_c and s_c["observed_inside"])
            if kind == "orig_only" and obs_o and not obs_c:
                mem_diff_wrong = True
                details.append("r4_false_searched_go")
            elif kind == "cf_only" and not obs_o and obs_c:
                mem_diff_missing = True
                details.append("r4_missing_searched_go")
            nav_o = _navigation_purpose(dest, task, mem_orig, hist_orig)
            nav_c = _navigation_purpose(dest, task, mem_cf, hist_cf)
            if nav_o != nav_c:
                if kind == "orig_only":
                    mem_diff_missing = True
                    details.append("r4_missing_nav_purpose")
                else:
                    mem_diff_wrong = True
                    details.append("r4_false_nav_purpose")

        # 比较当前 signature（包含 holding、objects、searched）与历史停滞窗口差异
        if sig_o != sig_c:
            extra_objs = set(sig_o["objects"]) - set(sig_c["objects"])
            miss_objs = set(sig_c["objects"]) - set(sig_o["objects"])
            wrong_vals = any(
                sig_o["objects"][k] != sig_c["objects"][k]
                for k in (set(sig_o["objects"]) & set(sig_c["objects"]))
            ) or (sig_o["holding"] != sig_c["holding"] and sig_o["holding"] is not None)
            miss_vals = sig_o["holding"] is None and sig_c["holding"] is not None

            sr_o = {s["location"]: s for s in sig_o["searched"]}
            sr_c = {s["location"]: s for s in sig_c["searched"]}
            extra_sr = set(sr_o) - set(sr_c)
            miss_sr = set(sr_c) - set(sr_o)
            wrong_sr = any(sr_o[k] != sr_c[k] for k in (set(sr_o) & set(sr_c)))

            if extra_objs or wrong_vals or extra_sr or wrong_sr:
                mem_diff_wrong = True
                details.append("r4_cur_sig_wrong")
            if miss_objs or miss_vals or miss_sr:
                mem_diff_missing = True
                details.append("r4_cur_sig_missing")

        # 若当前与历史存在记忆停滞（stagnant）判定分歧，排查是历史步错改还是缺失更新
        o_map = {h["step"]: h for h in hist_orig}
        c_map = {h["step"]: h for h in hist_cf}
        for st in sorted(set(o_map) & set(c_map)):
            ho, hc = o_map[st], c_map[st]
            o_changed = ho["before_signature"] != sig_o or ho["after_signature"] != sig_o
            c_changed = hc["before_signature"] != sig_c or hc["after_signature"] != sig_c
            if o_changed != c_changed:
                if kind == "cf_only" and o_changed and not c_changed:
                    mem_diff_wrong = True
                    details.append("r4_hist_spurious_change")
                elif kind == "orig_only" and not o_changed and c_changed:
                    mem_diff_missing = True
                    details.append("r4_hist_missed_change")

        if mem_diff_wrong and mem_diff_missing:
            return "both", "+".join(sorted(set(details)))
        if mem_diff_wrong:
            return "memory_wrong", "+".join(sorted(set(details)))
        if mem_diff_missing:
            return "memory_missing", "+".join(sorted(set(details)))
        return "history_drift", "r4_history_window_drift"

    if rule == "R5":
        held_o = mem_orig["holding"]
        held_c = mem_cf["holding"]
        pend_o = _pending_operation(held_o, task, mem_orig) if entity_type(held_o) == task.object_type else None
        pend_c = _pending_operation(held_c, task, mem_cf) if entity_type(held_c) == task.object_type else None
        if kind == "orig_only":
            # 原本不应该罚 R5（因为要么没拿目标物，要么已经加工完毕），却在原记忆下被 R5 误罚
            if pend_o is not None and entity_type(held_c) != task.object_type:
                return "memory_wrong", "r5_false_holding_target"
            if pend_o is not None and pend_c is None:
                # 加工早已完成（truth/M5 已知 state=clean/hot/cool），原记忆漏记加工状态或错标相反态
                req = OP_STATE.get(pend_o)
                opposite = {"hot": "cool", "cool": "hot"}.get(req or "")
                if opposite and opposite in _states(held_o, mem_orig):
                    return "memory_wrong", "r5_opposite_state_wrong"
                return "memory_missing", "r5_missing_processed_state"
            return "memory_wrong", "r5_other_false"
        else:
            # 原本应该罚 R5，但原记忆未处罚
            if pend_c is not None and entity_type(held_o) != task.object_type:
                if held_o is None:
                    return "memory_missing", "r5_missing_holding_target"
                return "memory_wrong", "r5_wrong_holding_entity"
            if pend_c is not None and pend_o is None:
                return "memory_wrong", "r5_false_processed_claim"
            return "memory_missing", "r5_other_missing"

    return "history_drift", "unknown_rule"


def _process_m4v_episode(ep_path_str: str, enabled_rules: list[str], verifier_version: str) -> dict[str, Any]:
    """处理单局 M4-V 轨迹：校验线上复现并使用 M5 RuleMemory 运行反事实重打分。"""
    ep_path = Path(ep_path_str)
    rows = _load_jsonl(ep_path)
    meta0 = rows[0]
    room, task_text = split_initial_observation(meta0["observation"])
    initial_receptacles = _extract_initial_receptacles(room)
    plan = build_plan(task_text)
    task = TaskSpec(**meta0["task_spec"])

    rule_backend = RuleMemory()
    cf_memory = rule_backend.initialize(task=task_text, plan=deepcopy(plan), initial_observation=meta0["observation"])
    validate_memory(cf_memory)

    hist_orig: list[dict[str, Any]] = []
    hist_cf: list[dict[str, Any]] = []
    round_records: list[dict[str, Any]] = []
    skipped_malformed_rounds = 0

    for row in rows:
        mem_orig = row["memory_before"]
        mem_cf_before = deepcopy(cf_memory)
        for rnd, logged in enumerate(row["decision"]["selection_rounds"]):
            if "audit" not in logged:
                skipped_malformed_rounds += 1
                continue
            pool = [a["raw_command"] for a in logged["audit"]]
            rules = logged.get("enabled_rules", enabled_rules)
            regen_attempt = logged.get("regeneration_attempt", 0)

            orig = select_action(
                pool,
                row["admissible_commands_before"],
                task,
                mem_orig,
                history=hist_orig,
                initial_receptacles=initial_receptacles,
                enabled_rules=rules,
                visible_paths=(row.get("memory_render") or {}).get("visible_paths"),
                regeneration_attempt=regen_attempt,
                verifier_version=verifier_version,
            )
            if orig["scored_candidates"] != logged["scored_candidates"] or orig["command"] != logged["command"]:
                raise RuntimeError(f"M4-V 线上基线复现失败: {ep_path.name} step={row['step']} round={rnd}")

            cf = select_action(
                pool,
                row["admissible_commands_before"],
                task,
                mem_cf_before,
                history=hist_cf,
                initial_receptacles=initial_receptacles,
                enabled_rules=rules,
                visible_paths=None,
                regeneration_attempt=regen_attempt,
                verifier_version=verifier_version,
            )
            round_records.append(
                _compare_round(
                    row=row,
                    rnd=rnd,
                    task=task,
                    mem_orig=mem_orig,
                    mem_cf=mem_cf_before,
                    hist_orig=list(hist_orig),
                    hist_cf=list(hist_cf),
                    orig=orig,
                    cf=cf,
                    initial_receptacles=initial_receptacles,
                )
            )

        # 同步推进原始历史与 M5 规则反事实记忆/历史
        hist_orig.append(
            record_transition(
                row["command"],
                mem_orig,
                row["memory_after"],
                row["step"],
                feedback=row["feedback"],
                admissible_after=row["admissible_commands"],
            )
        )
        hist_orig = hist_orig[-5:]

        cf_update = rule_backend.update(
            mem_cf_before,
            task=task_text,
            plan=deepcopy(plan),
            command=row["command"],
            feedback=row["feedback"],
            step=row["step"],
            task_id=row["task_id"],
            repeat_id=row["repeat_id"],
        )
        cf_memory = cf_update.memory
        hist_cf.append(
            record_transition(
                row["command"],
                mem_cf_before,
                cf_memory,
                row["step"],
                feedback=row["feedback"],
                admissible_after=row["admissible_commands"],
            )
        )
        hist_cf = hist_cf[-5:]

    return {
        "arm": "M4-V",
        "phase": "must" if int(meta0["repeat_id"]) == 0 else "should",
        "split": meta0["split"],
        "task_id": meta0["task_id"],
        "repeat_id": int(meta0["repeat_id"]),
        "run_key": meta0["run_key"],
        "won": bool(rows[-1]["won"]),
        "steps": len(rows),
        "skipped_malformed_rounds": skipped_malformed_rounds,
        "replay_matched": None,
        "nested_null_location_count": 0,
        "rounds": round_records,
    }


def _process_m5v_episode(args: tuple[str, list[str], str]) -> dict[str, Any]:
    """在工作进程中处理单局 M5-V 轨迹：先 PDDL 精确重放，再用截至当前步真值记忆运行反事实重打分。"""
    ep_path_str, enabled_rules, verifier_version = args
    if _WORKER_ENV is None or _WORKER_DATA_DIR is None:
        raise RuntimeError("Replay worker 未初始化")
    ep_path = Path(ep_path_str)
    rows = _load_jsonl(ep_path)
    recs, rep = replay_trajectory(ep_path, _WORKER_DATA_DIR, env=_WORKER_ENV)
    if not rep["replay_matched"]:
        raise RuntimeError(f"M5-V 回放失配: {ep_path.name} -> {rep.get('first_mismatch')}")

    init_rec = recs[0]
    step_recs = [r for r in recs if r.get("event") == "step"]
    if len(step_recs) != len(rows):
        raise RuntimeError(f"M5-V 回放步数不一致: {ep_path.name} {len(step_recs)} != {len(rows)}")

    meta0 = rows[0]
    room, task_text = split_initial_observation(meta0["observation"])
    initial_receptacles = _extract_initial_receptacles(room)
    plan = build_plan(task_text)
    task = TaskSpec(**meta0["task_spec"])

    builder = ObservedTruthMemoryBuilder(task, plan.subgoals, meta0["observation"], init_rec["truth"])
    hist_orig: list[dict[str, Any]] = []
    hist_cf: list[dict[str, Any]] = []
    round_records: list[dict[str, Any]] = []
    skipped_malformed_rounds = 0

    for row, rep_step in zip(rows, step_recs):
        mem_orig = row["memory_before"]
        mem_cf_before = builder.build_memory(rep_step["truth_before"])

        for rnd, logged in enumerate(row["decision"]["selection_rounds"]):
            if "audit" not in logged:
                skipped_malformed_rounds += 1
                continue
            pool = [a["raw_command"] for a in logged["audit"]]
            rules = logged.get("enabled_rules", enabled_rules)
            regen_attempt = logged.get("regeneration_attempt", 0)

            orig = select_action(
                pool,
                row["admissible_commands_before"],
                task,
                mem_orig,
                history=hist_orig,
                initial_receptacles=initial_receptacles,
                enabled_rules=rules,
                visible_paths=(row.get("memory_render") or {}).get("visible_paths"),
                regeneration_attempt=regen_attempt,
                verifier_version=verifier_version,
            )
            if orig["scored_candidates"] != logged["scored_candidates"] or orig["command"] != logged["command"]:
                raise RuntimeError(f"M5-V 线上基线复现失败: {ep_path.name} step={row['step']} round={rnd}")

            cf = select_action(
                pool,
                row["admissible_commands_before"],
                task,
                mem_cf_before,
                history=hist_cf,
                initial_receptacles=initial_receptacles,
                enabled_rules=rules,
                visible_paths=None,
                regeneration_attempt=regen_attempt,
                verifier_version=verifier_version,
            )
            round_records.append(
                _compare_round(
                    row=row,
                    rnd=rnd,
                    task=task,
                    mem_orig=mem_orig,
                    mem_cf=mem_cf_before,
                    hist_orig=list(hist_orig),
                    hist_cf=list(hist_cf),
                    orig=orig,
                    cf=cf,
                    initial_receptacles=initial_receptacles,
                )
            )

        hist_orig.append(
            record_transition(
                row["command"],
                mem_orig,
                row["memory_after"],
                row["step"],
                feedback=row["feedback"],
                admissible_after=row["admissible_commands"],
            )
        )
        hist_orig = hist_orig[-5:]

        builder.advance(row=row, truth_before=rep_step["truth_before"], truth_after=rep_step["truth_after"])
        mem_cf_after = builder.build_memory(rep_step["truth_after"])
        hist_cf.append(
            record_transition(
                row["command"],
                mem_cf_before,
                mem_cf_after,
                row["step"],
                feedback=row["feedback"],
                admissible_after=row["admissible_commands"],
            )
        )
        hist_cf = hist_cf[-5:]

    return {
        "arm": "M5-V",
        "phase": "must" if int(meta0["repeat_id"]) == 0 else "should",
        "split": meta0["split"],
        "task_id": meta0["task_id"],
        "repeat_id": int(meta0["repeat_id"]),
        "run_key": meta0["run_key"],
        "won": bool(rows[-1]["won"]),
        "steps": len(rows),
        "skipped_malformed_rounds": skipped_malformed_rounds,
        "replay_matched": True,
        "nested_null_location_count": builder.nested_null_location_count,
        "rounds": round_records,
    }


def _compare_round(
    *,
    row: dict[str, Any],
    rnd: int,
    task: TaskSpec,
    mem_orig: dict[str, Any],
    mem_cf: dict[str, Any],
    hist_orig: list[dict[str, Any]],
    hist_cf: list[dict[str, Any]],
    orig: dict[str, Any],
    cf: dict[str, Any],
    initial_receptacles: list[str],
) -> dict[str, Any]:
    """比较同一候选池在原记忆与反事实记忆下的选择与逐候选规则处罚。"""
    orig_sc = orig["scored_candidates"]
    cf_sc = cf["scored_candidates"]
    orig_cmd = orig["command"]
    cf_cmd = cf["command"]
    selection_flipped = orig_cmd != cf_cmd
    admissible = row["admissible_commands_before"]

    both_events: list[dict[str, Any]] = []
    fp_events: list[dict[str, Any]] = []  # orig_only（误罚）
    fn_events: list[dict[str, Any]] = []  # cf_only（漏罚）

    for co, cc in zip(orig_sc, cf_sc):
        rules_o = set(co["rules"])
        rules_c = set(cc["rules"])
        cmd = co["command"]
        for r in sorted(rules_o & rules_c):
            both_events.append({"rule": r, "command": cmd, "cand_idx": co["candidate_index"]})
        for r in sorted(rules_o - rules_c):
            cause, detail = _classify_penalty_diff(
                kind="orig_only",
                rule=r,
                command=cmd,
                task=task,
                mem_orig=mem_orig,
                mem_cf=mem_cf,
                hist_orig=hist_orig,
                hist_cf=hist_cf,
                admissible=admissible,
                initial_receptacles=initial_receptacles,
            )
            fp_events.append(
                {
                    "rule": r,
                    "command": cmd,
                    "cand_idx": co["candidate_index"],
                    "cause": cause,
                    "detail": detail,
                }
            )
        for r in sorted(rules_c - rules_o):
            cause, detail = _classify_penalty_diff(
                kind="cf_only",
                rule=r,
                command=cmd,
                task=task,
                mem_orig=mem_orig,
                mem_cf=mem_cf,
                hist_orig=hist_orig,
                hist_cf=hist_cf,
                admissible=admissible,
                initial_receptacles=initial_receptacles,
            )
            fn_events.append(
                {
                    "rule": r,
                    "command": cmd,
                    "cand_idx": co["candidate_index"],
                    "cause": cause,
                    "detail": detail,
                }
            )

    return {
        "step": row["step"],
        "round": rnd,
        "admissible_pool_size": len(orig_sc),
        "orig_cmd": orig_cmd,
        "cf_cmd": cf_cmd,
        "selection_flipped": selection_flipped,
        "orig_changed_from_first": bool(orig.get("changed_from_first")),
        "cf_changed_from_first": bool(cf.get("changed_from_first")),
        "both_events": both_events,
        "fp_events": fp_events,
        "fn_events": fn_events,
        "orig_top_penalties": [c["penalty"] for c in orig_sc],
        "cf_top_penalties": [c["penalty"] for c in cf_sc],
    }


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 6) if den > 0 else None


def _aggregate_episodes(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """对一组局结果聚合全量反事实指标与分规则拆解。"""
    n_eps = len(episodes)
    n_won = sum(1 for e in episodes if e["won"])
    n_steps = sum(e["steps"] for e in episodes)
    skipped_malformed = sum(e["skipped_malformed_rounds"] for e in episodes)
    eps_with_flip = 0

    total_rounds = 0
    non_empty_rounds = 0
    multi_cand_rounds = 0
    flipped_rounds = 0
    flipped_multi_rounds = 0
    orig_changed_first = 0
    cf_changed_first = 0

    both_cnt = 0
    fp_cnt = 0
    fn_cnt = 0
    fp_by_cause: Counter[str] = Counter()
    fn_by_cause: Counter[str] = Counter()
    fp_by_detail: Counter[str] = Counter()
    fn_by_detail: Counter[str] = Counter()
    per_rule: dict[str, dict[str, Any]] = {
        r: {
            "both": 0,
            "fp": 0,
            "fn": 0,
            "fp_causes": Counter(),
            "fn_causes": Counter(),
        }
        for r in RULES
    }

    examples: list[dict[str, Any]] = []
    for ep in episodes:
        ep_flipped = False
        for rnd in ep["rounds"]:
            total_rounds += 1
            if rnd["admissible_pool_size"] >= 1:
                non_empty_rounds += 1
            if rnd["admissible_pool_size"] >= 2:
                multi_cand_rounds += 1
            if rnd["selection_flipped"]:
                flipped_rounds += 1
                ep_flipped = True
                if rnd["admissible_pool_size"] >= 2:
                    flipped_multi_rounds += 1
            if rnd["orig_changed_from_first"]:
                orig_changed_first += 1
            if rnd["cf_changed_from_first"]:
                cf_changed_first += 1

            for ev in rnd["both_events"]:
                both_cnt += 1
                per_rule[ev["rule"]]["both"] += 1
            for ev in rnd["fp_events"]:
                fp_cnt += 1
                fp_by_cause[ev["cause"]] += 1
                fp_by_detail[ev["detail"]] += 1
                per_rule[ev["rule"]]["fp"] += 1
                per_rule[ev["rule"]]["fp_causes"][ev["cause"]] += 1
            for ev in rnd["fn_events"]:
                fn_cnt += 1
                fn_by_cause[ev["cause"]] += 1
                fn_by_detail[ev["detail"]] += 1
                per_rule[ev["rule"]]["fn"] += 1
                per_rule[ev["rule"]]["fn_causes"][ev["cause"]] += 1

            if len(examples) < 12 and (rnd["selection_flipped"] or rnd["fp_events"] or rnd["fn_events"]):
                examples.append(
                    {
                        "task_id": ep["task_id"],
                        "split": ep["split"],
                        "repeat_id": ep["repeat_id"],
                        "won": ep["won"],
                        "step": rnd["step"],
                        "round": rnd["round"],
                        "orig_cmd": rnd["orig_cmd"],
                        "cf_cmd": rnd["cf_cmd"],
                        "selection_flipped": rnd["selection_flipped"],
                        "fp_events": rnd["fp_events"],
                        "fn_events": rnd["fn_events"],
                    }
                )
        if ep_flipped:
            eps_with_flip += 1

    orig_total_penalties = both_cnt + fp_cnt
    cf_total_penalties = both_cnt + fn_cnt

    # 记忆写错导致的误罚统计（提供严格 memory_wrong 与含 both 两个精确口径）
    fp_wrong_strict = fp_by_cause["memory_wrong"]
    fp_wrong_incl_both = fp_by_cause["memory_wrong"] + fp_by_cause["both"]
    # 记忆缺失导致的漏罚统计（提供严格 memory_missing 与含 both 两个精确口径）
    fn_missing_strict = fn_by_cause["memory_missing"]
    fn_missing_incl_both = fn_by_cause["memory_missing"] + fn_by_cause["both"]

    per_rule_out = {}
    for r in RULES:
        pr = per_rule[r]
        o_tot = pr["both"] + pr["fp"]
        c_tot = pr["both"] + pr["fn"]
        fw_strict = pr["fp_causes"]["memory_wrong"]
        fw_incl = fw_strict + pr["fp_causes"]["both"]
        fm_strict = pr["fn_causes"]["memory_missing"]
        fm_incl = fm_strict + pr["fn_causes"]["both"]
        per_rule_out[r] = {
            "both_fired": pr["both"],
            "orig_only_fp": pr["fp"],
            "cf_only_fn": pr["fn"],
            "orig_total_penalties": o_tot,
            "cf_total_penalties": c_tot,
            "false_penalty_rate": _rate(pr["fp"], o_tot),
            "missed_penalty_rate": _rate(pr["fn"], c_tot),
            "fp_from_memory_wrong_strict": fw_strict,
            "fp_from_memory_wrong_incl_both": fw_incl,
            "fp_wrong_over_orig_penalties_strict": _rate(fw_strict, o_tot),
            "fp_wrong_over_orig_penalties_incl_both": _rate(fw_incl, o_tot),
            "fp_wrong_share_of_fp_strict": _rate(fw_strict, pr["fp"]),
            "fn_from_memory_missing_strict": fm_strict,
            "fn_from_memory_missing_incl_both": fm_incl,
            "fn_missing_over_cf_penalties_strict": _rate(fm_strict, c_tot),
            "fn_missing_over_cf_penalties_incl_both": _rate(fm_incl, c_tot),
            "fn_missing_share_of_fn_strict": _rate(fm_strict, pr["fn"]),
            "fp_causes": dict(pr["fp_causes"]),
            "fn_causes": dict(pr["fn_causes"]),
        }

    return {
        "episodes": n_eps,
        "episodes_won": n_won,
        "decision_steps": n_steps,
        "skipped_malformed_rounds": skipped_malformed,
        "total_scored_rounds": total_rounds,
        "non_empty_pool_rounds": non_empty_rounds,
        "multi_candidate_rounds": multi_cand_rounds,
        "selection_changed_rounds": flipped_rounds,
        "selection_flip_rate": _rate(flipped_rounds, total_rounds),
        "selection_changed_multi_cand_rounds": flipped_multi_rounds,
        "selection_flip_rate_multi_cand": _rate(flipped_multi_rounds, multi_cand_rounds),
        "episodes_with_any_flip": eps_with_flip,
        "episode_flip_rate": _rate(eps_with_flip, n_eps),
        "orig_changed_from_first_rounds": orig_changed_first,
        "cf_changed_from_first_rounds": cf_changed_first,
        "both_fired_penalties": both_cnt,
        "orig_only_false_penalties": fp_cnt,
        "cf_only_missed_penalties": fn_cnt,
        "orig_total_penalties": orig_total_penalties,
        "cf_total_penalties": cf_total_penalties,
        "false_penalty_rate_overall": _rate(fp_cnt, orig_total_penalties),
        "missed_penalty_rate_overall": _rate(fn_cnt, cf_total_penalties),
        "fp_from_memory_wrong_strict": fp_wrong_strict,
        "fp_from_memory_wrong_incl_both": fp_wrong_incl_both,
        "fp_wrong_over_orig_penalties_strict": _rate(fp_wrong_strict, orig_total_penalties),
        "fp_wrong_over_orig_penalties_incl_both": _rate(fp_wrong_incl_both, orig_total_penalties),
        "fp_wrong_share_of_fp_strict": _rate(fp_wrong_strict, fp_cnt),
        "fp_wrong_share_of_fp_incl_both": _rate(fp_wrong_incl_both, fp_cnt),
        "fn_from_memory_missing_strict": fn_missing_strict,
        "fn_from_memory_missing_incl_both": fn_missing_incl_both,
        "fn_missing_over_cf_penalties_strict": _rate(fn_missing_strict, cf_total_penalties),
        "fn_missing_over_cf_penalties_incl_both": _rate(fn_missing_incl_both, cf_total_penalties),
        "fn_missing_share_of_fn_strict": _rate(fn_missing_strict, fn_cnt),
        "fn_missing_share_of_fn_incl_both": _rate(fn_missing_incl_both, fn_cnt),
        "fp_causes": dict(fp_by_cause),
        "fn_causes": dict(fn_by_cause),
        "fp_details": dict(fp_by_detail.most_common()),
        "fn_details": dict(fn_by_detail.most_common()),
        "per_rule": per_rule_out,
        "examples": examples,
    }


def _pct(val: float | None) -> str:
    return "—" if val is None else f"{val * 100:.2f}%"


def _render_markdown(report: dict[str, Any]) -> str:
    """生成易读的中文分析报告。"""
    lines = [
        "# 正式 4,360 局 Verifier 反事实分析报告（`verifier-v3`）",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 冻结 Profile：`{report['verifier_profile_sha256'][:16]}...`（`{report['verifier_version']}`, release `{report['release_id']}`, 51 个冻结源码哈希全部校验通过）",
        f"- 线上调用次数：`{report['live_api_requests']}`（纯离线分析）",
        f"- 基线复现验证：全部 {report['total_episodes']} 局（{report['total_steps']} 步，{report['total_scored_rounds']} 轮打分）100% 精确复现线上 `verifier-v3` 得分与动作选择",
        f"- M5-V PDDL 离线回放验证：{report['m5v_replay_matched']}/{report['m5v_episodes']} 局全部 `replay_matched=True`（nested movable null 边界事件：{report['m5v_nested_null_location_count']}）",
        "",
        "## 一、核心对比总表",
        "",
        "| 实验臂 / 口径 | 局数 | 决策步 | 轮次数 | 改选轮次 (改选率) | 含多候选改选率 | 含改选局占比 | 原惩罚总数 | 误罚数 (误罚率) | 记忆写错误罚占比(含并存/占误罚) | 反事实惩罚总数 | 漏罚数 (漏罚率) | 记忆缺失漏罚占比(含并存/占漏罚) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |",
    ]
    labels = [
        ("M4-V_must", "M4-V（must r0，对 M5 规则）"),
        ("M4-V_should", "M4-V（should r1-r2，对 M5 规则）"),
        ("M4-V_all", "M4-V 合计（542 局，对 M5 规则）"),
        ("M5-V_must", "M5-V（must r0，对已观测真值）"),
    ]
    for key, title in labels:
        s = report["cohorts"][key]
        fp_desc = (
            f"{s['fp_from_memory_wrong_strict']} ({_pct(s['fp_wrong_over_orig_penalties_strict'])}) / "
            f"含并存 {_pct(s['fp_wrong_over_orig_penalties_incl_both'])} / 占误罚 {_pct(s['fp_wrong_share_of_fp_incl_both'])}"
        )
        fn_desc = (
            f"{s['fn_from_memory_missing_strict']} ({_pct(s['fn_missing_over_cf_penalties_strict'])}) / "
            f"含并存 {_pct(s['fn_missing_over_cf_penalties_incl_both'])} / 占漏罚 {_pct(s['fn_missing_share_of_fn_incl_both'])}"
        )
        lines.append(
            f"| {title} | {s['episodes']} | {s['decision_steps']:,} | {s['total_scored_rounds']:,} | "
            f"{s['selection_changed_rounds']} ({_pct(s['selection_flip_rate'])}) | "
            f"{_pct(s['selection_flip_rate_multi_cand'])} | {_pct(s['episode_flip_rate'])} | "
            f"{s['orig_total_penalties']:,} | {s['orig_only_false_penalties']} ({_pct(s['false_penalty_rate_overall'])}) | "
            f"{fp_desc} | {s['cf_total_penalties']:,} | {s['cf_only_missed_penalties']} ({_pct(s['missed_penalty_rate_overall'])}) | {fn_desc} |"
        )

    for key, title in [("M4-V_all", "M4-V 全集（542 局，对 C 的 M5 规则记忆）"), ("M5-V_must", "M5-V（274 局，对截至该步已观测真值记忆）")]:
        s = report["cohorts"][key]
        lines += [
            "",
            f"## 二、分规则拆解：{title}",
            "",
            "| 规则 | 同罚(TP) | 原记忆误罚(FP) | 漏罚(FN) | 误罚率(FP/原罚) | 漏罚率(FN/真罚) | 误罚主因(写错/缺失/并存/漂移) | 漏罚主因(缺失/写错/并存/漂移) |",
            "| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        for r in RULES:
            pr = s["per_rule"][r]
            fc = pr["fp_causes"]
            mc = pr["fn_causes"]
            f_str = f"{fc.get('memory_wrong',0)}/{fc.get('memory_missing',0)}/{fc.get('both',0)}/{fc.get('history_drift',0)}"
            m_str = f"{mc.get('memory_missing',0)}/{mc.get('memory_wrong',0)}/{mc.get('both',0)}/{mc.get('history_drift',0)}"
            lines.append(
                f"| {r} | {pr['both_fired']:,} | {pr['orig_only_fp']} | {pr['cf_only_fn']} | "
                f"{_pct(pr['false_penalty_rate'])} | {_pct(pr['missed_penalty_rate'])} | {f_str} | {m_str} |"
            )

    lines += ["", "## 三、Split 分项摘要", "", "| 子集 | 局数 | 轮次 | 改选轮次 (改选率) | 误罚数 (误罚率) | 漏罚数 (漏罚率) |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for skey, s in sorted(report["by_cohort_split"].items()):
        lines.append(
            f"| {skey} | {s['episodes']} | {s['total_scored_rounds']:,} | "
            f"{s['selection_changed_rounds']} ({_pct(s['selection_flip_rate'])}) | "
            f"{s['orig_only_false_penalties']} ({_pct(s['false_penalty_rate_overall'])}) | "
            f"{s['cf_only_missed_penalties']} ({_pct(s['missed_penalty_rate_overall'])}) |"
        )
    return "\n".join(lines) + "\n"


def discover_v_episodes(log_dir: Path, max_episodes: int | None = None) -> tuple[list[Path], list[Path]]:
    """发现正式日志目录中的 M4-V 与 M5-V 轨迹文件列表。"""
    m4v_files: list[Path] = []
    m5v_files: list[Path] = []
    for cfg_dir in sorted(p for p in log_dir.iterdir() if p.is_dir()):
        if "-M4-V-" in cfg_dir.name:
            eps = sorted(cfg_dir.glob("*.jsonl"))
            m4v_files.extend(eps[:max_episodes] if max_episodes else eps)
        elif "-M5-V-" in cfg_dir.name:
            eps = sorted(cfg_dir.glob("*.jsonl"))
            m5v_files.extend(eps[:max_episodes] if max_episodes else eps)
    return m4v_files, m5v_files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="正式 4,360 局 M4-V / M5-V 零 API 反事实 Verifier 分析")
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR)
    parser.add_argument("--verifier-profile", type=Path, default=DEFAULT_PROFILE)
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("ALFWORLD_DATA", "")))
    parser.add_argument("--output-json", type=Path, default=DEFAULT_OUTPUT_JSON)
    parser.add_argument("--output-md", type=Path, default=DEFAULT_OUTPUT_MD)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-episodes", type=int, default=None)
    args = parser.parse_args(argv)

    t0 = time.monotonic()
    profile_data, profile_sha = load_verifier_profile(args.verifier_profile, REPO_ROOT)
    verifier_version = profile_data["verifier_version"]
    rules_by_group = profile_data["enabled_rules_by_group"]

    if not args.data_dir or not (args.data_dir / "json_2.1.1").exists():
        raise FileNotFoundError(f"未找到 ALFWORLD_DATA/json_2.1.1: {args.data_dir}")

    m4v_files, m5v_files = discover_v_episodes(args.log_dir, args.max_episodes)
    if not m4v_files or not m5v_files:
        raise RuntimeError(f"未在 {args.log_dir} 发现 M4-V / M5-V 日志")

    print(f"[counterfactual] 发现 M4-V={len(m4v_files)} 局，M5-V={len(m5v_files)} 局；profile={profile_sha[:12]}", flush=True)

    # 1. 运行 M4-V 反事实分析（纯内存、无 env 重放，秒级完成）
    m4v_episodes = [
        _process_m4v_episode(str(fp), rules_by_group["M4-V"], verifier_version)
        for fp in m4v_files
    ]
    print(f"[counterfactual] M4-V 处理完成 ({time.monotonic() - t0:.1f}s)", flush=True)

    # 2. 并行运行 M5-V 回放与已观测真值反事实分析
    t1 = time.monotonic()
    tasks = [(str(fp), rules_by_group["M5-V"], verifier_version) for fp in m5v_files]
    workers = max(1, min(args.workers, len(tasks)))
    if workers == 1:
        _init_replay_worker(str(args.data_dir))
        m5v_episodes = [_process_m5v_episode(t) for t in tasks]
    else:
        with ProcessPoolExecutor(
            max_workers=workers,
            initializer=_init_replay_worker,
            initargs=(str(args.data_dir),),
        ) as pool:
            m5v_episodes = list(pool.map(_process_m5v_episode, tasks, chunksize=8))
    print(f"[counterfactual] M5-V 回放与反事实完成 ({time.monotonic() - t1:.1f}s)", flush=True)

    all_episodes = m4v_episodes + m5v_episodes
    m4v_must = [e for e in m4v_episodes if e["phase"] == "must"]
    m4v_should = [e for e in m4v_episodes if e["phase"] == "should"]

    by_cohort_split: dict[str, Any] = {}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ep in all_episodes:
        grouped[f"{ep['arm']}_{ep['phase']}_{ep['split']}"].append(ep)
    for k, grp in sorted(grouped.items()):
        by_cohort_split[k] = _aggregate_episodes(grp)

    report = {
        "schema_version": "counterfactual-verifier-v3-r2-v1",
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "verifier_version": verifier_version,
        "release_id": profile_data["release_id"],
        "verifier_profile_sha256": profile_sha,
        "live_api_requests": 0,
        "total_episodes": len(all_episodes),
        "total_steps": sum(e["steps"] for e in all_episodes),
        "total_scored_rounds": sum(len(e["rounds"]) for e in all_episodes),
        "m5v_episodes": len(m5v_episodes),
        "m5v_replay_matched": sum(1 for e in m5v_episodes if e["replay_matched"]),
        "m5v_nested_null_location_count": sum(e["nested_null_location_count"] for e in m5v_episodes),
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "cohorts": {
            "M4-V_must": _aggregate_episodes(m4v_must),
            "M4-V_should": _aggregate_episodes(m4v_should),
            "M4-V_all": _aggregate_episodes(m4v_episodes),
            "M5-V_must": _aggregate_episodes(m5v_episodes),
        },
        "by_cohort_split": by_cohort_split,
    }

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_md.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.output_md.write_text(_render_markdown(report), encoding="utf-8")
    print(f"[counterfactual] 已写入 {args.output_json} 与 {args.output_md}，总耗时 {report['elapsed_seconds']}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
