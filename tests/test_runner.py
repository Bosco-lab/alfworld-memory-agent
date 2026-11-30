"""Offline unit and live-ALFWorld concurrency tests for runner/run.py."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import openai
import pytest

try:
    import httpx2 as httpx
except ImportError:  # pragma: no cover
    import httpx

from agent import llm_client as lc
from agent.env import AlfworldSlotEnv, normalize_command
from agent.llm_client import LLMClient
from agent.loop import episode_log_path
from agent.prompts import DEMO_OBS
from runner.run import (
    GuardrailsConfig,
    JobSpec,
    RunnerConfig,
    build_interleaved_schedule,
    load_runner_config,
    run_experiment,
)

DEFAULT_ADMISSIBLE = [
    "go to cabinet 1",
    "go to cabinet 2",
    "inventory",
    "look",
]


def reply(
    content: str,
    *,
    finish: str = "stop",
    pt: int = 500,
    ct: int = 20,
    model: str = lc.SNAPSHOT_MODEL,
    reasoning_content: str | None = None,
    reasoning_tokens: int = 0,
) -> SimpleNamespace:
    details = (
        SimpleNamespace(reasoning_tokens=reasoning_tokens)
        if reasoning_tokens > 0
        else None
    )
    return SimpleNamespace(
        id="req-runner-test",
        model=model,
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=content, reasoning_content=reasoning_content
                ),
                finish_reason=finish,
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=pt,
            completion_tokens=ct,
            completion_tokens_details=details,
        ),
    )


def cand_json(*cmds: str, thought: str | None = "t") -> str:
    d: dict = {"candidates": [{"subgoal": "s", "command": c, "reason": "r"} for c in cmds]}
    if thought is not None:
        d = {"thought": thought, **d}
    return json.dumps(d)


def word_counter(text: str) -> int:
    return len(text.split())


class FakeAPI:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict] = []
        self._lock = threading.Lock()
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw: object) -> object:
        with self._lock:
            self.calls.append(kw)
        return self._handler(kw)


class FakeEnv:
    def __init__(
        self,
        *,
        on_reset=None,
        on_step=None,
        include_gamefile_in_obs: bool = True,
    ) -> None:
        self._on_reset = on_reset
        self._on_step = on_step
        self._include_gamefile_in_obs = include_gamefile_in_obs
        self.reset_calls: list[str] = []
        self.step_calls: list[str] = []
        self.closed = False
        self._current_gamefile = ""

    def reset_task(self, gamefile: str | Path) -> dict:
        self._current_gamefile = str(gamefile)
        self.reset_calls.append(self._current_gamefile)
        if self._on_reset is not None:
            self._on_reset(self._current_gamefile)
        obs = DEMO_OBS
        if self._include_gamefile_in_obs:
            obs = obs.replace(
                "You are in the middle of a room.",
                f"You are in the middle of a room [{self._current_gamefile}].",
                1,
            )
        return {
            "gamefile": self._current_gamefile,
            "feedback": obs,
            "admissible_commands": list(DEFAULT_ADMISSIBLE),
            "won": False,
            "done": False,
            "expert_plan": None,
        }

    def step(self, raw_command: str) -> dict:
        norm = normalize_command(raw_command)
        self.step_calls.append(norm)
        if self._on_step is not None:
            self._on_step(norm)
        is_invalid = norm not in DEFAULT_ADMISSIBLE
        feedback = "Nothing happens." if is_invalid else f"Executed {norm}."
        return {
            "gamefile": self._current_gamefile,
            "feedback": feedback,
            "admissible_commands": list(DEFAULT_ADMISSIBLE),
            "won": False,
            "done": False,
            "expert_plan": None,
            "raw_command": raw_command,
            "command": norm,
            "score": 0.0,
            "is_invalid_action": is_invalid,
        }

    def close(self) -> None:
        self.closed = True


def make_dummy_tasks(tmp_path: Path, count: int) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    task_ids: list[str] = []
    for idx in range(count):
        tid = f"pick_and_place_simple-Mug-None-Desk-1/trial_{idx:03d}"
        gf = data_dir / "json_2.1.1" / "train" / tid / "game.tw-pddl"
        gf.parent.mkdir(parents=True, exist_ok=True)
        gf.write_text("", encoding="utf-8")
        task_ids.append(tid)
    task_file = tmp_path / f"tasks_{count}.txt"
    task_file.write_text("\n".join(task_ids) + "\n", encoding="utf-8")
    return data_dir, task_file


def make_client(tmp_path: Path, handler) -> tuple[LLMClient, FakeAPI]:
    api = FakeAPI(handler)
    llm = LLMClient(
        client=api,
        model=lc.SNAPSHOT_MODEL,
        cache_dir=tmp_path / "cache",
        sleep=lambda _: None,
    )
    return llm, api


def test_interleaved_schedule_must_before_should_and_batch_size(tmp_path: Path) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 4)
    jobs = [
        JobSpec(config_id="S1", group="M1", task_file=str(task_file), phase="should"),
        JobSpec(config_id="M1", group="M1", task_file=str(task_file), phase="must"),
        JobSpec(config_id="M2", group="M2", task_file=str(task_file), phase="must"),
    ]
    batches, skipped = build_interleaved_schedule(jobs, data_dir, batch_size=2)
    assert skipped == 0
    order = [(b.phase, b.config_id, b.batch_index, len(b.items)) for b in batches]
    assert order == [
        ("must", "M1", 0, 2),
        ("must", "M2", 0, 2),
        ("must", "M1", 1, 2),
        ("must", "M2", 1, 2),
        ("should", "S1", 0, 2),
        ("should", "S1", 1, 2),
    ]


def test_resume_skips_completed_cleans_tmp_and_partial_jsonl_and_retries_infra(
    tmp_path: Path,
) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 3)
    out_dir = tmp_path / "out"
    (out_dir / "M1").mkdir(parents=True)

    # Confirm t0 as completed in summary + log file.
    t0_id = "pick_and_place_simple-Mug-None-Desk-1/trial_000"
    t1_id = "pick_and_place_simple-Mug-None-Desk-1/trial_001"
    t2_id = "pick_and_place_simple-Mug-None-Desk-1/trial_002"
    t0_log = out_dir / "M1" / f"{t0_id.replace('/', '__')}_r0.jsonl"
    t0_log.write_text('{"step": 1}\n', encoding="utf-8")

    # Unconfirmed partial log for t1 and leftover .tmp for t2 must be purged on resume.
    t1_partial = out_dir / "M1" / f"{t1_id.replace('/', '__')}_r0.jsonl"
    t1_partial.write_text('{"step": 1}\n', encoding="utf-8")
    t2_tmp = out_dir / "M1" / f"{t2_id.replace('/', '__')}_r0.jsonl.tmp"
    t2_tmp.write_text('{"step": 1}\n', encoding="utf-8")

    summary_path = out_dir / "summary.jsonl"
    summary_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "status": "completed",
                        "phase": "must",
                        "run_key": f"M1:{t0_id}:r0",
                        "config_id": "M1",
                        "task_id": t0_id,
                        "repeat_id": 0,
                        "cost_yuan_actual": 0.0001,
                    }
                ),
                json.dumps(
                    {
                        "status": "infra_failure",
                        "phase": "must",
                        "run_key": f"M1:{t1_id}:r0",
                        "config_id": "M1",
                        "task_id": t1_id,
                        "repeat_id": 0,
                        "cost_yuan_actual": 0.0,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    seen_resets: list[str] = []

    def handler(_kw: dict) -> SimpleNamespace:
        return reply(cand_json("look"))

    llm, _ = make_client(tmp_path, handler)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                max_steps=1,
            )
        ],
        output_dir=out_dir,
        batch_size=3,
        workers=1,
    )

    report = run_experiment(
        cfg,
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(on_reset=seen_resets.append),
        token_counter=word_counter,
    )

    assert report.skipped_completed == 1
    assert report.cleaned_tmp_files == 1
    assert report.cleaned_partial_logs == 1
    assert report.completed == 2
    assert len(seen_resets) == 2
    assert not any("trial_000" in gf for gf in seen_resets)
    assert t0_log.is_file()
    assert t1_partial.is_file()
    assert not t2_tmp.exists()

    # Immediate re-run should skip all 3 tasks cleanly.
    seen_resets.clear()
    report2 = run_experiment(
        cfg,
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(on_reset=seen_resets.append),
        token_counter=word_counter,
    )
    assert report2.completed == 0
    assert report2.skipped_completed == 3
    assert seen_resets == []


@pytest.mark.parametrize(
    "case,expected_token",
    [
        ("account", "account_error"),
        ("request", "request_error"),
        ("thinking", "thinking_detected"),
        ("model_mismatch", "model_mismatch"),
    ],
)
def test_api_error_classification_triggers_global_pause(
    tmp_path: Path, case: str, expected_token: str
) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 3)
    req = httpx.Request("POST", "https://example.com")

    def handler(_kw: dict) -> object:
        if case == "account":
            raise openai.AuthenticationError(
                "invalid key", response=httpx.Response(401, request=req), body=None
            )
        if case == "request":
            raise openai.BadRequestError(
                "bad params", response=httpx.Response(400, request=req), body=None
            )
        if case == "thinking":
            return reply(cand_json("look"), reasoning_tokens=5)
        return reply(cand_json("look"), model="wrong-model-snapshot")

    resets: list[str] = []
    llm, _ = make_client(tmp_path, handler)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                max_steps=1,
            )
        ],
        output_dir=tmp_path / f"out_{case}",
        batch_size=1,
        workers=1,
    )

    report = run_experiment(
        cfg,
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(on_reset=resets.append),
        token_counter=word_counter,
    )

    assert report.global_pause_reason is not None
    assert expected_token in report.global_pause_reason
    assert report.completed == 0
    assert len(resets) == 1
    pause_events = (tmp_path / f"out_{case}" / "pause_events.jsonl").read_text(
        encoding="utf-8"
    )
    assert expected_token in pause_events


def test_content_filter_excludes_task_across_configs(tmp_path: Path) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 2)
    req = httpx.Request("POST", "https://example.com")
    out_dir = tmp_path / "out"

    def handler(kw: dict) -> object:
        user_msg = kw["messages"][1]["content"]
        if "trial_000" in user_msg:
            raise openai.BadRequestError(
                "blocked",
                response=httpx.Response(400, request=req),
                body={"code": "DataInspectionFailed"},
            )
        return reply(cand_json("look"))

    llm, _ = make_client(tmp_path, handler)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                max_steps=1,
            ),
            JobSpec(
                config_id="M2",
                group="M2",
                task_file=str(task_file),
                phase="must",
                max_steps=1,
            ),
        ],
        output_dir=out_dir,
        batch_size=2,
        workers=1,
    )

    report = run_experiment(
        cfg, llm, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )

    assert report.global_pause_reason is None
    assert report.content_filtered == 1
    assert report.skipped_excluded == 1
    assert report.completed == 2
    excluded = [
        json.loads(line)
        for line in (out_dir / "excluded_tasks.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(excluded) == 1
    assert "trial_000" in excluded[0]["task_id"]


def test_infra_and_env_failure_recorded_without_stopping_batch(
    tmp_path: Path,
) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 3)
    out_dir = tmp_path / "out"

    def handler(kw: dict) -> object:
        if "trial_000" in kw["messages"][1]["content"]:
            raise TimeoutError("transient timeout")
        return reply(cand_json("look"))

    def on_reset(gf: str) -> None:
        if "trial_001" in gf:
            raise RuntimeError("env boom")

    llm, _ = make_client(tmp_path, handler)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                max_steps=1,
            )
        ],
        output_dir=out_dir,
        batch_size=3,
        workers=1,
    )

    report = run_experiment(
        cfg,
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(on_reset=on_reset),
        token_counter=word_counter,
    )

    assert report.global_pause_reason is None
    assert report.infra_failures == 2
    assert report.completed == 1
    rows = [
        json.loads(line)
        for line in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [r["status"] for r in rows].count("infra_failure") == 2
    assert [r["status"] for r in rows].count("completed") == 1
    assert not (
        out_dir / "M1" / "pick_and_place_simple-Mug-None-Desk-1__trial_000_r0.jsonl"
    ).exists()
    assert not (
        out_dir / "M1" / "pick_and_place_simple-Mug-None-Desk-1__trial_001_r0.jsonl"
    ).exists()


def test_guardrail_format_error_window_pauses_only_affected_config(
    tmp_path: Path,
) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 4)
    out_dir = tmp_path / "out"

    # Separate M1 (k=1) and M2 (k=2) prompts so they never collide in LLMClient cache.
    def handler(kw: dict) -> SimpleNamespace:
        sys_msg = kw["messages"][0]["content"]
        if "Give exactly 1 candidate." in sys_msg:
            return reply("not valid json")
        return reply(cand_json("look", "inventory"))

    llm, _ = make_client(tmp_path, handler)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                k=1,
                max_steps=1,
            ),
            JobSpec(
                config_id="M2",
                group="M2",
                task_file=str(task_file),
                phase="must",
                k=2,
                max_steps=1,
            ),
        ],
        output_dir=out_dir,
        batch_size=2,
        workers=1,
        guardrails=GuardrailsConfig(
            total_budget_yuan=10.0,
            format_error_window=2,
            format_error_rate_limit=0.25,
        ),
    )

    report = run_experiment(
        cfg, llm, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )

    assert report.global_pause_reason is None
    assert "M1" in report.paused_configs
    assert "M2" not in report.paused_configs
    summary_rows = [
        json.loads(line)
        for line in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    m1_done = [r for r in summary_rows if r["config_id"] == "M1"]
    m2_done = [r for r in summary_rows if r["config_id"] == "M2"]
    assert len(m1_done) == 1
    assert len(m2_done) == 4


def test_guardrail_input_token_spike_pauses_only_affected_config(
    tmp_path: Path,
) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 4)
    out_dir = tmp_path / "out"

    def handler(kw: dict) -> SimpleNamespace:
        sys_msg = kw["messages"][0]["content"]
        if "Give exactly 1 candidate." in sys_msg:
            return reply(cand_json("look"), pt=200)
        return reply(cand_json("look", "inventory"), pt=80)

    llm, _ = make_client(tmp_path, handler)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                k=1,
                max_steps=1,
            ),
            JobSpec(
                config_id="M2",
                group="M2",
                task_file=str(task_file),
                phase="must",
                k=2,
                max_steps=1,
            ),
        ],
        output_dir=out_dir,
        batch_size=2,
        workers=1,
        guardrails=GuardrailsConfig(
            total_budget_yuan=10.0,
            input_token_p999={"generate": 100},
            input_token_multiplier=1.5,
        ),
    )

    report = run_experiment(
        cfg,
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(),
        token_counter=lambda _s: 20,
    )

    assert report.global_pause_reason is None
    assert "M1" in report.paused_configs
    assert "M2" not in report.paused_configs
    summary_rows = [
        json.loads(line)
        for line in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert sum(1 for r in summary_rows if r["config_id"] == "M1") == 1
    assert sum(1 for r in summary_rows if r["config_id"] == "M2") == 4


def test_guardrail_pre_call_input_token_spike_blocks_before_api_call(
    tmp_path: Path,
) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 4)
    out_dir = tmp_path / "out"

    def handler(kw: dict) -> SimpleNamespace:
        sys_msg = kw["messages"][0]["content"]
        if "Give exactly 1 candidate." in sys_msg:
            return reply(cand_json("look"), pt=80)
        return reply(cand_json("look", "inventory"), pt=80)

    llm, api = make_client(tmp_path, handler)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                k=1,
                max_steps=1,
            ),
            JobSpec(
                config_id="M2",
                group="M2",
                task_file=str(task_file),
                phase="must",
                k=2,
                max_steps=1,
            ),
        ],
        output_dir=out_dir,
        batch_size=2,
        workers=1,
        guardrails=GuardrailsConfig(
            total_budget_yuan=10.0,
            input_token_p999={"generate": 100},
            input_token_multiplier=1.5,
        ),
    )

    report = run_experiment(
        cfg,
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(),
        token_counter=lambda s: 200 if "Give exactly 1 candidate." in s else 20,
    )

    assert report.global_pause_reason is None
    assert "M1" in report.paused_configs
    assert "input_token_spike (pre-call)" in report.paused_configs["M1"]
    assert "M2" not in report.paused_configs
    assert report.infra_failures == 0
    assert len(api.calls) == 4
    assert not any(
        "Give exactly 1 candidate." in call["messages"][0]["content"]
        for call in api.calls
    )
    summary_rows = [
        json.loads(line)
        for line in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert sum(1 for r in summary_rows if r["config_id"] == "M1") == 0
    assert sum(1 for r in summary_rows if r["config_id"] == "M2") == 4


def test_guardrail_phase_and_total_budget_caps_and_resume_persistence(
    tmp_path: Path,
) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 4)
    per_ep_cost = lc.cost_yuan(500, 20)  # 0.00014 RMB

    def handler(kw: dict) -> SimpleNamespace:
        if "Give exactly 1 candidate." in kw["messages"][0]["content"]:
            return reply(cand_json("look"), pt=500, ct=20)
        return reply(cand_json("look", "inventory"), pt=500, ct=20)

    # Part A: must phase cap pauses must while allowing should to run.
    llm_a, _ = make_client(tmp_path / "a", handler)
    out_a = tmp_path / "out_a"
    cfg_a = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                k=1,
                max_steps=1,
            ),
            JobSpec(
                config_id="S1",
                group="M2",
                task_file=str(task_file),
                phase="should",
                k=2,
                max_steps=1,
            ),
        ],
        output_dir=out_a,
        batch_size=2,
        workers=1,
        guardrails=GuardrailsConfig(
            total_budget_yuan=1.0,
            phase_budget_yuan={"must": per_ep_cost * 1.5},
        ),
    )
    rep_a = run_experiment(
        cfg_a, llm_a, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )
    assert rep_a.global_pause_reason is None
    assert "must" in rep_a.paused_phases
    assert "should" not in rep_a.paused_phases
    rows_a = [
        json.loads(line)
        for line in (out_a / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert sum(1 for r in rows_a if r["phase"] == "must") == 2
    assert sum(1 for r in rows_a if r["phase"] == "should") == 4

    # Part B: total budget cap persists across restart / resume.
    llm_b, _ = make_client(tmp_path / "b", handler)
    out_b = tmp_path / "out_b"
    cfg_b = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                k=1,
                max_steps=1,
            )
        ],
        output_dir=out_b,
        batch_size=2,
        workers=1,
        guardrails=GuardrailsConfig(total_budget_yuan=per_ep_cost * 1.5),
    )
    rep_b1 = run_experiment(
        cfg_b, llm_b, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )
    assert rep_b1.global_pause_reason is not None
    assert "total_budget_exceeded" in rep_b1.global_pause_reason
    assert rep_b1.completed == 2

    rep_b2 = run_experiment(
        cfg_b, llm_b, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )
    assert rep_b2.completed == 0
    assert rep_b2.global_pause_reason is not None
    assert "total_budget_exceeded" in rep_b2.global_pause_reason


def test_yaml_config_loading_and_run_meta_written(tmp_path: Path) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 1)
    out_dir = tmp_path / "yaml_out"
    yaml_path = tmp_path / "runner.yaml"
    yaml_path.write_text(
        f"""
