"""依据明确的公开反馈诊断开关状态，仅读取 memory-v1。"""
from __future__ import annotations

import re

from agent.memory_contract import entity_type

FEEDBACK_DIAGNOSTICS_VERSION = "memory-feedback-v1"

_ACTION = re.compile(r"You (open|close) the ([^.]+)\.")
_ARRIVAL = re.compile(r"You arrive at ([^.]+)\.")
_OBSERVATION = re.compile(r"The ([^.]+) is (open|closed)\.")
_ITEM = r"(?:a|an) [a-z][a-z0-9_]* [1-9][0-9]*"
_CONTENTS = re.compile(rf"In it, you see (?:nothing|{_ITEM}(?:, {_ITEM})*(?:,? and {_ITEM})?)\.")


def _opened_evidence(feedback: str) -> tuple[dict[str, bool], str | None]:
    """识别整段规范句子。任何不受支持的句子使整段不参与评估。"""
    sentences = re.split(r"(?<=\.)\s+", feedback.strip())
    first = sentences[0]
    action = _ACTION.fullmatch(first)
    arrival = _ARRIVAL.fullmatch(first)
    context_entity = None
    assertions = []
    if action:
        verb, context_entity = action.groups()
        assertions.append((context_entity, verb == "open"))
        sentences = sentences[1:]
    elif arrival:
        context_entity = arrival[1]
        sentences = sentences[1:]

    if sentences and _CONTENTS.fullmatch(sentences[-1]):
        sentences = sentences[:-1]
        has_contents = True
    else:
        has_contents = False

    for sentence in sentences:
        observed = _OBSERVATION.fullmatch(sentence)
        if not observed or (context_entity is not None and observed[1] != context_entity):
            return {}, "unsupported_feedback"
        assertions.append((observed[1], observed[2] == "open"))

    opened_by_entity: dict[str, bool] = {}
    for entity, opened in assertions:
        if entity_type(entity) is None:
            return {}, "unsupported_feedback"
        if entity in opened_by_entity and opened_by_entity[entity] != opened:
            return {}, "conflicting_feedback"
        opened_by_entity[entity] = opened

    # 内容列表依附于紧邻的明确开启句。列表自身不构成开关证据。
    if not assertions or (has_contents and not assertions[-1][1]):
        return {}, "unsupported_feedback"
    return opened_by_entity, None


def diagnose_feedback(
    memory_before: dict,
    memory_after: dict,
    *,
    command: str | None,
    feedback: str | None,
    update_failed: bool = False,
) -> dict:
    """逐个实体比较公开反馈与更新后记忆，命令不用于推断状态。"""
    evidence = []
    issues = []
    if update_failed:
        opened_by_entity, reason = {}, "update_failed"
    elif not isinstance(command, str) or not command.strip():
        opened_by_entity, reason = {}, "missing_command"
    elif not isinstance(feedback, str) or not feedback.strip():
        opened_by_entity, reason = {}, "missing_or_invalid_feedback"
    else:
        opened_by_entity, reason = _opened_evidence(feedback)

    if opened_by_entity:
        before_opened = {row["location"]: row["opened"] for row in memory_before["searched"]}
        after_rows = {row["location"]: (index, row["opened"])
                      for index, row in enumerate(memory_after["searched"])}
        for entity, expected in opened_by_entity.items():
            index, actual = after_rows.get(entity, (None, None))
            path = "/memory/searched" if index is None else f"/memory/searched/{index}/opened"
            if actual is None:
                status = "missing_or_unknown"
            elif actual == expected:
                status = "matched"
            else:
                status = "conflict"
            item = {
                "entity": entity,
                "expected_opened": expected,
                "before_opened": before_opened.get(entity),
                "after_opened": actual,
                "status": status,
                "paths": [path],
            }
            evidence.append(item)
            if status != "matched":
                issues.append({**item, "code": f"opened_{status}"})

    return {
        "version": FEEDBACK_DIAGNOSTICS_VERSION,
        "status": "not_assessed" if reason else ("issues" if issues else "consistent"),
        "reason": reason,
        "evidence_count": len(evidence),
        "evaluated_count": len(evidence),
        "issue_count": len(issues),
        "evidence": evidence,
        "issues": issues,
    }
