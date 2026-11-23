"""Single-episode agent loop and batch runner for M1/M2 (Member A, M1).

Connects ``agent.env.AlfworldSlotEnv``, ``agent.prompts``, ``agent.generator.Generator``,
and ``agent.llm_client.LLMClient``. Outputs step-level JSONL logs and episode summaries
aligned with Section 4.4 / 5.7 of the project proposal.

Usage example::

    python -m agent.loop --groups M1 M2 --tasks configs/tasks/trial5_train.txt
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.env import AlfworldSlotEnv, normalize_command, parse_game_metadata
from agent.generator import Generator
from agent.llm_client import LLMClient
from agent.prompts import (
    Round,
    build_messages,
    make_plan_line,
    split_initial_observation,
)

SCHEMA_VERSION = "loop-v1"


@dataclass
class EpisodeConfig:
    """Configuration for a single agent episode run."""

    group: str
    config_id: str | None = None
    k: int = 1
    thought: bool = True
    max_steps: int = 50
    max_rounds: int | None = None
    repeat_id: int = 0

    @property
    def resolved_config_id(self) -> str:
        return self.config_id or self.group


@dataclass
class EpisodeResult:
    """Outputs produced by a single episode execution."""

    rows: list[dict[str, Any]]
    summary: dict[str, Any]


def write_jsonl_atomic(rows: Sequence[dict[str, Any]], dest: Path) -> None:
    """Write JSONL rows to ``dest.tmp`` and atomically replace ``dest``."""
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(target.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp_path, target)


def append_jsonl_line(row: dict[str, Any], dest: Path) -> None:
    """Append a single JSON object line to ``dest``."""
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def episode_log_path(
    output_dir: Path,
    config_id: str,
    task_id: str,
    repeat_id: int = 0,
) -> Path:
    """Return canonical per-episode log path under ``output_dir/config_id``."""
    safe_id = task_id.replace("/", "__")
    return Path(output_dir) / config_id / f"{safe_id}_r{repeat_id}.jsonl"


def load_task_list(
    task_file: str | Path,
    data_dir: str | Path,
    split: str = "train",
) -> list[Path]:
    """Resolve ``game.tw-pddl`` paths from a task ID list file."""
    task_path = Path(task_file)
    data_root = Path(data_dir).expanduser().resolve()
    gamefiles: list[Path] = []

    with task_path.open("r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            gf = data_root / "json_2.1.1" / split / line / "game.tw-pddl"
            if not gf.is_file():
                raise FileNotFoundError(f"Gamefile not found for task {line!r}: {gf}")
            gamefiles.append(gf)

    if not gamefiles:
        raise FileNotFoundError(f"No tasks found in task list: {task_path}")
    return gamefiles


def _history_window_stats(
    n_rounds: int,
    group: str,
    max_rounds: int | None,
) -> tuple[int, int]:
    if group == "M1":
        kept = min(n_rounds, 3)
        return kept, n_rounds - kept
    if group == "M2":
        if max_rounds is None:
            return n_rounds, 0
        kept = min(n_rounds, max(max_rounds, 0))
        return kept, n_rounds - kept
    raise ValueError(f"Unsupported group for loop.py: {group!r}")


def run_episode(
    env: Any,
    llm: LLMClient,
    gamefile: str | Path,
    config: EpisodeConfig,
    *,
    data_dir: str | Path | None = None,
    plan_fn: Callable[[str], str] = make_plan_line,
) -> EpisodeResult:
    """Execute one ALFWorld episode for M1/M2 and return step rows + summary."""
    if config.group not in ("M1", "M2"):
        raise ValueError(f"Unsupported group for loop.py: {config.group!r}")

    t0 = time.monotonic()
    meta = parse_game_metadata(gamefile, data_dir=data_dir)
    cfg_id = config.resolved_config_id
    run_key = f"{cfg_id}:{meta['task_id']}:r{config.repeat_id}"

    state = env.reset_task(gamefile)
    initial_obs = state["feedback"]
    room, task = split_initial_observation(initial_obs)
    plan = plan_fn(task)

    generator = Generator(llm, k=config.k, thought=config.thought)
    observation = initial_obs
    admissible_before = list(state["admissible_commands"])
    history: list[Round] = []
    rows: list[dict[str, Any]] = []
    end_reason = "step_limit"

    for step_idx in range(1, config.max_steps + 1):
        if state["won"]:
            end_reason = "won"
            break

        rounds_before = history[:-1]
        last_round = history[-1] if history else None
        kept_rounds, omitted_rounds = _history_window_stats(
            len(rounds_before), config.group, config.max_rounds
        )

        messages = build_messages(
            group=config.group,
            k=config.k,
            thought=config.thought,
            task=task,
            room=room,
            plan=plan,
            rounds=rounds_before,
            last=last_round,
            admissible=admissible_before,
            step=step_idx,
            max_rounds=config.max_rounds,
        )

        # Let LLMError subclasses propagate so runner / caller can classify them.
        gen_res = generator.generate(
            messages,
            task_id=meta["task_id"],
            repeat_id=config.repeat_id,
            step=step_idx,
        )

        raw_cmd = gen_res.first_command
        ts = int(time.time())
        out = env.step(raw_cmd)

        # Format-error fallback ("look") does not count as an invalid action (Spec 3.5).
        is_invalid = False if gen_res.format_error else bool(out["is_invalid_action"])

        history.append(
            Round(
                step=step_idx,
                command=out["command"],
                feedback=out["feedback"],
                thought=gen_res.thought,
            )
        )

        prompt_tokens = sum(int(c["input_tokens"]) for c in gen_res.calls)
        completion_tokens = sum(int(c["output_tokens"]) for c in gen_res.calls)
        cost_nominal = sum(float(c["cost_yuan_nominal"]) for c in gen_res.calls)
        cost_actual = sum(float(c["cost_yuan"]) for c in gen_res.calls)

        rows.append(
            {
                "schema_version": SCHEMA_VERSION,
                "log_source": "agent_loop",
                "run_key": run_key,
                "config_id": cfg_id,
                "group": config.group,
                "split": meta["split"],
                "task_id": meta["task_id"],
                "task_type": meta["task_type"],
                "repeat_id": config.repeat_id,
                "gamefile": meta["gamefile"],
                "step": step_idx,
                "timestamp": ts,
                "observation": observation,
                "admissible_commands_before": list(admissible_before),
                "at": None,
                "holding": None,
                "raw_command": out["raw_command"],
                "command": out["command"],
                "feedback": out["feedback"],
                "admissible_commands": list(out["admissible_commands"]),
                "won": bool(out["won"]),
                "done": bool(out["done"]),
                "is_invalid_action": is_invalid,
                "inconsistency": {"holding": None, "location": None, "open": None},
                "history_rounds_in_prompt": kept_rounds,
                "history_rounds_omitted": omitted_rounds,
                "context_truncated": omitted_rounds > 0,
                "llm_thought": gen_res.thought,
                "candidates": [c.to_dict() for c in gen_res.candidates],
                "candidates_normalized": [
                    normalize_command(c.command) for c in gen_res.candidates
                ],
                "repaired": gen_res.repaired,
                "is_format_error": gen_res.format_error,
                "parse_errors": list(gen_res.errors),
                "llm_calls": list(gen_res.calls),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cost_cny": cost_nominal,
                "cost_yuan_nominal": cost_nominal,
                "cost_yuan_actual": cost_actual,
            }
        )

        state = out
        observation = out["feedback"]
        admissible_before = list(out["admissible_commands"])

        if out["won"]:
            end_reason = "won"
            break
        if out["done"]:
            end_reason = "done"
            break

    all_calls = [c for row in rows for c in row["llm_calls"]]
    total_prompt = sum(int(row["prompt_tokens"]) for row in rows)
    total_completion = sum(int(row["completion_tokens"]) for row in rows)
    won = bool(rows[-1]["won"]) if rows else bool(state.get("won", False))

    summary: dict[str, Any] = {
        "run_key": run_key,
        "config_id": cfg_id,
        "group": config.group,
        "split": meta["split"],
        "task_id": meta["task_id"],
        "task_type": meta["task_type"],
        "repeat_id": config.repeat_id,
        "gamefile": meta["gamefile"],
        "won": won,
        "steps": len(rows),
        "end_reason": end_reason,
        "llm_calls": len(all_calls),
        "api_calls": sum(1 for c in all_calls if not c.get("cached")),
        "cache_hits": sum(1 for c in all_calls if c.get("cached")),
        "prompt_tokens": total_prompt,
        "completion_tokens": total_completion,
        "total_tokens": total_prompt + total_completion,
        "cost_yuan_nominal": sum(float(row["cost_yuan_nominal"]) for row in rows),
        "cost_yuan_actual": sum(float(row["cost_yuan_actual"]) for row in rows),
        "format_error_steps": sum(1 for row in rows if row["is_format_error"]),
        "repaired_steps": sum(1 for row in rows if row["repaired"]),
        "invalid_actions": sum(1 for row in rows if row["is_invalid_action"]),
        "elapsed_s": round(time.monotonic() - t0, 3),
    }
    return EpisodeResult(rows=rows, summary=summary)


def run_batch(
    gamefiles: Sequence[Path],
    llm: LLMClient,
    config: EpisodeConfig,
    *,
    data_dir: str | Path | None = None,
    output_dir: Path | None = None,
    summary_path: Path | None = None,
    env: Any = None,
    plan_fn: Callable[[str], str] = make_plan_line,
) -> list[dict[str, Any]]:
    """Run ``gamefiles`` sequentially on a single reused environment slot."""
    summaries: list[dict[str, Any]] = []

    def _run_on(active_env: Any) -> None:
        for gf in gamefiles:
            result = run_episode(
                active_env,
                llm,
                gf,
                config,
                data_dir=data_dir,
                plan_fn=plan_fn,
            )
            if output_dir is not None:
                log_file = episode_log_path(
                    output_dir,
                    config.resolved_config_id,
                    result.summary["task_id"],
                    config.repeat_id,
                )
                write_jsonl_atomic(result.rows, log_file)
                result.summary["log_path"] = log_file.as_posix()
            if summary_path is not None:
                append_jsonl_line(result.summary, summary_path)
            summaries.append(result.summary)

    if env is None:
        with AlfworldSlotEnv() as slot_env:
            _run_on(slot_env)
    else:
        _run_on(env)

    return summaries


def summarize_group(summaries: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Compute aggregate episode metrics for a group run."""
    n = len(summaries)
    if n == 0:
        return {
            "episodes": 0,
            "won": 0,
            "success_rate": 0.0,
            "avg_steps": 0.0,
            "avg_prompt_tokens": 0.0,
            "avg_completion_tokens": 0.0,
            "avg_total_tokens": 0.0,
            "avg_cost_yuan_nominal": 0.0,
            "total_cost_yuan_nominal": 0.0,
            "total_cost_yuan_actual": 0.0,
            "format_error_steps": 0,
            "repaired_steps": 0,
            "invalid_actions": 0,
        }

    won_count = sum(1 for s in summaries if s.get("won"))
    total_nominal = sum(float(s["cost_yuan_nominal"]) for s in summaries)
    total_actual = sum(float(s["cost_yuan_actual"]) for s in summaries)
    return {
        "episodes": n,
        "won": won_count,
        "success_rate": won_count / n,
        "avg_steps": sum(int(s["steps"]) for s in summaries) / n,
        "avg_prompt_tokens": sum(int(s["prompt_tokens"]) for s in summaries) / n,
        "avg_completion_tokens": sum(int(s["completion_tokens"]) for s in summaries) / n,
        "avg_total_tokens": sum(int(s["total_tokens"]) for s in summaries) / n,
        "avg_cost_yuan_nominal": total_nominal / n,
        "total_cost_yuan_nominal": total_nominal,
        "total_cost_yuan_actual": total_actual,
        "format_error_steps": sum(int(s["format_error_steps"]) for s in summaries),
        "repaired_steps": sum(int(s["repaired_steps"]) for s in summaries),
        "invalid_actions": sum(int(s["invalid_actions"]) for s in summaries),
    }


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--groups",
        nargs="+",
        default=["M1", "M2"],
        choices=("M1", "M2"),
        help="Experiment groups to run (default: M1 M2)",
    )
    parser.add_argument(
        "--tasks",
        type=Path,
        default=Path("configs/tasks/trial5_train.txt"),
        help="Path to task ID list file (default: configs/tasks/trial5_train.txt)",
    )
    parser.add_argument(
        "--split",
        default="train",
        help="ALFWorld split folder under json_2.1.1 (default: train)",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=50,
        help="Max environment steps per episode (default: 50)",
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=None,
        help="Optional M2 history round cap (default: None = full history)",
    )
    parser.add_argument(
        "--repeat-id",
        type=int,
        default=0,
        help="Repeat ID for run_key and seed (default: 0)",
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
        default=Path("logs/trial_m1m2"),
        help="Directory for JSONL logs (default: logs/trial_m1m2)",
    )
    parser.add_argument(
        "--summary-out",
        type=Path,
        default=None,
        help="Path for summary JSONL (default: <output-dir>/summary.jsonl)",
    )
    args = parser.parse_args(argv)

    if not args.data_dir:
        parser.error("Set ALFWORLD_DATA or pass --data-dir")

    data_dir = args.data_dir.expanduser().resolve()
    gamefiles = load_task_list(args.tasks, data_dir, split=args.split)
    summary_path = args.summary_out or (args.output_dir / "summary.jsonl")

    llm = LLMClient()
    group_stats: dict[str, dict[str, Any]] = {}

    with AlfworldSlotEnv() as env:
        for group in args.groups:
            cfg = EpisodeConfig(
                group=group,
                max_steps=args.max_steps,
                max_rounds=args.max_rounds,
                repeat_id=args.repeat_id,
            )
            summaries = run_batch(
                gamefiles,
                llm,
                cfg,
                data_dir=data_dir,
                output_dir=args.output_dir,
                summary_path=summary_path,
                env=env,
            )
            for s in summaries:
                print(
                    f"[{s['config_id']}] task={s['task_id']} won={s['won']} "
                    f"steps={s['steps']} end={s['end_reason']} "
                    f"tokens={s['prompt_tokens']}+{s['completion_tokens']} "
                    f"cost_nom={s['cost_yuan_nominal']:.5f} "
                    f"fmt_err={s['format_error_steps']} inv={s['invalid_actions']}"
                )
            group_stats[group] = summarize_group(summaries)

    print("\n=== Group Summary ===")
    for group, st in group_stats.items():
        print(
            f"{group}: won={st['won']}/{st['episodes']} ({st['success_rate']:.1%}) | "
            f"avg_steps={st['avg_steps']:.1f} | "
            f"avg_tokens={st['avg_prompt_tokens']:.0f}+{st['avg_completion_tokens']:.0f}"
            f"={st['avg_total_tokens']:.0f} | "
            f"avg_cost_nom={st['avg_cost_yuan_nominal']:.5f} RMB | "
            f"total_actual={st['total_cost_yuan_actual']:.5f} RMB | "
            f"fmt_err={st['format_error_steps']} inv={st['invalid_actions']}"
        )
        if st["episodes"] > 0 and st["won"] == 0:
            print(
                f"WARNING: {group} had 0 wins across {st['episodes']} episodes "
                "(possible floor effect; inspect failure modes per Proposal 5.3).",
                file=sys.stderr,
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
