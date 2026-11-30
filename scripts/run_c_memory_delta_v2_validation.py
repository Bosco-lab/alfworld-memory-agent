"""固定40例比较原p3、delta v1与delta v2；累计2元，单轮120次，不执行整局。"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict
import fcntl
from pathlib import Path
import signal
import sys
import time
import json

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 旧入口导入时已隔离dotenv；只复用安全组件，不修改其版本、请求或门槛全局条件。
from scripts.run_c_memory_delta_validation import (
    LLMClient, SNAPSHOT_MODEL, PRICE_INPUT_PER_M, PRICE_OUTPUT_PER_M,
    MAX_OUTPUT_TOKENS, TRANSPORT_ATTEMPTS_UPPER_BOUND, INPUT_TOKEN_PADDING,
    ReservedLedgerClient, reserve_request, score_update, source_hashes,
    digest, messages_digest, get_counter, ModelMemory, build_memory_messages,
    validate_memory, build_plan, load_cases, evaluate_case, summarize, budget, save_manifest,
)

VERSION = "memory-delta-validation-v2"
CANDIDATE = "memory-delta-candidate-v2"
VARIANTS = ("memory-p3", "memory-delta-candidate-v1", CANDIDATE)
STOP_YUAN = 2.0
MAX_REQUESTS = 120
FIXTURE_FILES = tuple(sorted((ROOT / "examples/memory_capabilities").glob("*.json")))
REQUIRED_PRIOR_MANIFESTS = tuple(ROOT / "logs" / folder / "reports/manifest.json" for folder in (
    "c_memory_pilot_20261127", "c_memory_p5_validation_20261127",
    "c_memory_p5_validation_20261127_candidate2", "c_memory_p5_validation_20261127_candidate3",
    "c_memory_p6_pilot_20261129", "c_memory_delta_validation_20261129"))


def _empty_output(root):
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError("输出根目录非空，拒绝覆盖、恢复或自动补跑。")


def _prior_paths(paths):
    paths = [Path(path).expanduser().resolve() for path in paths]
    required = {path.resolve() for path in REQUIRED_PRIOR_MANIFESTS}
    if len(paths) != len(set(paths)) or not required.issubset(paths):
        raise ValueError("必须显式提供原pilot、三个p5候选、p6和delta v1全部六份历史manifest。")
    return paths


def _candidate(variant):
    if variant == "memory-delta-candidate-v1":
        from scripts import c_memory_delta_candidate as module
    elif variant == CANDIDATE:
        from scripts import c_memory_delta_candidate_v2 as module
    else:
        raise ValueError("未知候选版本。")
    if module.VERSION != variant:
        raise ValueError("候选源码声明版本与请求不一致。")
    return module


def build_messages(variant, public):
    plan = build_plan(public["task"])
    args = (public["task"], plan, public["memory_before"], public["step"],
            public["command"], public["feedback"])
    if variant == "memory-p3":
        return build_memory_messages(*args, prompt_version="memory-p3")
    return _candidate(variant).build_candidate_messages(*args)


def prepare(root, counter, prior_paths):
    """只读准备；冻结公开输入和实际消息，所有gold仅由执行后的评分器读取。"""
    root = Path(root).expanduser().resolve()
    _empty_output(root)
    paths = _prior_paths(prior_paths)
    budget.check_registry(paths)
    prior = budget.audit_prior_manifests(paths)
    remaining = STOP_YUAN - prior["cost_yuan_actual"]
    if remaining <= 0:
        raise ValueError("累计2元停止阈值已用完。")
    cases = load_cases(FIXTURE_FILES)
    if len(cases) != 40 or sum(len(case["assertions"]) for case in cases) != 515:
        raise ValueError("固定能力集必须保持40例、515条断言。")
    requests, tokens = [], {variant: [] for variant in VARIANTS}
    system_tokens = {}
    for index, case in enumerate(cases):
        public = {key: deepcopy(case[key]) for key in
                  ("task", "memory_before", "step", "command", "feedback")}
        offset = index % 3
        for variant in VARIANTS[offset:] + VARIANTS[:offset]:
            messages = build_messages(variant, public)
            reservation = reserve_request(messages, counter)
            tokens[variant].append(reservation["input_tokens_counted"])
            system_tokens[variant] = (counter.count(messages[0]["content"])
                if hasattr(counter, "count") else counter.count_messages([messages[0]]))
            requests.append(dict(case_id=case["id"], variant=variant, task_id=case["id"],
                repeat_id=0, public_input=deepcopy(public), messages_sha256=messages_digest(messages),
                reservation=reservation))
    registry = budget.REGISTRY_DIR / "registry.json"
    return dict(schema_version=VERSION, status="ready", api_requests=0,
        model=SNAPSHOT_MODEL, variants=list(VARIANTS), case_count=40, assertion_count=515,
        max_requests=MAX_REQUESTS, output_dir=str(root), threshold_yuan=STOP_YUAN,
        remaining_threshold_yuan=remaining, prior_cost_yuan_actual=prior["cost_yuan_actual"],
        prior_manifests=[str(path) for path in paths], prior_evidence=prior["manifests"],
        budget_registry=str(registry),
        budget_registry_sha256_before=digest(registry) if registry.exists() else None,
        source_hashes=source_hashes(), tokenizer=counter.info(),
        fixture_hashes={str(path.relative_to(ROOT)): digest(path) for path in FIXTURE_FILES},
        public_input_policy="同源task/memory_before/step/command/feedback；消息可有公开派生上下文差异",
        token_statistics={variant: dict(system_tokens=system_tokens[variant],
            input_min=min(tokens[variant]), input_max=max(tokens[variant])) for variant in VARIANTS},
        reservation_policy=dict(transport_attempts_upper_bound=TRANSPORT_ATTEMPTS_UPPER_BOUND,
            input_token_padding=INPUT_TOKEN_PADDING, input_bound="max(tokenizer,utf8_json_bytes)+padding",
            max_output_tokens=MAX_OUTPUT_TOKENS, input_yuan_per_million=PRICE_INPUT_PER_M,
            output_yuan_per_million=PRICE_OUTPUT_PER_M),
        max_single_request_reserved_yuan=max(row["reservation"]["cost_yuan_upper_bound"] for row in requests),
        total_all_requests_reserved_yuan=sum(row["reservation"]["cost_yuan_upper_bound"] for row in requests),
        requests=requests)


def _summaries(results):
    return {variant: summarize([row["evaluation"] for row in results if row["variant"] == variant])
            for variant in VARIANTS}


def candidate_gate(results, stop_reason):
    """门槛仅检查v2全部40例通过；基线失败不会阻断本轮收集。"""
    candidates = [row for row in results if row["variant"] == CANDIDATE]
    return (stop_reason is None and len(results) == MAX_REQUESTS and len(candidates) == 40
            and all(row["evaluation"]["passed"] for row in candidates))


def _progress(manifest, path, client, results, started):
    totals = client.totals()
    manifest.update(totals=totals, stop_reason=client.stop_reason, completed_requests=len(results),
        cumulative_cost_yuan_actual=manifest["prior_cost_yuan_actual"] + totals["cost_yuan_actual"],
        summaries=_summaries(results), wall_time_s=time.monotonic() - started)
    save_manifest(path.parent / "probes.json", dict(schema_version=VERSION, results=results,
                                                   summaries=manifest["summaries"]))
    save_manifest(path, manifest)


def execute(plan, root, counter):
    """在共享预算锁内重新生成计划；任何来源、账本或登记变化均拒绝执行。"""
    root = Path(root).expanduser().resolve()
    budget.REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    with (budget.REGISTRY_DIR / "budget.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("同轮预算锁正在使用，拒绝并行请求。") from None
        try:
            if prepare(root, counter, plan["prior_manifests"]) != plan:
                raise ValueError("来源、预算登记或请求计划在准备后变化，必须重新检查。")
            return _execute_locked(plan, root, counter)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _execute_locked(plan, root, counter):
    from dotenv import load_dotenv

    started = time.monotonic()
    root.mkdir(parents=True, exist_ok=True)
    (root / ".validation.lock").write_text("本目录不支持恢复或补跑。\n", encoding="utf-8")
    reports = root / "reports"
    reports.mkdir()
    path, ledger = reports / "manifest.json", reports / "ledger.jsonl"
    manifest = dict(deepcopy(plan), status="starting", started_at=time.time(),
        ledger_path=str(ledger), probe_results_path=str(reports / "probes.json"),
        candidate_gate_passed=False, completed_requests=0,
        cache_dirs={variant: str(root / "cache" / variant) for variant in VARIANTS})
    manifest.pop("api_requests", None)
    save_manifest(path, manifest)
    budget.register_run(path, plan["prior_manifests"])
    manifest["budget_registry_sha256_after_registration"] = digest(budget.REGISTRY_DIR / "registry.json")
    save_manifest(path, manifest)
    client, previous, results = None, {}, []
    try:
        load_dotenv(ROOT / ".env")
        clients = {variant: LLMClient(model=SNAPSHOT_MODEL, cache_dir=root / "cache" / variant,
                                     token_counter=counter.count_messages) for variant in VARIANTS}
        client = ReservedLedgerClient(clients[VARIANTS[0]], ledger, counter=counter,
                                      threshold_yuan=plan["remaining_threshold_yuan"])
        def stop(signum, frame):
            client.stop_reason = "interrupted"
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous[signum] = signal.signal(signum, stop)
        manifest["client_metadata"] = {variant: raw.run_metadata() for variant, raw in clients.items()}
        cases = {case["id"]: case for case in load_cases(FIXTURE_FILES)}
        _progress(manifest, path, client, results, started)
        for request in plan["requests"]:
            if client.stop_reason:
                break
            variant, public = request["variant"], deepcopy(request["public_input"])
            client.client = clients[variant]
            client.episode = request["case_id"] + "-" + variant
            client.expected_request = request
            client.last_response = None
            client.last_reservation = None
            entry = dict(case_id=request["case_id"], variant=variant,
                memory_prompt_version=variant, status="running", started_at=time.time(),
                messages_sha256=request["messages_sha256"], task_id=request["task_id"],
                repeat_id=0, step=public["step"])
            before = client.totals()
            try:
                memory = public.pop("memory_before")
                kwargs = dict(public, plan=build_plan(public["task"]),
                              task_id=request["task_id"], repeat_id=0)
                if variant == "memory-p3":
                    update = ModelMemory(client, prompt_version="memory-p3").update(memory, **kwargs)
                else:
                    update = _candidate(variant).update_candidate(client, memory, **kwargs)
                validate_memory(update.memory)
                entry.update(status="finished", candidate=asdict(update),
                             evaluation=score_update(cases[request["case_id"]], update))
            except BaseException as exc:
                entry.update(status="failed", error_type=type(exc).__name__,
                    evaluation=evaluate_case(cases[request["case_id"]],
                        request["public_input"]["memory_before"], failed=True))
                client.stop_reason = client.stop_reason or "execution_exception"
                if not isinstance(exc, Exception):
                    raise
            finally:
                response = client.last_response
                if response is not None:
                    entry.update(raw_content=response.content, finish_reason=response.finish_reason,
                                 response_log=response.log)
                total = client.totals()
                entry.update(reservation=client.last_reservation,
                    cost_yuan_actual=total["cost_yuan_actual"] - before["cost_yuan_actual"],
                    api_calls=total["api_calls"] - before["api_calls"])
                results.append(entry)
                _progress(manifest, path, client, results, started)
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
            totals = dict(cost_yuan_actual=0.0, cost_yuan_nominal=0.0, calls=0,
                api_calls=0, cache_hits=0, api_attempts=0, input_tokens=0, output_tokens=0,
                accounting_uncertain=False)
            reason = "client_initialization_failed"
        else:
            totals, reason = client.totals(), client.stop_reason
        gate = candidate_gate(results, reason)
        manifest.update(status="stopped" if reason else "completed", stop_reason=reason,
            totals=totals, completed_requests=len(results), candidate_gate_passed=gate,
            cumulative_cost_yuan_actual=plan["prior_cost_yuan_actual"] + totals["cost_yuan_actual"],
            finished_at=time.time(), wall_time_s=time.monotonic() - started, summaries=_summaries(results))
        save_manifest(reports / "probes.json", dict(schema_version=VERSION, results=results,
                                                   summaries=manifest["summaries"]))
        save_manifest(path, manifest)
    print(json.dumps({key: manifest[key] for key in ("status", "stop_reason", "completed_requests",
        "candidate_gate_passed", "totals", "cumulative_cost_yuan_actual")}, ensure_ascii=False))
    return int(bool(manifest["stop_reason"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs/c_memory_delta_v2_validation_20261129")
    parser.add_argument("--prior-manifest", type=Path, action="append",
                        help="必须逐个提供全部六份既有manifest，另包含任何后来已登记运行。")
    parser.add_argument("--check", action="store_true", help="只读预检，不读取.env、不创建客户端或输出目录。")
    args = parser.parse_args(argv)
    try:
        root = args.output_dir.expanduser().resolve()
        counter = get_counter()
        plan = prepare(root, counter, args.prior_manifest or [])
        if args.check:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        return execute(plan, root, counter)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"delta v2验证准备失败：{type(exc).__name__}：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
