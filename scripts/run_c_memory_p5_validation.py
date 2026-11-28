"""先比较六个历史单步输入，再可选运行 p5；所有历史费用共享一元阈值。"""
from __future__ import annotations

import argparse
import fcntl
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.context import get_counter
from agent.experiment import make_episode_runner
from agent.llm_client import LLMClient, SNAPSHOT_MODEL, cost_yuan
from agent.memory import ModelMemory, MEMORY_PROMPT_VERSIONS
from agent.memory_contract import validate_memory
from agent.plan import build_plan
from agent.prompts import split_initial_observation
from runner.run import GuardrailsConfig, JobSpec, RunnerConfig, run_experiment
from scripts import run_c_memory_pilot as pilot
from scripts.run_c_memory_pilot import LedgerClient, save_manifest

SOURCE_MANIFEST = ROOT / "logs/c_memory_pilot_20261127/reports/manifest.json"
REGISTRY_DIR = ROOT / "logs/c_memory_p5_budget_20261127"
PROBE_SPECS = (
    ("heat_seen", 3, 2, "open cabinet 1"),
    ("heat_take", 3, 30, "take mug 1 from cabinet 1"),
    ("heat_heat", 3, 33, "heat mug 1 with microwave 1"),
    ("heat_place", 3, 35, "move mug 1 to sidetable 1"),
    ("heat_recover", 3, 36, "inventory"),
    ("clean_positive", 2, 5, "clean bowl 1 with sinkbasin 1"),
)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def finite_amount(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def audit_prior_manifests(paths):
    """只累计每份相邻账本本身的费用，不重复累计其历史合计。"""
    paths = [Path(p).expanduser().resolve() for p in paths]
    if not paths or len(set(paths)) != len(paths):
        raise ValueError("必须明确提供互不重复的历史 manifest。")
    details, ledgers, total = [], set(), 0.0
    for path in paths:
        manifest = read_json(path)
        if (manifest.get("status") not in {"completed", "stopped"}
                or manifest.get("totals", {}).get("accounting_uncertain") is not False):
            raise ValueError("历史运行未结束或费用未核清。")
        if any(Path(p).resolve() not in paths for p in manifest.get("prior_manifests", [])):
            raise ValueError("历史 manifest 的前序费用清单必须全部显式传入。")
        ledger = (path.parent / "ledger.jsonl").resolve()
        if Path(manifest.get("ledger_path", ledger)).resolve() != ledger or ledger in ledgers:
            raise ValueError("历史账本必须位于 manifest 同级，且不得重复计入。")
        ledgers.add(ledger)
        events = [json.loads(s) for s in ledger.read_text(encoding="utf-8").splitlines() if s.strip()]
        if len(events) % 2:
            raise ValueError("历史账本有未结束请求。")
        amount = 0.0
        for index in range(0, len(events), 2):
            start, end = events[index:index + 2]
            request_index = index // 2 + 1
            if (start.get("event") != "request_started"
                    or end.get("event") not in {"request_finished", "request_failed"}
                    or start.get("request_index") != request_index
                    or end.get("request_index") != request_index
                    or any(start.get(k) != end.get(k) for k in
                           ("episode", "purpose", "task_id", "step", "repeat_id", "sample_idx", "retry_idx"))):
                raise ValueError("历史请求起止没有按顺序配对。")
            inputs, outputs = end.get("input_tokens"), end.get("output_tokens")
            cached, attempts = end.get("cached"), end.get("attempts")
            if (end.get("accounting_uncertain") is not False or type(cached) is not bool
                    or any(type(t) is not int or t < 0 for t in (inputs, outputs))
                    or type(attempts) is not int or attempts != (0 if cached else 1)):
                raise ValueError("历史请求存在未知用量或重试费用。")
            nominal = cost_yuan(inputs, outputs)
            actual = 0.0 if cached else nominal
            amount += actual
            for key, expected in (("cost_yuan_actual", actual), ("cost_yuan_nominal", nominal),
                                  ("cumulative_cost_yuan_actual", amount)):
                value = end.get(key)
                if not finite_amount(value) or not math.isclose(value, expected, rel_tol=0, abs_tol=1e-9):
                    raise ValueError("历史账本费用与用量不一致。")
        reported = manifest["totals"].get("cost_yuan_actual")
        if not finite_amount(reported) or not math.isclose(reported, amount, rel_tol=0, abs_tol=1e-9):
            raise ValueError("历史 manifest 与账本费用不一致。")
        total += amount
        details.append(dict(manifest=str(path), manifest_sha256=digest(path), ledger_sha256=digest(ledger),
                            cost_yuan_actual=amount, calls=len(events) // 2))
    return dict(cost_yuan_actual=total, manifests=details)



def check_registry(prior_paths):
    """只读核对同轮已登记运行；check 不创建目录或锁文件。"""
    path = REGISTRY_DIR / "registry.json"
    if not path.exists():
        return []
    registered = read_json(path).get("manifests")
    if (not isinstance(registered, list) or any(not isinstance(p, str) for p in registered)
            or len(set(registered)) != len(registered)):
        raise ValueError("同轮费用登记损坏，拒绝继续。")
    supplied = {Path(p).resolve() for p in prior_paths}
    if any(Path(p).resolve() not in supplied for p in registered):
        raise ValueError("必须通过 --prior-manifest 包含同轮所有已登记运行。")
    return registered


def register_run(path, prior_paths):
    registered = check_registry(prior_paths)
    destination = str(Path(path).resolve())
    if destination in registered:
        raise ValueError("本次运行已登记，禁止重新执行。")
    save_manifest(REGISTRY_DIR / "registry.json", dict(manifests=registered + [destination]))


def build_probes(source_manifest):
    source_manifest = Path(source_manifest).resolve()
    manifest = read_json(source_manifest)
    sources = {}
    for task_index in (2, 3):
        matches = [e for e in manifest["episodes"] if e.get("task_index") == task_index
                   and e.get("memory_prompt_version") == "memory-p3"
                   and e.get("memory_renderer_version") == "memory-render-v1"
                   and e.get("status") == "finished" and e.get("run_result", {}).get("completed") == 1]
        if len(matches) != 1 or len(matches[0].get("log_paths", [])) != 1:
            raise ValueError("缺少指定的已完成旧 p3 轨迹。")
        entry = matches[0]
        path = Path(entry["log_paths"][0]).resolve()
        rows = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]
        if not rows or [r["step"] for r in rows] != list(range(1, len(rows) + 1)):
            raise ValueError("来源轨迹步号不连续。")
        _, task = split_initial_observation(rows[0]["observation"])
        plan = build_plan(task)
        if plan.task_spec.object_type != ("cup" if task_index == 3 else "bowl"):
            raise ValueError("来源公开任务与固定探针不匹配。")
        if any(r.get("schema_version") != "loop-memory-v1" or r.get("task_id") != entry["task_id"]
               or r.get("task_spec") != plan.task_spec.to_dict() for r in rows):
            raise ValueError("来源轨迹身份或公开任务解析不一致。")
        sources[task_index] = path, rows, task
    probes = []
    for probe_id, task_index, step, command in PROBE_SPECS:
        path, rows, task = sources[task_index]
        row = rows[step - 1]
        if row["command"] != command:
            raise ValueError("来源动作与固定探针不匹配。")
        validate_memory(row["memory_before"])
        probes.append(dict(probe_id=probe_id, task=task, task_id=row["task_id"], step=step,
                           repeat_id=row["repeat_id"], command=command, feedback=row["feedback"],
                           memory_before=deepcopy(row["memory_before"]),
                           source=dict(manifest=str(source_manifest), log=str(path), log_sha256=digest(path),
                                       run_key=row["run_key"], step=step)))
    return probes


def evaluate_probe(probe, update):
    """仅验证公开反馈支持的候选；绝不替模型修改结果。"""
    memory, before, kind = update.memory, probe["memory_before"], probe["probe_id"]
    checks = {"update_succeeded": not update.failed, "no_illegal_operations": not update.illegal_operations}
    try:
        validate_memory(memory)
        checks["valid_schema"] = True
    except ValueError:
        return dict(passed=False, checks={**checks, "valid_schema": False})
    checks["goal_contract_preserved"] = (
        [(g["id"], g["kind"], g["name"]) for g in memory["subgoals"]]
        == [(g["id"], g["kind"], g["name"]) for g in before["subgoals"]])
    checks["agent_location_preserved"] = memory["at"] == before["at"]
    allowed_search = {"heat_seen": "cabinet 1", "heat_take": "cabinet 1",
                      "heat_heat": "microwave 1", "heat_place": "sidetable 1"}.get(kind)
    checks["unrelated_search_preserved"] = (
        [s for s in memory["searched"] if s["location"] != allowed_search]
        == [s for s in before["searched"] if s["location"] != allowed_search])
    checks["failures_preserved"] = memory["failures"] == before["failures"]
    positive = kind == "clean_positive"
    name = "bowl 1" if positive else "mug 1"
    checks["no_invented_objects"] = set(memory["objects"]) <= set(before["objects"]) | {name}
    obj = memory["objects"].get(name, {})
    expected_location = {"heat_seen": "cabinet 1", "heat_take": "hand", "heat_heat": "hand",
                         "heat_place": "sidetable 1", "heat_recover": "sidetable 1", "clean_positive": "hand"}[kind]
    checks["object_location"] = obj.get("location") == expected_location
    checks["holding"] = memory["holding"] == (name if expected_location == "hand" else None)
    states = obj.get("states", [])
    required_state = "clean" if positive else "hot" if kind in {"heat_heat", "heat_place", "heat_recover"} else None
    checks["object_states"] = (required_state in states if required_state else
                               states == before["objects"].get(name, {}).get("states", []))
    if required_state == "hot": checks["no_opposite_state"] = "cool" not in states
    if kind != "heat_recover":
        checks["observation_metadata"] = obj.get("last_seen") == probe["step"] and obj.get("source") == "feedback"
    checks["unrelated_objects_preserved"] = all(memory["objects"].get(k) == v for k, v in before["objects"].items() if k != name)
    if positive:
        goals = {g["kind"]: g for g in memory["subgoals"]}
        checks["clean_goal"] = all(goals.get("clean", {}).get(k) == v for k, v in
                                    {"status": "done", "object": name, "instance": "sinkbasin 1"}.items())
        checks["history_preserved"] = all(goals.get(k, {}).get("status") == "done"
                                          and goals[k]["object"] == name for k in ("find", "take"))
        checks["place_not_completed"] = goals.get("place", {}).get("status") == "todo"
        checks["search_history_preserved"] = memory["searched"] == before["searched"]
    else:
        checks["target_goals_reset"] = all(g["status"] == "todo" and g["object"] is None
                                           and g["instance"] is None for g in memory["subgoals"])
        searches = {s["location"]: s for s in memory["searched"]}
        if kind == "heat_seen":
            search = searches.get("cabinet 1", {})
            checks["observed_mug_retained"] = (name in search.get("found", []) and search.get("opened") is True
                                               and search.get("observed_inside") is True and search.get("step") == probe["step"])
        elif kind == "heat_take":
            checks["source_found_updated"] = name not in searches.get("cabinet 1", {}).get("found", [name])
        elif kind == "heat_place":
            search = searches.get("sidetable 1", {})
            checks["placement_retained"] = name in search.get("found", []) and search.get("last_placed_step") == 35
        elif kind == "heat_recover":
            checks["placement_history_retained"] = searches.get("sidetable 1", {}).get("last_placed_step") == 35
    return dict(passed=all(checks.values()), checks=checks)


def run_probes(probes, client, path):
    results = []
    for probe in probes:
        for version in ("memory-p4", "memory-p5"):
            if client.stop_reason:
                return results
            client.episode = probe["probe_id"] + "-" + version
            plan = build_plan(probe["task"])
            update = ModelMemory(client, prompt_version=version).update(
                deepcopy(probe["memory_before"]), task=probe["task"], plan=plan,
                command=probe["command"], feedback=probe["feedback"], step=probe["step"],
                task_id=probe["task_id"], repeat_id=probe["repeat_id"])
            results.append(dict(evaluation_role="local_memory_update_probe", probe_id=probe["probe_id"],
                                prompt_version=version, source=probe["source"], candidate=asdict(update),
                                evaluation=evaluate_probe(probe, update)))
            save_manifest(path, dict(evaluation_role="local_memory_update_probe", results=results))
    return results


def probe_gate_passed(results):
    selected = [r for r in results if r["prompt_version"] == "memory-p5"]
    return (len(selected) == 6 and {r["probe_id"] for r in selected} == {s[0] for s in PROBE_SPECS}
            and all(r["evaluation"]["passed"] for r in selected))


def prepare(data_dir, output_dir, counter, prior_paths):
    baseline = pilot.prepare(data_dir, output_dir, counter)
    if "memory-p5" not in MEMORY_PROMPT_VERSIONS:
        raise ValueError("memory-p5 尚未实现。")
    prior_paths = [Path(p).resolve() for p in prior_paths]
    if SOURCE_MANIFEST.resolve() not in prior_paths:
        raise ValueError("必须计入本轮原试跑的费用。")
    check_registry(prior_paths)
    prior = audit_prior_manifests(prior_paths)
    remaining = pilot.STOP_YUAN - prior["cost_yuan_actual"]
    if remaining <= 0:
        raise ValueError("累计一元停止阈值已用完。")
    probes = build_probes(SOURCE_MANIFEST)
    originals = {e["task_index"]: e for e in baseline["episodes"]}
    if any(p["task_id"] != originals[3 if p["probe_id"].startswith("heat") else 2]["task_id"] for p in probes):
        raise ValueError("来源轨迹不属于固定三训练任务。")
    episodes = []
    for index in (3, 1, 2):
        item = dict(originals[index], memory_prompt_version="memory-p5", memory_renderer_version="memory-render-v1")
        item["episode_id"] = f"task{index:02d}-p3-memory-p5-memory-render-v1"
        item["output_dir"] = str(output_dir / item["episode_id"])
        episodes.append(item)
    hashes = {str(p.relative_to(ROOT)): digest(p) for folder in ("agent", "runner")
              for p in sorted((ROOT / folder).glob("*.py"))}
    for p in (Path(__file__), ROOT / "scripts/run_c_memory_pilot.py", ROOT / "requirements.lock", pilot.TASK_FILE):
        hashes[str(p.relative_to(ROOT))] = digest(p)
    return dict(status="ready", api_requests=0, model=SNAPSHOT_MODEL, prompt_version="p3",
                threshold_yuan=pilot.STOP_YUAN, remaining_threshold_yuan=remaining,
                prior_cost_yuan_actual=prior["cost_yuan_actual"], prior_manifests=[str(p) for p in prior_paths],
                prior_evidence=prior["manifests"], budget_registry=str(REGISTRY_DIR / "registry.json"),
                source_hashes=hashes, tokenizer=counter.info(),
                group="M4-V", k=3, thought=True, max_steps=100, budget_tokens=300,
                workers=1, batch_size=1, retry_infra=False, probes=probes, planned_episodes=episodes)


def execute(plan, data_dir, root, counter, *, episodes=False):
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    with (REGISTRY_DIR / "budget.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("同轮验证正在运行，拒绝并行消费预算。") from None
        try:
            check_registry(plan["prior_manifests"])
            prior = audit_prior_manifests(plan["prior_manifests"])
            remaining = pilot.STOP_YUAN - prior["cost_yuan_actual"]
            if (remaining <= 0 or not math.isclose(prior["cost_yuan_actual"], plan["prior_cost_yuan_actual"], abs_tol=1e-9)
                    or not math.isclose(remaining, plan["remaining_threshold_yuan"], abs_tol=1e-9)):
                raise ValueError("费用检查后历史记录变化，必须重新准备。")
            if root.exists() and (not root.is_dir() or any(root.iterdir())):
                raise ValueError("输出根目录非空，拒绝覆盖。")
            return _execute_locked(plan, data_dir, root, counter, episodes=episodes)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _execute_locked(plan, data_dir, root, counter, *, episodes=False):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".validation.lock").open("x", encoding="utf-8") as stream:
        stream.write("本目录不支持恢复或补跑。\n")
    reports = root / "reports"
    reports.mkdir()
    path = reports / "manifest.json"
    manifest = dict(plan, status="starting", started_at=time.time(), episodes=[],
                    ledger_path=str(reports / "ledger.jsonl"), cache_dir=str(root / "cache"),
                    episodes_requested=episodes, probe_gate_passed=False)
    manifest.pop("api_requests", None)
    save_manifest(path, manifest)
    register_run(path, plan["prior_manifests"])
    client, previous = None, {}
    try:
        raw = LLMClient(model=SNAPSHOT_MODEL, cache_dir=root / "cache", token_counter=counter.count_messages)
        client = LedgerClient(raw, reports / "ledger.jsonl", threshold_yuan=plan["remaining_threshold_yuan"])
        def stop(signum, frame): client.stop_reason = "interrupted"
        for signum in (signal.SIGINT, signal.SIGTERM): previous[signum] = signal.signal(signum, stop)
        results = run_probes(plan["probes"], client, reports / "probes.json")
        manifest["probe_gate_passed"] = probe_gate_passed(results)
        manifest["probe_results_path"] = str(reports / "probes.json")
        save_manifest(path, manifest)
        if episodes and manifest["probe_gate_passed"] and not client.stop_reason:
            for spec in plan["planned_episodes"]:
                if client.stop_reason: break
                client.episode = spec["episode_id"]
                task_file = reports / f"task{spec['task_index']:02d}.txt"
                task_file.write_text(spec["task_id"] + "\n", encoding="utf-8")
                config = RunnerConfig(jobs=[JobSpec(config_id=spec["episode_id"], group="M4-V", task_file=str(task_file),
                                                   k=3, thought=True, max_steps=100, budget_tokens=300)],
                                      output_dir=Path(spec["output_dir"]), workers=1, batch_size=1, retry_infra=False,
                                      guardrails=GuardrailsConfig(total_budget_yuan=plan["remaining_threshold_yuan"]),
                                      notify_webhook=None)
                entry = dict(spec, status="running")
                manifest["episodes"].append(entry)
                save_manifest(path, manifest)
                before = client.totals(); started = time.monotonic()
                result = run_experiment(config, client, data_dir=data_dir, token_counter=counter,
                                        episode_runner=make_episode_runner(counter=counter, guardrails=config.guardrails,
                                            memory_prompt_version="memory-p5", memory_renderer_version="memory-render-v1"),
                                        install_signal_handlers=False)
                entry.update(status="finished", run_result=asdict(result), wall_time_s=time.monotonic() - started,
                             cost_yuan_actual=client.totals()["cost_yuan_actual"] - before["cost_yuan_actual"])
                summary = config.output_dir / "summary.jsonl"
                entry["summary_path"] = str(summary) if summary.exists() else None
                entry["summaries"] = [json.loads(s) for s in summary.read_text().splitlines() if s.strip()] if summary.exists() else []
                entry["log_paths"] = [s["log_path"] for s in entry["summaries"] if s.get("log_path")]
                if (result.completed != 1 or result.global_pause_reason or result.paused_configs
                        or result.paused_phases or result.infra_failures or result.content_filtered):
                    client.stop_reason = client.stop_reason or "runner_stopped"
                manifest.update(totals=client.totals(), cumulative_cost_yuan_actual=plan["prior_cost_yuan_actual"] + client.totals()["cost_yuan_actual"])
                save_manifest(path, manifest)
    except BaseException as exc:
        manifest["error_type"] = type(exc).__name__
        if client: client.stop_reason = client.stop_reason or "execution_exception"
        if not isinstance(exc, Exception): raise
    finally:
        for signum, handler in previous.items(): signal.signal(signum, handler)
        totals = client.totals() if client else dict(cost_yuan_actual=0.0, accounting_uncertain=False)
        reason = client.stop_reason if client else "client_initialization_failed"
        manifest.update(status="stopped" if reason else "completed", stop_reason=reason, totals=totals,
                        cumulative_cost_yuan_actual=plan["prior_cost_yuan_actual"] + totals["cost_yuan_actual"], finished_at=time.time())
        save_manifest(path, manifest)
    print(json.dumps({k: manifest[k] for k in ("status", "stop_reason", "probe_gate_passed", "totals", "cumulative_cost_yuan_actual")}, ensure_ascii=False))
    return int(bool(manifest["stop_reason"] or not manifest["probe_gate_passed"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("ALFWORLD_DATA"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs/c_memory_p5_validation_20261127")
    parser.add_argument("--prior-manifest", type=Path, action="append", help="可重复指定；包括全部前序费用")
    parser.add_argument("--check", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--probes-only", action="store_true", help="默认仅做六例两版本探针")
    mode.add_argument("--episodes", action="store_true", help="仅 p5 六例全部通过才追加三局端到端")
    args = parser.parse_args(argv)
    try:
        if args.data_dir is None: raise ValueError("必须提供 ALFWORLD_DATA 或 --data-dir。")
        root = args.output_dir.expanduser().resolve()
        counter = get_counter()
        plan = prepare(args.data_dir, root, counter, args.prior_manifest or [SOURCE_MANIFEST])
        if args.check:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        return execute(plan, args.data_dir, root, counter, episodes=args.episodes)
    except (ValueError, OSError, KeyError, IndexError) as exc:
        print(f"p5 验证准备失败：{type(exc).__name__}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
