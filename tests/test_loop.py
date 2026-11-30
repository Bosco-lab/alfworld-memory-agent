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
from agent.context import TokenizerError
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
from agent.prompts import DEMO_OBS, PROMPT_VERSION


def word_counter(text: str) -> int:
    return len(text.split())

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
    res = run_episode(
        env,
        llm,
        SAMPLE_GAME,
        EpisodeConfig(group="M1", max_steps=10),
        token_counter=word_counter,
    )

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
        "context_kind",
        "budget_tokens",
        "part3_tokens",
        "prompt_tokens_est",
        "prompt_version",
        "history_rounds_total",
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
    assert "summary_text" not in res.rows[0]
    assert "summary_in_prompt" not in res.rows[0]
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

    # M1 wide: keeps last 3 rounds prior to `last` (steps 2..4); 3-round window is NOT truncation.
    env_m1 = FakeEnv(winning_command=None)
    llm_m1, api_m1 = make_client(tmp_path / "m1", *replies)
    res_m1 = run_episode(
        env_m1,
        llm_m1,
        SAMPLE_GAME,
        EpisodeConfig(group="M1", max_steps=6),
        token_counter=word_counter,
    )

    step6_m1_user = api_m1.calls[5]["messages"][1]["content"]
    assert "Step 1\n" not in step6_m1_user
    assert "earlier steps omitted" not in step6_m1_user
    assert "Step 2\n" in step6_m1_user
    assert "Step 4\n" in step6_m1_user
    assert "Last step (step 5)\nCommand: go to countertop 1" in step6_m1_user
    assert res_m1.rows[5]["history_rounds_total"] == 4
    assert res_m1.rows[5]["history_rounds_in_prompt"] == 3
    assert res_m1.rows[5]["history_rounds_omitted"] == 1
    assert res_m1.rows[5]["context_truncated"] is False

    # M1 tight (budget_tokens=45): drops below 3 rounds and marks context_truncated=True.
    env_m1_tight = FakeEnv(winning_command=None)
    llm_m1_tight, api_m1_tight = make_client(tmp_path / "m1_tight", *replies)
    res_m1_tight = run_episode(
        env_m1_tight,
        llm_m1_tight,
        SAMPLE_GAME,
        EpisodeConfig(group="M1", config_id="M1-tight", max_steps=6, budget_tokens=45),
        token_counter=word_counter,
    )
    step6_m1_tight_user = api_m1_tight.calls[5]["messages"][1]["content"]
    assert "Step 2\n" not in step6_m1_tight_user
    assert "Step 3\n" in step6_m1_tight_user
    assert res_m1_tight.rows[5]["history_rounds_in_prompt"] == 2
    assert res_m1_tight.rows[5]["history_rounds_omitted"] == 2
    assert res_m1_tight.rows[5]["context_truncated"] is True

    # M2 wide: keeps all prior rounds (steps 1..4).
    env_m2 = FakeEnv(winning_command=None)
    llm_m2, api_m2 = make_client(tmp_path / "m2", *replies)
    res_m2 = run_episode(
        env_m2,
        llm_m2,
        SAMPLE_GAME,
        EpisodeConfig(group="M2", max_steps=6),
        token_counter=word_counter,
    )

    step6_m2_user = api_m2.calls[5]["messages"][1]["content"]
    assert "Step 1\n" in step6_m2_user
    assert "Step 4\n" in step6_m2_user
    assert "earlier steps omitted" not in step6_m2_user
    assert res_m2.rows[5]["history_rounds_in_prompt"] == 4
    assert res_m2.rows[5]["history_rounds_omitted"] == 0
    assert res_m2.rows[5]["context_truncated"] is False

    # M2 budgeted (budget_tokens=45): keeps steps 3, 4 and marks 2 omitted steps.
    env_m2_cap = FakeEnv(winning_command=None)
    llm_m2_cap, api_m2_cap = make_client(tmp_path / "m2cap", *replies)
    res_m2_cap = run_episode(
        env_m2_cap,
        llm_m2_cap,
        SAMPLE_GAME,
        EpisodeConfig(group="M2", config_id="M2-b45", max_steps=6, budget_tokens=45),
        token_counter=word_counter,
    )

    step6_cap_user = api_m2_cap.calls[5]["messages"][1]["content"]
    assert "[2 earlier steps omitted]" in step6_cap_user
    assert "Step 2\n" not in step6_cap_user
    assert "Step 3\n" in step6_cap_user
    assert res_m2_cap.rows[5]["history_rounds_in_prompt"] == 2
    assert res_m2_cap.rows[5]["history_rounds_omitted"] == 2
    assert res_m2_cap.rows[5]["context_truncated"] is True
    assert res_m2_cap.rows[5]["part3_tokens"] <= 45


