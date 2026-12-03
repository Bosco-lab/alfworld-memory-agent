"""Multi-slot concurrent experiment runner with resume and guardrails (Member A).

Implements Proposal v7.0 Sections 4.4 and 5.7:
- Per-slot ``AlfworldSlotEnv`` reuse guarded across threads for TextWorld parser safety
  while keeping LLM API calls concurrent.
- Interleaved scheduling: must-do jobs first in batches of N (default 20), then should-do.
- Atomic episode logs and resume from ``summary.jsonl``, deleting leftover ``.tmp`` and
  unconfirmed ``.jsonl`` logs on restart.
- Four API error categories (``account`` / ``request`` / ``thinking`` / ``model_mismatch``
  pause globally; ``content_filter`` excludes task across configs; ``infra`` & env errors
  record failure for retry).
- Four automatic circuit-breaker guardrails (reasoning leakage, sliding-window parse/length
  failure rate, input token spike vs p99.9, phase and total budget hard caps).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import yaml

from agent.context import TokenCounter, get_counter
from agent.env import AlfworldSlotEnv, parse_game_metadata
from agent.llm_client import (
    AccountError,
    ContentFilterError,
    InfraFailure,
    LLMClient,
    ModelMismatch,
    RequestError,
    ThinkingDetected,
)
from agent.loop import (
    DEFAULT_MAX_STEPS,
    EpisodeConfig,
    EpisodeResult,
    InputTokenSpikeError,
    append_jsonl_line,
    episode_log_path,
    load_task_list,
    run_episode,
    summarize_call_logs,
    write_jsonl_atomic,
)
from agent.prompts import PROMPT_VERSION
from agent.verifier_settings import normalize_enabled_rules


@dataclass
class JobSpec:
    """One experiment configuration job in a runner manifest."""

    config_id: str
    group: str
    task_file: str
    phase: str = "must"
    split: str = "train"
    repeats: int = 1
    repeat_ids: list[int] | None = None
    k: int = 1
    thought: bool = True
    max_steps: int = DEFAULT_MAX_STEPS
    budget_tokens: int | None = None
    enabled_rules: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        self.enabled_rules = normalize_enabled_rules(self.enabled_rules, group=self.group)
        if self.phase not in ("must", "should"):
            raise ValueError(f"Invalid phase {self.phase!r} (expected 'must' or 'should')")
        if self.repeats < 1:
            raise ValueError("repeats must be >= 1")
        if self.budget_tokens is not None and self.budget_tokens <= 0:
            raise ValueError("budget_tokens must be >= 1")

    def resolved_repeat_ids(self) -> list[int]:
        if self.repeat_ids is not None:
            return [int(r) for r in self.repeat_ids]
        return list(range(self.repeats))


@dataclass
class GuardrailsConfig:
    """Automatic circuit-breaker and budget settings (Proposal 5.7)."""

    total_budget_yuan: float = 350.0
    phase_budget_yuan: dict[str, float] = field(default_factory=dict)
    format_error_window: int = 200
    format_error_rate_limit: float = 0.02
    input_token_p999: dict[str, int] = field(default_factory=dict)
    input_token_multiplier: float = 1.5
    http_429_rate_limit: float | None = None
    http_429_min_attempts: int = 50


@dataclass
class RunnerConfig:
    """Top-level configuration for ``run_experiment``."""

    jobs: list[JobSpec]
    output_dir: Path = Path("logs/run_s100")
    batch_size: int = 20
    workers: int = 4
    retry_infra: bool = True
    guardrails: GuardrailsConfig = field(default_factory=GuardrailsConfig)
    notify_webhook: str | None = None

    def __post_init__(self) -> None:
        self.output_dir = Path(self.output_dir)
        if self.batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if self.workers < 1:
            raise ValueError("workers must be >= 1")


@dataclass
class TaskItem:
    """Concrete single-episode unit scheduled by the runner."""

    phase: str
    config_id: str
    episode_config: EpisodeConfig
    task_id: str
    split: str
    gamefile: Path
    run_key: str


@dataclass
class Batch:
    """Contiguous slice of items for one job inside a phase."""

    phase: str
    config_id: str
    batch_index: int
    items: list[TaskItem]


@dataclass
class ResumeState:
    """State reconstructed from ``summary.jsonl`` and filesystem cleanup."""

    completed_keys: set[str]
    excluded_task_ids: set[str]
    prior_actual_cost_yuan: float
    prior_phase_actual_cost_yuan: dict[str, float]
    cleaned_tmp_files: int
    cleaned_partial_logs: int
    prior_unknown_cost_calls: int = 0
    prior_request_attempts: int = 0
    prior_http_429_count: int = 0
    prior_http_429_unknown: bool = False
    prior_http_429_unknown_calls: int = 0


@dataclass
class RunnerReport:
    """Final execution counts, costs, and pause states."""

    completed: int
    skipped_completed: int
    skipped_excluded: int
    infra_failures: int
    content_filtered: int
    cleaned_tmp_files: int
    cleaned_partial_logs: int
    total_actual_cost_yuan: float
    total_nominal_cost_yuan: float
    global_pause_reason: str | None
    paused_configs: dict[str, str]
    paused_phases: dict[str, str]
    unknown_cost_calls: int = 0
    total_request_attempts: int = 0
    total_http_429_count: int = 0
    http_429_unknown: bool = False
    http_429_unknown_calls: int = 0
    http_429_rate: float | None = None


def load_runner_config(path: str | Path) -> RunnerConfig:
    """Load and validate a YAML runner config file."""
    cfg_path = Path(path)
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Runner config must be a YAML mapping: {cfg_path}")

    raw_jobs = raw.get("jobs")
    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise ValueError(f"Runner config 'jobs' must be a non-empty list: {cfg_path}")

    jobs: list[JobSpec] = []
    for idx, entry in enumerate(raw_jobs):
        if not isinstance(entry, dict):
            raise ValueError(f"jobs[{idx}] must be a mapping")
        for req_key in ("config_id", "group", "task_file"):
            if not entry.get(req_key):
                raise ValueError(f"jobs[{idx}] missing required field {req_key!r}")
        repeat_ids = entry.get("repeat_ids")
        if repeat_ids is not None:
            repeat_ids = [int(x) for x in repeat_ids]
        raw_budget = entry.get("budget_tokens")
        budget_tokens = int(raw_budget) if raw_budget is not None else None
        jobs.append(
            JobSpec(
                config_id=str(entry["config_id"]),
                group=str(entry["group"]),
                task_file=str(entry["task_file"]),
                phase=str(entry.get("phase", "must")),
                split=str(entry.get("split", "train")),
                repeats=int(entry.get("repeats", 1)),
                repeat_ids=repeat_ids,
                k=int(entry.get("k", 1)),
                thought=bool(entry.get("thought", True)),
                max_steps=int(entry.get("max_steps", DEFAULT_MAX_STEPS)),
                budget_tokens=budget_tokens,
                enabled_rules=entry.get("enabled_rules"),
            )
        )

    raw_gr = raw.get("guardrails") or {}
    if not isinstance(raw_gr, dict):
        raise ValueError("Runner config 'guardrails' must be a mapping")
    guardrails = GuardrailsConfig(
        total_budget_yuan=float(raw_gr.get("total_budget_yuan", 350.0)),
        phase_budget_yuan={
            str(k): float(v) for k, v in (raw_gr.get("phase_budget_yuan") or {}).items()
        },
        format_error_window=int(raw_gr.get("format_error_window", 200)),
        format_error_rate_limit=float(raw_gr.get("format_error_rate_limit", 0.02)),
        input_token_p999={
            str(k): int(v) for k, v in (raw_gr.get("input_token_p999") or {}).items()
        },
        input_token_multiplier=float(raw_gr.get("input_token_multiplier", 1.5)),
        http_429_rate_limit=(
            float(raw_gr["http_429_rate_limit"])
            if raw_gr.get("http_429_rate_limit") is not None
            else None
        ),
        http_429_min_attempts=int(raw_gr.get("http_429_min_attempts", 50)),
    )
    if guardrails.http_429_rate_limit is not None and guardrails.http_429_rate_limit <= 0:
        raise ValueError("guardrails.http_429_rate_limit must be > 0")
    if guardrails.http_429_min_attempts < 1:
        raise ValueError("guardrails.http_429_min_attempts must be >= 1")

    return RunnerConfig(
        jobs=jobs,
        output_dir=Path(raw.get("output_dir", "logs/run_s100")),
        batch_size=int(raw.get("batch_size", 20)),
        workers=int(raw.get("workers", 4)),
        retry_infra=bool(raw.get("retry_infra", True)),
        guardrails=guardrails,
        notify_webhook=raw.get("notify_webhook"),
    )


def prepare_resume_state(
    output_dir: Path,
    *,
    retry_infra: bool = True,
) -> ResumeState:
    """Read ``summary.jsonl`` and purge unconfirmed logs and ``.tmp`` leftovers."""
    root = Path(output_dir)
    if not root.exists():
        return ResumeState(
            completed_keys=set(),
            excluded_task_ids=set(),
            prior_actual_cost_yuan=0.0,
            prior_phase_actual_cost_yuan={},
            cleaned_tmp_files=0,
            cleaned_partial_logs=0,
        )

    summary_file = root / "summary.jsonl"
    excluded_file = root / "excluded_tasks.jsonl"
    latest_by_key: dict[str, dict[str, Any]] = {}
    prior_actual_cost = 0.0
    prior_unknown_cost_calls = 0
    prior_request_attempts = 0
    prior_http_429_count = 0
    prior_http_429_unknown = False
    prior_http_429_unknown_calls = 0
    prior_phase_cost: dict[str, float] = {}

    if summary_file.is_file():
        with summary_file.open("r", encoding="utf-8") as f:
            for lineno, raw_line in enumerate(f, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError as exc:
                    print(
                        f"[runner resume] skipping corrupt line {lineno} in {summary_file}: {exc}",
                        file=sys.stderr,
                    )
                    continue
                actual = float(rec.get("cost_yuan_actual", 0.0) or 0.0)
                prior_actual_cost += actual
                unknown = rec.get("unknown_cost_calls")
                if type(unknown) is int and unknown >= 0:
                    prior_unknown_cost_calls += unknown

                att = rec.get("request_attempts")
                if type(att) is int and att >= 0:
                    prior_request_attempts += att
                c429 = rec.get("http_429_count")
                if type(c429) is int and c429 >= 0:
                    prior_http_429_count += c429
                    if rec.get("http_429_unknown") is True:
                        prior_http_429_unknown = True
                        unk429 = rec.get("http_429_unknown_calls")
                        prior_http_429_unknown_calls += (
                            unk429 if (type(unk429) is int and unk429 > 0) else 1
                        )
                else:
                    all_zero_or_cached = (
                        type(att) is int
                        and att == 0
                        and rec.get("api_calls", 0) == 0
                        and rec.get("failed_calls", 0) == 0
                    )
                    if not all_zero_or_cached:
                        prior_http_429_unknown = True
                        prior_http_429_unknown_calls += 1
                phase = rec.get("phase")
                if isinstance(phase, str) and phase:
                    prior_phase_cost[phase] = prior_phase_cost.get(phase, 0.0) + actual
                run_key = rec.get("run_key")
                if isinstance(run_key, str) and run_key:
                    latest_by_key[run_key] = rec

    completed_keys: set[str] = set()
    excluded_task_ids: set[str] = set()
    valid_log_paths: set[Path] = set()

    if excluded_file.is_file():
        with excluded_file.open("r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                tid = rec.get("task_id")
                if isinstance(tid, str) and tid:
                    excluded_task_ids.add(tid)

    for run_key, rec in latest_by_key.items():
        status = rec.get("status", "completed")
        if status == "completed":
            completed_keys.add(run_key)
            cfg_id = rec.get("config_id")
            task_id = rec.get("task_id")
            if isinstance(cfg_id, str) and isinstance(task_id, str):
                rep_id = int(rec.get("repeat_id", 0))
                expected = episode_log_path(root, cfg_id, task_id, rep_id).resolve()
                valid_log_paths.add(expected)
        elif status == "content_filter":
            completed_keys.add(run_key)
            task_id = rec.get("task_id")
            if isinstance(task_id, str) and task_id:
                excluded_task_ids.add(task_id)
        elif status == "infra_failure" and not retry_infra:
            completed_keys.add(run_key)

    cleaned_tmp = 0
    cleaned_partial = 0

    for p in root.glob("*.tmp"):
        if p.is_file():
            p.unlink()
            cleaned_tmp += 1

    for child in root.iterdir():
        if not child.is_dir():
            continue
        for p in child.rglob("*"):
            if not p.is_file():
                continue
            if p.suffix == ".tmp" or p.name.endswith(".jsonl.tmp"):
                p.unlink()
                cleaned_tmp += 1
            elif p.suffix == ".jsonl" and p.resolve() not in valid_log_paths:
                p.unlink()
                cleaned_partial += 1

    return ResumeState(
        completed_keys=completed_keys,
        excluded_task_ids=excluded_task_ids,
        prior_actual_cost_yuan=prior_actual_cost,
        prior_unknown_cost_calls=prior_unknown_cost_calls,
        prior_request_attempts=prior_request_attempts,
        prior_http_429_count=prior_http_429_count,
        prior_http_429_unknown=prior_http_429_unknown,
        prior_http_429_unknown_calls=prior_http_429_unknown_calls,
        prior_phase_actual_cost_yuan=prior_phase_cost,
        cleaned_tmp_files=cleaned_tmp,
        cleaned_partial_logs=cleaned_partial,
    )


def build_interleaved_schedule(
    jobs: Sequence[JobSpec],
    data_dir: str | Path,
    *,
    batch_size: int = 20,
    completed_keys: set[str] | None = None,
) -> tuple[list[Batch], int]:
    """Build round-robin batches per phase, running all ``must`` batches before ``should``."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")

    done_keys = completed_keys or set()
    skipped_completed = 0
    task_cache: dict[tuple[str, str], list[tuple[Path, dict[str, str]]]] = {}
    batches: list[Batch] = []

    for phase in ("must", "should"):
        phase_jobs = [j for j in jobs if j.phase == phase]
        per_job_chunks: list[tuple[str, list[list[TaskItem]]]] = []

        for job in phase_jobs:
            cache_k = (job.task_file, job.split)
            if cache_k not in task_cache:
                gamefiles = load_task_list(job.task_file, data_dir, split=job.split)
                task_cache[cache_k] = [
                    (gf, parse_game_metadata(gf, data_dir=data_dir)) for gf in gamefiles
                ]

            pending: list[TaskItem] = []
            for rep_id in job.resolved_repeat_ids():
                for gf, meta in task_cache[cache_k]:
                    run_key = f"{job.config_id}:{meta['task_id']}:r{rep_id}"
                    if run_key in done_keys:
                        skipped_completed += 1
                        continue
                    ep_cfg = EpisodeConfig(
                        group=job.group,
                        config_id=job.config_id,
                        k=job.k,
                        thought=job.thought,
                        max_steps=job.max_steps,
                        budget_tokens=job.budget_tokens,
                        repeat_id=rep_id,
                        enabled_rules=job.enabled_rules,
                    )
                    pending.append(
                        TaskItem(
                            phase=phase,
                            config_id=job.config_id,
                            episode_config=ep_cfg,
                            task_id=meta["task_id"],
                            split=meta["split"],
                            gamefile=gf,
                            run_key=run_key,
                        )
                    )

            chunks = [
                pending[i : i + batch_size] for i in range(0, len(pending), batch_size)
            ]
            per_job_chunks.append((job.config_id, chunks))

        max_chunks = max((len(chunks) for _, chunks in per_job_chunks), default=0)
        for batch_idx in range(max_chunks):
            for cfg_id, chunks in per_job_chunks:
                if batch_idx < len(chunks):
                    batches.append(
                        Batch(
                            phase=phase,
                            config_id=cfg_id,
                            batch_index=batch_idx,
                            items=chunks[batch_idx],
                        )
                    )

    return batches, skipped_completed


