"""Offline unit and live-ALFWorld integration tests for agent/loop.py."""

from __future__ import annotations

import json
import os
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
from agent.llm_client import AccountError, InfraFailure, LLMClient
from agent.loop import (
    SCHEMA_VERSION,
    EpisodeConfig,
    episode_log_path,
    load_task_list,
    run_batch,
    run_episode,
    summarize_group,
    write_jsonl_atomic,
)
from agent.prompts import DEMO_OBS

DEFAULT_ADMISSIBLE = [
    "examine bed 1",
    "go to cabinet 1",
    "go to cabinet 2",
    "go to cabinet 3",
    "go to cabinet 4",
    "go to countertop 1",
    "go to diningtable 1",
    "clean mug 1 with sinkbasin 1",
    "move mug 1 to diningtable 1",
    "inventory",
    "look",
]


def reply(content: str, finish: str = "stop", pt: int = 500, ct: int = 20) -> SimpleNamespace:
    return SimpleNamespace(
        id="req-test",
        model=lc.SNAPSHOT_MODEL,
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, reasoning_content=None),
                finish_reason=finish,
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=pt,
            completion_tokens=ct,
            completion_tokens_details=None,
        ),
    )


def cand_json(*cmds: str, thought: str | None = "t") -> str:
    d: dict = {"candidates": [{"subgoal": "s", "command": c, "reason": "r"} for c in cmds]}
    if thought is not None:
        d = {"thought": thought, **d}
    return json.dumps(d)


class FakeAPI:
    def __init__(self, *outs: object) -> None:
        self.outs = list(outs)
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw: object) -> object:
        self.calls.append(kw)
        o = self.outs.pop(0) if len(self.outs) > 1 else self.outs[0]
        if isinstance(o, Exception):
            raise o
        return reply(o) if isinstance(o, str) else o


class FakeEnv:
    def __init__(
        self,
        *,
        initial_obs: str = DEMO_OBS,
        admissible: list[str] | None = None,
        winning_command: str | None = "move mug 1 to diningtable 1",
    ) -> None:
        self.initial_obs = initial_obs
        self.admissible = list(admissible or DEFAULT_ADMISSIBLE)
        self.winning_command = winning_command
        self.reset_calls: list[str] = []
        self.step_calls: list[str] = []
        self.closed = False
        self._step_num = 0
        self._current_gamefile = ""

    def reset_task(self, gamefile: str | Path) -> dict:
        self._current_gamefile = str(gamefile)
        self._step_num = 0
        self.reset_calls.append(self._current_gamefile)
        return {
            "gamefile": self._current_gamefile,
            "feedback": self.initial_obs,
            "admissible_commands": list(self.admissible),
            "won": False,
            "done": False,
            "expert_plan": None,
        }

    def step(self, raw_command: str) -> dict:
        self._step_num += 1
        norm = normalize_command(raw_command)
        self.step_calls.append(norm)
        if self.winning_command and norm == self.winning_command:
            won = True
            is_invalid = False
            feedback = "You move the mug 1 to the diningtable 1."
        elif norm not in self.admissible:
            won = False
            is_invalid = True
            feedback = "Nothing happens."
        else:
            won = False
            is_invalid = False
            feedback = f"Executed {norm} at step {self._step_num}."
        return {
            "gamefile": self._current_gamefile,
            "feedback": feedback,
            "admissible_commands": list(self.admissible),
            "won": won,
            "done": won,
            "expert_plan": None,
            "raw_command": raw_command,
            "command": norm,
            "score": 1.0 if won else 0.0,
            "is_invalid_action": is_invalid,
        }

    def close(self) -> None:
        self.closed = True


def make_client(tmp_path: Path, *outs: object) -> tuple[LLMClient, FakeAPI]:
    api = FakeAPI(*outs)
    llm = LLMClient(
        client=api,
        model=lc.SNAPSHOT_MODEL,
        cache_dir=tmp_path / "cache",
        sleep=lambda _: None,
    )
    return llm, api


SAMPLE_GAME = Path(
    "json_2.1.1/train/pick_clean_then_place_in_recep-Mug-None-DiningTable-1/trial_001/game.tw-pddl"
)