def test_format_repair_success_counts_both_calls_single_step(tmp_path: Path) -> None:
    env = FakeEnv(winning_command=None)
    llm, _ = make_client(tmp_path, "not json at all", cand_json("look", thought="recovered"))

    res = run_episode(
        env, llm, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=1), token_counter=word_counter
    )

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

    res = run_episode(
        env, llm, SAMPLE_GAME, EpisodeConfig(group="M2", max_steps=1), token_counter=word_counter
    )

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

    res = run_episode(
        env, llm, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=2), token_counter=word_counter
    )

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

    res = run_episode(
        env, llm, SAMPLE_GAME, EpisodeConfig(group="M2", max_steps=3), token_counter=word_counter
    )

    assert res.summary["won"] is False
    assert res.summary["steps"] == 3
    assert res.summary["end_reason"] == "step_limit"


def test_llm_errors_propagate_unswallowed(tmp_path: Path) -> None:
    req = httpx.Request("POST", "https://example.com")
    auth_err = openai.AuthenticationError("invalid key", response=httpx.Response(401, request=req), body=None)
    llm_acc, _ = make_client(tmp_path / "acc", auth_err)
    with pytest.raises(AccountError):
        run_episode(
            FakeEnv(),
            llm_acc,
            SAMPLE_GAME,
            EpisodeConfig(group="M1", max_steps=1),
            token_counter=word_counter,
        )

    llm_infra, _ = make_client(tmp_path / "infra", TimeoutError("timed out"))
    with pytest.raises(InfraFailure):
        run_episode(
            FakeEnv(),
            llm_infra,
            SAMPLE_GAME,
            EpisodeConfig(group="M1", max_steps=1),
            token_counter=word_counter,
        )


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

    jsonl_file = tmp_path / "tasks.jsonl"
    jsonl_file.write_text(
        json.dumps({"task_id": "taskA/trial1", "split": "train"})
        + "\n\n"
        + json.dumps({"task_id": "taskB/trial2", "split": "train"})
        + "\n",
        encoding="utf-8",
    )
    assert load_task_list(jsonl_file, data_dir, split="train") == [gf1, gf2]

    mismatch_jsonl = tmp_path / "mismatch.jsonl"
    mismatch_jsonl.write_text(
        json.dumps({"task_id": "taskA/trial1", "split": "valid_seen"}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Split mismatch"):
        load_task_list(mismatch_jsonl, data_dir, split="train")

    bad_jsonl = tmp_path / "bad.jsonl"
    bad_jsonl.write_text(json.dumps({"split": "train"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="task_id"):
        load_task_list(bad_jsonl, data_dir, split="train")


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
        token_counter=word_counter,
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
        token_counter=word_counter,
    )
    rs = repeat_summaries[0]
    assert rs["cache_hits"] == 1
    assert rs["api_calls"] == 0
    assert rs["cost_yuan_nominal"] > 0
    assert rs["cost_yuan_actual"] == 0.0


def test_m3_summary_loop_updates_truncates_and_handles_summary_failure(tmp_path: Path) -> None:
    long_summary = " ".join([f"w{i}" for i in range(25)] + ["taildrop"])
    # 3-step M3 episode:
    # Step 1: gen -> sum (26 words > budget 15)
    # Step 2: gen (receives truncated 15-word summary) -> sum fails with length (keeps prev summary)
    # Step 3 (terminal max_steps=3): gen only (skips unused summarizer call)
    env = FakeEnv(winning_command=None)
    llm, api = make_client(
        tmp_path / "m3",
        reply(cand_json("go to cabinet 1"), pt=400, ct=15),
        reply(long_summary, pt=100, ct=30),
        reply(cand_json("look"), pt=420, ct=16),
        reply("truncated output", finish="length", pt=110, ct=280),
        reply(cand_json("inventory"), pt=430, ct=12),
    )

    res = run_episode(
        env,
        llm,
        SAMPLE_GAME,
        EpisodeConfig(group="M3", max_steps=3, budget_tokens=15),
        token_counter=word_counter,
    )

    assert len(api.calls) == 5
    assert res.summary["steps"] == 3
    assert res.summary["llm_calls"] == 5
    assert res.summary["summary_failed_steps"] == 1
    assert res.summary["truncated_steps"] == 2
    assert res.summary["prompt_tokens"] == 400 + 100 + 420 + 110 + 430
    assert res.summary["completion_tokens"] == 15 + 30 + 16 + 280 + 12
    expected_cost = sum(
        [
            lc.cost_yuan(400, 15),
            lc.cost_yuan(100, 30),
            lc.cost_yuan(420, 16),
            lc.cost_yuan(110, 280),
            lc.cost_yuan(430, 12),
        ]
    )
    assert res.summary["cost_yuan_nominal"] == pytest.approx(expected_cost)
    assert res.summary["cost_yuan_actual"] == pytest.approx(expected_cost)

    # Step 1: 2 calls (generate + summary)
    row0, row1, row2 = res.rows
    assert len(row0["llm_calls"]) == 2
    assert row0["context_kind"] == "summary"
    assert row0["context_truncated"] is False
    assert row0["summary_in_prompt"] == "(none)"
    assert row0["summary_text"] == long_summary
    assert row0["summary_failed"] is False

    # Step 2: summary truncated from 26 words down to 15 words; summarizer failed with "length"
    step2_user = api.calls[2]["messages"][1]["content"]
    assert "Summary:\nw0 w1 " in step2_user
    assert "taildrop" not in step2_user
    assert row1["summary_tokens_raw"] == 26
    assert row1["part3_tokens"] == 15
    assert row1["context_truncated"] is True
    assert "taildrop" not in row1["summary_in_prompt"]
    assert len(row1["summary_in_prompt"].split()) == 15
    assert row1["summary_text"] == long_summary
    assert row1["summary_failed"] is True
    assert row1["summary_fail_reason"] == "length"
    assert len(row1["llm_calls"]) == 2

    # Step 3: preserved previous summary; skipped trailing summarizer call at max_steps
    step3_user = api.calls[4]["messages"][1]["content"]
    assert "Summary:\nw0 w1 " in step3_user
    assert row2["summary_in_prompt"] == row1["summary_in_prompt"]
    assert row2["summary_text"] == long_summary
    assert row2["summary_failed"] is False
    assert row2["summary_fail_reason"] is None
    assert len(row2["llm_calls"]) == 1

    # Also verify InfraFailure on summary (e.g. missing usage tokens in error log) & win-step skip.
    infra_outs: list[object] = [reply(cand_json("look"), pt=300, ct=10)]
    infra_outs.extend([TimeoutError("summary timeout")] * 6)
    infra_outs.append(reply(cand_json("move mug 1 to diningtable 1"), pt=310, ct=12))
    llm_inf, api_inf = make_client(tmp_path / "m3_inf", *infra_outs)
    res_inf = run_episode(
        FakeEnv(),
        llm_inf,
        SAMPLE_GAME,
        EpisodeConfig(group="M3", max_steps=5, budget_tokens=15),
        token_counter=word_counter,
    )
    assert res_inf.summary["won"] is True
    assert res_inf.summary["steps"] == 2
    assert res_inf.summary["summary_failed_steps"] == 1
    assert res_inf.summary["prompt_tokens"] == 300 + 310
    assert res_inf.rows[0]["summary_in_prompt"] == "(none)"
    assert res_inf.rows[0]["summary_text"] == ""
    assert res_inf.rows[0]["summary_failed"] is True
    assert res_inf.rows[0]["summary_fail_reason"] == "infra"
    assert len(res_inf.rows[1]["llm_calls"]) == 1  # win step skips summary update
    assert api_inf.calls[-1]["messages"][1]["content"].count("Summary:\n(none)") == 1


def test_live_tokenizer_default_in_run_episode(tmp_path: Path) -> None:
    env = FakeEnv(winning_command=None)
    llm, _ = make_client(tmp_path, cand_json("look"))
    try:
        res = run_episode(env, llm, SAMPLE_GAME, EpisodeConfig(group="M1", max_steps=1))
    except TokenizerError:
        pytest.skip("Qwen tokenizer not cached locally")
    row = res.rows[0]
    assert row["part3_tokens"] >= 1
    assert row["prompt_tokens_est"] > 50
    assert row["prompt_version"] == PROMPT_VERSION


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
            token_counter=word_counter,
        )

    assert res.summary["steps"] == 2
    assert res.summary["split"] == "train"
    assert res.rows[0]["command"] == "look"
    assert res.rows[1]["command"] == "inventory"
    assert res.rows[0]["is_invalid_action"] is False
    assert res.rows[1]["is_invalid_action"] is False
    assert "Your task is to:" in res.rows[0]["observation"]
    assert len(api.calls) == 2


def test_load_task_list_live_official_jsonl_manifests() -> None:
    data_env = os.environ.get("ALFWORLD_DATA")
    if not data_env:
        pytest.skip("ALFWORLD_DATA is not set")
    tasks_dir = Path(__file__).resolve().parent.parent / "configs" / "tasks"
    seen_file = tasks_dir / "valid_seen.jsonl"
    unseen_file = tasks_dir / "valid_unseen.jsonl"
    if not seen_file.is_file() or not unseen_file.is_file():
        pytest.skip("Official JSONL task manifests not present")

    seen = load_task_list(seen_file, data_env, split="valid_seen")
    unseen = load_task_list(unseen_file, data_env, split="valid_unseen")
    assert len(seen) == 140
    assert len(unseen) == 134


def test_b08_retry_cache_and_m3_summary_failure_accounting(tmp_path: Path) -> None:
    from eval.cli import aggregate, trajectory_summary, validate

    # 1. Retry-then-success keeps api_calls=1, request_attempts=2, cost_unknown=False,
    # and subsequent repeat hits cache with actual cost=0.0 and request_attempts=0.
    llm_retry, _ = make_client(
        tmp_path / "retry",
        TimeoutError("transient 1"),
        reply(cand_json("move mug 1 to diningtable 1"), pt=500, ct=20),
    )
    res_retry = run_episode(
        FakeEnv(),
        llm_retry,
        SAMPLE_GAME,
        EpisodeConfig(group="M1", max_steps=1),
        token_counter=word_counter,
    )
    assert res_retry.summary["won"] is True
    assert res_retry.summary["llm_calls"] == 1
    assert res_retry.summary["api_calls"] == 1
    assert res_retry.summary["cache_hits"] == 0
    assert res_retry.summary["failed_calls"] == 0
    assert res_retry.summary["request_attempts"] == 2
    assert res_retry.summary["cost_unknown"] is False
    assert res_retry.summary["unknown_cost_calls"] == 0
    assert res_retry.summary["cost_yuan_actual"] == pytest.approx(lc.cost_yuan(500, 20))

    res_cached = run_episode(
        FakeEnv(),
        llm_retry,
        SAMPLE_GAME,
        EpisodeConfig(group="M1", config_id="M1-cached", max_steps=1),
        token_counter=word_counter,
    )
    assert res_cached.summary["llm_calls"] == 1
    assert res_cached.summary["api_calls"] == 0
    assert res_cached.summary["cache_hits"] == 1
    assert res_cached.summary["request_attempts"] == 0
    assert res_cached.summary["cost_yuan_actual"] == 0.0
    assert res_cached.summary["cost_unknown"] is False

    # 2. M3 summary InfraFailure: known generation cost preserved as lower bound,
    # unknown summary call flagged separately, and eval.cli.validate reports 0 issues.
    outs: list[object] = [reply(cand_json("look"), pt=300, ct=10)]
    outs.extend([TimeoutError("summary timeout")] * lc.MAX_ATTEMPTS)
    outs.append(reply(cand_json("move mug 1 to diningtable 1"), pt=310, ct=12))
    llm_m3, _ = make_client(tmp_path / "m3_b08", *outs)
    res_m3 = run_episode(
        FakeEnv(),
        llm_m3,
        SAMPLE_GAME,
        EpisodeConfig(group="M3", max_steps=3),
        token_counter=word_counter,
    )
    row0, row1 = res_m3.rows
    assert row0["cost_yuan_actual"] == pytest.approx(lc.cost_yuan(300, 10))
    assert row0["cost_unknown"] is True
    assert row0["unknown_cost_calls"] == 1
    assert row0["failed_calls"] == 1
    assert row0["request_attempts"] == 1 + lc.MAX_ATTEMPTS
    assert row1["cost_unknown"] is False
    assert row1["unknown_cost_calls"] == 0

    assert res_m3.summary["llm_calls"] == 2
    assert res_m3.summary["api_calls"] == 2
    assert res_m3.summary["cache_hits"] == 0
    assert res_m3.summary["failed_calls"] == 1
    assert res_m3.summary["request_attempts"] == 2 + lc.MAX_ATTEMPTS
    assert res_m3.summary["cost_unknown"] is True
    assert res_m3.summary["unknown_cost_calls"] == 1
    assert res_m3.summary["cost_yuan_actual"] == pytest.approx(
        lc.cost_yuan(300, 10) + lc.cost_yuan(310, 12)
    )

    assert validate(res_m3.rows, "trajectory") == []
    assert validate([res_m3.summary], "summary") == []
    evaluated = trajectory_summary(res_m3.rows, max_steps=3)[0]
    assert evaluated["llm_calls"] == 2
    assert evaluated["call_records"] == 3
    assert evaluated["failed_calls"] == 1
    assert aggregate([res_m3.summary])[0]["total_api_calls"] == 2



def test_summarize_call_logs_http_429_accounting():
    from agent.loop import summarize_call_logs

    mixed = [
        {"cached": False, "attempts": 3, "http_429_count": 1, "input_tokens": 100, "output_tokens": 10, "cost_yuan": 0.0001, "cost_yuan_nominal": 0.0001},
        {"cached": False, "failed": True, "usage_unknown": True, "attempts": 5, "http_429_count": 2},
        {"cached": True, "attempts": 0, "http_429_count": 0, "input_tokens": 100, "output_tokens": 10, "cost_yuan": 0.0, "cost_yuan_nominal": 0.0001},
    ]
    res = summarize_call_logs(mixed)
    assert res["request_attempts"] == 8
    assert res["http_429_count"] == 3
    assert res["http_429_unknown"] is False
    assert res["http_429_unknown_calls"] == 0
    assert res["http_429_rate"] == pytest.approx(3 / 8)

    with_missing = mixed + [{"cached": False, "attempts": 1, "input_tokens": 10, "output_tokens": 2, "cost_yuan": 0.0001, "cost_yuan_nominal": 0.0001}]
    res_unk = summarize_call_logs(with_missing)
    assert res_unk["http_429_count"] == 3
    assert res_unk["http_429_unknown"] is True
    assert res_unk["http_429_unknown_calls"] == 1
    assert res_unk["http_429_rate"] is None

    cache_only = [{"cached": True, "attempts": 0, "http_429_count": 0, "input_tokens": 10, "output_tokens": 2, "cost_yuan": 0.0, "cost_yuan_nominal": 0.0001}]
    res_cache = summarize_call_logs(cache_only)
    assert res_cache["request_attempts"] == 0
    assert res_cache["http_429_count"] == 0
    assert res_cache["http_429_unknown"] is False
    assert res_cache["http_429_rate"] is None