output_dir: {out_dir.as_posix()}
batch_size: 5
workers: 2
retry_infra: true
guardrails:
  total_budget_yuan: 350.0
  phase_budget_yuan:
    must: 200.0
  format_error_window: 50
  format_error_rate_limit: 0.02
  input_token_p999:
    generate: 4000
jobs:
  - config_id: M1
    group: M1
    task_file: {task_file.as_posix()}
    phase: must
    max_steps: 1
""".lstrip(),
        encoding="utf-8",
    )

    cfg = load_runner_config(yaml_path)
    assert cfg.output_dir == out_dir
    assert cfg.batch_size == 5
    assert cfg.workers == 2
    assert cfg.guardrails.phase_budget_yuan == {"must": 200.0}
    assert cfg.guardrails.input_token_p999 == {"generate": 4000}

    llm, _ = make_client(tmp_path, lambda _kw: reply(cand_json("look")))
    report = run_experiment(
        cfg, llm, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )
    assert report.completed == 1

    meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["started_at"] is not None
    assert meta["finished_at"] is not None
    assert meta["llm_metadata"]["model"] == lc.SNAPSHOT_MODEL
    assert task_file.as_posix() in meta["task_files_sha256"]
    assert meta["report"]["completed"] == 1


def test_yaml_budget_tokens_and_m3_scheduling(tmp_path: Path) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 1)
    out_dir = tmp_path / "yaml_m3_out"
    yaml_path = tmp_path / "runner_m3.yaml"
    yaml_path.write_text(
        f"""
