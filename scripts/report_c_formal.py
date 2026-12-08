"""核验 C 私有逐局评分，导出不含任务身份的中文交接统计表。"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import io
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import score_c_formal as scorer

VERSION = "c-formal-report-v1"
CATEGORIES = ("holding", "at", "object_location", "object_state", "searched_opened", "searched_found")
COUNTS = ("claims", "evaluated", "correct", "incorrect", "unevaluated")


def fact_category(path):
    if path == "/holding":
        return "holding"
    if path == "/at":
        return "at"
    patterns = (
        (r"/objects/[^/]+/location", "object_location"),
        (r"/objects/[^/]+/states/[^/]+", "object_state"),
        (r"/searched/[^/]+/opened", "searched_opened"),
        (r"/searched/[^/]+/found/[^/]+", "searched_found"))
    for pattern, category in patterns:
        if re.fullmatch(pattern, path):
            return category
    raise ValueError(f"未登记的事实精确率路径：{path}")


def fact_counts(episode):
    categories = {category: Counter({k: 0 for k in COUNTS}) for category in CATEGORIES}
    for step in episode["steps"]:
        if step["skipped"] and step["checks"]:
            raise ValueError("跳过末步不应包含动作后评分")
        for check in step["checks"]:
            if check["kind"] != "fact_precision":
                continue
            correct = check["correct"]
            if correct is not None and type(correct) is not bool:
                raise ValueError("事实判断必须为 bool 或 null")
            count = categories[fact_category(check["path"])]
            count["claims"] += 1
            count["unevaluated" if correct is None else "evaluated"] += 1
            if correct is not None:
                count["correct" if correct else "incorrect"] += 1
    total = Counter()
    for counts in categories.values():
        total.update(counts)
    expected = episode["metrics"]["fact_precision"]
    if any(total[k] != expected[k] for k in COUNTS):
        raise ValueError("逐步事实分类不能还原逐局精确率计数")
    return categories


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_text(rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: scorer.canonical(v) if v is None or isinstance(v, (list,dict,bool)) else v
                         for k,v in row.items()})
    return "\ufeff" + stream.getvalue()


def condition_columns(conditions):
    return dict(condition_id=scorer.fingerprint(conditions)[:16],
                aggregation_scope="all_available" if conditions["split"] == "all_available" else "original_split",
                **conditions)


def export_results(scored_dir, output_dir, *, expected_episodes=2454):
    source, output = Path(scored_dir).resolve(), Path(output_dir).resolve()
    if output.exists():
        raise FileExistsError("输出目录必须不存在，不能覆盖已有交付")
    if output.is_relative_to(source):
        raise ValueError("公开输出必须与私有评分目录分离")
    input_hashes = {name:scorer.digest(source/name) for name in
        ("input_receipt.json","inputs.json","episode_index.json.gz","aggregate.json")}
    receipt = scorer.read_json(source/"input_receipt.json")
    inputs = scorer.read_json(source/"inputs.json")
    index = scorer.read_json(source/"episode_index.json.gz")
    original = scorer.read_json(source/"aggregate.json")
    if (receipt.get("schema_version") != scorer.RUNNER_VERSION or
            receipt.get("metric_version") != scorer.VERSION or receipt.get("api_requests") != 0):
        raise ValueError("不兼容的评分版本或请求登记")
    if receipt.get("fingerprint") != scorer.fingerprint(inputs):
        raise ValueError("私有输入清单指纹不符")
    if receipt["expected_episodes"] != expected_episodes or len(index) != expected_episodes:
        raise ValueError("评分覆盖不完整")
    if receipt["source_sha256"] != inputs["source_sha256"]:
        raise ValueError("生产者源码登记与输入指纹不一致")
    for path, expected in receipt["source_sha256"].items():
        if scorer.digest(ROOT/path) != expected:
            raise ValueError(f"评分生产者源码不一致：{path}")
    if original != scorer.aggregate(index, receipt):
        raise ValueError("逐局索引不能精确复算原聚合")
    jobs = {j["run_key"]:j for j in inputs["jobs"]}
    keys = {e["run_key"] for e in index}
    if len(jobs) != len(inputs["jobs"]) or len(keys) != len(index) or set(jobs) != keys:
        raise ValueError("索引与输入清单的逐局身份不唯一或不完整")
    wanted = {scorer.fingerprint(k)+".json.gz" for k in keys}
    if {p.name for p in (source/"episodes").iterdir()} != wanted:
        raise ValueError("评分分片集合存在遗漏或额外文件")
    by_condition = defaultdict(lambda: {c: Counter({k:0 for k in COUNTS}) for c in CATEGORIES})
    condition_episodes = defaultdict(list)
    for number, compact in enumerate(index,1):
        key, job = compact["run_key"], jobs[compact["run_key"]]
        saved = scorer.read_json(source/"episodes"/(scorer.fingerprint(key)+".json.gz"))
        payload = dict(episode=saved["episode"], replay_report=saved["replay_report"])
        if saved.get("payload_sha256") != scorer.fingerprint(payload):
            raise ValueError("评分分片载荷 SHA256 不符")
        if (saved.get("fingerprint") != receipt["fingerprint"] or
                saved.get("source_sha256") != job["source_sha256"] or
                saved.get("game_sha256") != job["game_sha256"]):
            raise ValueError("评分分片的生产者或原始来源不符")
        if (compact["source_log_sha256"] != job["source_sha256"] or
                compact["gamefile_sha256"] != job["game_sha256"]):
            raise ValueError("索引的原始来源不符")
        for field, expected in job["conditions"].items():
            if field == "temperature_status" or (field == "temperature" and expected is None):
                continue
            if compact["conditions"].get(field) != expected:
                raise ValueError(f"评分条件与原始输入清单不符：{field}")
        if scorer.compact_episode(saved["episode"]) != compact:
            raise ValueError("评分分片与逐局索引不一致")
        if saved["replay_report"].get("replay_matched") is not True:
            raise ValueError("评分分片缺少精确回放凭据")
        counts = fact_counts(saved["episode"])
        condition = scorer.canonical(compact["conditions"])
        for category, values in counts.items():
            by_condition[condition][category].update(values)
        condition_episodes[condition].append(compact)
        if number % 100 == 0:
            print(f"已核验 {number}/{len(index)} 个评分分片", flush=True)

    # 只有相同全部条件下同时包含 seen 与 unseen，才派生 all_available；重复编号不混合。
    split_sets = defaultdict(dict)
    for condition, episodes in condition_episodes.items():
        values = scorer.loads(condition)
        split = values.pop("split")
        split_sets[scorer.canonical(values)][split] = episodes
    pooled_groups = []
    for other, splits in sorted(split_sets.items()):
        if set(splits) != {"valid_seen","valid_unseen"}:
            continue
        combined = []
        pooled_conditions = dict(scorer.loads(other), split="all_available")
        pooled_key = scorer.canonical(pooled_conditions)
        for split, episodes in splits.items():
            original_key = scorer.canonical(dict(scorer.loads(other),split=split))
            for category in CATEGORIES:
                by_condition[pooled_key][category].update(by_condition[original_key][category])
            for episode in episodes:
                copied = dict(episode, conditions=pooled_conditions)
                combined.append(copied)
        pooled_groups.extend(scorer.aggregate(combined, receipt)["groups"])

    metric_rows, update_rows, fact_rows = [], [], []
    for group in [*original["groups"], *pooled_groups]:
        conditions = condition_columns(group["conditions"])
        for kind, values in group["metrics"].items():
            metric_rows.append(dict(conditions, episodes=group["episodes"], metric=kind, **values))
        update_rows.append(dict(conditions, episodes=group["episodes"], **group["updates"],
            episodes_with_failed_update=group["episodes_with_failed_update"],
            episodes_with_illegal_operation=group["episodes_with_illegal_operation"],
            episodes_with_critical_error=group["episodes_with_critical_error"],
            critical_error_steps=group["critical_error_steps"]))
        counts = by_condition[scorer.canonical(group["conditions"])]
        total = Counter()
        for category in CATEGORIES:
            values = dict(counts[category]); total.update(values)
            values["rate"] = values["correct"]/values["evaluated"] if values["evaluated"] else None
            fact_rows.append(dict(conditions, episodes=group["episodes"], category=category, **values))
        if any(total[k] != group["metrics"]["fact_precision"][k] for k in COUNTS):
            raise ValueError("条件事实分类不能精确还原总计")

    export_receipt = dict(schema_version=VERSION, verified_shards=len(index), api_requests=0,
        aggregate_recomputed_exactly=True, shard_payloads_verified=True,
        fact_category_counts_reconciled=True,
        inputs_sha256=input_hashes,
        exporter_sha256=scorer.digest(Path(__file__)),
        scope="groups 保留原分层；pooled_groups 仅同条件 seen+unseen，不能把两者再次求和",
        unknowns="null 保持未评估、不适用或无分母；不将 M5 非法操作率写为 0")
    public = dict(original, pooled_groups=pooled_groups, export_receipt=export_receipt)
    artifacts = {
        "aggregate.json": scorer.canonical(public)+"\n",
        "metrics_by_condition.csv": csv_text(metric_rows),
        "updates_by_condition.csv": csv_text(update_rows),
        "fact_precision_by_category.csv": csv_text(fact_rows),
        "export_receipt.json": scorer.canonical(export_receipt)+"\n"}
    # 公开交付不得包含逐局身份及本机绝对目录；原始载荷继续保存在私有目录。
    serialized = "\n".join(artifacts.values())
    forbidden = {e["run_key"] for e in index} | {e["task_id"] for e in index} | {str(source)}
    if any(value and value in serialized for value in forbidden):
        raise ValueError("公开输出包含私有逐局身份或目录")
    if re.search(r"/(?:home|mnt|Users)/|[A-Za-z]:[\\/]", serialized):
        raise ValueError("公开输出包含本机绝对路径")
    if any(scorer.digest(source/name) != value for name,value in input_hashes.items()):
        raise ValueError("导出期间私有来源改变")
    output.mkdir(parents=True, exist_ok=False)
    for name, text in artifacts.items():
        with (output/name).open("x",encoding="utf8",newline="") as stream:
            stream.write(text)
    print(f"已导出 {len(original['groups'])} 个原分层、{len(pooled_groups)} 个跨划分聚合；模型请求 0 次",flush=True)
    return export_receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scored-dir",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args(argv)
    export_results(args.scored_dir,args.out)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