class _LockedEnvProxy:
    """Serializes TextWorld parser/state calls across worker threads."""

    def __init__(self, env: Any, lock: threading.Lock) -> None:
        self._env = env
        self._lock = lock

    def reset_task(self, gamefile: str | Path) -> dict[str, Any]:
        with self._lock:
            return self._env.reset_task(gamefile)

    def step(self, raw_command: str) -> dict[str, Any]:
        with self._lock:
            return self._env.step(raw_command)

    def close(self) -> None:
        with self._lock:
            self._env.close()

    def __enter__(self) -> _LockedEnvProxy:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._env, name)


class _EpisodeCallLedgerClient:
    """Per-episode proxy capturing all ``llm.chat`` calls/errors without sharing state."""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm
        self.calls: list[dict[str, Any]] = []

    def chat(self, *args: Any, **kwargs: Any) -> Any:
        try:
            res = self._llm.chat(*args, **kwargs)
        except Exception as exc:
            log = getattr(exc, "log", None)
            if isinstance(log, dict):
                self.calls.append(dict(log))
            raise
        log = getattr(res, "log", None)
        if isinstance(log, dict):
            self.calls.append(dict(log))
        return res

    def completed_steps_before_failure(self) -> int:
        def _is_failed(call: dict[str, Any]) -> bool:
            return bool(
                call.get("error_category")
                or call.get("failed")
                or call.get("cached") is None
            )

        last = self.calls[-1] if self.calls else None
        fail_step = last.get("step") if last is not None and _is_failed(last) else None
        steps: set[int] = set()
        for call in self.calls:
            if _is_failed(call):
                continue
            step = call.get("step")
            if isinstance(step, int) and not isinstance(step, bool) and step > 0:
                if isinstance(fail_step, int) and not isinstance(fail_step, bool):
                    if step < fail_step:
                        steps.add(step)
                else:
                    steps.add(step)
        return len(steps)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._llm, name)


