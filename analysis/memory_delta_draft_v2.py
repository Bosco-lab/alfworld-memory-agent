"""独立v2结构转换：完整目标条目展开为旧patch的三个独立原子。

不接收TaskSpec、命令、反馈或客户端，不纠正合法但错误的目标信念。
"""
from copy import deepcopy

from analysis.memory_delta_draft import (
    DRAFT_VERSION as V1_VERSION,
    _evidence,
    _locate,
    _strict_json,
    convert_delta,
)

DRAFT_VERSION = "memory-delta-draft-v2"
_FACT_SELECTORS = {
    "root": set(), "object": {"key"}, "searched": {"key"},
    "searched_list": set(), "failure": {"index"}, "failures_list": set(),
}
_GOAL_FIELDS = (
    ("target_instance", "object"),
    ("tool_or_destination_instance", "instance"),
    ("status", "status"),
)
_GOAL_KEYS = {"goal_id", *(source for source, _ in _GOAL_FIELDS)}


def _expand_fact(entry):
    """只确定v2固定动词；路径和值继续由旧转换器及patch判断。"""
    if not isinstance(entry, dict):
        raise ValueError("事实条目必须为对象")
    record = entry.get("record")
    if not isinstance(record, str) or record not in _FACT_SELECTORS:
        raise ValueError("未知事实记录类型")
    required = {"record", "path", "value"} | _FACT_SELECTORS[record]
    if set(entry) != required:
        raise ValueError("事实条目键缺失或多余；v2不允许op")
    verb = "append" if record in ("searched_list", "failures_list") else "set"
    return {**deepcopy(entry), "op": verb}


def _expand_goal(memory, entry):
    """形状与身份定位通过后不预验三个值，保留原patch独立丢弃语义。"""
    if not isinstance(entry, dict) or not _GOAL_KEYS <= entry.keys():
        raise ValueError("目标条目必须包含goal_id及完整三字段")
    if set(entry) - (_GOAL_KEYS | {"evidence"}):
        raise ValueError("目标条目包含未定义键")
    _locate(memory["subgoals"], "id", entry["goal_id"])
    return [{"id": entry["goal_id"], "field": field, "value": deepcopy(entry[source])}
            for source, field in _GOAL_FIELDS]


def convert_delta_v2(memory, payload, *, step):
    """机械展开并重放，输出来源对应原始v2条目而非中间v1位置。"""
    expanded = {"schema_version": V1_VERSION, "fact_delta": [], "goal_delta": []}
    # 复用旧入口验证原输入及step，且获得独立工作副本。
    result = convert_delta(memory, expanded, step=step)
    result["draft_version"] = DRAFT_VERSION
    result["expanded_delta_v1"] = deepcopy(expanded)
    try:
        # 在丢弃任何未知字段或拆分条目前验证整棵树，禁止掩盖NaN/tuple。
        _strict_json(payload)
        if not isinstance(payload, dict) or set(payload) != {"schema_version", "fact_delta", "goal_delta"}:
            raise ValueError("响应根键错误")
        if payload["schema_version"] != DRAFT_VERSION:
            raise ValueError("草案版本错误")
        if not isinstance(payload["fact_delta"], list) or not isinstance(payload["goal_delta"], list):
            raise ValueError("两个delta必须为列表")
    except (ValueError, TypeError, RecursionError):
        result.update(failed=True, reason="invalid_envelope")
        return result

    sources = {"fact_delta": [], "goal_delta": []}
    shape_rejections = []
    evidence = []
    for section in ("fact_delta", "goal_delta"):
        for index, entry in enumerate(payload[section]):
            origin = {"section": section, "index": index}
            if section == "goal_delta":
                evidence.append(_evidence(memory, entry, index))
            try:
                if section == "fact_delta":
                    entries = [_expand_fact(entry)]
                    fields = ["value"]
                else:
                    entries = _expand_goal(memory, entry)
                    fields = [source for source, _ in _GOAL_FIELDS]
            except (ValueError, TypeError, KeyError) as exc:
                shape_rejections.append({**origin, "reason": str(exc)})
                continue
            expanded[section].extend(entries)
            sources[section].extend({**origin, "source_field": field} for field in fields)

    converted = convert_delta(memory, expanded, step=step)

    def source_of(row):
        return sources[row["section"]][row["index"]]

    result = {
        **converted,
        "draft_version": DRAFT_VERSION,
        "expanded_delta_v1": deepcopy(expanded),
        "evidence": evidence,
        "operation_sources": [
            {**source_of(row), "operation_index": index}
            for index, row in enumerate(converted["operation_sources"])
        ],
        "conversion_rejections": shape_rejections + [
            {**row, **source_of(row)} for row in converted["conversion_rejections"]
        ],
        "patch_rejections": [
            {**row, **source_of(row)} for row in converted["patch_rejections"]
        ],
    }
    result["conversion_rejections"].sort(
        key=lambda row: (row["section"] == "goal_delta", row["index"]))
    return deepcopy(result)
