"""独立比较40例memory-p6与delta候选；累计2元，单轮80次，不执行环境整局。"""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 导入/--check不读取密钥；实际执行在取得预算锁并登记之后才加载.env。
_dotenv_setting = os.environ.get("PYTHON_DOTENV_DISABLED")
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
try:
    from agent.context import get_counter
    from agent.llm_client import (LLMClient, RequestError, SNAPSHOT_MODEL, MAX_ATTEMPTS,
                                  PRICE_INPUT_PER_M, PRICE_OUTPUT_PER_M, cost_yuan)
    from agent.memory import ModelMemory, build_memory_messages
    from agent.memory_contract import validate_memory
    from agent.plan import build_plan
    from analysis.memory_capabilities import load_cases, evaluate_case, summarize
    from scripts import run_c_memory_p5_validation as budget
    from scripts.run_c_memory_pilot import LedgerClient, save_manifest
finally:
    if _dotenv_setting is None:
        os.environ.pop("PYTHON_DOTENV_DISABLED", None)
    else:
        os.environ["PYTHON_DOTENV_DISABLED"] = _dotenv_setting

VERSION = "memory-delta-validation-v1"
CANDIDATE = "memory-delta-candidate-v1"
VARIANTS = ("memory-p6", CANDIDATE)
STOP_YUAN = 2.0
MAX_OUTPUT_TOKENS = 1024
# B的暂时错误最多5次，但第5次内容审核允许再试一次，因此保留6次传输费用。
TRANSPORT_ATTEMPTS_UPPER_BOUND = MAX_ATTEMPTS + 1
INPUT_TOKEN_PADDING = 256
FIXTURE_FILES = tuple(sorted((ROOT / "examples/memory_capabilities").glob("*.json")))
REQUIRED_PRIOR_MANIFESTS = tuple(ROOT / "logs" / folder / "reports/manifest.json" for folder in (
    "c_memory_pilot_20261127", "c_memory_p5_validation_20261127",
    "c_memory_p5_validation_20261127_candidate2", "c_memory_p5_validation_20261127_candidate3",
    "c_memory_p6_pilot_20261129"))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def messages_digest(messages):
    return hashlib.sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def source_hashes():
    paths = {p for folder in ("agent", "analysis", "scripts", "runner")
             for p in (ROOT / folder).rglob("*.py")}
    paths.update(FIXTURE_FILES)
    paths.add(ROOT / "requirements.lock")
    return {str(p.relative_to(ROOT)): digest(p) for p in sorted(paths)}


def _empty_output(root):
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError("输出根目录非空，拒绝覆盖、恢复或自动补跑。")


def _prior_paths(paths):
    paths = [Path(p).expanduser().resolve() for p in paths]
    if len(paths) != len(set(paths)) or not set(REQUIRED_PRIOR_MANIFESTS).issubset(paths):
        raise ValueError("必须显式提供原pilot、三个p5候选及p6的全部五份历史manifest。")
    return paths


def build_messages(variant, public):
    plan = build_plan(public["task"])
    args = (public["task"], plan, public["memory_before"], public["step"],
            public["command"], public["feedback"])
    if variant == "memory-p6":
        return build_memory_messages(*args, prompt_version="memory-p6")
    from scripts.c_memory_delta_candidate import VERSION as candidate_version, build_candidate_messages
    if variant != CANDIDATE or candidate_version != CANDIDATE:
        raise ValueError("候选版本不匹配。")
    return build_candidate_messages(*args)


def reserve_request(messages, counter):
    counted = counter.count_messages(messages)
    if type(counted) is not int or counted < 0:
        raise ValueError("分词器必须返回非负整数。")
    # UTF-8序列化字节数通常远大于token数；另加模板余量，不将点估计视为硬上界。
    serialized_bytes = len(json.dumps(messages, ensure_ascii=False).encode("utf-8"))
    reserved_inputs = max(counted, serialized_bytes) + INPUT_TOKEN_PADDING
    one = cost_yuan(reserved_inputs, MAX_OUTPUT_TOKENS)
    return dict(input_tokens_counted=counted, input_tokens_reserved=reserved_inputs,
                max_output_tokens=MAX_OUTPUT_TOKENS,
                transport_attempts_upper_bound=TRANSPORT_ATTEMPTS_UPPER_BOUND,
                cost_yuan_upper_bound=one * TRANSPORT_ATTEMPTS_UPPER_BOUND)