def test_m1_wins_and_logs_complete_schema(tmp_path: Path) -> None:
    env = FakeEnv()
    llm, api = make_client(
        tmp_path,
        cand_json("go to cabinet 1", thought="check cabinet 1"),
        cand_json("clean mug 1 with sinkbasin 1", thought="clean the mug"),
        cand_json("move mug 1 to diningtable 1", thought="finish task"),
    )
    res = run_episode(env, llm, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=10))

    assert res.summary["won"] is True
    assert res.summary["steps"] == 3
    assert res.summary["end_reason"] == "won"
    assert res.summary["split"] == "train"
    assert res.summary["task_type"] == "pick_clean_then_place_in_recep"
    assert res.summary["task_id"] == "pick_clean_then_place_in_recep-Mug-None-DiningTable-1/trial_001"
    assert res.summary["run_key"] == (
        "M1:pick_clean_then_place_in_recep-Mug-None-DiningTable-1/trial_001:r0"
    )
    assert res.summary["llm_calls"] == 3
    assert res.summary["api_calls"] == 3
    assert res.summary["cache_hits"] == 0
    assert res.summary["prompt_tokens"] == 1500
    assert res.summary["completion_tokens"] == 60
    assert res.summary["total_tokens"] == 1560
    assert res.summary["cost_yuan_nominal"] == pytest.approx(3 * lc.cost_yuan(500, 20))
    assert res.summary["cost_yuan_actual"] == pytest.approx(3 * lc.cost_yuan(500, 20))
    assert res.summary["format_error_steps"] == 0
    assert res.summary["repaired_steps"] == 0
    assert res.summary["invalid_actions"] == 0

    required_keys = {
        "schema_version",
        "log_source",
        "run_key",
        "config_id",
        "group",
        "split",
        "task_id",
        "task_type",
        "repeat_id",
        "gamefile",
        "step",
        "timestamp",
        "observation",
        "admissible_commands_before",
        "at",
        "holding",
        "raw_command",
        "command",
        "feedback",
        "admissible_commands",
        "won",
        "done",
        "is_invalid_action",
        "inconsistency",
        "history_rounds_in_prompt",
        "history_rounds_omitted",
        "context_truncated",
        "llm_thought",
        "candidates",
        "candidates_normalized",
        "repaired",
        "is_format_error",
        "parse_errors",
        "llm_calls",
        "prompt_tokens",
        "completion_tokens",
        "cost_cny",
        "cost_yuan_nominal",
        "cost_yuan_actual",
    }
    assert required_keys.issubset(res.rows[0].keys())
    assert res.rows[0]["schema_version"] == SCHEMA_VERSION
    assert res.rows[2]["won"] is True
    assert res.rows[2]["done"] is True

    # Step 3 user prompt should place step 1 in History and step 2 in Last step.
    step3_user = api.calls[2]["messages"][1]["content"]
    assert "History:\nStep 1\nThought: check cabinet 1" in step3_user
    assert "Last step (step 2)\nCommand: clean mug 1 with sinkbasin 1" in step3_user


def test_m1_vs_m2_history_window_and_omission_metadata(tmp_path: Path) -> None:
    cmds = [
        "go to cabinet 1",
        "go to cabinet 2",
        "go to cabinet 3",
        "go to cabinet 4",
        "go to countertop 1",
        "inventory",
    ]
    replies = [cand_json(c, thought=f"thought-{i + 1}") for i, c in enumerate(cmds)]

    # M1: keeps only last 3 rounds prior to `last` (on step 6: steps 2, 3, 4; omits step 1).
    env_m1 = FakeEnv(winning_command=None)
    llm_m1, api_m1 = make_client(tmp_path / "m1", *replies)
    res_m1 = run_episode(env_m1, llm_m1, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=6))

    step6_m1_user = api_m1.calls[5]["messages"][1]["content"]
    assert "Step 1\n" not in step6_m1_user
    assert "earlier steps omitted" not in step6_m1_user
    assert "Step 2\n" in step6_m1_user
    assert "Step 4\n" in step6_m1_user
    assert "Last step (step 5)\nCommand: go to countertop 1" in step6_m1_user
    assert res_m1.rows[5]["history_rounds_in_prompt"] == 3
    assert res_m1.rows[5]["history_rounds_omitted"] == 1
    assert res_m1.rows[5]["context_truncated"] is True

    # M2 wide: keeps all prior rounds (steps 1..4).
    env_m2 = FakeEnv(winning_command=None)
    llm_m2, api_m2 = make_client(tmp_path / "m2", *replies)
    res_m2 = run_episode(env_m2, llm_m2, SAMPLE_GAME, EpisodeConfig(group="M2", max_steps=6))

    step6_m2_user = api_m2.calls[5]["messages"][1]["content"]
    assert "Step 1\n" in step6_m2_user
    assert "Step 4\n" in step6_m2_user
    assert "earlier steps omitted" not in step6_m2_user
    assert res_m2.rows[5]["history_rounds_in_prompt"] == 4
    assert res_m2.rows[5]["history_rounds_omitted"] == 0
    assert res_m2.rows[5]["context_truncated"] is False

    # M2 capped at max_rounds=2: keeps steps 3, 4 and marks 2 omitted steps.
    env_m2_cap = FakeEnv(winning_command=None)
    llm_m2_cap, api_m2_cap = make_client(tmp_path / "m2cap", *replies)
    res_m2_cap = run_episode(
        env_m2_cap,
        llm_m2_cap,
        SAMPLE_GAME,
        EpisodeConfig(group="M2", config_id="M2-cap2", max_steps=6, max_rounds=2),
    )

    step6_cap_user = api_m2_cap.calls[5]["messages"][1]["content"]
    assert "[2 earlier steps omitted]" in step6_cap_user
    assert "Step 2\n" not in step6_cap_user
    assert "Step 3\n" in step6_cap_user
    assert res_m2_cap.rows[5]["history_rounds_in_prompt"] == 2
    assert res_m2_cap.rows[5]["history_rounds_omitted"] == 2
    assert res_m2_cap.rows[5]["context_truncated"] is True


