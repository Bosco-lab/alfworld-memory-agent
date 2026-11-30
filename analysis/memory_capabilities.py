"""依据独立人工断言评价记忆更新；不调用模型、不修正记忆。"""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re

from agent.memory_contract import validate_memory

VERSION = "memory-capabilities-v1"
DIMENSIONS = frozenset(("feedback_coverage", "history_preservation", "event_consistency",
                       "target_binding", "progress_retention", "corrupted_state_recovery"))
ROLES = frozenset(("synthetic_contract", "historical_regression", "new_train_probe"))
MISSING = object()


def pointer_parts(path):
    """解析标准JSON Pointer，拒绝非法转义和非字符串。"""
    if not isinstance(path, str) or (path and not path.startswith("/")):
        raise ValueError(f"非法JSON Pointer：{path!r}")
    if re.search(r"~(?![01])", path):
        raise ValueError(f"非法JSON Pointer转义：{path!r}")
    return tuple(p.replace("~1", "/").replace("~0", "~") for p in path.split("/")[1:]) if path else ()


def _read(value, parts):
    for part in parts:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", part) and int(part) < len(value):
            value = value[int(part)]
        else:
            return MISSING
    return value


def _require_json(value):
    if type(value) is dict:
        if not all(type(key) is str for key in value):
            raise ValueError("JSON对象键必须是字符串")
        for item in value.values():
            _require_json(item)
    elif type(value) is list:
        for item in value:
            _require_json(item)
    elif value is not None and type(value) not in (str, int, float, bool):
        raise ValueError("记忆包含非JSON类型")


def _json(value):
    _require_json(value)
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _equal(left, right):
    return left is not MISSING and right is not MISSING and _json(left) == _json(right)


def _path(parts):
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def _changes(before, after, parts=()):
    if before is not MISSING and after is not MISSING and _equal(before, after):
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            yield from _changes(before.get(key, MISSING), after.get(key, MISSING), parts + (key,))
    elif isinstance(before, list) and isinstance(after, list):
        for index in range(max(len(before), len(after))):
            yield from _changes(before[index] if index < len(before) else MISSING,
                                after[index] if index < len(after) else MISSING, parts + (str(index),))
    else:
        yield parts, before, after


def validate_case(case):
    required = {"id", "family", "role", "source", "task", "step", "command", "feedback",
                "memory_before", "assertions", "allowed_change_paths"}
    if not isinstance(case, dict) or not required <= case.keys() or set(case) - required - {"description"}:
        raise ValueError("用例缺少必要字段或包含未定义字段")
    for key in ("id", "task", "command", "feedback"):
        if not isinstance(case[key], str) or not case[key].strip():
            raise ValueError(f"{key}必须为非空文本")
    if case["family"] not in DIMENSIONS or case["role"] not in ROLES:
        raise ValueError("未知能力类别或样本来源分类")
    if not isinstance(case["source"], dict) or not case["source"]:
        raise ValueError("source必须为非空来源对象")
    if type(case["step"]) is not int or case["step"] < 1:
        raise ValueError("step必须为正整数")
    validate_memory(case["memory_before"])
    _json(case)
    if not isinstance(case["assertions"], list) or not case["assertions"]:
        raise ValueError("至少需要一条明确断言")
    ids = set()
    for assertion in case["assertions"]:
        if not isinstance(assertion, dict) or not {"id", "dimension", "path", "op"} <= assertion.keys():
            raise ValueError("断言结构不完整")
        aid = assertion["id"]
        if not isinstance(aid, str) or not aid or aid in ids:
            raise ValueError("断言id必须非空且唯一")
        ids.add(aid)
        if assertion["dimension"] not in DIMENSIONS:
            raise ValueError("未知断言维度")
        parts = pointer_parts(assertion["path"])
        op = assertion["op"]
        if op not in {"equals", "set_equals", "unchanged", "absent", "length_equals", "one_of", "contains"}:
            raise ValueError("未知断言操作")
        keys = {"id", "dimension", "path", "op"} | ({"value"} if op in {"equals", "set_equals", "length_equals", "one_of", "contains"} else set())
        if set(assertion) != keys:
            raise ValueError("断言value缺失或存在未定义字段")
        if op == "unchanged" and _read(case["memory_before"], parts) is MISSING:
            raise ValueError("unchanged必须指向原记忆中的已有字段")
        if op == "set_equals":
            value = assertion["value"]
            if not isinstance(value, list) or len({_json(x) for x in value}) != len(value):
                raise ValueError("set_equals期望必须为无重复项的列表")
        if op == "one_of" and (not isinstance(assertion["value"], list) or not assertion["value"]):
            raise ValueError("one_of必须列出至少一个合法值")
        if op == "contains" and (not isinstance(assertion["value"], str) or not assertion["value"]):
            raise ValueError("contains必须指定非空文本证据")
        if op == "length_equals" and (type(assertion["value"]) is not int or assertion["value"] < 0):
            raise ValueError("length_equals期望必须为非负整数")
    paths = case["allowed_change_paths"]
    if not isinstance(paths, list):
        raise ValueError("allowed_change_paths必须为列表")
    for path in paths:
        if not pointer_parts(path):
            raise ValueError("不能允许任意根对象变化")


