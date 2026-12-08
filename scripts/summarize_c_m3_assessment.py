"""校验并汇总既有 M3 评阅标签；不读取参考 facts，不自动判断语义。"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

QUESTIONS = ("holding", "target_location", "target_state")
LABELS = ("correct", "incorrect", "not_stated", "unevaluable")
VERSION = "c-m3-assessment-summary-v1"


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _index(samples):
    if not isinstance(samples, list) or not samples:
        raise ValueError("样本必须为非空列表")
    result = {}
    for sample in samples:
        if not isinstance(sample, dict):
            raise ValueError("样本必须为对象")
        key = sample.get("sample_id")
        if not isinstance(key, str) or not key or key in result:
            raise ValueError("sample_id 缺失或重复")
        result[key] = sample
    return result


def _validated_rows(packet, assessment):
    manifest = packet.get("manifest")
    if not isinstance(manifest, dict):
        raise ValueError("缺少材料来源登记")
    originals = _index(packet.get("samples"))
    labels = _index(assessment.get("samples"))
    immutable = [{k: v for k, v in sample.items() if k not in {"answers", "reviewer"}}
                 for sample in packet["samples"]]
    hashes = {"manifest_sha256": _hash(manifest),
              "materials_sha256": _hash({"manifest": manifest, "samples": immutable})}
    if any(packet.get(key) != value or assessment.get(key) != value for key, value in hashes.items()):
        raise ValueError("材料或来源散列不一致")
    if manifest.get("requested_count") != len(originals) or set(originals) != set(labels):
        raise ValueError("评阅样本集合或数量不完整")
    split = manifest.get("split")
    if split not in {"valid_seen", "valid_unseen"}:
        raise ValueError("只接收正式 valid_seen 或 valid_unseen 材料")
    rows = []
    for key, original in originals.items():
        summary = original.get("summary")
        if not isinstance(summary, str):
            raise ValueError("原材料缺少摘要文本")
        answers = labels[key].get("answers")
        if not isinstance(answers, dict) or set(answers) != set(QUESTIONS):
            raise ValueError("每个样本必须完整保留三个问题")
        for answer in answers.values():
            if not isinstance(answer, dict):
                raise ValueError("答案必须为对象")
            for field in ("answer", "reason"):
                if not isinstance(answer.get(field), str) or not answer[field].strip():
                    raise ValueError("答案和理由必须为非空文本")
            if answer.get("judgment") not in LABELS:
                raise ValueError("判断标签非法或尚未填写")
            evidence = answer.get("summary_evidence")
            quotes = [evidence] if isinstance(evidence, str) else evidence
            if (not isinstance(quotes, list) or not quotes
                    or any(not isinstance(q, str) or not q.strip() or q not in summary for q in quotes)):
                raise ValueError("摘要证据必须是原摘要中的非空子串")
        rows.append({"split": split, "initial_placeholder": original.get("step") == 1 and summary.strip() == "(none)",
                     "answers": answers})
    return rows, {"split": split, "sample_count": len(rows), **hashes}, set(originals)


def _metrics(labels):
    labels = list(labels)
    counts = Counter(labels)
    total = len(labels)
    evaluated = counts["correct"] + counts["incorrect"]
    return {"total_questions": total, "counts": {key: counts[key] for key in LABELS},
            "accuracy_numerator": counts["correct"], "accuracy_denominator": evaluated,
            "accuracy": counts["correct"] / evaluated if evaluated else None,
            "answered_fraction_numerator": evaluated, "answered_fraction_denominator": total,
            "answered_fraction": evaluated / total if total else None}


def _aggregate(rows):
    return {"sample_count": len(rows),
            **_metrics(row["answers"][question]["judgment"] for row in rows for question in QUESTIONS),
            "by_question": {question: _metrics(row["answers"][question]["judgment"] for row in rows)
                            for question in QUESTIONS}}


def _with_splits(rows):
    return {**_aggregate(rows), "by_split": {
        split: _aggregate([row for row in rows if row["split"] == split])
        for split in sorted({row["split"] for row in rows})}}


def summarize_assessments(pairs):
    """只汇总已给定的标签；材料与引用校验不构成自动语义判分。"""
    rows, sources, seen = [], [], set()
    for packet, assessment in pairs:
        current, source, ids = _validated_rows(packet, assessment)
        if seen & ids:
            raise ValueError("不同输入包重复包含相同样本，不能重复计数")
        seen.update(ids)
        rows.extend(current)
        sources.append(source)
    if not rows:
        raise ValueError("至少需要一组完整材料与评阅标签")
    initial = [row for row in rows if row["initial_placeholder"]]
    sensitivity = [row for row in rows if not row["initial_placeholder"]]
    return {"schema_version": VERSION, **_with_splits(rows),
            "packets": sources,
            "initial_placeholders": {"definition": "step=1 且摘要去除首尾空白后等于 (none)",
                                     **_with_splits(initial)},
            "sensitivity_without_initial_placeholders": _with_splits(sensitivity),
            "interpretation": [
                "accuracy = correct / (correct + incorrect)，零分母为 null。",
                "answered_fraction = (correct + incorrect) / 全部问题数，同时保留 not_stated 和 unevaluable。",
                "not_stated 可能是目标尚未发现或摘要未写明，不等于漏记率。",
                "初始占位摘要单列；敏感性结果只排除原样本中的初始占位，不重抽，也不把初始化空白归因于漏记。",
                "局步样本只作描述性抽查，不作为相互独立的任务成功率试验。",
            ]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="校验材料后汇总已有 M3 标签，不自动语义判分")
    parser.add_argument("--packet", action="append", type=Path, required=True,
                        help="原始 review.json，可重复；按给出顺序与 assessment 配对")
    parser.add_argument("--assessment", action="append", type=Path, required=True,
                        help="已有标签 JSON，可重复；按给出顺序与 packet 配对")
    parser.add_argument("--output-dir", type=Path, required=True, help="必须是不存在的新目录")
    args = parser.parse_args(argv)
    if len(args.packet) != len(args.assessment):
        parser.error("packet 与 assessment 的数量必须相同")
    if args.output_dir.exists():
        raise FileExistsError(args.output_dir)
    pairs = [(json.loads(p.read_text(encoding="utf8")), json.loads(a.read_text(encoding="utf8")))
             for p, a in zip(args.packet, args.assessment)]
    result = summarize_assessments(pairs)
    args.output_dir.mkdir(parents=True, exist_ok=False)
    with (args.output_dir / "summary.json").open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(f"已汇总 {result['sample_count']} 个样本、{result['total_questions']} 个问题。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