def test_format_repair_success_counts_both_calls_single_step(tmp_path: Path) -> None:
    env = FakeEnv(winning_command=None)
    llm, _ = make_client(tmp_path, "not json at all", cand_json("look", thought="recovered"))

    res = run_episode(env, llm, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=1))

    assert len(res.rows) == 1
    row = res.rows[0]
    assert row["repaired"] is True
    assert row["is_format_error"] is False
    assert row["command"] == "look"
    assert len(row["llm_calls"]) == 2
    assert len(row["parse_errors"]) == 1
    assert row["prompt_tokens"] == 1000
    assert row["completion_tokens"] == 40
    assert res.summary["llm_calls"] == 2
    assert res.summary["repaired_steps"] == 1
    assert res.summary["format_error_steps"] == 0


def test_format_repair_failure_falls_back_to_look(tmp_path: Path) -> None:
    env = FakeEnv(winning_command=None)
    llm, _ = make_client(
        tmp_path,
        "broken reply",
        json.dumps({"thought": "still broken", "candidates": []}),
    )

    res = run_episode(env, llm, SAMPLE_GAME, EpisodeConfig(group="M2", max_steps=1))

    assert env.step_calls == ["look"]
    row = res.rows[0]
    assert row["command"] == "look"
    assert row["repaired"] is True
    assert row["is_format_error"] is True
    assert row["is_invalid_action"] is False
    assert len(row["llm_calls"]) == 2
    assert res.summary["format_error_steps"] == 1
    assert res.summary["repaired_steps"] == 1
    assert res.summary["invalid_actions"] == 0


def test_invalid_action_recorded_and_normalized_command_saved(tmp_path: Path) -> None:
    env = FakeEnv(winning_command=None)
    llm, api = make_client(
        tmp_path,
        cand_json('  "Go  to   sinkbasin  9."  ', thought="bad receptacle"),
        cand_json("look", thought="ok"),
    )

    res = run_episode(env, llm, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=2))

    row0 = res.rows[0]
    assert row0["raw_command"] == '"Go  to   sinkbasin  9."'
    assert row0["command"] == "go to sinkbasin 9"
    assert row0["is_invalid_action"] is True
    assert row0["is_format_error"] is False
    assert res.summary["invalid_actions"] == 1

    step2_user = api.calls[1]["messages"][1]["content"]
    assert "Last step (step 1)\nCommand: go to sinkbasin 9" in step2_user


def test_step_limit_reached(tmp_path: Path) -> None:
    env = FakeEnv(winning_command=None)
    llm, _ = make_client(tmp_path, cand_json("look"), cand_json("look"), cand_json("look"))

    res = run_episode(env, llm, SAMPLE_GAME, EpisodeConfig(group="M2", max_steps=3))

    assert res.summary["won"] is False
    assert res.summary["steps"] == 3
    assert res.summary["end_reason"] == "step_limit"


def test_llm_errors_propagate_unswallowed(tmp_path: Path) -> None:
    req = httpx.Request("POST", "https://example.com")
    auth_err = openai.AuthenticationError("invalid key", response=httpx.Response(401, request=req), body=None)
    llm_acc, _ = make_client(tmp_path / "acc", auth_err)
    with pytest.raises(AccountError):
        run_episode(FakeEnv(), llm_acc, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=1))

    llm_infra, _ = make_client(tmp_path / "infra", TimeoutError("timed out"))
    with pytest.raises(InfraFailure):
        run_episode(FakeEnv(), llm_infra, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=1))


