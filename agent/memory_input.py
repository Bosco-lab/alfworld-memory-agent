"""M4 的可选无损路径记录输入。"""
from copy import deepcopy
import json


_PATH_RECORDS_INTRO = (
    "Full previous memory is encoded losslessly below as JSON Pointer-addressed records. "
    "Keys are the current path index in the original memory; never prefix output paths with "
    "/memory_by_path. Array indices refer to this snapshot and shift after removals.\n"
)


def _escape_segment(segment: str) -> str:
    """按 RFC 6901 转义 JSON Pointer 的单个路径段。"""
    return segment.replace("~", "~0").replace("/", "~1")


def build_path_records(memory: dict) -> dict:
    """按原顺序展开已知集合，并复制完整记录、空集合及根扩展字段。"""
    records = {}
    for field, value in memory.items():
        path = f"/{_escape_segment(field)}"
        if field == "objects" and value:
            for name, record in value.items():
                records[f"{path}/{_escape_segment(name)}"] = deepcopy(record)
        elif field in {"searched", "subgoals", "failures"} and value:
            for index, record in enumerate(value):
                records[f"{path}/{index}"] = deepcopy(record)
        else:
            records[path] = deepcopy(value)
    return records


def build_path_record_message(
    task: str, plan: str, memory: dict, step: int, command: str, feedback: str,
) -> str:
    """用完整记忆、计划文本和公开反馈构造 memory-p6 的用户消息。"""
    payload = {
        "input_format": "memory-path-records-v1",
        "task": task,
        "plan": plan,
        "memory_by_path": build_path_records(memory),
        "step": step,
        "command": command,
        "feedback": feedback,
    }
    return _PATH_RECORDS_INTRO + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