class GuardrailMonitor:
    """Thread-safe monitor enforcing API error handling and Proposal 5.7 pause rules."""

    def __init__(
        self,
        guardrails: GuardrailsConfig,
        output_dir: Path,
        io_lock: threading.Lock,
        *,
        excluded_tasks: set[str] | None = None,
        prior_actual_cost: float = 0.0,
        prior_unknown_cost_calls: int = 0,
        prior_request_attempts: int = 0,
        prior_http_429_count: int = 0,
        prior_http_429_unknown: bool = False,
        prior_http_429_unknown_calls: int = 0,
        prior_phase_actual_cost: dict[str, float] | None = None,
        notify_webhook: str | None = None,
    ) -> None:
        self.guardrails = guardrails
        self.pause_events_path = output_dir / "pause_events.jsonl"
        self.io_lock = io_lock
        self.notify_webhook = notify_webhook

        self._lock = threading.Lock()
        self.global_stop = threading.Event()
        self.global_pause_reason: str | None = None
        self.paused_configs: dict[str, str] = {}
        self.paused_phases: dict[str, str] = {}
        self.excluded_tasks: set[str] = set(excluded_tasks or ())

        self.total_actual_cost_yuan = float(prior_actual_cost)
        self.total_nominal_cost_yuan = 0.0
        self.unknown_cost_calls = prior_unknown_cost_calls
        self.total_request_attempts = int(prior_request_attempts)
        self.total_http_429_count = int(prior_http_429_count)
        self.http_429_unknown = bool(prior_http_429_unknown)
        self.http_429_unknown_calls = int(prior_http_429_unknown_calls)
        self.phase_actual_cost_yuan: dict[str, float] = dict(
            prior_phase_actual_cost or {}
        )
        self._recent_calls: dict[str, deque[bool]] = {}

    def _emit_pause(self, scope: str, target: str, reason: str) -> None:
        event = {
            "timestamp": time.time(),
            "scope": scope,
            "target": target,
            "reason": reason,
        }
        with self.io_lock:
            append_jsonl_line(event, self.pause_events_path)
        print(
            f"[RUNNER PAUSE] scope={scope} target={target} reason={reason}",
            file=sys.stderr,
        )
        if self.notify_webhook:
            self._post_webhook(event)

    def _post_webhook(self, payload: dict[str, Any]) -> None:
        assert self.notify_webhook is not None
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.notify_webhook,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5.0):
                pass
        except (OSError, urllib.error.URLError) as exc:
            print(f"[runner notify] webhook failed: {exc}", file=sys.stderr)

    def pause_global(self, reason: str) -> None:
        emit = False
        with self._lock:
            if self.global_pause_reason is None:
                self.global_pause_reason = reason
                self.global_stop.set()
                emit = True
        if emit:
            self._emit_pause("global", "all", reason)

    def pause_phase(self, phase: str, reason: str) -> None:
        emit = False
        with self._lock:
            if phase not in self.paused_phases:
                self.paused_phases[phase] = reason
                emit = True
        if emit:
            self._emit_pause("phase", phase, reason)

    def pause_config(self, config_id: str, reason: str) -> None:
        emit = False
        with self._lock:
            if config_id not in self.paused_configs:
                self.paused_configs[config_id] = reason
                emit = True
        if emit:
            self._emit_pause("config", config_id, reason)

    def http_429_rate(self) -> float | None:
        if self.total_request_attempts <= 0 or self.http_429_unknown:
            return None
        return self.total_http_429_count / self.total_request_attempts

    def _check_http_429_limit_locked(self) -> str | None:
        limit = self.guardrails.http_429_rate_limit
        if limit is None or self.http_429_unknown:
            return None
        if self.total_request_attempts < self.guardrails.http_429_min_attempts:
            return None
        rate = self.total_http_429_count / self.total_request_attempts
        if rate >= limit:
            return (
                f"http_429_rate_exceeded: {self.total_http_429_count}/{self.total_request_attempts} "
                f"({rate:.4f}) >= {limit:.4f} "
                f"(min_attempts={self.guardrails.http_429_min_attempts}, "
                f"actual_cost={self.total_actual_cost_yuan:.5f} RMB)"
            )
        return None

    def check_initial_budgets(self, phases: Sequence[str]) -> None:
        total_cap = self.guardrails.total_budget_yuan
        if total_cap is not None and self.total_actual_cost_yuan >= total_cap:
            self.pause_global(
                f"total_budget_exceeded: {self.total_actual_cost_yuan:.4f} >= {total_cap:.4f}"
            )
            return
        with self._lock:
            trigger_429 = self._check_http_429_limit_locked()
        if trigger_429 is not None:
            self.pause_global(trigger_429)
            return
        for phase in phases:
            cap = self.guardrails.phase_budget_yuan.get(phase)
            spent = self.phase_actual_cost_yuan.get(phase, 0.0)
            if cap is not None and spent >= cap:
                self.pause_phase(phase, f"phase_budget_exceeded: {spent:.4f} >= {cap:.4f}")

    def should_skip(self, item: TaskItem) -> str | None:
        with self._lock:
            if self.global_pause_reason is not None:
                return "global_pause"
            if item.phase in self.paused_phases:
                return "phase_pause"
            if item.config_id in self.paused_configs:
                return "config_pause"
            if item.task_id in self.excluded_tasks:
                return "excluded_content_filter"
            return None

    def record_episode_success(self, item: TaskItem, result: EpisodeResult) -> None:
        trigger_global: str | None = None
        trigger_phase: str | None = None
        trigger_config: str | None = None

        with self._lock:
            window_size = self.guardrails.format_error_window
            if window_size > 0 and item.config_id not in self._recent_calls:
                self._recent_calls[item.config_id] = deque(maxlen=window_size)
            win = self._recent_calls.get(item.config_id)

            for row in result.rows:
                calls = row.get("llm_calls") or []
                n_parse_err = len(row.get("parse_errors") or [])

                for idx, call in enumerate(calls):
                    # Guardrail 1: thinking content / reasoning tokens in non-thinking run.
                    if (
                        call.get("has_reasoning_content")
                        or int(call.get("reasoning_tokens") or 0) > 0
                    ):
                        trigger_global = (
                            f"thinking_detected in {item.run_key} step={row.get('step')}"
                        )

                    # Guardrail 2: sliding window format-parse / length-truncation rate.
                    if win is not None and window_size > 0:
                        bad = (idx < n_parse_err) or (call.get("finish_reason") == "length")
                        win.append(bad)
                        if len(win) >= window_size:
                            rate = sum(win) / len(win)
                            if rate > self.guardrails.format_error_rate_limit:
                                trigger_config = (
                                    f"format_or_length_rate_exceeded: "
                                    f"{sum(win)}/{len(win)} ({rate:.3f}) > "
                                    f"{self.guardrails.format_error_rate_limit:.3f}"
                                )

                    # Guardrail 3: input token spike vs p99.9 threshold.
                    purpose = call.get("purpose")
                    p999 = self.guardrails.input_token_p999.get(str(purpose))
                    if p999 is not None:
                        in_tok = int(call.get("input_tokens") or 0)
                        limit = float(p999) * self.guardrails.input_token_multiplier
                        if in_tok > limit:
                            trigger_config = (
                                f"input_token_spike: purpose={purpose} "
                                f"{in_tok} > {limit:.1f}"
                            )

            # Guardrail 4: phase and total hard budget caps.
            actual = float(result.summary.get("cost_yuan_actual", 0.0) or 0.0)
            nominal = float(result.summary.get("cost_yuan_nominal", 0.0) or 0.0)
            self.unknown_cost_calls += int(result.summary.get("unknown_cost_calls") or 0)
            self.total_actual_cost_yuan += actual
            self.total_nominal_cost_yuan += nominal
            self.phase_actual_cost_yuan[item.phase] = (
                self.phase_actual_cost_yuan.get(item.phase, 0.0) + actual
            )

            total_cap = self.guardrails.total_budget_yuan
            if total_cap is not None and self.total_actual_cost_yuan >= total_cap:
                trigger_global = (
                    f"total_budget_exceeded: "
                    f"{self.total_actual_cost_yuan:.4f} >= {total_cap:.4f}"
                )

            phase_cap = self.guardrails.phase_budget_yuan.get(item.phase)
            phase_spent = self.phase_actual_cost_yuan[item.phase]
            if phase_cap is not None and phase_spent >= phase_cap:
                trigger_phase = (
                    f"phase_budget_exceeded: {phase_spent:.4f} >= {phase_cap:.4f}"
                )

            if "http_429_count" in result.summary and "request_attempts" in result.summary:
                self.total_request_attempts += int(result.summary.get("request_attempts") or 0)
                self.total_http_429_count += int(result.summary.get("http_429_count") or 0)
                if result.summary.get("http_429_unknown") is True:
                    self.http_429_unknown = True
                self.http_429_unknown_calls += int(
                    result.summary.get("http_429_unknown_calls") or 0
                )
            else:
                row_calls = [
                    c for row in result.rows for c in (row.get("llm_calls") or ())
                ]
                ep_429 = summarize_call_logs(row_calls)
                self.total_request_attempts += ep_429["request_attempts"]
                self.total_http_429_count += ep_429["http_429_count"]
                if ep_429["http_429_unknown"]:
                    self.http_429_unknown = True
                self.http_429_unknown_calls += ep_429["http_429_unknown_calls"]

            trigger_429 = self._check_http_429_limit_locked()
            if trigger_global is None and trigger_429 is not None:
                trigger_global = trigger_429

        if trigger_global is not None:
            self.pause_global(trigger_global)
        if trigger_phase is not None:
            self.pause_phase(item.phase, trigger_phase)
        if trigger_config is not None:
            self.pause_config(item.config_id, trigger_config)

    def check_pre_call_input_tokens(
        self,
        item: TaskItem,
        purpose: str,
        estimated_tokens: int,
    ) -> None:
        """Fail fast before an API call if estimated prompt tokens exceed ``p99.9 * multiplier``."""
        p999 = self.guardrails.input_token_p999.get(purpose)
        if p999 is not None:
            limit = float(p999) * self.guardrails.input_token_multiplier
            if estimated_tokens > limit:
                raise InputTokenSpikeError(purpose, estimated_tokens, limit)

    def record_exception(
        self,
        item: TaskItem,
        exc: Exception,
        tb_str: str,
        *,
        ledger: _EpisodeCallLedgerClient | None = None,
    ) -> dict[str, Any]:
        if isinstance(exc, ThinkingDetected):
            self.pause_global(f"thinking_detected: {exc}")
            status = "paused_fatal"
        elif isinstance(exc, ModelMismatch):
            self.pause_global(f"model_mismatch: {exc}")
            status = "paused_fatal"
        elif isinstance(exc, AccountError):
            self.pause_global(f"account_error: {exc}")
            status = "paused_fatal"
        elif isinstance(exc, RequestError):
            self.pause_global(f"request_error: {exc}")
            status = "paused_fatal"
        elif isinstance(exc, InputTokenSpikeError):
            self.pause_config(item.config_id, str(exc))
            status = "paused_config"
        elif isinstance(exc, ContentFilterError):
            with self._lock:
                self.excluded_tasks.add(item.task_id)
            status = "content_filter"
        elif isinstance(exc, InfraFailure):
            status = "infra_failure"
        else:
            status = "infra_failure"

        acc = summarize_call_logs(ledger.calls if ledger is not None else ())
        trigger_global: str | None = None
        trigger_phase: str | None = None
        with self._lock:
            self.total_actual_cost_yuan += acc["cost_yuan_actual"]
            self.total_nominal_cost_yuan += acc["cost_yuan_nominal"]
            self.unknown_cost_calls += acc["unknown_cost_calls"]
            self.phase_actual_cost_yuan[item.phase] = (
                self.phase_actual_cost_yuan.get(item.phase, 0.0) + acc["cost_yuan_actual"]
            )
            self.total_request_attempts += acc["request_attempts"]
            self.total_http_429_count += acc["http_429_count"]
            if acc["http_429_unknown"]:
                self.http_429_unknown = True
            self.http_429_unknown_calls += acc["http_429_unknown_calls"]
            total_cap = self.guardrails.total_budget_yuan
            if total_cap is not None and self.total_actual_cost_yuan >= total_cap:
                trigger_global = (
                    f"total_budget_exceeded: "
                    f"{self.total_actual_cost_yuan:.4f} >= {total_cap:.4f}"
                )
            trigger_429 = self._check_http_429_limit_locked()
            if trigger_global is None and trigger_429 is not None:
                trigger_global = trigger_429
            phase_cap = self.guardrails.phase_budget_yuan.get(item.phase)
            phase_spent = self.phase_actual_cost_yuan[item.phase]
            if phase_cap is not None and phase_spent >= phase_cap:
                trigger_phase = (
                    f"phase_budget_exceeded: {phase_spent:.4f} >= {phase_cap:.4f}"
                )

        if trigger_global is not None:
            self.pause_global(trigger_global)
        if trigger_phase is not None:
            self.pause_phase(item.phase, trigger_phase)

        steps_before = ledger.completed_steps_before_failure() if ledger is not None else 0
        return {
            "status": status,
            "phase": item.phase,
            "run_key": item.run_key,
            "config_id": item.config_id,
            "group": item.episode_config.group,
            "split": item.split,
            "task_id": item.task_id,
            "repeat_id": item.episode_config.repeat_id,
            "gamefile": item.gamefile.as_posix(),
            "won": False,
            "steps": steps_before,
            "llm_calls": acc["llm_calls"],
            "api_calls": acc["api_calls"],
            "cache_hits": acc["cache_hits"],
            "failed_calls": acc["failed_calls"],
            "request_attempts": acc["request_attempts"],
            "http_429_count": acc["http_429_count"],
            "http_429_unknown": acc["http_429_unknown"],
            "http_429_unknown_calls": acc["http_429_unknown_calls"],
            "http_429_rate": acc["http_429_rate"],
            "prompt_tokens": acc["prompt_tokens"],
            "completion_tokens": acc["completion_tokens"],
            "total_tokens": acc["total_tokens"],
            "cost_yuan_nominal": acc["cost_yuan_nominal"],
            "cost_yuan_actual": acc["cost_yuan_actual"],
            "cost_unknown": acc["cost_unknown"],
            "unknown_cost_calls": acc["unknown_cost_calls"],
            "error_type": type(exc).__name__,
            "error": str(exc),
            "traceback": tb_str,
            "timestamp": time.time(),
        }


