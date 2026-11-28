"""按固定顺序比较 C 的三个版本；全轮共用一元停止阈值，不自动恢复或补跑。"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import math
import os
import signal
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.context import get_counter
from agent.env import parse_game_metadata
from agent.experiment import make_episode_runner
from agent.llm_client import AccountError, LLMClient, RequestError, SNAPSHOT_MODEL, cost_yuan
from agent.loop import load_task_list
from agent.memory import MEMORY_PROMPT_VERSIONS, MEMORY_RENDERER_VERSIONS
from agent.prompts import PROMPT_VERSION
from runner.run import GuardrailsConfig, JobSpec, RunnerConfig, run_experiment

TASK_FILE = ROOT / "configs/tasks/cd_memory_p3_dev3_train.txt"
VARIANTS = (("memory-p3", "memory-render-v1"),
            ("memory-p4", "memory-render-v1"),
            ("memory-p4", "memory-render-v2"))
STOP_YUAN = 1.0


class LedgerClient:
    """只包装公开 chat 接口；沿用 B 的内部重试，逐次落盘最小费用证据。"""

    def __init__(self, client, path, *, threshold_yuan=STOP_YUAN):
        if (type(threshold_yuan) not in (int, float) or not math.isfinite(threshold_yuan)
                or threshold_yuan <= 0):
            raise ValueError("费用停止阈值必须为有限正数。")
        self.threshold_yuan = float(threshold_yuan)
        self.client = client
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=False)
        self.episode = None
        self.stop_reason = None
        self._totals = dict(cost_yuan_actual=0.0, cost_yuan_nominal=0.0,
                            calls=0, api_calls=0, cache_hits=0, api_attempts=0,
                            input_tokens=0, output_tokens=0, accounting_uncertain=False)

    def totals(self):
        return dict(self._totals)

    def run_metadata(self):
        return self.client.run_metadata()

    def _append(self, record):
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def _record(self, context, log, *, error_type=None):
        # 白名单字段不包含提示、回复、Key、SDK 错误原文。
        log = log if isinstance(log, dict) else {}
        inputs, outputs = log.get("input_tokens"), log.get("output_tokens")
        usage_known = all(type(v) is int and v >= 0 for v in (inputs, outputs))
        attempts = log.get("attempts")
        attempts_known = type(attempts) is int and attempts >= 0
        cached = log.get("cached", False if error_type else None)
        cache_known = type(cached) is bool
        nominal = cost_yuan(inputs, outputs) if usage_known else 0.0
        actual = 0.0 if cached is True else nominal
        known = usage_known and cache_known and attempts_known
        known = known and ((cached and attempts == 0) or (not cached and attempts == 1))
        for key, expected in (("cost_yuan", actual), ("cost_yuan_nominal", nominal)):
            if key in log:
                supplied = log[key]
                known = known and type(supplied) in (int, float) and math.isfinite(supplied)
                known = known and math.isclose(supplied, expected, abs_tol=1e-10)
        self._totals["calls"] += 1
        self._totals["api_calls"] += int(cached is not True)
        self._totals["cache_hits"] += int(cached is True)
        self._totals["api_attempts"] += attempts if attempts_known else 0
        self._totals["cost_yuan_actual"] += actual
        self._totals["cost_yuan_nominal"] += nominal
        self._totals["input_tokens"] += inputs if usage_known else 0
        self._totals["output_tokens"] += outputs if usage_known else 0
        self._totals["accounting_uncertain"] |= not known
        if not known:
            self.stop_reason = "accounting_uncertain"
        elif error_type:
            self.stop_reason = "request_exception"
        elif self._totals["cost_yuan_actual"] >= self.threshold_yuan:
            self.stop_reason = "budget_threshold"
        event = dict(context, event="request_failed" if error_type else "request_finished",
                     timestamp=time.time(), input_tokens=inputs if usage_known else None,
                     output_tokens=outputs if usage_known else None,
                     attempts=attempts if attempts_known else None,
                     cached=cached if cache_known else None,
                     cost_yuan_actual=actual, cost_yuan_nominal=nominal,
                     accounting_uncertain=not known, error_type=error_type,
                     cumulative_cost_yuan_actual=self._totals["cost_yuan_actual"])
        self._append(event)

    def chat(self, messages, **kwargs):
        if self.stop_reason or self._totals["cost_yuan_actual"] >= self.threshold_yuan:
            raise RequestError("本轮已停止，禁止继续模型请求。")
        context = dict(request_index=self._totals["calls"] + 1, episode=self.episode,
                       purpose=kwargs.get("purpose"), task_id=kwargs.get("task_id"),
                       step=kwargs.get("step", 0), repeat_id=kwargs.get("repeat_id", 0),
                       sample_idx=kwargs.get("sample_idx", 0), retry_idx=kwargs.get("retry_idx", 0))
        self._append(dict(context, event="request_started", timestamp=time.time()))
        try:
            response = self.client.chat(messages, **kwargs)
        except BaseException as exc:
            self._record(context, getattr(exc, "log", {}), error_type=type(exc).__name__)
            if not isinstance(exc, Exception):
                raise
            raise RequestError("模型请求异常，本轮停止；费用请查独立账本。") from None
        self._record(context, response.log)
        if self._totals["accounting_uncertain"]:
            raise RequestError("模型费用无法完全核清，本轮停止；请查独立账本。")
        return response


def prepare(data_dir, output_dir, counter):
    """检查真实任务文件和分词器，产生任务优先的固定九局顺序。"""
    if output_dir.exists() and (not output_dir.is_dir() or any(output_dir.iterdir())):
        raise ValueError("输出根目录非空，拒绝覆盖、恢复或自动补跑。")
    if PROMPT_VERSION != "p3":
        raise ValueError("本轮必须固定 B 的公共提示 p3。")
    for prompt, renderer in VARIANTS:
        if prompt not in MEMORY_PROMPT_VERSIONS or renderer not in MEMORY_RENDERER_VERSIONS:
            raise ValueError("请求的 C 版本尚未实现。")
    files = load_task_list(TASK_FILE, data_dir, split="train")
    metas = [parse_game_metadata(path, data_dir=data_dir) for path in files]
    if len(metas) != 3 or len({m["task_id"] for m in metas}) != 3:
        raise ValueError("本轮必须恰好使用三个不同训练任务。")
    if any(m["split"] != "train" for m in metas):
        raise ValueError("本轮只允许训练任务。")
    episodes = []
    for task_index, meta in enumerate(metas, 1):
        for prompt, renderer in VARIANTS:
            episode_id = f"task{task_index:02d}-{PROMPT_VERSION}-{prompt}-{renderer}"
            episodes.append(dict(episode_id=episode_id, task_index=task_index,
                                 task_id=meta["task_id"], task_type=meta["task_type"],
                                 memory_prompt_version=prompt, memory_renderer_version=renderer,
                                 output_dir=str(output_dir / episode_id)))
    return dict(status="ready", api_requests=0, max_episodes=9, prompt_version=PROMPT_VERSION,
                model=SNAPSHOT_MODEL, threshold_yuan=STOP_YUAN, group="M4-V", k=3,
                thought=True, max_steps=100, budget_tokens=300, workers=1, batch_size=1,
                retry_infra=False, notify_webhook=None, tokenizer=counter.info(),
                task_file=str(TASK_FILE), task_file_sha256=hashlib.sha256(TASK_FILE.read_bytes()).hexdigest(),
                output_dir=str(output_dir), episodes=episodes)


def save_manifest(path, manifest):
    temporary = path.with_suffix(".json.tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def execute(plan, data_dir, root, counter):
    started = time.monotonic()
    root.mkdir(parents=True, exist_ok=True)
    # 独占标记还阻止两个新进程同时使用同一个空目录。
    with (root / ".pilot.lock").open("x", encoding="utf-8") as stream:
        stream.write("本目录不支持自动恢复或重跑。\n")
    reports = root / "reports"
    reports.mkdir()
    manifest_path = reports / "manifest.json"
    manifest = dict(plan, status="starting", started_at=time.time(), episodes=[],
                    planned_episodes=plan["episodes"], ledger_path=str(reports / "ledger.jsonl"),
                    cache_dir=str(root / "cache"))
    manifest.pop("api_requests", None)
    save_manifest(manifest_path, manifest)
    try:
        raw_client = LLMClient(model=SNAPSHOT_MODEL, cache_dir=root / "cache",
                               token_counter=counter.count_messages)
    except AccountError:
        manifest.update(status="configuration_missing", stop_reason="缺少可用的 DASHSCOPE_API_KEY 配置。")
        save_manifest(manifest_path, manifest)
        print("缺少可用的 DASHSCOPE_API_KEY 配置；未发出 API 请求。", file=sys.stderr)
        return 2
    client = LedgerClient(raw_client, reports / "ledger.jsonl")
    previous_handlers = {}
    def stop_on_signal(signum, frame):
        # 允许在途请求落账；下一个逻辑请求立即拒绝。
        client.stop_reason = "interrupted"
    for signum in (signal.SIGINT, signal.SIGTERM):
        previous_handlers[signum] = signal.signal(signum, stop_on_signal)
    try:
        for spec in plan["episodes"]:
            if client.stop_reason:
                break
            client.episode = spec["episode_id"]
            task_file = reports / f"task{spec['task_index']:02d}.txt"
            if not task_file.exists():
                task_file.write_text(spec["task_id"] + "\n", encoding="utf-8")
            config = RunnerConfig(
                jobs=[JobSpec(config_id=spec["episode_id"], group="M4-V",
                              task_file=str(task_file), k=3, thought=True,
                              max_steps=100, budget_tokens=300)],
                output_dir=Path(spec["output_dir"]), batch_size=1, workers=1, retry_infra=False,
                guardrails=GuardrailsConfig(total_budget_yuan=STOP_YUAN,
                                             phase_budget_yuan={"must": STOP_YUAN}),
                notify_webhook=None)
            hook = make_episode_runner(counter=counter, guardrails=config.guardrails,
                                       memory_prompt_version=spec["memory_prompt_version"],
                                       memory_renderer_version=spec["memory_renderer_version"])
            before = client.totals()
            t0 = time.monotonic()
            entry = dict(spec, status="running", started_at=time.time())
            manifest["episodes"].append(entry)
            save_manifest(manifest_path, manifest)
            try:
                report = run_experiment(config, client, data_dir=data_dir, token_counter=counter,
                                        episode_runner=hook, install_signal_handlers=False)
                entry.update(status="finished", run_result=asdict(report))
                if (report.global_pause_reason or report.paused_configs or report.paused_phases
                        or report.infra_failures or report.content_filtered or report.completed != 1):
                    client.stop_reason = client.stop_reason or "runner_stopped"
            except BaseException as exc:
                entry.update(status="interrupted" if not isinstance(exc, Exception) else "failed",
                             error_type=type(exc).__name__)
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
                manifest.update(totals=total, stop_reason=client.stop_reason,
                                wall_time_s=time.monotonic() - started)
                save_manifest(manifest_path, manifest)
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
        manifest.update(status="stopped" if client.stop_reason else "completed",
                        stop_reason=client.stop_reason, totals=client.totals(),
                        finished_at=time.time(), wall_time_s=time.monotonic() - started)
        save_manifest(manifest_path, manifest)
    print(json.dumps(dict(status=manifest["status"], stop_reason=client.stop_reason,
                          episodes=len(manifest["episodes"]), totals=client.totals(),
                          manifest_path=str(manifest_path)), ensure_ascii=False, indent=2))
    return int(bool(client.stop_reason))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("ALFWORLD_DATA"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs/c_memory_pilot_20261127")
    parser.add_argument("--check", action="store_true", help="核对任务与真实分词器，不创建客户端或输出目录")
    args = parser.parse_args(argv)
    try:
        if args.data_dir is None:
            raise ValueError("请设置 ALFWORLD_DATA 或传入 --data-dir。")
        root = args.output_dir.expanduser().resolve()
        counter = get_counter()
        plan = prepare(args.data_dir, root, counter)
        if args.check:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        return execute(plan, args.data_dir, root, counter)
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        print(f"试跑配置错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("试跑已中断；本目录不自动恢复，请先核对费用账本。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