output_dir: {out_dir.as_posix()}
batch_size: 1
workers: 1
jobs:
  - config_id: M3-tight
    group: M3
    task_file: {task_file.as_posix()}
    phase: must
    budget_tokens: 12
    max_steps: 2
  - config_id: M2-wide
    group: M2
    task_file: {task_file.as_posix()}
    phase: must
    budget_tokens: null
    max_steps: 1
""".lstrip(),
        encoding="utf-8",
    )

    cfg = load_runner_config(yaml_path)
    assert cfg.jobs[0].budget_tokens == 12
    assert cfg.jobs[1].budget_tokens is None

    long_summary = " ".join(f"tok{i}" for i in range(20))

    def handler(kw: dict) -> SimpleNamespace:
        if "plain text only" in kw["messages"][0]["content"]:
            return reply(long_summary)
        return reply(cand_json("look"))

    llm, _ = make_client(tmp_path, handler)
    report = run_experiment(
        cfg, llm, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )

    assert report.completed == 2
    assert report.infra_failures == 0
    assert report.global_pause_reason is None
    summary_rows = [
        json.loads(line)
        for line in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert {r["config_id"] for r in summary_rows} == {"M3-tight", "M2-wide"}

    m3_log = episode_log_path(
        out_dir, "M3-tight", "pick_and_place_simple-Mug-None-Desk-1/trial_000", 0
    )
    m3_rows = [json.loads(line) for line in m3_log.read_text(encoding="utf-8").splitlines()]
    assert len(m3_rows) == 2
    assert m3_rows[1]["budget_tokens"] == 12
    assert m3_rows[1]["part3_tokens"] <= 12
    assert m3_rows[1]["context_truncated"] is True
    assert m3_rows[1]["summary_tokens_raw"] == 20


def test_multithread_slot_concurrency_and_lock(tmp_path: Path) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 8)
    out_dir = tmp_path / "concurrent_out"

    api_lock = threading.Lock()
    in_api = 0
    max_in_api = 0
    in_env = 0
    max_in_env = 0
    created_envs: list[FakeEnv] = []

    def handler(_kw: dict) -> SimpleNamespace:
        nonlocal in_api, max_in_api
        with api_lock:
            in_api += 1
            max_in_api = max(max_in_api, in_api)
        try:
            time.sleep(0.04)
            return reply(cand_json("look"))
        finally:
            with api_lock:
                in_api -= 1

    def env_hook(_arg: str) -> None:
        nonlocal in_env, max_in_env
        in_env += 1
        max_in_env = max(max_in_env, in_env)
        try:
            time.sleep(0.01)
        finally:
            in_env -= 1

    def make_env() -> FakeEnv:
        e = FakeEnv(on_reset=env_hook, on_step=env_hook)
        created_envs.append(e)
        return e

    llm, _ = make_client(tmp_path, handler)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                max_steps=1,
            )
        ],
        output_dir=out_dir,
        batch_size=8,
        workers=4,
    )

    report = run_experiment(
        cfg, llm, data_dir=data_dir, env_factory=make_env, token_counter=word_counter
    )

    assert report.completed == 8
    assert max_in_env == 1
    assert max_in_api >= 2
    assert len(created_envs) == 4
    assert all(e.closed for e in created_envs)


def test_live_alfworld_runner_two_slots_with_fake_llm(tmp_path: Path) -> None:
    data_env = os.environ.get("ALFWORLD_DATA")
    if not data_env:
        pytest.skip("ALFWORLD_DATA is not set")
    trial5 = Path(__file__).resolve().parent.parent / "configs" / "tasks" / "trial5_train.txt"
    if not trial5.is_file():
        pytest.skip(f"Missing {trial5}")

    lines = [ln.strip() for ln in trial5.read_text(encoding="utf-8").splitlines() if ln.strip()]
    live2 = tmp_path / "live2.txt"
    live2.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")

    llm, _ = make_client(tmp_path, lambda _kw: reply(cand_json("look")))
    out_dir = tmp_path / "live_out"
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(live2),
                phase="must",
                max_steps=2,
            ),
            JobSpec(
                config_id="M2",
                group="M2",
                task_file=str(live2),
                phase="must",
                max_steps=2,
            ),
        ],
        output_dir=out_dir,
        batch_size=2,
        workers=2,
    )

    report1 = run_experiment(cfg, llm, data_dir=data_env, token_counter=word_counter)
    assert report1.completed == 4
    assert report1.infra_failures == 0
    assert report1.global_pause_reason is None
    assert len(list((out_dir / "M1").glob("*.jsonl"))) == 2
    assert len(list((out_dir / "M2").glob("*.jsonl"))) == 2

    report2 = run_experiment(cfg, llm, data_dir=data_env, token_counter=word_counter)
    assert report2.completed == 0
    assert report2.skipped_completed == 4


def test_repo_smoke_runner_yaml_is_valid() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    yaml_path = repo_root / "configs" / "runner_smoke_m1m2.yaml"
    assert yaml_path.is_file(), f"Missing {yaml_path}"

    cfg = load_runner_config(yaml_path)
    assert cfg.output_dir == Path("logs/runner_smoke_m1m2_s100")
    assert cfg.batch_size == 2
    assert cfg.workers == 2
    assert cfg.retry_infra is True
    assert [job.config_id for job in cfg.jobs] == ["M1", "M2"]
    assert [job.group for job in cfg.jobs] == ["M1", "M2"]
    assert cfg.jobs[0].thought is False
    assert cfg.jobs[1].thought is True
    for job in cfg.jobs:
        assert job.max_steps == 100
        assert job.phase == "must"
        assert job.split == "train"
        assert job.task_file == "configs/tasks/trial5_train.txt"
        assert (repo_root / job.task_file).is_file()


def test_run_experiment_extra_metadata_writes_non_core_fields_for_run_audit(
    tmp_path: Path,
) -> None:
    from eval.run_audit import metadata_defaults

    data_dir, task_file = make_dummy_tasks(tmp_path, 1)
    out_dir = tmp_path / "extra_meta_out"
    llm, _ = make_client(tmp_path, lambda _kw: reply(cand_json("look")))
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                max_steps=1,
            )
        ],
        output_dir=out_dir,
        batch_size=1,
        workers=1,
    )
    report = run_experiment(
        cfg,
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(),
        token_counter=word_counter,
        extra_metadata={
            "memory_prompt_version": "memory-p3",
            "memory_render_version": "memory-render-v1",
            "config": "should_not_overwrite_core_key",
        },
    )
    assert report.completed == 1
    meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["memory_prompt_version"] == "memory-p3"
    assert meta["memory_render_version"] == "memory-render-v1"
    assert isinstance(meta["config"], dict)

    parsed_defaults = metadata_defaults(meta, "M1")
    assert parsed_defaults["memory_prompt_version"] == "memory-p3"
    assert parsed_defaults["memory_render_version"] == "memory-render-v1"


def test_b08_later_step_infra_failure_preserves_cost_across_resume_and_concurrency(
    tmp_path: Path,
) -> None:
    from eval.cli import aggregate, validate

    # Part A: Step 1 succeeds (500/20), Step 2 times out MAX_ATTEMPTS -> infra_failure
    # keeps Step 1 cost & step count, then resume hits Step 1 cache (0.0) & completes Step 2.
    data_dir, task_file = make_dummy_tasks(tmp_path / "part_a", 1)
    out_dir = tmp_path / "out_a"

    def handler_fail(kw: dict) -> SimpleNamespace:
        user_msg = kw["messages"][1]["content"]
        if "Last step (step 1)" not in user_msg:
            return reply(cand_json("look"), pt=500, ct=20)
        raise TimeoutError("step 2 transient")

    llm, _ = make_client(tmp_path / "client_a", handler_fail)
    cfg = RunnerConfig(
        jobs=[
            JobSpec(
                config_id="M1",
                group="M1",
                task_file=str(task_file),
                phase="must",
                max_steps=2,
            )
        ],
        output_dir=out_dir,
        batch_size=1,
        workers=1,
    )
    rep1 = run_experiment(
        cfg, llm, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )
    step1_cost = lc.cost_yuan(500, 20)
    assert rep1.infra_failures == 1
    assert rep1.unknown_cost_calls == 1
    assert rep1.total_actual_cost_yuan == pytest.approx(step1_cost)

    rows1 = [
        json.loads(line)
        for line in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert validate(rows1, "summary") == []
    assert len(rows1) == 1
    fail_row = rows1[0]
    assert fail_row["status"] == "infra_failure"
    assert fail_row["steps"] == 1
    assert fail_row["llm_calls"] == 1
    assert fail_row["api_calls"] == 1
    assert fail_row["failed_calls"] == 1
    assert fail_row["request_attempts"] == 1 + lc.MAX_ATTEMPTS
    assert fail_row["cost_unknown"] is True
    assert fail_row["unknown_cost_calls"] == 1
    assert fail_row["cost_yuan_actual"] == pytest.approx(step1_cost)
    evaluated1 = aggregate(rows1)[0]
    assert evaluated1["recorded_attempt_cost_yuan_actual"] is None
    assert evaluated1["recorded_attempt_cost_yuan_actual_lower_bound"] == pytest.approx(step1_cost)

    # Resume with Step 2 succeeding (400/15): Step 1 hits cache (actual=0.0), no double counting.
    def handler_resume(kw: dict) -> SimpleNamespace:
        user_msg = kw["messages"][1]["content"]
        if "Last step (step 1)" not in user_msg:
            raise AssertionError("Step 1 should hit LLM cache")
        return reply(cand_json("inventory"), pt=400, ct=15)

    llm_res, _ = make_client(tmp_path / "client_a", handler_resume)
    step2_cost = lc.cost_yuan(400, 15)
    rep2 = run_experiment(
        cfg, llm_res, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter
    )
    assert rep2.completed == 1
    assert rep2.total_actual_cost_yuan == pytest.approx(step1_cost + step2_cost)
    assert rep2.unknown_cost_calls == 1
    rows2 = [
        json.loads(line)
        for line in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert validate(rows2, "summary") == []
    evaluated2 = aggregate(rows2)[0]
    assert evaluated2["recorded_attempt_cost_yuan_actual"] is None
    assert evaluated2["recorded_attempt_cost_yuan_actual_lower_bound"] == pytest.approx(
        step1_cost + step2_cost
    )

    # Part B: Generate succeeds + format-repair fails on Step 1 -> steps=0, preserves gen cost.
    data_b, task_b = make_dummy_tasks(tmp_path / "part_b", 1)

    def handler_repair_fail(kw: dict) -> SimpleNamespace:
        if len(kw["messages"]) > 2:
            raise TimeoutError("repair timeout")
        return reply("bad json", pt=250, ct=10)

    llm_b, _ = make_client(tmp_path / "client_b", handler_repair_fail)
    out_b = tmp_path / "out_b"
    rep_b = run_experiment(
        RunnerConfig(
            jobs=[
                JobSpec(
                    config_id="M1",
                    group="M1",
                    task_file=str(task_b),
                    phase="must",
                    max_steps=1,
                )
            ],
            output_dir=out_b,
            workers=1,
        ),
        llm_b,
        data_dir=data_b,
        env_factory=lambda: FakeEnv(),
        token_counter=word_counter,
    )
    gen_cost = lc.cost_yuan(250, 10)
    assert rep_b.infra_failures == 1
    assert rep_b.total_actual_cost_yuan == pytest.approx(gen_cost)
    row_b = json.loads((out_b / "summary.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert row_b["steps"] == 0
    assert row_b["llm_calls"] == 1
    assert row_b["failed_calls"] == 1
    assert row_b["unknown_cost_calls"] == 1
    assert row_b["cost_unknown"] is True

    # Part C: Concurrency isolation across 2 tasks (trial_000 succeeds, trial_001 fails Step 2).
    data_c, task_c = make_dummy_tasks(tmp_path / "part_c", 2)

    def handler_conc(kw: dict) -> SimpleNamespace:
        user_msg = kw["messages"][1]["content"]
        if "Last step (step 1)" not in user_msg:
            if "trial_000" in user_msg:
                time.sleep(0.02)
                return reply(cand_json("look"), pt=300, ct=10)
            return reply(cand_json("look"), pt=600, ct=20)
        if "trial_000" in user_msg:
            return reply(cand_json("inventory"), pt=320, ct=12)
        raise TimeoutError("trial_001 step 2 timeout")

    llm_c, _ = make_client(tmp_path / "client_c", handler_conc)
    out_c = tmp_path / "out_c"
    rep_c = run_experiment(
        RunnerConfig(
            jobs=[
                JobSpec(
                    config_id="M1",
                    group="M1",
                    task_file=str(task_c),
                    phase="must",
                    max_steps=2,
                )
            ],
            output_dir=out_c,
            batch_size=2,
            workers=2,
        ),
        llm_c,
        data_dir=data_c,
        env_factory=lambda: FakeEnv(),
        token_counter=word_counter,
    )
    c_t0 = lc.cost_yuan(300, 10) + lc.cost_yuan(320, 12)
    c_t1 = lc.cost_yuan(600, 20)
    assert rep_c.completed == 1
    assert rep_c.infra_failures == 1
    assert rep_c.total_actual_cost_yuan == pytest.approx(c_t0 + c_t1)
    by_task = {
        r["task_id"]: r
        for r in (
            json.loads(ln)
            for ln in (out_c / "summary.jsonl").read_text(encoding="utf-8").splitlines()
        )
    }
    assert by_task["pick_and_place_simple-Mug-None-Desk-1/trial_000"]["cost_yuan_actual"] == pytest.approx(c_t0)
    assert by_task["pick_and_place_simple-Mug-None-Desk-1/trial_001"]["cost_yuan_actual"] == pytest.approx(c_t1)


@pytest.mark.parametrize("case", ["thinking", "model_mismatch"])
def test_b08_thinking_and_model_mismatch_pauses_persist_incurred_cost(
    tmp_path: Path, case: str
) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path / case, 1)
    out_dir = tmp_path / f"out_{case}"

    def handler(_kw: dict) -> SimpleNamespace:
        if case == "thinking":
            return reply(cand_json("look"), pt=450, ct=18, reasoning_tokens=7)
        return reply(cand_json("look"), pt=450, ct=18, model="wrong-model-snapshot")

    llm, _ = make_client(tmp_path / f"cli_{case}", handler)
    report = run_experiment(
        RunnerConfig(
            jobs=[
                JobSpec(
                    config_id="M1",
                    group="M1",
                    task_file=str(task_file),
                    phase="must",
                    max_steps=1,
                )
            ],
            output_dir=out_dir,
            workers=1,
        ),
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(),
        token_counter=word_counter,
    )
    expected_cost = lc.cost_yuan(450, 18)
    assert report.global_pause_reason is not None
    assert report.total_actual_cost_yuan == pytest.approx(expected_cost)
    rows = [
        json.loads(ln)
        for ln in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 1
    assert rows[0]["status"] == "paused_fatal"
    assert rows[0]["steps"] == 0
    assert rows[0]["failed_calls"] == 1
    assert rows[0]["cost_yuan_actual"] == pytest.approx(expected_cost)
    assert rows[0]["cost_unknown"] is False



def _make_429_error() -> openai.RateLimitError:
    resp = httpx.Response(429, request=httpx.Request("POST", "https://example.invalid/v1/chat/completions"))
    return openai.RateLimitError("rate limited", response=resp, body=None)


def test_runner_http_429_mixed_success_failure_cache_and_eval_validate(tmp_path: Path) -> None:
    from eval.cli import validate as eval_validate

    data_dir, task_file = make_dummy_tasks(tmp_path, 3)
    cache_dir = tmp_path / "shared_cache"
    t0 = "pick_and_place_simple-Mug-None-Desk-1/trial_000"
    t1 = "pick_and_place_simple-Mug-None-Desk-1/trial_001"
    t2 = "pick_and_place_simple-Mug-None-Desk-1/trial_002"

    # Pre-warm t2 in the shared LLM cache dir using a separate temporary output dir.
    pre_file = tmp_path / "pre_t2.txt"
    pre_file.write_text(t2 + "\n", encoding="utf-8")
    pre_llm = LLMClient(
        api_key="test-key",
        cache_dir=cache_dir,
        client=FakeAPI(lambda _kw: reply(cand_json("look"), pt=100, ct=10)),
        sleep=lambda _s: None,
    )
    pre_rep = run_experiment(
        RunnerConfig(
            jobs=[JobSpec(config_id="M1", group="M1", task_file=str(pre_file), phase="must", max_steps=1)],
            output_dir=tmp_path / "pre_out",
            workers=1,
        ),
        pre_llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(),
        token_counter=word_counter,
    )
    assert pre_rep.completed == 1

    # Now run t0 (429->500->ok: attempts=3,429=1), t1 (2x429+3x500->fail: attempts=5,429=2), t2 (cache hit: attempts=0,429=0).
    s0 = lc.make_seed(t0, 0, 1, "generate")
    s1 = lc.make_seed(t1, 0, 1, "generate")
    counts = {s0: 0, s1: 0}

    def mixed_handler(kw: dict) -> SimpleNamespace:
        sd = kw["seed"]
        if sd == s0:
            n = counts[s0]
            counts[s0] += 1
            if n == 0:
                raise _make_429_error()
            if n == 1:
                r500 = httpx.Response(500, request=httpx.Request("POST", "https://example.invalid/v1/chat/completions"))
                raise openai.InternalServerError("500", response=r500, body=None)
            return reply(cand_json("look"), pt=100, ct=10)
        if sd == s1:
            n = counts[s1]
            counts[s1] += 1
            if n < 2:
                raise _make_429_error()
            r500 = httpx.Response(500, request=httpx.Request("POST", "https://example.invalid/v1/chat/completions"))
            raise openai.InternalServerError("500", response=r500, body=None)
        raise AssertionError(f"Unexpected network call for cached task seed={sd}")

    llm = LLMClient(
        api_key="test-key",
        cache_dir=cache_dir,
        client=FakeAPI(mixed_handler),
        sleep=lambda _s: None,
    )
    out_dir = tmp_path / "out_429_mix"
    report = run_experiment(
        RunnerConfig(
            jobs=[JobSpec(config_id="M1", group="M1", task_file=str(task_file), phase="must", max_steps=1)],
            output_dir=out_dir,
            workers=1,
            batch_size=1,
        ),
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(),
        token_counter=word_counter,
    )
    assert report.completed == 2
    assert report.infra_failures == 1
    assert report.total_request_attempts == 8
    assert report.total_http_429_count == 3
    assert report.http_429_unknown is False
    assert report.http_429_unknown_calls == 0
    assert report.http_429_rate == pytest.approx(3 / 8)

    summary_rows = [
        json.loads(ln)
        for ln in (out_dir / "summary.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(summary_rows) == 3
    assert eval_validate(summary_rows, "summary") == []
    by_tid = {r["task_id"]: r for r in summary_rows}
    assert by_tid[t0]["http_429_count"] == 1
    assert by_tid[t0]["request_attempts"] == 3
    assert by_tid[t1]["status"] == "infra_failure"
    assert by_tid[t1]["http_429_count"] == 2
    assert by_tid[t1]["request_attempts"] == 5
    assert by_tid[t2]["cache_hits"] == 1
    assert by_tid[t2]["http_429_count"] == 0
    assert by_tid[t2]["request_attempts"] == 0

    meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["report"]["total_request_attempts"] == 8
    assert meta["report"]["total_http_429_count"] == 3
    assert meta["report"]["http_429_rate"] == pytest.approx(3 / 8)


def test_runner_http_429_missing_field_marked_unknown(tmp_path: Path) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 1)
    out_dir = tmp_path / "out_429_unk"
    out_dir.mkdir(parents=True, exist_ok=True)
    legacy_line = {
        "status": "infra_failure",
        "phase": "must",
        "run_key": "M1:pick_and_place_simple-Mug-None-Desk-1/trial_000:r0",
        "config_id": "M1",
        "task_id": "pick_and_place_simple-Mug-None-Desk-1/trial_000",
        "repeat_id": 0,
        "api_calls": 0,
        "failed_calls": 1,
        "request_attempts": 5,
        "cost_yuan_actual": 0.0,
    }
    (out_dir / "summary.jsonl").write_text(json.dumps(legacy_line) + "\n", encoding="utf-8")

    llm, _ = make_client(tmp_path / "cli_unk", lambda _kw: reply(cand_json("look"), pt=100, ct=10))
    report = run_experiment(
        RunnerConfig(
            jobs=[JobSpec(config_id="M1", group="M1", task_file=str(task_file), phase="must", max_steps=1)],
            output_dir=out_dir,
            workers=1,
            guardrails=GuardrailsConfig(http_429_rate_limit=0.01, http_429_min_attempts=1),
        ),
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(),
        token_counter=word_counter,
    )
    assert report.completed == 1
    assert report.global_pause_reason is None
    assert report.http_429_unknown is True
    assert report.http_429_unknown_calls >= 1
    assert report.http_429_rate is None


def test_runner_http_429_resume_accumulates_prior_attempts(tmp_path: Path) -> None:
    data_dir, task_file = make_dummy_tasks(tmp_path, 2)
    out_dir = tmp_path / "out_429_resume"
    t0 = "pick_and_place_simple-Mug-None-Desk-1/trial_000"
    s0 = lc.make_seed(t0, 0, 1, "generate")

    c1 = {"n": 0}

    def handler_run1(kw: dict) -> SimpleNamespace:
        if kw["seed"] == s0:
            idx = c1["n"]
            c1["n"] += 1
            if idx < 2:
                raise _make_429_error()
            resp500 = httpx.Response(500, request=httpx.Request("POST", "https://example.invalid/v1/chat/completions"))
            raise openai.InternalServerError("500", response=resp500, body=None)
        return reply(cand_json("look"), pt=100, ct=10)

    llm1, _ = make_client(tmp_path / "cli_r1", handler_run1)
    cfg = RunnerConfig(
        jobs=[JobSpec(config_id="M1", group="M1", task_file=str(task_file), phase="must", max_steps=1)],
        output_dir=out_dir,
        workers=1,
        batch_size=1,
        retry_infra=True,
    )
    rep1 = run_experiment(cfg, llm1, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter)
    assert rep1.infra_failures == 1 and rep1.completed == 1
    assert rep1.total_request_attempts == 6
    assert rep1.total_http_429_count == 2

    c2 = {"n": 0}

    def handler_run2(_kw: dict) -> SimpleNamespace:
        idx = c2["n"]
        c2["n"] += 1
        if idx == 0:
            raise _make_429_error()
        return reply(cand_json("look"), pt=100, ct=10)

    llm2, _ = make_client(tmp_path / "cli_r2", handler_run2)
    rep2 = run_experiment(cfg, llm2, data_dir=data_dir, env_factory=lambda: FakeEnv(), token_counter=word_counter)
    assert rep2.skipped_completed == 1
    assert rep2.completed == 1
    assert rep2.total_request_attempts == 8
    assert rep2.total_http_429_count == 3
    assert rep2.http_429_unknown is False
    assert rep2.http_429_rate == pytest.approx(3 / 8)


def test_runner_http_429_rate_limit_stops_dispatch_and_logs_pause(tmp_path: Path) -> None:
    from agent.loop import EpisodeResult

    data_dir, task_file = make_dummy_tasks(tmp_path, 3)
    out_dir = tmp_path / "out_429_stop"
    dispatched: list[str] = []

    def fake_runner(_env, _llm, gamefile, ep_cfg, **_kwargs):
        tid = Path(gamefile).parent.name
        dispatched.append(tid)
        is_first = tid == "trial_000"
        c429 = 1 if is_first else 0
        call_rec = {
            "purpose": "generate",
            "cached": False,
            "attempts": 5,
            "http_429_count": c429,
            "input_tokens": 100,
            "output_tokens": 10,
            "cost_yuan": 0.00004,
            "cost_yuan_nominal": 0.00004,
        }
        row = {
            "step": 1,
            "llm_calls": [call_rec],
            "parse_errors": [],
            "won": False,
        }
        summary = {
            "run_key": f"M1:pick_and_place_simple-Mug-None-Desk-1/{tid}:r0",
            "config_id": ep_cfg.resolved_config_id,
            "group": "M1",
            "split": "train",
            "task_id": f"pick_and_place_simple-Mug-None-Desk-1/{tid}",
            "repeat_id": 0,
            "won": False,
            "steps": 1,
            "end_reason": "max_steps",
            "request_attempts": 5,
            "http_429_count": c429,
            "http_429_unknown": False,
            "http_429_unknown_calls": 0,
            "http_429_rate": c429 / 5,
            "cost_yuan_actual": 0.00004,
            "cost_yuan_nominal": 0.00004,
            "unknown_cost_calls": 0,
        }
        return EpisodeResult(rows=[row], summary=summary)

    llm, _ = make_client(tmp_path / "cli_stop", lambda _kw: reply(cand_json("look")))
    report = run_experiment(
        RunnerConfig(
            jobs=[JobSpec(config_id="M1", group="M1", task_file=str(task_file), phase="must", max_steps=1)],
            output_dir=out_dir,
            workers=1,
            batch_size=1,
            guardrails=GuardrailsConfig(http_429_rate_limit=0.01, http_429_min_attempts=10),
        ),
        llm,
        data_dir=data_dir,
        env_factory=lambda: FakeEnv(),
        episode_runner=fake_runner,
        token_counter=word_counter,
    )
    assert dispatched == ["trial_000", "trial_001"]
    assert report.completed == 2
    assert report.total_request_attempts == 10
    assert report.total_http_429_count == 1
    assert report.http_429_rate == pytest.approx(0.1)
    assert report.global_pause_reason is not None
    assert "http_429_rate_exceeded" in report.global_pause_reason
    assert "actual_cost=" in report.global_pause_reason
    pause_events = [
        json.loads(ln)
        for ln in (out_dir / "pause_events.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(pause_events) == 1
    assert pause_events[0]["scope"] == "global"
    assert "http_429_rate_exceeded" in pause_events[0]["reason"]