def _file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _git_commit() -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3.0,
        )
        return out.strip() or None
    except Exception:
        return None


def _pkg_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _serialize_runner_config(config: RunnerConfig) -> dict[str, Any]:
    raw = asdict(config)
    raw["output_dir"] = config.output_dir.as_posix()
    return raw


def write_run_metadata(
    output_dir: Path,
    config: RunnerConfig,
    llm: LLMClient,
    *,
    started_at: float,
    finished_at: float | None = None,
    report: RunnerReport | None = None,
    tokenizer_info: dict[str, Any] | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> None:
    """Atomically write ``run_meta.json`` in ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    task_hashes: dict[str, str | None] = {}
    for job in config.jobs:
        if job.task_file not in task_hashes:
            task_hashes[job.task_file] = _file_sha256(Path(job.task_file))

    llm_meta = llm.run_metadata() if hasattr(llm, "run_metadata") else {}
    meta: dict[str, Any] = {
        "started_at": started_at,
        "finished_at": finished_at,
        "git_commit": _git_commit(),
        "python": sys.version.split()[0],
        "packages": {
            "alfworld": _pkg_version("alfworld"),
            "textworld": _pkg_version("textworld"),
            "fast-downward-textworld": _pkg_version("fast-downward-textworld"),
        },
        "data_sha256_file_sha256": _file_sha256(Path("configs/tasks/data_sha256.txt")),
        "task_files_sha256": task_hashes,
        "llm_metadata": llm_meta,
        "config": _serialize_runner_config(config),
    }
    if tokenizer_info is not None:
        meta["tokenizer"] = tokenizer_info
    if report is not None:
        meta["report"] = asdict(report)
    if extra_metadata:
        for k, v in extra_metadata.items():
            if k not in meta:
                meta[k] = v

    target = output_dir / "run_meta.json"
    tmp_path = target.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, target)


def run_experiment(
    config: RunnerConfig,
    llm: LLMClient,
    *,
    data_dir: str | Path,
    env_factory: Callable[[], Any] = AlfworldSlotEnv,
    episode_runner: Callable[..., EpisodeResult] = run_episode,
    token_counter: Callable[[str], int] | None = None,
    install_signal_handlers: bool = False,
    extra_metadata: dict[str, Any] | None = None,
) -> RunnerReport:
    """Run scheduled must/should batches concurrently with resume and guardrails."""
    started_at = time.time()
    output_dir = config.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    resume = prepare_resume_state(output_dir, retry_infra=config.retry_infra)
    batches, skipped_completed = build_interleaved_schedule(
        config.jobs,
        data_dir,
        batch_size=config.batch_size,
        completed_keys=resume.completed_keys,
    )

    io_lock = threading.Lock()
    stats_lock = threading.Lock()
    env_lock = threading.Lock()
    summary_path = output_dir / "summary.jsonl"
    excluded_path = output_dir / "excluded_tasks.jsonl"

    monitor = GuardrailMonitor(
        config.guardrails,
        output_dir,
        io_lock,
        excluded_tasks=resume.excluded_task_ids,
        prior_actual_cost=resume.prior_actual_cost_yuan,
        prior_unknown_cost_calls=resume.prior_unknown_cost_calls,
        prior_request_attempts=resume.prior_request_attempts,
        prior_http_429_count=resume.prior_http_429_count,
        prior_http_429_unknown=resume.prior_http_429_unknown,
        prior_http_429_unknown_calls=resume.prior_http_429_unknown_calls,
        prior_phase_actual_cost=resume.prior_phase_actual_cost_yuan,
        notify_webhook=config.notify_webhook,
    )

    tokenizer_info = (
        token_counter.info() if isinstance(token_counter, TokenCounter) else None
    )
    write_run_metadata(
        output_dir,
        config,
        llm,
        started_at=started_at,
        tokenizer_info=tokenizer_info,
        extra_metadata=extra_metadata,
    )
    monitor.check_initial_budgets(tuple({j.phase for j in config.jobs}))

    prev_sigint: Any = None
    prev_sigterm: Any = None
    signals_installed = False
    if install_signal_handlers and threading.current_thread() is threading.main_thread():
        def _handle_sig(signum: int, _frame: Any) -> None:
            sig_name = signal.Signals(signum).name
            monitor.pause_global(f"interrupted_by_signal: {sig_name}")

        prev_sigint = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, _handle_sig)
        if hasattr(signal, "SIGTERM"):
            prev_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGTERM, _handle_sig)
        signals_installed = True

    counters = {
        "completed": 0,
        "skipped_excluded": 0,
        "infra_failures": 0,
        "content_filtered": 0,
    }

    created_envs: list[_LockedEnvProxy] = []
    slot_queue: queue.Queue[_LockedEnvProxy] = queue.Queue()

    try:
        for _ in range(config.workers):
            proxy = _LockedEnvProxy(env_factory(), env_lock)
            created_envs.append(proxy)
            slot_queue.put(proxy)

        def _execute_item(item: TaskItem) -> tuple[str, bool]:
            skip_reason = monitor.should_skip(item)
            if skip_reason is not None:
                if skip_reason == "excluded_content_filter":
                    with stats_lock:
                        counters["skipped_excluded"] += 1
                return skip_reason, False

            slot = slot_queue.get()
            episode_llm = _EpisodeCallLedgerClient(llm)
            try:
                if episode_runner is run_episode:
                    res = episode_runner(
                        slot,
                        episode_llm,
                        item.gamefile,
                        item.episode_config,
                        data_dir=data_dir,
                        token_counter=token_counter,
                        before_llm_call=lambda purpose, est: monitor.check_pre_call_input_tokens(
                            item, purpose, est
                        ),
                    )
                else:
                    res = episode_runner(
                        slot,
                        episode_llm,
                        item.gamefile,
                        item.episode_config,
                        data_dir=data_dir,
                    )
            except Exception as exc:  # noqa: BLE001
                rec = monitor.record_exception(
                    item, exc, traceback.format_exc(), ledger=episode_llm
                )
                if rec["status"] == "content_filter":
                    with io_lock:
                        append_jsonl_line(rec, summary_path)
                        append_jsonl_line(
                            {
                                "task_id": item.task_id,
                                "run_key": item.run_key,
                                "config_id": item.config_id,
                                "error": rec["error"],
                                "timestamp": rec["timestamp"],
                            },
                            excluded_path,
                        )
                    with stats_lock:
                        counters["content_filtered"] += 1
                elif rec["status"] == "infra_failure":
                    with io_lock:
                        append_jsonl_line(rec, summary_path)
                    with stats_lock:
                        counters["infra_failures"] += 1
                elif rec["status"] in ("paused_fatal", "paused_config") and episode_llm.calls:
                    with io_lock:
                        append_jsonl_line(rec, summary_path)
                return str(rec["status"]), False
            finally:
                slot_queue.put(slot)

            log_file = episode_log_path(
                output_dir,
                item.config_id,
                item.task_id,
                item.episode_config.repeat_id,
            )
            write_jsonl_atomic(res.rows, log_file)
            summary_rec = {
                **res.summary,
                "status": "completed",
                "phase": item.phase,
                "log_path": log_file.as_posix(),
            }
            with io_lock:
                append_jsonl_line(summary_rec, summary_path)
            monitor.record_episode_success(item, res)
            with stats_lock:
                counters["completed"] += 1
            return "completed", bool(res.summary.get("won"))

        with ThreadPoolExecutor(max_workers=config.workers) as pool:
            for batch in batches:
                if monitor.global_stop.is_set():
                    break
                # Peek pause status via representative item flags before dispatching batch.
                sample_item = batch.items[0]
                if monitor.should_skip(sample_item) in (
                    "global_pause",
                    "phase_pause",
                    "config_pause",
                ):
                    continue

                futures: list[Future[tuple[str, bool]]] = []
                for item in batch.items:
                    skip_reason = monitor.should_skip(item)
                    if skip_reason == "excluded_content_filter":
                        with stats_lock:
                            counters["skipped_excluded"] += 1
                        continue
                    if skip_reason in ("global_pause", "phase_pause", "config_pause"):
                        break
                    futures.append(pool.submit(_execute_item, item))

                batch_done = 0
                batch_won = 0
                batch_failed = 0
                for fut in as_completed(futures):
                    status, won = fut.result()
                    if status == "completed":
                        batch_done += 1
                        if won:
                            batch_won += 1
                    elif status in ("infra_failure", "content_filter"):
                        batch_failed += 1

                print(
                    f"[batch] phase={batch.phase} config={batch.config_id} "
                    f"idx={batch.batch_index} done={batch_done} won={batch_won} "
                    f"failed={batch_failed} | total_actual={monitor.total_actual_cost_yuan:.5f} "
                    f"nom={monitor.total_nominal_cost_yuan:.5f} RMB"
                )
    finally:
        for proxy in created_envs:
            try:
                proxy.close()
            except Exception as exc:  # noqa: BLE001
                print(f"[runner close] env close warning: {exc}", file=sys.stderr)
        if signals_installed:
            signal.signal(signal.SIGINT, prev_sigint)
            if hasattr(signal, "SIGTERM") and prev_sigterm is not None:
                signal.signal(signal.SIGTERM, prev_sigterm)

    report = RunnerReport(
        completed=counters["completed"],
        skipped_completed=skipped_completed,
        skipped_excluded=counters["skipped_excluded"],
        infra_failures=counters["infra_failures"],
        content_filtered=counters["content_filtered"],
        cleaned_tmp_files=resume.cleaned_tmp_files,
        cleaned_partial_logs=resume.cleaned_partial_logs,
        total_actual_cost_yuan=monitor.total_actual_cost_yuan,
        total_nominal_cost_yuan=monitor.total_nominal_cost_yuan,
        global_pause_reason=monitor.global_pause_reason,
        paused_configs=dict(monitor.paused_configs),
        paused_phases=dict(monitor.paused_phases),
        unknown_cost_calls=monitor.unknown_cost_calls,
        total_request_attempts=monitor.total_request_attempts,
        total_http_429_count=monitor.total_http_429_count,
        http_429_unknown=monitor.http_429_unknown,
        http_429_unknown_calls=monitor.http_429_unknown_calls,
        http_429_rate=monitor.http_429_rate(),
    )
    write_run_metadata(
        output_dir,
        config,
        llm,
        started_at=started_at,
        finished_at=time.time(),
        report=report,
        tokenizer_info=tokenizer_info,
        extra_metadata=extra_metadata,
    )
    return report


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Underlying runner engine and lightweight M1-M3 debug CLI. "
            "For full 8-group formal experiments, gates, and ablations, use scripts/run_cd_experiment.py."
        )
    )
    parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to runner YAML configuration file",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=os.environ.get("ALFWORLD_DATA"),
        help="ALFWorld data root (defaults to $ALFWORLD_DATA)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Override output_dir from YAML config",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Override worker slot count from YAML config",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Override batch_size from YAML config",
    )
    parser.add_argument(
        "--no-retry-infra",
        action="store_true",
        help="Skip retrying previous infra_failure records on resume",
    )
    args = parser.parse_args(argv)

    if not args.data_dir:
        parser.error("Set ALFWORLD_DATA or pass --data-dir")

    cfg = load_runner_config(args.config)
    if args.output_dir is not None:
        cfg.output_dir = args.output_dir
    if args.workers is not None:
        if args.workers < 1:
            parser.error("--workers must be >= 1")
        cfg.workers = args.workers
    if args.batch_size is not None:
        if args.batch_size < 1:
            parser.error("--batch-size must be >= 1")
        cfg.batch_size = args.batch_size
    if args.no_retry_infra:
        cfg.retry_infra = False

    counter = get_counter()
    llm = LLMClient(token_counter=counter.count_messages)
    report = run_experiment(
        cfg,
        llm,
        data_dir=args.data_dir,
        token_counter=counter,
        install_signal_handlers=True,
        extra_metadata={"entrypoint": "runner.run", "prompt_version": PROMPT_VERSION},
    )

    print("\n=== Runner Report ===")
    print(
        f"completed={report.completed} skipped_completed={report.skipped_completed} "
        f"skipped_excluded={report.skipped_excluded} infra_failures={report.infra_failures} "
        f"content_filtered={report.content_filtered}"
    )
    print(
        f"cleaned_tmp={report.cleaned_tmp_files} cleaned_partial={report.cleaned_partial_logs} | "
        f"actual_cost={report.total_actual_cost_yuan:.5f} RMB | "
        f"nominal_cost_this_run={report.total_nominal_cost_yuan:.5f} RMB"
    )
    if report.paused_configs:
        print(f"paused_configs={report.paused_configs}")
    if report.paused_phases:
        print(f"paused_phases={report.paused_phases}")
    if report.global_pause_reason:
        print(f"GLOBAL PAUSE: {report.global_pause_reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
