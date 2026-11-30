"""准备 M3 人工抽查材料；只抽样和回放，不自动判断摘要对错。"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.replay import load_trajectory, replay_trajectory, sha256_file, validate_trajectory

VERSION = "c-m3-human-review-v1"
QUESTIONS = {
    "holding": "仅根据摘要，目前手持什么？未写明请记 unknown。",
    "target_location": "仅根据摘要，目标物体的具体实例及位置是什么？未写明请记 unknown。",
    "target_state": "仅根据摘要，目标物体的状态是什么？未写明请记 unknown。",
}
JUDGMENTS = {"correct", "incorrect", "not_stated", "unevaluable"}


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _task(rows):
    initial = rows[0]["observation"]
    marker = "Your task is to:"
    if initial.count(marker) != 1:
        raise ValueError("首步观察缺少唯一任务指令，不能从游戏路径推导任务")
    task = initial.split(marker, 1)[1].strip()
    if not task:
        raise ValueError("任务指令为空")
    return task


def _update_flag(row):
    if "summary_updated" not in row or type(row["summary_updated"]) is not bool:
        raise ValueError("after 模式要求显式 summary_updated，不能猜测更新是否发生")
    if type(row.get("summary_failed")) is not bool:
        raise ValueError("summary_failed 必须为布尔值")
    if row["summary_updated"] and (row["summary_failed"] or row["done"] or row["won"]):
        raise ValueError("摘要更新标记与失败或环境终止标记冲突")
    return row["summary_updated"]


def select_candidates(sources, *, count=30, seed=20261130, split, snapshot="prompt"):
    """按任务轮转，再按局轮转；局内以稳定散列顺序抽取，不按成败筛选。"""
    if type(count) is not int or count <= 0 or type(seed) is not int:
        raise ValueError("count须为正整数，seed须为整数")
    if split not in {"train", "valid_seen", "valid_unseen"} or snapshot not in {"prompt", "after"}:
        raise ValueError("无效split或snapshot")
    if not sources:
        raise ValueError("没有输入日志")
    candidates = []
    excluded = Counter()
    runs = set()
    config_id = None
    for source in sources:
        rows = source["rows"]
        validate_trajectory(rows)
        first = rows[0]
        if first.get("group") != "M3" or first["split"] != split:
            raise ValueError("只能使用指定split的M3日志，不能混组或混划分")
        cid = first.get("config_id")
        if not isinstance(cid, str) or not cid:
            raise ValueError("缺少config_id，不能确认配置一致")
        if config_id is None:
            config_id = cid
        if cid != config_id:
            raise ValueError("一个人工抽查包不能混合config_id")
        if first["run_key"] in runs:
            raise ValueError("重复run_key，不能重复计算一局")
        runs.add(first["run_key"])
        task = _task(rows)
        for i, row in enumerate(rows):
            if row.get("group") != "M3" or row.get("config_id") != cid:
                raise ValueError("同一日志的组或配置发生变化")
            if type(row.get("summary_failed")) is not bool:
                raise ValueError("summary_failed必须为布尔值")
            if snapshot == "prompt":
                summary = row.get("summary_in_prompt")
                if not isinstance(summary, str):
                    raise ValueError("缺少summary_in_prompt，不能用summary_text替代决策前摘要")
                if i == 0:
                    origin = "initial"
                elif rows[i - 1]["summary_failed"]:
                    origin = "carried_after_failed_update"
                elif rows[i - 1].get("summary_updated") is False:
                    origin = "carried_without_update"
                elif rows[i - 1].get("summary_updated") is True:
                    origin = "previous_step_updated"
                else:
                    origin = "update_flag_unavailable"
                phase = "before"
            else:
                if not _update_flag(row):
                    excluded["not_updated"] += 1
                    continue
                summary = row.get("summary_after")
                if not isinstance(summary, str):
                    raise ValueError("after模式要求显式summary_after")
                if row.get("summary_text") != summary:
                    raise ValueError("summary_after与实际存储的summary_text不一致")
                origin = "this_step_updated"
                phase = "after"
            if snapshot == "prompt" and i == 0 and not summary.strip():
                excluded["initial_empty_summary"] += 1
                continue
            sample_id = _hash([row["run_key"], row["task_id"], row["step"], snapshot])[:24]
            candidates.append({
                "sample_id": sample_id, "source_log": str(Path(source["path"]).resolve()),
                "run_key": row["run_key"], "task_id": row["task_id"],
                "task_type": row["task_type"], "step": row["step"], "task": task,
                "summary": summary, "snapshot": snapshot, "truth_phase": phase,
                "summary_origin": origin, "terminal_action": bool(row["won"] or row["done"]),
                "last_logged_action": i == len(rows) - 1,
                "context_truncated": row.get("context_truncated"),
            })
    if len(candidates) < count:
        raise ValueError(f"可用样本不足：需要{count}，只有{len(candidates)}；不会自动缩减或造样本")
    tasks = defaultdict(lambda: defaultdict(list))
    for item in candidates:
        tasks[item["task_id"]][item["run_key"]].append(item)
    queues = {}
    for task_id, episodes in tasks.items():
        run_ids = sorted(episodes, key=lambda run: _hash([seed, task_id, run]))
        by_run = {run: deque(sorted(episodes[run], key=lambda s: _hash([seed, s["sample_id"]])))
                  for run in run_ids}
        ordered = []
        while any(by_run.values()):
            for run in run_ids:
                if by_run[run]:
                    ordered.append(by_run[run].popleft())
        queues[task_id] = deque(ordered)
    task_ids = sorted(queues, key=lambda task: _hash([seed, task]))
    selected = []
    while len(selected) < count:
        for task in task_ids:
            if queues[task]:
                selected.append(queues[task].popleft())
                if len(selected) == count:
                    break
    return selected, {
        "sampling": "task_then_episode_round_robin_with_seeded_sha256_step_order",
        "seed": seed, "requested_count": count, "eligible_samples": len(candidates),
        "source_episodes": len(runs), "source_tasks": len(tasks),
        "sampled_episodes": len({s["run_key"] for s in selected}),
        "sampled_tasks": len({s["task_id"] for s in selected}),
        "config_id": config_id, "split": split, "snapshot": snapshot,
        "excluded": dict(excluded),
    }


def prepare_packet(paths, data_dir, *, count=30, seed=20261130, split, scope,
                   snapshot="prompt"):
    """先验证所有来源日志，再构造相互分离的填写包与回放参考包。"""
    if scope not in {"development", "formal"}:
        raise ValueError("scope必须显式为development或formal")
    if scope == "formal" and split == "train":
        raise ValueError("训练日志不能标为正式结果")
    paths = [Path(p).expanduser().resolve() for p in paths]
    sources = []
    for path in paths:
        source_hash = sha256_file(path)
        rows = load_trajectory(path)
        if sha256_file(path) != source_hash:
            raise ValueError("读取期间日志SHA发生变化")
        sources.append({"path": path, "rows": rows, "sha256": source_hash})
    selected, sampling = select_candidates(sources, count=count, seed=seed,
                                          split=split, snapshot=snapshot)
    replayed = {}
    source_manifest = []
    for source in sources:
        path = source["path"]
        original_hash = source["sha256"]
        if sha256_file(path) != original_hash:
            raise ValueError("抽样后来源SHA发生变化")
        records, report = replay_trajectory(path, Path(data_dir))
        if (report.get("status") != "matched" or report.get("replay_matched") is not True
                or report.get("matched_steps") != len(source["rows"])
                or report.get("expected_steps") != len(source["rows"])
                or report.get("source_log_sha256") != original_hash
                or sha256_file(path) != original_hash):
            raise ValueError(f"回放或来源SHA核对失败：{path}")
        steps = [x for x in records if x.get("event") == "step"]
        if (len(steps) != len(source["rows"])
                or [x.get("step") for x in steps] != list(range(1, len(steps) + 1))
                or any(x.get("matches_log") is not True or x.get("offline_ground_truth") is not True
                       for x in steps)):
            raise ValueError(f"回放记录不完整或未经验证：{path}")
        replayed[str(path)] = {x["step"]: x for x in steps}
        source_manifest.append({
            "path": str(path), "sha256": original_hash,
            "run_key": source["rows"][0]["run_key"],
            "task_id": source["rows"][0]["task_id"],
            "gamefile": source["rows"][0]["gamefile"],
            "gamefile_sha256": report["gamefile_sha256"],
            "replay_matched_steps": len(steps),
        })
    manifest = {**sampling, "scope": scope, "api_requests": 0,
                "source_logs": sorted(source_manifest, key=lambda s: s["run_key"])}
    review = {"schema_version": VERSION, "status": "pending_human_review",
              "manifest": deepcopy(manifest), "samples": []}
    reference = {"schema_version": VERSION, "offline_only": True,
                 "manifest": deepcopy(manifest), "samples": []}
    for item in selected:
        review["samples"].append({**deepcopy(item), "reviewer": None,
                                  "answers": {key: {"question": q, "answer": None,
                                                    "judgment": None, "reason": None}
                                              for key, q in QUESTIONS.items()}})
        record = replayed[item["source_log"]][item["step"]]
        phase = item["truth_phase"]
        truth = record.get("truth_" + phase)
        facts = record.get("facts_" + phase)
        if not isinstance(truth, dict) or not isinstance(facts, list):
            raise ValueError("选中时点缺少回放真值或事实记录")
        reference["samples"].append({
            "sample_id": item["sample_id"], "run_key": item["run_key"],
            "task_id": item["task_id"], "step": item["step"],
            "truth_phase": phase, "truth": deepcopy(truth), "facts": deepcopy(facts),
            "projection_note": "位置投影不包含inreceptacleobject等未导出谓词；无法核实时记unevaluable。",
        })
    manifest_hash = _hash(manifest)
    review["manifest_sha256"] = reference["manifest_sha256"] = manifest_hash
    review["materials_sha256"] = _hash({
        "manifest": manifest,
        "samples": [{k: v for k, v in row.items() if k not in {"answers", "reviewer"}}
                    for row in review["samples"]],
    })
    reference["materials_sha256"] = review["materials_sha256"]
    return review, reference


def summarize_reviews(review):
    """只统计人工填写的标签，不读取/理解摘要，也不自动对比truth。"""
    if review.get("schema_version") != VERSION or not isinstance(review.get("samples"), list):
        raise ValueError("不是有效人工抽查包")
    samples = review["samples"]
    material_hash = _hash({
        "manifest": review["manifest"],
        "samples": [{k: v for k, v in row.items() if k not in {"answers", "reviewer"}}
                    for row in samples],
    })
    if material_hash != review.get("materials_sha256") or _hash(review["manifest"]) != review.get("manifest_sha256"):
        raise ValueError("抽查材料或来源登记已被修改，请只填写answers和reviewer")
    if not samples or len(samples) != review["manifest"]["requested_count"]:
        raise ValueError("人工样本数量与登记不一致")
    if len({r["sample_id"] for r in samples}) != len(samples):
        raise ValueError("重复sample_id")
    total = Counter()
    by_question = {key: Counter() for key in QUESTIONS}
    for row in samples:
        answers = row.get("answers")
        if not isinstance(answers, dict) or set(answers) != set(QUESTIONS):
            raise ValueError("每个样本必须保留三个问题")
        for key, answer in answers.items():
            if not isinstance(answer, dict):
                raise ValueError("答案必须为对象")
            label = answer.get("judgment")
            if label is None:
                total["pending"] += 1
                by_question[key]["pending"] += 1
                continue
            if label not in JUDGMENTS:
                raise ValueError("无效人工标签")
            if not isinstance(row.get("reviewer"), str) or not row["reviewer"].strip():
                raise ValueError("已填写判断必须登记人工reviewer")
            if not isinstance(answer.get("answer"), str) or not answer["answer"].strip():
                raise ValueError("已填写判断必须保留人工答案，未知可写unknown")
            total[label] += 1
            by_question[key][label] += 1
    complete = total["pending"] == 0
    evaluated = total["correct"] + total["incorrect"]
    return {
        "schema_version": VERSION, "status": "completed_human_review" if complete else "pending_human_review",
        "sample_count": len(samples), "total_questions": len(samples) * len(QUESTIONS),
        "pending": total["pending"], "correct": total["correct"], "incorrect": total["incorrect"],
        "not_stated": total["not_stated"], "unevaluable": total["unevaluable"],
        "accuracy": total["correct"] / evaluated if complete and evaluated else None,
        "accuracy_denominator": evaluated if complete else None,
        "answered_fraction": evaluated / (len(samples) * len(QUESTIONS)) if complete else None,
        "by_question": {k: {**dict(v), "accuracy": (v["correct"] / (v["correct"] + v["incorrect"]))
                           if complete and (v["correct"] + v["incorrect"]) else None}
                        for k, v in by_question.items()},
        "grading": "human_labels_only_no_automatic_semantic_judgment",
        "manifest_sha256": review.get("manifest_sha256"),
        "materials_sha256": review.get("materials_sha256"),
    }


def write_packet(output_dir, review, reference):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=False)
    for name, payload in [("review.json", review), ("references.json", reference)]:
        (output_dir / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    paragraphs = [
        "# M3 人工抽查材料\n",
        "先只看review.json中的任务与摘要回答三个问题，再打开references.json核对。所有判断由C本人填写；本工具不自动判分。",
        "prompt模式检查决策前实际摘要与动作前truth；末步决策仍可抽取，末步未更新的旧摘要不会拿去比较动作后truth。",
        "after模式只纳入明确summary_updated=true的摘要；失败沿用与终步跳过单列排除，不能据此解释成整个M3系统的错误率。",
        "correct表示已写明且可核实正确；incorrect表示已写明且可核实错误；not_stated表示摘要未说明；unevaluable表示参考投影或证据不足。",
        "answer记录从摘要读出的答案，unknown用于未写明；reason记录判定依据。不要从参考事实反向补写摘要中没有的信息。",
        "全部样本填写reviewer和judgment后才汇总；准确率分母为correct+incorrect，同时单列未写明和不可评估比例，不能用少写信息制造高准确率。",
        "公开材料与离线真值必须分开保存。隐藏facts只供事后人工核对，不能进入Agent或提示词。",
        f"本包用途：{review['manifest']['scope']}；划分：{review['manifest']['split']}；样本数：{len(review['samples'])}。训练材料不是正式结果。",
        "这些局步样本彼此相关，不是独立任务；小样本人工结果只能作描述性分析。",
    ]
    (output_dir / "人工抽查说明.md").write_text("\n\n".join(paragraphs) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description="准备M3人工抽查材料或汇总人工填写的标签；零API")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", help="固定抽样并精确回放，生成空白人工标签")
    p.add_argument("logs", type=Path, nargs="+")
    p.add_argument("--data-dir", type=Path, required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--split", choices=["train", "valid_seen", "valid_unseen"], required=True)
    p.add_argument("--scope", choices=["development", "formal"], required=True)
    p.add_argument("--count", type=int, default=30)
    p.add_argument("--seed", type=int, default=20261130)
    p.add_argument("--snapshot", choices=["prompt", "after"], default="prompt")
    s = sub.add_parser("summarize", help="仅汇总人工标签；未填写完成不输出准确率")
    s.add_argument("review", type=Path)
    s.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "prepare":
        if args.output_dir.exists():
            raise FileExistsError(args.output_dir)
        review, refs = prepare_packet(args.logs, args.data_dir, count=args.count, seed=args.seed,
                                     split=args.split, scope=args.scope, snapshot=args.snapshot)
        write_packet(args.output_dir, review, refs)
        print(f"已准备{len(review['samples'])}个空白人工样本；0次API，尚无人工准确率。")
        return 0
    review = json.loads(args.review.read_text())
    summary = summarize_reviews(review)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as f:
        f.write(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    print(summary["status"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