class ReservedLedgerClient(LedgerClient):
    """保留旧账本格式，在请求开始前预留本次所有传输的保守费用。"""

    def __init__(self, client, path, *, counter, threshold_yuan):
        super().__init__(client, path, threshold_yuan=threshold_yuan)
        self.counter = counter
        self.expected_request = None
        self.last_response = None
        self.last_reservation = None

    def chat(self, messages, **kwargs):
        if self.stop_reason:
            raise RequestError("本轮已停止，禁止继续模型请求。")
        if (kwargs.get("purpose") != "memory_update"
                or kwargs.get("max_completion_tokens", MAX_OUTPUT_TOKENS) != MAX_OUTPUT_TOKENS
                or kwargs.get("temperature", 0) != 0
                or kwargs.get("json_mode", True) is not True):
            raise ValueError("本轮仅允许原memory_update默认解码参数。")
        expected = self.expected_request
        if expected is not None and (
                messages_digest(messages) != expected["messages_sha256"]
                or kwargs.get("task_id") != expected["task_id"]
                or kwargs.get("step", 0) != expected["public_input"]["step"]
                or kwargs.get("repeat_id", 0) != 0):
            raise ValueError("实际请求与冻结计划不一致。")
        reservation = reserve_request(messages, self.counter)
        self.last_reservation = reservation
        if self.totals()["cost_yuan_actual"] + reservation["cost_yuan_upper_bound"] > self.threshold_yuan:
            self.stop_reason = "budget_reservation"
            raise RequestError("剩余额度不足以预留本次最坏传输费用，停止本轮。")
        self.last_response = None
        response = super().chat(messages, **kwargs)
        self.last_response = response
        if (response.log.get("input_tokens", 0) > reservation["input_tokens_reserved"]
                or response.log.get("output_tokens", 0) > MAX_OUTPUT_TOKENS):
            self.stop_reason = "reservation_assumption_exceeded"
            raise RequestError("实际用量超出预留假设，停止后续请求。")
        return response


def prepare(root, counter, prior_paths):
    root = Path(root).expanduser().resolve()
    _empty_output(root)
    paths = _prior_paths(prior_paths)
    budget.check_registry(paths)
    prior = budget.audit_prior_manifests(paths)
    remaining = STOP_YUAN - prior["cost_yuan_actual"]
    if remaining <= 0:
        raise ValueError("累计2元停止阈值已用完。")
    cases = load_cases(FIXTURE_FILES)
    if len(cases) != 40 or sum(len(c["assertions"]) for c in cases) != 515:
        raise ValueError("固定能力集必须保持40例、515条断言。")
    requests, tokens = [], {v: [] for v in VARIANTS}
    system_tokens = {}
    for index, case in enumerate(cases):
        public = {key: deepcopy(case[key]) for key in
                  ("task", "memory_before", "step", "command", "feedback")}
        for variant in (VARIANTS if index % 2 == 0 else tuple(reversed(VARIANTS))):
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
        max_requests=80, output_dir=str(root), threshold_yuan=STOP_YUAN,
        remaining_threshold_yuan=remaining, prior_cost_yuan_actual=prior["cost_yuan_actual"],
        prior_manifests=[str(p) for p in paths], prior_evidence=prior["manifests"],
        budget_registry=str(registry),
        budget_registry_sha256_before=digest(registry) if registry.exists() else None,
        source_hashes=source_hashes(), tokenizer=counter.info(),
        fixture_hashes={str(p.relative_to(ROOT)): digest(p) for p in FIXTURE_FILES},
        token_statistics={v: dict(system_tokens=system_tokens[v], input_min=min(tokens[v]),
                                 input_max=max(tokens[v])) for v in VARIANTS},
        reservation_policy=dict(transport_attempts_upper_bound=TRANSPORT_ATTEMPTS_UPPER_BOUND,
            input_token_padding=INPUT_TOKEN_PADDING, input_bound="max(tokenizer,utf8_json_bytes)+padding",
            max_output_tokens=MAX_OUTPUT_TOKENS, input_yuan_per_million=PRICE_INPUT_PER_M,
            output_yuan_per_million=PRICE_OUTPUT_PER_M),
        max_single_request_reserved_yuan=max(r["reservation"]["cost_yuan_upper_bound"] for r in requests),
        total_all_requests_reserved_yuan=sum(r["reservation"]["cost_yuan_upper_bound"] for r in requests),
        requests=requests)