def load_cases(paths):
    cases, ids = [], set()
    for path in paths:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or set(payload) != {"schema_version", "description", "cases"}:
            raise ValueError(f"{path}：用例文件结构错误")
        if payload["schema_version"] != VERSION or not isinstance(payload["description"], str):
            raise ValueError(f"{path}：版本或说明错误")
        if not isinstance(payload["cases"], list) or not payload["cases"]:
            raise ValueError(f"{path}：用例列表为空")
        for case in payload["cases"]:
            validate_case(case)
            if case["id"] in ids:
                raise ValueError(f"重复用例id：{case['id']}")
            ids.add(case["id"])
            cases.append(case)
    if not cases:
        raise ValueError("没有用例")
    return cases


def evaluate_case(case, memory, *, failed=False, illegal_operations=()):
    validate_case(case)
    error = None
    try:
        validate_memory(memory)
        _json(memory)
    except (ValueError, TypeError) as exc:
        error = str(exc)
    if error:
        return deepcopy({"case_id": case["id"], "family": case["family"], "role": case["role"],
            "passed": False, "valid_memory": False, "validation_error": error,
            "update_failed": bool(failed), "illegal_operations": list(illegal_operations),
            "assertions": [dict(a, passed=False, reason="invalid_memory") for a in case["assertions"]],
            "unexpected_changes": []})
    assertions = []
    for assertion in case["assertions"]:
        actual = _read(memory, pointer_parts(assertion["path"]))
        op = assertion["op"]
        expected = (_read(case["memory_before"], pointer_parts(assertion["path"]))
                    if op == "unchanged" else assertion.get("value", MISSING))
        if op == "absent":
            passed = actual is MISSING
        elif op == "length_equals":
            passed = isinstance(actual, (list, dict)) and len(actual) == expected
        elif op == "one_of":
            passed = any(_equal(actual, candidate) for candidate in expected)
        elif op == "contains":
            passed = isinstance(actual, str) and expected in actual
        elif op == "set_equals":
            passed = (isinstance(actual, list) and len(actual) == len(expected)
                      and Counter(_json(x) for x in actual) == Counter(_json(x) for x in expected))
        else:
            passed = _equal(actual, expected)
        row = dict(assertion, passed=passed, actual_present=actual is not MISSING)
        if actual is not MISSING:
            row["actual"] = actual
        if expected is not MISSING:
            row["expected"] = expected
        assertions.append(row)
    allowed = [pointer_parts(p) for p in case["allowed_change_paths"]]
    unexpected = []
    for parts, before, after in _changes(case["memory_before"], memory):
        if any(parts[:len(prefix)] == prefix for prefix in allowed):
            continue
        row = {"path": _path(parts), "before_present": before is not MISSING, "after_present": after is not MISSING}
        if before is not MISSING:
            row["before"] = before
        if after is not MISSING:
            row["after"] = after
        unexpected.append(row)
    return deepcopy({"case_id": case["id"], "family": case["family"], "role": case["role"],
            "passed": not error and not failed and not illegal_operations and not unexpected
                      and all(a["passed"] for a in assertions),
            "valid_memory": error is None, "validation_error": error, "update_failed": bool(failed),
            "illegal_operations": list(illegal_operations), "assertions": assertions,
            "unexpected_changes": unexpected})


def summarize(evaluations):
    def counts(rows):
        return {"total": len(rows), "passed": sum(bool(x["passed"]) for x in rows),
                "failed": sum(not x["passed"] for x in rows)}
    result = counts(evaluations)
    for field in ("family", "role"):
        result["by_" + field] = {
            key: counts([row for row in evaluations if row[field] == key])
            for key in sorted({row[field] for row in evaluations})}
    result["by_dimension"] = {
        dimension: counts([a for row in evaluations for a in row["assertions"] if a["dimension"] == dimension])
        for dimension in sorted({a["dimension"] for row in evaluations for a in row["assertions"]})}
    return result
