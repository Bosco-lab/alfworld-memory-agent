"""独立离线响应草案：只转换结构，不接入在线M4或执行语义纠错。"""
from copy import deepcopy
import math
import re

from agent.memory_contract import validate_memory
from agent.memory_patch import apply_operations

DRAFT_VERSION = "memory-delta-draft-v1"
_MISSING = object()


def _strict_json(value):
    """防止Python对象被序列化器隐式正规化为不同的JSON值。"""
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise ValueError("JSON对象键必须为字符串")
        for item in value.values():
            _strict_json(item)
    elif type(value) is list:
        for item in value:
            _strict_json(item)
    elif type(value) is float:
        if not math.isfinite(value):
            raise ValueError("JSON数值必须有限")
    elif value is not None and type(value) not in (str, int, bool):
        raise ValueError("只接受原生JSON类型")


def _pointer(path):
    if not isinstance(path, str) or (path and not path.startswith("/")):
        raise ValueError("path必须是JSON Pointer")
    if re.search(r"~(?![01])", path):
        raise ValueError("JSON Pointer转义无效")
    return tuple(p.replace("~1", "/").replace("~0", "~")
                 for p in path.split("/")[1:]) if path else ()


def _read(original, path):
    node = original
    for part in _pointer(path):
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and re.fullmatch(r"0|[1-9][0-9]*", part) and int(part) < len(node):
            node = node[int(part)]
        else:
            return _MISSING
    return node


def _escape(text):
    return text.replace("~", "~0").replace("/", "~1")


def _nonempty_text(value, name):
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name}必须为非空文本")
    return value


def _locate(records, field, value):
    _nonempty_text(value, field)
    matches = [i for i, record in enumerate(records) if record[field] == value]
    if len(matches) != 1:
        raise ValueError(f"{field}无法精确定位唯一已有记录")
    return matches[0]


def _fact_operation(current, entry):
    if not isinstance(entry, dict):
        raise ValueError("事实条目必须为对象")
    record = entry.get("record")
    selectors = {"root": set(), "object": {"key"}, "searched": {"key"},
                 "searched_list": set(), "failure": {"index"}, "failures_list": set()}
    if not isinstance(record, str) or record not in selectors:
        raise ValueError("未知事实记录类型")
    verb = entry.get("op")
    if verb not in ("set", "append", "remove"):
        raise ValueError("未知操作")
    required = {"record", "path", "op"} | selectors[record]
    if verb != "remove":
        required.add("value")
    if set(entry) != required:
        raise ValueError("事实条目键缺失或多余；remove不得含value")
    path = entry["path"]
    _pointer(path)
    if record == "root":
        if path not in ("/at", "/holding"):
            raise ValueError("root仅允许at或holding")
        absolute = path
    elif record == "object":
        absolute = "/objects/" + _escape(_nonempty_text(entry["key"], "key")) + path
    elif record == "searched":
        index = _locate(current["searched"], "location", entry["key"])
        absolute = f"/searched/{index}" + path
    elif record in ("searched_list", "failures_list"):
        if path != "":
            raise ValueError("集合条目path必须为空")
        absolute = "/searched" if record == "searched_list" else "/failures"
    else:
        index = entry["index"]
        if type(index) is not int or index < 0:
            raise ValueError("failure index必须是非负整数")
        absolute = f"/failures/{index}" + path
    operation = {"op": verb, "path": absolute}
    if verb != "remove":
        operation["value"] = deepcopy(entry["value"])
    return operation


def _goal_operation(current, entry):
    if not isinstance(entry, dict) or not {"id", "field", "value"} <= entry.keys():
        raise ValueError("目标条目必须包含id/field/value")
    if set(entry) - {"id", "field", "value", "evidence"}:
        raise ValueError("目标条目包含未定义键")
    if entry["field"] not in ("status", "object", "instance"):
        raise ValueError("目标仅允许编辑status/object/instance")
    index = _locate(current["subgoals"], "id", entry["id"])
    return {"op": "set", "path": f"/subgoals/{index}/{entry['field']}",
            "value": deepcopy(entry["value"])}


def _evidence(original, entry, index):
    result = {"goal_index": index, "status": "missing", "references": []}
    if not isinstance(entry, dict):
        result["status"] = "invalid"
        return result
    if "evidence" not in entry or entry["evidence"] == []:
        return result
    references = entry["evidence"]
    if not isinstance(references, list):
        result["status"] = "invalid"
        return result
    result["status"] = "recorded"
    for i, reference in enumerate(references):
        source = reference.get("source") if isinstance(reference, dict) else None
        row = {"index": i, "source": deepcopy(source), "reference": deepcopy(reference),
               "status": "invalid"}
        try:
            if not isinstance(reference, dict):
                raise ValueError("证据引用必须是对象")
            if source == "memory":
                if set(reference) != {"source", "path"}:
                    raise ValueError("memory引用只能有source/path")
                # 原输入存在不代表为真，也不认可同次写入作为原证据。
                found = _read(original, reference["path"])
                row["status"] = "memory_path_missing" if found is _MISSING else "memory_path_present"
            elif source in ("task", "feedback"):
                if set(reference) != {"source", "quote"}:
                    raise ValueError("文本引用只能有source/quote")
                quote = reference["quote"]
                if not isinstance(quote, str) or not quote.strip():
                    raise ValueError("引用文本必须非空")
                row["status"] = "well_formed_not_verified"
            else:
                raise ValueError("未知证据来源")
        except (ValueError, TypeError) as exc:
            row["reason"] = str(exc)
        result["references"].append(row)
    return result


def convert_delta(memory, payload, *, step):
    """转换模型给出的编辑；不接收任务、反馈或客户端，不推断任何字段值。

    只保证固定fact→goal展开顺序的旧patch重放等价。
    """
    try:
        _strict_json(memory)
    except RecursionError as exc:
        raise ValueError("输入记忆不是有限JSON树") from exc
    validate_memory(memory)
    if type(step) is not int or step < 0:
        raise ValueError("step必须是非负整数")
    result = {"draft_version": DRAFT_VERSION, "failed": False, "reason": None,
              "memory": deepcopy(memory), "operations": [], "operation_sources": [],
              "conversion_rejections": [], "patch_rejections": [], "evidence": []}
    try:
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

    for section in ("fact_delta", "goal_delta"):
        for index, entry in enumerate(payload[section]):
            origin = {"section": section, "index": index}
            if section == "goal_delta":
                result["evidence"].append(_evidence(memory, entry, index))
            try:
                operation = (_fact_operation(result["memory"], entry) if section == "fact_delta"
                             else _goal_operation(result["memory"], entry))
            except (ValueError, TypeError, KeyError) as exc:
                result["conversion_rejections"].append(dict(origin, reason=str(exc)))
                continue
            op_index = len(result["operations"])
            result["operations"].append(operation)
            result["operation_sources"].append(dict(origin))
            updated, rejected = apply_operations(result["memory"], [operation], step=step)
            for rejection in rejected:
                result["patch_rejections"].append(dict(
                    origin, operation_index=op_index, operation=deepcopy(rejection["operation"]),
                    reason=rejection["reason"]))
            # 原patch已保证拒绝单条不改变当前状态；后续仅看已接受前缀。
            result["memory"] = updated
    return deepcopy(result)