def score_update(case, update):
    return evaluate_case(case, update.memory, failed=update.failed,
                         illegal_operations=update.illegal_operations)


def _summaries(results):
    return {variant: summarize([row["evaluation"] for row in results
                                if row["variant"] == variant]) for variant in VARIANTS}


def _progress(manifest, path, client, results, started):
    totals = client.totals()
    manifest.update(totals=totals, stop_reason=client.stop_reason, completed_requests=len(results),
        cumulative_cost_yuan_actual=manifest["prior_cost_yuan_actual"] + totals["cost_yuan_actual"],
        summaries=_summaries(results), wall_time_s=time.monotonic() - started)
    save_manifest(path.parent / "probes.json", dict(schema_version=VERSION, results=results,
                                                  summaries=manifest["summaries"]))
    save_manifest(path, manifest)


def execute(plan, root, counter):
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
    from scripts.c_memory_delta_candidate import update_candidate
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
        cache_dirs={v: str(root / "cache" / v) for v in VARIANTS})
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
        manifest["client_metadata"] = {v: raw.run_metadata() for v, raw in clients.items()}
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
                if variant == "memory-p6":
                    update = ModelMemory(client, prompt_version="memory-p6").update(memory, **kwargs)
                else:
                    update = update_candidate(client, memory, **kwargs)
                validate_memory(update.memory)
                entry.update(status="finished", candidate=asdict(update),
                             evaluation=score_update(cases[request["case_id"]], update))
                response = client.last_response
                if response is not None:
                    entry.update(raw_content=response.content, finish_reason=response.finish_reason,
                                 response_log=response.log)
            except BaseException as exc:
                entry.update(status="failed", error_type=type(exc).__name__,
                    evaluation=evaluate_case(cases[request["case_id"]],
                        request["public_input"]["memory_before"], failed=True))
                client.stop_reason = client.stop_reason or "execution_exception"
                if not isinstance(exc, Exception):
                    raise
            finally:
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
        candidates = [row for row in results if row["variant"] == CANDIDATE]
        gate = (reason is None and len(results) == 80 and len(candidates) == 40
                and all(row["evaluation"]["passed"] for row in candidates))
        manifest.update(status="stopped" if reason else "completed", stop_reason=reason,
            totals=totals, completed_requests=len(results), candidate_gate_passed=gate,
            cumulative_cost_yuan_actual=plan["prior_cost_yuan_actual"] + totals["cost_yuan_actual"],
            finished_at=time.time(), wall_time_s=time.monotonic() - started, summaries=_summaries(results))
        save_manifest(reports / "probes.json", dict(schema_version=VERSION, results=results,
                                                   summaries=manifest["summaries"]))
        save_manifest(path, manifest)
    print(json.dumps({k: manifest[k] for k in ("status", "stop_reason", "completed_requests",
        "candidate_gate_passed", "totals", "cumulative_cost_yuan_actual")}, ensure_ascii=False))
    return int(bool(manifest["stop_reason"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs/c_memory_delta_validation_20261129")
    parser.add_argument("--prior-manifest", type=Path, action="append",
                        help="必须逐个显式提供全部五份既有manifest，另包含任何后来已登记运行。")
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
        print(f"delta验证准备失败：{type(exc).__name__}：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
