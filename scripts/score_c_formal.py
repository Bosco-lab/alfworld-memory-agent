"""C 正式轨迹的可恢复离线评分；冻结评分器保持不变，禁止模型请求。"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import gzip
import hashlib
from importlib.metadata import version
import json
import multiprocessing
import os
from pathlib import Path, PurePosixPath
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")

from analysis.memory_mainline_metrics import VERSION, evaluate_episode, summarize_episodes
from eval.formal_run_audit import canonical_metadata, repeat_ids
from eval.run_audit import FIELDS, metadata_defaults

RUNNER_VERSION = "c-formal-memory-v1"
SUMMARY_SHA = "16f182a604a364a1cafad6e7bfb38acecf1509fc1ab63920a7cc3d44656de05c"
METADATA_SHA = "ef89ab0e234b0bc9cb9d662ea21af906813bd07fddd5d2b919f2a1193ae11cc9"
STRUCTURED = {"M4", "M5", "M4-V", "M5-V", "M4-SC"}
WORKER = {}


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复 JSON 键：{key}")
        result[key] = value
    return result


def _constant(value):
    raise ValueError(f"非法 JSON 常量：{value}")


def loads(text):
    return json.loads(text, object_pairs_hook=_object, parse_constant=_constant)


def read_json(path):
    path = Path(path)
    raw = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
    return loads(raw.decode("utf-8-sig"))


def read_jsonl(path):
    return [loads(line) for line in Path(path).read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def write_immutable(path, value):
    """完整临时文件以硬链接独占发布；已有内容只核对，永不替换。"""
    path = Path(path)
    if path.exists():
        if read_json(path) != value:
            raise ValueError(f"拒绝覆盖不一致结果：{path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (canonical(value) + "\n").encode()
    if path.suffix == ".gz":
        raw = gzip.compress(raw, mtime=0)
    fd, temporary = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if read_json(path) != value:
                raise ValueError(f"并发写入结果不一致：{path}")
    finally:
        os.unlink(temporary)


def inside(root, relative):
    rel = PurePosixPath(relative)
    if rel.is_absolute() or ".." in rel.parts or "\\" in relative:
        raise ValueError("路径必须位于指定目录内")
    result = (Path(root) / str(rel)).resolve()
    if not result.is_relative_to(Path(root).resolve()):
        raise ValueError("符号链接越出指定目录")
    return result


def build_jobs(summary, metadata, run_dir, data_dir, games):
    """读取原生字段；不从文件名或 run_key 推断 repeat、组别或预算。"""
    view, _ = canonical_metadata(metadata)
    schedules = metadata["config"]["jobs"]
    jobs, keys, identities, paths = [], set(), set(), set()
    for row in summary:
        for field in ("run_key", "config_id", "group", "split", "task_id", "task_type", "gamefile", "log_path"):
            if not isinstance(row.get(field), str) or not row[field]:
                raise ValueError(f"summary 缺少原生字段：{field}")
        if type(row.get("repeat_id")) is not int or row["repeat_id"] < 0:
            raise ValueError("summary 必须显式记录 repeat_id")
        identity = (row["split"], row["config_id"], row["task_id"], row["repeat_id"])
        if row["run_key"] in keys or identity in identities:
            raise ValueError("重复 run_key 或实验身份")
        keys.add(row["run_key"]); identities.add(identity)
        matching = [j for j in schedules if j["config_id"] == row["config_id"]
                    and row["repeat_id"] in repeat_ids(j)]
        if len(matching) != 1:
            raise ValueError("原生配置与 repeat 排程不唯一或缺失")
        config = matching[0]
        for field in ("group", "split"):
            if row[field] != config[field]:
                raise ValueError(f"summary 与 metadata 的 {field} 不符")
        if row.get("phase") != config.get("phase", "must"):
            raise ValueError("summary 的 phase 与 repeat 排程不符")
        if row["gamefile"] not in games:
            raise ValueError("任务不在冻结验证集")
        game = games[row["gamefile"]]
        for field in ("task_id", "task_type", "split"):
            if row[field] != game[field]:
                raise ValueError(f"任务清单的 {field} 不符")
        values = metadata_defaults(view, row["config_id"])
        for field in FIELDS:
            nullable = field == "budget_tokens" or (
                field == "memory_prompt_version" and row["group"].startswith("M5"))
            if field not in values or (values[field] is None and not nullable):
                # A 的原生 metadata 未登记 temperature；只能由逐步调用审计补齐。
                if field == "temperature":
                    values[field] = None
                    continue
                # 非结构化组不要求记忆更新器版本。
                if field in ("memory_prompt_version", "memory_render_version") and row["group"] not in STRUCTURED:
                    continue
                raise ValueError(f"metadata 缺少字段：{field}")
            if field in row and row[field] != values[field]:
                raise ValueError(f"summary 条件冲突：{field}")
        if row["group"] not in STRUCTURED:
            continue
        if len(PurePosixPath(row["config_id"]).parts) != 1:
            raise ValueError("非法 config_id 路径")
        source = inside(run_dir, row["config_id"] + "/" + PurePosixPath(row["log_path"]).name)
        if source in paths or source.suffix != ".jsonl":
            raise ValueError("重复或非法源日志路径")
        paths.add(source)
        gamepath = inside(data_dir, row["gamefile"])
        if digest(gamepath) != game["sha256"]:
            raise ValueError("游戏文件 SHA256 与冻结任务清单不符")
        role = metadata.get("evaluation_role")
        if "evaluation_role" in row and row["evaluation_role"] != role:
            raise ValueError("evaluation_role 与原生 metadata 不符")
        registry = metadata.get("group_verifier_versions", {})
        verifier = registry.get(row["config_id"])
        needs_verifier = row["group"] in {"M4-V", "M5-V"}
        if needs_verifier and (not isinstance(verifier, dict) or verifier.get("group") != row["group"]
                or not isinstance(verifier.get("verifier_version"), str)
                or not isinstance(verifier.get("enabled_rules"), list)):
            raise ValueError("缺少对应组的原生验证器登记")
        if not needs_verifier and verifier is not None:
            raise ValueError("非验证器组出现验证器登记")
        conditions = dict(values, group=row["group"], split=row["split"], repeat_id=row["repeat_id"],
            evaluation_role=role, evaluation_role_status="recorded" if role is not None else "not_recorded",
            verifier_version=verifier["verifier_version"] if needs_verifier else None,
            enabled_rules=verifier["enabled_rules"] if needs_verifier else [],
            verifier_status="recorded" if needs_verifier else "not_applicable",
            temperature_status="recorded" if values.get("temperature") is not None else "pending_native_trajectory_audit")
        jobs.append(dict(summary=row, conditions=conditions, source=str(source),
                         source_sha256=digest(source), game_sha256=game["sha256"]))
    return jobs


def load_completed(path, job, producer):
    saved = read_json(path)
    expected = (producer, job["source_sha256"], job["game_sha256"], job["summary"]["run_key"])
    actual = (saved.get("fingerprint"), saved.get("source_sha256"), saved.get("game_sha256"),
              saved.get("episode", {}).get("run_key"))
    report = saved.get("replay_report", {})
    payload = dict(episode=saved.get("episode"), replay_report=report)
    if saved.get("payload_sha256") != fingerprint(payload):
        raise ValueError("已有逐局评分的载荷校验失败")
    if actual != expected or report.get("status") != "matched" or report.get("replay_matched") is not True:
        raise ValueError("已有逐局评分的来源、身份或完整回放凭据不一致")
    episode, summary = saved["episode"], job["summary"]
    for field in ("run_key", "config_id", "group", "split", "task_id"):
        if episode.get(field) != summary.get(field):
            raise ValueError(f"已有逐局评分内部身份不符：{field}")
    for field in ("run_key", "split", "task_id", "task_type", "gamefile"):
        if report.get(field) != summary.get(field):
            raise ValueError(f"已有回放内部身份不符：{field}")
    for obj in (episode, report):
        if obj.get("source_log_sha256") != job["source_sha256"] or obj.get("gamefile_sha256") != job["game_sha256"]:
            raise ValueError("已有逐局评分内部源哈希不符")
    n = summary["steps"]
    if any(report.get(k) != n for k in ("expected_steps", "executed_steps", "matched_steps")):
        raise ValueError("已有回放步数不完整")
    if report.get("gamefile_checksum_verified") is not True:
        raise ValueError("已有回放未核对数据集校验值")
    if (episode.get("outcome") != dict(steps=n, won=summary["won"]) or
            any(report.get(k) != summary["won"] for k in ("recorded_final_won", "replayed_final_won"))):
        raise ValueError("已有逐局评分结局不符")
    counts, steps = episode["updates"], episode["steps"]
    if len(steps) != n or [x.get("step") for x in steps] != list(range(1,n+1)):
        raise ValueError("已有逐步评分不完整")
    skipped = sum(x.get("skipped") is not None for x in steps)
    if (counts.get("logged_steps") != n or counts.get("skipped") != skipped or
            counts.get("expected") != n-skipped or episode.get("scored_steps") != n-skipped):
        raise ValueError("已有逐局评分分母不符")
    conditions = episode["conditions"]
    for field, expected_value in job["conditions"].items():
        if field == "temperature_status" or (field == "temperature" and expected_value is None):
            continue
        if conditions.get(field) != expected_value:
            raise ValueError(f"已有逐局评分条件不符：{field}")
    if (conditions.get("temperature_status") != "verified_native_trajectory" or
            type(conditions.get("temperature")) not in (int,float)):
        raise ValueError("已有逐局评分尚未核实原生 temperature")
    return saved


def initialize(data_dir, out, producer, metadata):
    for key in list(os.environ):
        if "API_KEY" in key:
            os.environ.pop(key, None)
    os.environ.update(ALFWORLD_DATA=data_dir, PYTHON_DOTENV_DISABLED="1",
                      HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    def offline(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple):
            raise RuntimeError("C 离线评分禁止网络连接")
    sys.addaudithook(offline)
    from eval.replay_parse_cache import install
    install()
    from agent.replay import ReplaySlotEnv
    WORKER.update(data=Path(data_dir), out=Path(out), fingerprint=producer,
                  metadata=canonical_metadata(metadata)[0], env=ReplaySlotEnv())


def compact_episode(episode):
    return {key: value for key, value in episode.items() if key not in {"steps", "legacy_v1"}}


def calculate(job):
    from agent.replay import replay_trajectory
    from eval.run_audit import audit
    source = Path(job["source"])
    if digest(source) != job["source_sha256"]:
        raise ValueError("评分期间源日志改变")
    target = WORKER["out"] / "episodes" / (fingerprint(job["summary"]["run_key"]) + ".json.gz")
    if target.exists():
        saved = load_completed(target, job, WORKER["fingerprint"])
        return compact_episode(saved["episode"])
    rows = read_jsonl(source)
    summary = job["summary"]
    if not rows or any(r.get("schema_version") != "loop-memory-v1" for r in rows):
        raise ValueError("仅接受完整 loop-memory-v1")
    for row in rows:
        for field in ("run_key", "config_id", "group", "split", "task_id", "task_type", "gamefile", "repeat_id"):
            if row.get(field) != summary[field]:
                raise ValueError(f"轨迹与 summary 身份不符：{field}")
    if len(rows) != summary["steps"] or rows[-1]["won"] != summary["won"]:
        raise ValueError("轨迹步数或成功与 summary 不符")
    for row in rows:
        decision = row.get("decision", {})
        if decision.get("verifier_version") != job["conditions"]["verifier_version"]:
            raise ValueError("轨迹验证器版本与原生登记不符")
        for round_ in decision.get("selection_rounds", []):
            if "enabled_rules" in round_ and round_["enabled_rules"] != job["conditions"]["enabled_rules"]:
                raise ValueError("轨迹验证器规则与原生登记不符")
    audit_report = audit(rows, WORKER["metadata"], required_prompt="p3")
    if not audit_report["configuration_complete"]:
        raise ValueError("轨迹条件审计失败：" + canonical(audit_report))
    records, report = replay_trajectory(source, WORKER["data"], env=WORKER["env"],
                                        expected_game_sha256=job["game_sha256"])
    scored = evaluate_episode(rows, records, report)
    conditions = dict(job["conditions"])
    observed = audit_report["groups"][0]["observed"]
    for field in FIELDS:
        if len(observed[field]) != 1:
            raise ValueError(f"逐局条件不唯一：{field}")
        if conditions.get(field) is not None and conditions[field] != observed[field][0]:
            raise ValueError(f"逐局条件与来源冲突：{field}")
        conditions[field] = observed[field][0]
    conditions["temperature_status"] = "verified_native_trajectory"
    scored["conditions"] = conditions
    scored["outcome"] = dict(won=summary["won"], steps=summary["steps"])
    if digest(source) != job["source_sha256"]:
        raise ValueError("评分期间源日志改变")
    saved = dict(fingerprint=WORKER["fingerprint"], source_sha256=job["source_sha256"],
                 game_sha256=job["game_sha256"], episode=scored, replay_report=report)
    saved["payload_sha256"] = fingerprint(dict(episode=scored, replay_report=report))
    write_immutable(target, saved)
    return compact_episode(scored)


def calculate_batch(batch):
    output, failures = [], []
    for job in batch:
        try:
            output.append(calculate(job))
        except Exception as exc:
            failures.append(dict(run_key=job["summary"]["run_key"],
                                 error_type=type(exc).__name__, error=str(exc)))
    return output, failures


def aggregate(episodes, receipt):
    grouped, keys = defaultdict(list), set()
    for ep in episodes:
        if ep["run_key"] in keys:
            raise ValueError("聚合包含重复局")
        keys.add(ep["run_key"])
        grouped[canonical(ep["conditions"])].append(ep)
    groups = []
    for key, batch in sorted(grouped.items()):
        coverage = [e["public_evidence_coverage"] for e in batch]
        summary = summarize_episodes(batch)
        summary.update(conditions=loads(key),
            public_evidence_coverage=dict(episodes_with_unsupported=sum(bool(c["unsupported_steps"]) for c in coverage),
                unsupported_steps=sum(len(c["unsupported_steps"]) for c in coverage),
                unsupported_fragments=sum(len(f["fragments"]) for c in coverage for f in c["unsupported_fragments"])),
            critical_error_steps=sum(e["critical_errors"]["affected_steps"] for e in batch),
            first_error_step_counts=dict(sorted(__import__("collections").Counter(
                str(e["critical_errors"]["first_step"]) for e in batch
                if e["critical_errors"]["first_step"] is not None).items())))
        groups.append(summary)
    return dict(schema_version=RUNNER_VERSION, metric_version=VERSION, api_requests=0,
        input_receipt=receipt, inventory=dict(episodes=len(episodes),
            logged_steps=sum(e["updates"]["logged_steps"] for e in episodes),
            scored_steps=sum(e["scored_steps"] for e in episodes)),
        scope="分层描述性离线记忆评分；不自动证明因果关系，不将重复实验混入 r0",
        metric_limitations="有限公开句式、保守事实投影；缺失参照计未评估，M5 非法补丁率不适用",
        groups=groups)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--check", action="store_true", help="仅核验来源及完整范围，不回放")
    args = parser.parse_args(argv)
    if not 1 <= args.workers <= 32:
        parser.error("workers 必须为 1 到 32")
    run, data, out = (p.expanduser().resolve() for p in (args.run_dir, args.data_dir, args.out))
    if out == run or out.is_relative_to(run) or out == data or out.is_relative_to(data):
        parser.error("输出必须与原始轨迹和数据集目录分离")
    paths = dict(summary=run/"summary.jsonl", metadata=run/"run_meta.json")
    if digest(paths["summary"]) != SUMMARY_SHA or digest(paths["metadata"]) != METADATA_SHA:
        raise ValueError("输入不是已验收的原生 4360 局 summary / metadata")
    summary, metadata = read_jsonl(paths["summary"]), read_json(paths["metadata"])
    if len(summary) != 4360:
        raise ValueError("正式 summary 必须为 4360 局")
    profile = read_json(ROOT/"configs/verifier_final_v3_r2.json")
    sources = dict(profile["source_sha256"])
    for relative, expected in sources.items():
        if digest(ROOT/relative) != expected:
            raise ValueError(f"冻结源码变化：{relative}")
    for relative in ("scripts/score_c_formal.py", "eval/replay_parse_cache.py",
                     "eval/formal_run_audit.py", "configs/verifier_final_v3_r2.json",
                     "configs/tasks/valid_seen.jsonl", "configs/tasks/valid_unseen.jsonl"):
        sources[relative] = digest(ROOT/relative)
    games = {}
    for split in ("valid_seen", "valid_unseen"):
        for game in read_jsonl(ROOT/f"configs/tasks/{split}.jsonl"):
            games[game["gamefile"]] = game
    jobs = build_jobs(summary, metadata, run, data, games)
    if len(jobs) != 2454:
        raise ValueError("正式结构化记忆范围必须完整覆盖 2454 局")
    inputs = dict(summary_sha256=SUMMARY_SHA, metadata_sha256=METADATA_SHA,
        source_sha256=sources, package_versions={n: version(n) for n in ("alfworld", "textworld")},
        python_version=sys.version, schema_version=RUNNER_VERSION, metric_version=VERSION,
        jobs=[dict(run_key=j["summary"]["run_key"], source_sha256=j["source_sha256"],
                   game_sha256=j["game_sha256"], conditions=j["conditions"]) for j in jobs])
    producer = fingerprint(inputs)
    receipt = dict(fingerprint=producer, summary_sha256=SUMMARY_SHA, metadata_sha256=METADATA_SHA,
        source_sha256=sources, package_versions=inputs["package_versions"], python_version=sys.version,
        metric_version=VERSION, schema_version=RUNNER_VERSION, expected_episodes=2454,
        api_requests=0, frozen_sources_verified=len(profile["source_sha256"]),
        worker_optimization="只缓存深拷贝的纯语法树；每局全部动作仍精确回放")
    if args.check:
        print(canonical(dict(status="ready", episodes=len(jobs), fingerprint=producer, api_requests=0)))
        return 0
    out.mkdir(parents=True, exist_ok=True)
    import fcntl
    with (out/".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        existing = set(p.name for p in out.iterdir()) - {".lock"}
        if existing and not (out/"input_receipt.json").exists():
            raise ValueError("非空输出目录缺少来源凭据，拒绝接续")
        write_immutable(out/"input_receipt.json", receipt)
        write_immutable(out/"inputs.json", inputs)
        batches = defaultdict(list)
        for job in jobs:
            batches[job["summary"]["gamefile"]].append(job)
        results, failures = [], []
        started = time.monotonic()
        with ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context("spawn"),
                initializer=initialize, initargs=(str(data),str(out),producer,metadata)) as pool:
            futures = [pool.submit(calculate_batch, batch) for batch in batches.values()]
            for future in as_completed(futures):
                completed, errors = future.result()
                results.extend(completed); failures.extend(errors)
                print(f"已评分 {len(results)}/2454；失败 {len(failures)}；耗时 {time.monotonic()-started:.1f} 秒", flush=True)
        if failures:
            write_immutable(out/f"failures-{time.time_ns()}.json", failures)
            raise ValueError(f"{len(failures)} 局未通过；没有生成完整聚合")
        if len(results) != len(jobs):
            raise ValueError("完成范围不足")
        results.sort(key=lambda e:e["run_key"])
        # 只在源码、metadata、日志和数据均未变化时发布最终聚合。
        if any(digest(ROOT/p) != h for p,h in sources.items()):
            raise ValueError("评分期间源码改变")
        if any(digest(j["source"]) != j["source_sha256"] or
               digest(inside(data,j["summary"]["gamefile"])) != j["game_sha256"] for j in jobs):
            raise ValueError("评分期间输入改变")
        if digest(paths["summary"]) != SUMMARY_SHA or digest(paths["metadata"]) != METADATA_SHA:
            raise ValueError("评分期间原生来源改变")
        write_immutable(out/"episode_index.json.gz", results)
        write_immutable(out/"aggregate.json", aggregate(results,receipt))
        print("完整评分与聚合已生成；模型请求 0 次", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
