"""按预注册顺序比较 memory-p3/p6；四例探针和六局共享原累计一元停止阈值。"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.context import get_counter
from agent.env import parse_game_metadata
from agent.experiment import make_episode_runner
from agent.llm_client import LLMClient, SNAPSHOT_MODEL, PRICE_INPUT_PER_M, PRICE_OUTPUT_PER_M
from agent.loop import load_task_list
from agent.memory import ModelMemory, MEMORY_PROMPT_VERSIONS, MEMORY_RENDERER_VERSIONS
from agent.memory_contract import validate_memory
from agent.memory_ports import checked_update
from agent.plan import build_plan
from agent.prompts import PROMPT_VERSION, split_initial_observation
from runner.run import GuardrailsConfig, JobSpec, RunnerConfig, run_experiment
from scripts import run_c_memory_p5_validation as budget
from scripts.run_c_memory_pilot import LedgerClient, STOP_YUAN, save_manifest

SOURCE_MANIFEST = budget.SOURCE_MANIFEST
REGISTRY_DIR = budget.REGISTRY_DIR
REQUIRED_PRIOR_MANIFESTS = (
    SOURCE_MANIFEST,
    ROOT / "logs/c_memory_p5_validation_20261127/reports/manifest.json",
    ROOT / "logs/c_memory_p5_validation_20261127_candidate2/reports/manifest.json",
    ROOT / "logs/c_memory_p5_validation_20261127_candidate3/reports/manifest.json",
)
TASK_FILE = ROOT / "configs/tasks/c_memory_p6_pilot3_train_20261129.txt"
FIXTURE_FILE = ROOT / "examples/memory_feedback/open_state_cases_v1.json"
VERSIONS = ("memory-p3", "memory-p6")
RENDERER = "memory-render-v1"
PROBE_IDS = tuple(f"p3-v1-step{step}" for step in (7, 12, 18, 28))
EXTRA_SOURCE_FILES = (
    "requirements.lock", "docs/C_memory_p6_pilot_plan_20261129.md",
    "configs/tasks/README.md", "configs/tasks/trial5_train.txt",
    "configs/tasks/tuning20_train.txt", "configs/tasks/cd_spoon1_train.txt",
    "configs/tasks/train.jsonl",
)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _source_key(path):
    path = Path(path).resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def source_hashes():
    paths = {p for folder in ("agent", "runner", "eval", "analysis", "scripts")
             for p in (ROOT / folder).rglob("*.py")}
    paths.update(ROOT / name for name in EXTRA_SOURCE_FILES)
    paths.update((TASK_FILE, FIXTURE_FILE))
    return {_source_key(p): digest(p) for p in sorted(paths)}


def _empty_output(root):
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError("输出根目录非空，拒绝覆盖、恢复或自动补跑。")


def _prior_paths(paths):
    paths = [Path(p).expanduser().resolve() for p in paths]
    required = {Path(p).resolve() for p in REQUIRED_PRIOR_MANIFESTS} | {SOURCE_MANIFEST.resolve()}
    if len(paths) != len(set(paths)) or not required.issubset(paths):
        raise ValueError("必须显式传入原 pilot 和三个 p5 候选的全部四份历史 manifest。")
    return paths


def build_probes(fixture_path):
    """从带来源散列的夹具挑选四例，只提取更新器允许看到的公开输入。"""
    fixture = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    selected = [case for case in fixture["cases"] if case.get("memory_prompt_version") == "memory-p3"]
    if len(selected) != 4 or {case["id"] for case in selected} != set(PROBE_IDS):
        raise ValueError("必须恰好使用四例固定 p3 历史探针。")
    by_id = {case["id"]: case for case in selected}
    probes = []
    for probe_id in PROBE_IDS:
        case = by_id[probe_id]
        source = case["source"]
        path = (ROOT / source["path"]).resolve()
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != source["sha256"]:
            raise ValueError("探针来源日志 SHA256 不匹配。")
        lines = raw.splitlines(keepends=True)
        line = source["line"]
        if type(line) is not int or not 1 <= line <= len(lines):
            raise ValueError("探针来源行号无效。")
        if hashlib.sha256(lines[line - 1]).hexdigest() != source["line_sha256"]:
            raise ValueError("探针来源行 SHA256 不匹配。")
        row = json.loads(lines[line - 1])
        first = json.loads(lines[0])
        _, task = split_initial_observation(first["observation"])
        plan = build_plan(task)
        if (task != case["task"] or plan.plan_line != case["plan"]
                or plan.task_spec.to_dict() != case["task_spec"]
                or case.get("prompt_version") != "p3"
                or case.get("memory_renderer_version") != RENDERER
                or any(row.get(key) != case[key] for key in
                       ("step", "command", "feedback", "memory_before", "task_spec", "plan"))
                or row.get("schema_version") != "loop-memory-v1"
                or row.get("split") != "train" or row.get("task_id") != first.get("task_id")
                or not isinstance(row.get("task_id"), str)
                or type(row.get("repeat_id")) is not int):
            raise ValueError("探针公开输入与原始日志不一致。")
        validate_memory(row["memory_before"])
        probes.append(dict(probe_id=probe_id, task=task, plan=plan.plan_line,
                           task_spec=plan.task_spec.to_dict(), task_id=row["task_id"],
                           repeat_id=row["repeat_id"], step=row["step"], command=row["command"],
                           feedback=row["feedback"], memory_before=deepcopy(row["memory_before"]),
                           source={**source, "path": str(path)}))
    return probes


def prepare(data_dir, output_dir, counter, prior_paths):
    """只读准备；不创建输出、注册目录或付费客户端。"""
    output_dir = Path(output_dir)
    _empty_output(output_dir)
    if PROMPT_VERSION != "p3" or any(v not in MEMORY_PROMPT_VERSIONS for v in VERSIONS):
        raise ValueError("必须固定公共 p3，且 C 的 p3/p6 均已实现。")
    if RENDERER not in MEMORY_RENDERER_VERSIONS:
        raise ValueError("memory-render-v1 尚未实现。")
    prior_paths = _prior_paths(prior_paths)
    budget.check_registry(prior_paths)
    prior = budget.audit_prior_manifests(prior_paths)
    remaining = STOP_YUAN - prior["cost_yuan_actual"]
    if remaining <= 0:
        raise ValueError("原累计一元停止阈值已用完。")
    files = load_task_list(TASK_FILE, data_dir, split="train")
    metas = [parse_game_metadata(path, data_dir=data_dir) for path in files]
    types = ["pick_heat_then_place_in_recep", "pick_heat_then_place_in_recep",
             "pick_clean_then_place_in_recep"]
    if (len(metas) != 3 or len({m["task_id"] for m in metas}) != 3
            or any(m["split"] != "train" for m in metas)
            or [m["task_type"] for m in metas] != types):
        raise ValueError("必须按顺序使用三个不同 train 任务：加热、加热、清洗。")
    episodes = []
    for index, meta in enumerate(metas, 1):
        for version in (tuple(reversed(VERSIONS)) if index == 2 else VERSIONS):
            episode_id = f"task{index:02d}-p3-{version}-{RENDERER}"
            episodes.append(dict(episode_id=episode_id, task_index=index,
                                 task_id=meta["task_id"], task_type=meta["task_type"],
                                 memory_prompt_version=version, memory_renderer_version=RENDERER,
                                 output_dir=str(output_dir / episode_id)))
    registry = REGISTRY_DIR / "registry.json"
    return dict(status="ready", api_requests=0, model=SNAPSHOT_MODEL, prompt_version="p3",
                max_episodes=6, memory_prompt_versions=list(VERSIONS), memory_renderer_version=RENDERER,
                threshold_yuan=STOP_YUAN, remaining_threshold_yuan=remaining,
                prior_cost_yuan_actual=prior["cost_yuan_actual"],
                prior_manifests=[str(p) for p in prior_paths], prior_evidence=prior["manifests"],
                budget_registry=str(registry),
                budget_registry_sha256_before=digest(registry) if registry.exists() else None,
                source_hashes=source_hashes(), tokenizer=counter.info(),
                price_yuan_per_million=dict(input=PRICE_INPUT_PER_M, output=PRICE_OUTPUT_PER_M),
                group="M4-V", k=3, thought=True, max_steps=100, budget_tokens=300,
                workers=1, batch_size=1, retry_infra=False, notify_webhook=None,
                task_file=str(TASK_FILE), task_file_sha256=digest(TASK_FILE),
                output_dir=str(output_dir), probes=build_probes(FIXTURE_FILE),
                planned_episodes=episodes)


def execute(plan, data_dir, root, counter):
    """与 p5 共用一把预算锁；锁内重验历史证据与源码后才注册和创建客户端。"""
    root = Path(root)
    if REGISTRY_DIR.resolve() != budget.REGISTRY_DIR.resolve():
        raise ValueError("预算登记目录必须与 p5 完全一致。")
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    with (REGISTRY_DIR / "budget.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("同轮验证正在运行，拒绝并行消费预算。") from None
        try:
            _empty_output(root)
            paths = _prior_paths(plan["prior_manifests"])
            budget.check_registry(paths)
            prior = budget.audit_prior_manifests(paths)
            if (prior["manifests"] != plan["prior_evidence"]
                    or prior["cost_yuan_actual"] != plan["prior_cost_yuan_actual"]
                    or STOP_YUAN - prior["cost_yuan_actual"] != plan["remaining_threshold_yuan"]
                    or plan["remaining_threshold_yuan"] <= 0):
                raise ValueError("历史费用证据变化，必须重新准备。")
            registry = REGISTRY_DIR / "registry.json"
            if (digest(registry) if registry.exists() else None) != plan["budget_registry_sha256_before"]:
                raise ValueError("费用登记变化，必须重新准备。")
            if source_hashes() != plan["source_hashes"]:
                raise ValueError("源文件在准备后发生变化，拒绝开始运行。")
            if build_probes(FIXTURE_FILE) != plan["probes"]:
                raise ValueError("探针来源在准备后发生变化，拒绝开始运行。")
            if root.resolve() != Path(plan["output_dir"]).resolve():
                raise ValueError("输出目录与准备计划不一致。")
            return _execute_locked(plan, data_dir, root, counter)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _progress(manifest, path, client, started):
    totals = client.totals()
    manifest.update(totals=totals, stop_reason=client.stop_reason,
                    cumulative_cost_yuan_actual=manifest["prior_cost_yuan_actual"] + totals["cost_yuan_actual"],
                    wall_time_s=time.monotonic() - started)
    save_manifest(path, manifest)


def _run_probes(plan, clients, client, manifest, path, reports, started):
    for probe in plan["probes"]:
        for version in VERSIONS:
            if client.stop_reason:
                return
            client.client = clients[("probes", version)]
            client.episode = probe["probe_id"] + "-" + version
            entry = dict(evaluation_role="paired_memory_update_probe", probe_id=probe["probe_id"],
                         memory_prompt_version=version, memory_renderer_version=RENDERER,
                         source=deepcopy(probe["source"]), status="running", started_at=time.time())
            manifest["probe_results"].append(entry)
            before, t0 = client.totals(), time.monotonic()
            _progress(manifest, path, client, started)
            try:
                update = checked_update(
                    ModelMemory(client, prompt_version=version, renderer_version=RENDERER),
                    deepcopy(probe["memory_before"]), task=probe["task"], plan=build_plan(probe["task"]),
                    command=probe["command"], feedback=probe["feedback"], step=probe["step"],
                    task_id=probe["task_id"], repeat_id=probe["repeat_id"])
                entry.update(status="finished", candidate=asdict(update))
            except BaseException as exc:
                entry.update(status="failed", error_type=type(exc).__name__)
                client.stop_reason = client.stop_reason or "probe_exception"
                if not isinstance(exc, Exception):
                    raise
            finally:
                totals = client.totals()
                entry.update(wall_time_s=time.monotonic() - t0,
                             cost_yuan_actual=totals["cost_yuan_actual"] - before["cost_yuan_actual"],
                             cost_yuan_nominal=totals["cost_yuan_nominal"] - before["cost_yuan_nominal"])
                save_manifest(reports / "probes.json",
                              dict(evaluation_role="paired_memory_update_probe", results=manifest["probe_results"]))
                _progress(manifest, path, client, started)


def _run_episodes(plan, clients, client, manifest, path, reports, counter, data_dir, started):
    for spec in plan["planned_episodes"]:
        if client.stop_reason:
            return
        client.client = clients[("episodes", spec["memory_prompt_version"])]
        client.episode = spec["episode_id"]
        task_file = reports / f"task{spec['task_index']:02d}.txt"
        if not task_file.exists():
            task_file.write_text(spec["task_id"] + "\n", encoding="utf-8")
        config = RunnerConfig(
            jobs=[JobSpec(config_id=spec["episode_id"], group="M4-V", task_file=str(task_file),
                          k=3, thought=True, max_steps=100, budget_tokens=300)],
            output_dir=Path(spec["output_dir"]), batch_size=1, workers=1, retry_infra=False,
            guardrails=GuardrailsConfig(total_budget_yuan=plan["remaining_threshold_yuan"],
                                       phase_budget_yuan={"must": plan["remaining_threshold_yuan"]}),
            notify_webhook=None)
        entry = dict(spec, status="running", started_at=time.time())
        manifest["episodes"].append(entry)
        before, t0 = client.totals(), time.monotonic()
        _progress(manifest, path, client, started)
        try:
            report = run_experiment(
                config, client, data_dir=data_dir, token_counter=counter,
                episode_runner=make_episode_runner(
                    counter=counter, guardrails=config.guardrails,
                    memory_prompt_version=spec["memory_prompt_version"],
                    memory_renderer_version=RENDERER),
                install_signal_handlers=False)
            entry.update(status="finished", run_result=asdict(report))
            if (report.completed != 1 or report.global_pause_reason or report.paused_configs
                    or report.paused_phases or report.infra_failures or report.content_filtered):
                client.stop_reason = client.stop_reason or "runner_stopped"
        except BaseException as exc:
            entry.update(status="failed", error_type=type(exc).__name__)
            client.stop_reason = client.stop_reason or "execution_exception"
            if not isinstance(exc, Exception):
                raise
        finally:
            total = client.totals()
            entry.update(wall_time_s=time.monotonic() - t0,
                         cost_yuan_actual=total["cost_yuan_actual"] - before["cost_yuan_actual"],
                         cost_yuan_nominal=total["cost_yuan_nominal"] - before["cost_yuan_nominal"],
                         api_calls=total["api_calls"] - before["api_calls"],
                         cache_hits=total["cache_hits"] - before["cache_hits"])
            summary = config.output_dir / "summary.jsonl"
            entry["summary_path"] = str(summary) if summary.is_file() else None
            entry["summaries"] = ([json.loads(line) for line in summary.read_text(encoding="utf-8").splitlines()
                                   if line.strip()] if summary.is_file() else [])
            entry["log_paths"] = [row["log_path"] for row in entry["summaries"] if row.get("log_path")]
            _progress(manifest, path, client, started)


def _execute_locked(plan, data_dir, root, counter):
    started = time.monotonic()
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".pilot.lock").open("x", encoding="utf-8") as stream:
        stream.write("本目录不支持恢复、补跑或重新执行。\n")
    reports = root / "reports"
    reports.mkdir()
    path, ledger = reports / "manifest.json", reports / "ledger.jsonl"
    cache_dirs = {(stage, version): root / "cache" / stage / version
                  for stage in ("probes", "episodes") for version in VERSIONS}
    manifest = dict(deepcopy(plan), status="starting", started_at=time.time(), episodes=[],
                    probe_results=[], ledger_path=str(ledger),
                    probe_results_path=str(reports / "probes.json"),
                    cache_dirs={f"{stage}/{version}": str(folder)
                                for (stage, version), folder in cache_dirs.items()})
    manifest.pop("api_requests", None)
    save_manifest(path, manifest)
    budget.register_run(path, plan["prior_manifests"])
    manifest["budget_registry_sha256_after_registration"] = digest(REGISTRY_DIR / "registry.json")
    save_manifest(path, manifest)
    client, previous = None, {}
    try:
        clients = {}
        for key, folder in cache_dirs.items():
            raw = LLMClient(model=SNAPSHOT_MODEL, cache_dir=folder, token_counter=counter.count_messages)
            clients[key] = raw
            if client is None:
                client = LedgerClient(raw, ledger, threshold_yuan=plan["remaining_threshold_yuan"])
                def stop(signum, frame):
                    client.stop_reason = "interrupted"
                for signum in (signal.SIGINT, signal.SIGTERM):
                    previous[signum] = signal.signal(signum, stop)
        manifest["client_metadata"] = {f"{stage}/{version}": raw.run_metadata()
                                       for (stage, version), raw in clients.items()}
        _progress(manifest, path, client, started)
        _run_probes(plan, clients, client, manifest, path, reports, started)
        # 这是固定版本比较；反馈诊断只记录，不构成阻止整局的语义闸门。
        _run_episodes(plan, clients, client, manifest, path, reports, counter, data_dir, started)
    except BaseException as exc:
        manifest["error_type"] = type(exc).__name__
        if client:
            client.stop_reason = client.stop_reason or "execution_exception"
        if not isinstance(exc, Exception):
            raise
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        if client is None:
            ledger.touch(exist_ok=True)
            totals = dict(cost_yuan_actual=0.0, cost_yuan_nominal=0.0, calls=0, api_calls=0,
                          cache_hits=0, api_attempts=0, input_tokens=0, output_tokens=0,
                          accounting_uncertain=False)
            reason = "client_initialization_failed"
        else:
            totals, reason = client.totals(), client.stop_reason
        manifest.update(status="stopped" if reason else "completed", stop_reason=reason, totals=totals,
                        cumulative_cost_yuan_actual=plan["prior_cost_yuan_actual"] + totals["cost_yuan_actual"],
                        finished_at=time.time(), wall_time_s=time.monotonic() - started)
        save_manifest(path, manifest)
    print(json.dumps({key: manifest[key] for key in
                      ("status", "stop_reason", "totals", "cumulative_cost_yuan_actual", "wall_time_s")},
                     ensure_ascii=False, indent=2))
    return int(bool(manifest["stop_reason"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("ALFWORLD_DATA"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs/c_memory_p6_pilot_20261129")
    parser.add_argument("--prior-manifest", type=Path, action="append",
                        help="必须重复指定全部四份历史 manifest；不自动补充遗漏项")
    parser.add_argument("--check", action="store_true", help="只读检查，不创建目录或客户端")
    args = parser.parse_args(argv)
    try:
        if args.data_dir is None:
            raise ValueError("必须提供 ALFWORLD_DATA 或 --data-dir。")
        root = args.output_dir.expanduser().resolve()
        counter = get_counter()
        plan = prepare(args.data_dir, root, counter, args.prior_manifest or [])
        if args.check:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        return execute(plan, args.data_dir, root, counter)
    except (ValueError, OSError, KeyError, IndexError) as exc:
        print(f"p3/p6 对照准备失败：{type(exc).__name__}：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