def test_write_jsonl_atomic_and_load_task_list(tmp_path: Path) -> None:
    dest = tmp_path / "out" / "sample.jsonl"
    write_jsonl_atomic([{"step": 1}, {"step": 2}], dest)
    assert dest.is_file()
    assert not list((tmp_path / "out").glob("*.tmp"))
    loaded = [json.loads(line) for line in dest.read_text(encoding="utf-8").splitlines()]
    assert loaded == [{"step": 1}, {"step": 2}]

    data_dir = tmp_path / "alfworld_data"
    gf1 = data_dir / "json_2.1.1" / "train" / "taskA" / "trial1" / "game.tw-pddl"
    gf2 = data_dir / "json_2.1.1" / "train" / "taskB" / "trial2" / "game.tw-pddl"
    gf1.parent.mkdir(parents=True)
    gf2.parent.mkdir(parents=True)
    gf1.write_text("", encoding="utf-8")
    gf2.write_text("", encoding="utf-8")

    task_file = tmp_path / "tasks.txt"
    task_file.write_text("# header\n\ntaskA/trial1  \n  # skip\ntaskB/trial2\n", encoding="utf-8")
    assert load_task_list(task_file, data_dir, split="train") == [gf1, gf2]

    missing_file = tmp_path / "missing.txt"
    missing_file.write_text("taskA/trial1\nmissing/trial99\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        load_task_list(missing_file, data_dir, split="train")

    empty_file = tmp_path / "empty.txt"
    empty_file.write_text("# only comments\n\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        load_task_list(empty_file, data_dir, split="train")


def test_run_batch_reuses_slot_writes_logs_and_tracks_cache_cost(tmp_path: Path) -> None:
    g1 = Path("json_2.1.1/train/pick_and_place_simple-Laptop-None-Bed-302/trial_1/game.tw-pddl")
    g2 = Path("json_2.1.1/train/pick_clean_then_place_in_recep-Mug-None-DiningTable-1/trial_2/game.tw-pddl")
    env = FakeEnv()
    llm, _ = make_client(tmp_path, cand_json("look"), cand_json("move mug 1 to diningtable 1"))

    logs_dir = tmp_path / "logs"
    summary_path = logs_dir / "summary.jsonl"
    cfg = EpisodeConfig(group="M1", max_steps=1)

    summaries = run_batch(
        [g1, g2],
        llm,
        cfg,
        output_dir=logs_dir,
        summary_path=summary_path,
        env=env,
    )

    assert len(env.reset_calls) == 2
    assert env.closed is False
    assert len(summaries) == 2
    assert [s["won"] for s in summaries] == [False, True]

    for s in summaries:
        log_file = episode_log_path(logs_dir, "M1", s["task_id"], repeat_id=0)
        assert log_file.is_file()
        assert s["log_path"] == log_file.as_posix()

    summary_lines = [json.loads(line) for line in summary_path.read_text(encoding="utf-8").splitlines()]
    assert len(summary_lines) == 2

    agg = summarize_group(summaries)
    assert agg["episodes"] == 2
    assert agg["won"] == 1
    assert agg["success_rate"] == pytest.approx(0.5)
    assert agg["avg_steps"] == pytest.approx(1.0)
    assert agg["total_cost_yuan_nominal"] == pytest.approx(2 * lc.cost_yuan(500, 20))

    # Re-running g1 with a different config_id hits the deterministic LLM cache.
    repeat_summaries = run_batch(
        [g1],
        llm,
        EpisodeConfig(group="M1", config_id="M1-repeat", max_steps=1),
        output_dir=logs_dir,
        env=env,
    )
    rs = repeat_summaries[0]
    assert rs["cache_hits"] == 1
    assert rs["api_calls"] == 0
    assert rs["cost_yuan_nominal"] > 0
    assert rs["cost_yuan_actual"] == 0.0


def test_live_alfworld_episode_with_fake_llm(tmp_path: Path) -> None:
    data_env = os.environ.get("ALFWORLD_DATA")
    if not data_env:
        pytest.skip("ALFWORLD_DATA is not set")
    task_file = Path(__file__).resolve().parent.parent / "configs" / "tasks" / "trial5_train.txt"
    if not task_file.is_file():
        pytest.skip(f"Missing task list: {task_file}")

    gamefile = load_task_list(task_file, data_env, split="train")[0]
    llm, api = make_client(tmp_path, cand_json("look"), cand_json("inventory"))

    with AlfworldSlotEnv() as env:
        res = run_episode(
            env,
            llm,
            gamefile,
            EpisodeConfig(group="M2", max_steps=2),
            data_dir=data_env,
        )

    assert res.summary["steps"] == 2
    assert res.summary["split"] == "train"
    assert res.rows[0]["command"] == "look"
    assert res.rows[1]["command"] == "inventory"
    assert res.rows[0]["is_invalid_action"] is False
    assert res.rows[1]["is_invalid_action"] is False
    assert "Your task is to:" in res.rows[0]["observation"]
    assert len(api.calls) == 2
