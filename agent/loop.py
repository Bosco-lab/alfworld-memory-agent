"""Single-episode agent loop and batch runner for M1/M2/M3 (Member A).

Connects ``agent.env.AlfworldSlotEnv``, ``agent.context.ContextBuilder``,
``agent.generator.Generator`` / ``Summarizer``, and ``agent.llm_client.LLMClient``.
Outputs step-level JSONL logs and episode summaries aligned with Section 3.4 / 4.4 / 5.7
of the project proposal.

Usage example::

    python -m agent.loop --groups M1 M2 M3 --tasks configs/tasks/trial5_train.txt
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

from agent.context import ContextBuilder, MemoryRenderer, get_counter, summary_budget
from agent.env import AlfworldSlotEnv, normalize_command, parse_game_metadata
from agent.generator import Generator, Summarizer
from agent.llm_client import LLMClient
from agent.llm_client import cost_yuan as llm_cost_yuan
from agent.prompts import (
    Round,
    make_plan_line,
    split_initial_observation,
)

SCHEMA_VERSION = "loop-v1"


class InputTokenSpikeError(RuntimeError):
    """Raised before an API call when estimated input tokens exceed configured limit."""

    def __init__(self, purpose: str, estimated_tokens: int, limit: float) -> None:
        self.purpose = purpose
        self.estimated_tokens = estimated_tokens
        self.limit = limit
        super().__init__(
            f"input_token_spike (pre-call): purpose={purpose} {estimated_tokens} > {limit:.1f}"
        )


DEFAULT_MAX_STEPS = 100


@dataclass
class EpisodeConfig:
    """Configuration for a single agent episode run."""

    group: str
    config_id: str | None = None
    k: int = 1
    thought: bool = True
    max_steps: int = DEFAULT_MAX_STEPS
    budget_tokens: int | None = None
    repeat_id: int = 0
    enabled_rules: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        from agent.verifier_settings import normalize_enabled_rules
        self.enabled_rules = normalize_enabled_rules(self.enabled_rules, group=self.group)
        if self.budget_tokens is not None and self.budget_tokens <= 0:
            raise ValueError("budget_tokens must be a positive integer or None")

    @property
    def resolved_config_id(self) -> str:
        return self.config_id or self.group


@dataclass
class EpisodeResult:
    """Outputs produced by a single episode execution."""

    rows: list[dict[str, Any]]
    summary: dict[str, Any]


def _is_nonbool_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def summarize_call_logs(calls: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate token, cost, logical call, attempt, and HTTP 429 counts across call logs."""
    prompt_tokens = 0
    completion_tokens = 0
    cost_nominal = 0.0
    cost_actual = 0.0
    unknown_cost_calls = 0
    api_calls = 0
    cache_hits = 0
    failed_calls = 0
    request_attempts = 0
    http_429_count = 0
    http_429_unknown_calls = 0

    for call in calls:
        cached = call.get("cached")
        attempts = call.get("attempts")
        if _is_nonbool_int(attempts) and attempts > 0:
            request_attempts += attempts

        if cached is not True:
            c429 = call.get("http_429_count")
            has_429 = _is_nonbool_int(c429) and c429 >= 0
            has_att = _is_nonbool_int(attempts) and attempts >= 0
            if has_429:
                http_429_count += c429
            if not has_429 or not has_att:
                http_429_unknown_calls += 1

        in_tok = call.get("input_tokens")
        out_tok = call.get("output_tokens")
        if _is_nonbool_int(in_tok) and in_tok >= 0:
            prompt_tokens += in_tok
        if _is_nonbool_int(out_tok) and out_tok >= 0:
            completion_tokens += out_tok

        usage_unknown = bool(call.get("usage_unknown"))
        if (
            not usage_unknown
            and call.get("cost_yuan") is not None
            and call.get("cost_yuan_nominal") is not None
        ):
            cost_nominal += float(call["cost_yuan_nominal"])
            cost_actual += float(call["cost_yuan"])
        elif (
            not usage_unknown
            and _is_nonbool_int(in_tok)
            and in_tok >= 0
            and _is_nonbool_int(out_tok)
            and out_tok >= 0
        ):
            nom = float(llm_cost_yuan(in_tok, out_tok))
            cost_nominal += nom
            cost_actual += 0.0 if call.get("cached") is True else nom
        else:
            unknown_cost_calls += 1

        if cached is True:
            cache_hits += 1
        elif cached is False and not call.get("error_category") and not call.get("failed"):
            api_calls += 1
        else:
            failed_calls += 1

    http_429_unknown = http_429_unknown_calls > 0
    http_429_rate = (
        None
        if (request_attempts <= 0 or http_429_unknown)
        else (http_429_count / request_attempts)
    )
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "cost_yuan_nominal": cost_nominal,
        "cost_yuan_actual": cost_actual,
        "cost_unknown": unknown_cost_calls > 0,
        "unknown_cost_calls": unknown_cost_calls,
        "llm_calls": api_calls + cache_hits,
        "api_calls": api_calls,
        "cache_hits": cache_hits,
        "failed_calls": failed_calls,
        "request_attempts": request_attempts,
        "http_429_count": http_429_count,
        "http_429_unknown": http_429_unknown,
        "http_429_unknown_calls": http_429_unknown_calls,
        "http_429_rate": http_429_rate,
    }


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
    """Resolve ``game.tw-pddl`` paths from a ``.txt`` or ``.jsonl`` task list."""
    task_path = Path(task_file)
    data_root = Path(data_dir).expanduser().resolve()
    is_jsonl = task_path.suffix.lower() == ".jsonl"
    gamefiles: list[Path] = []

    with task_path.open("r", encoding="utf-8") as f:
        for line_no, raw_line in enumerate(f, 1):
            line = raw_line.strip()
            if not line:
                continue
            if is_jsonl:
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError(
                        f"Expected JSON object at {task_path}:{line_no}, got {type(record).__name__}"
                    )
                task_id = record.get("task_id")
                if not isinstance(task_id, str) or not task_id.strip():
                    raise ValueError(f"Missing non-empty 'task_id' at {task_path}:{line_no}")
                task_id = task_id.strip()
                rec_split = record.get("split")
                if rec_split is not None and rec_split != split:
                    raise ValueError(
                        f"Split mismatch at {task_path}:{line_no}: expected {split!r}, got {rec_split!r}"
                    )
            else:
                if line.startswith("#"):
                    continue
                task_id = line

            gf = data_root / "json_2.1.1" / split / task_id / "game.tw-pddl"
            if not gf.is_file():
                raise FileNotFoundError(f"Gamefile not found for task {task_id!r}: {gf}")
            gamefiles.append(gf)

    if not gamefiles:
        raise FileNotFoundError(f"No tasks found in task list: {task_path}")
    return gamefiles


def run_episode(
    env: Any,
    llm: LLMClient,
    gamefile: str | Path,
    config: EpisodeConfig,
    *,
    data_dir: str | Path | None = None,
    plan_fn: Callable[[str], str] = make_plan_line,
    token_counter: Callable[[str], int] | None = None,
    memory_renderer: MemoryRenderer | None = None,
    before_llm_call: Callable[[str, int], None] | None = None,
) -> EpisodeResult:
    """Execute one ALFWorld episode for M1/M2/M3 and return step rows + summary."""
    ctx = ContextBuilder(
        group=config.group,
        budget_tokens=config.budget_tokens,
        k=config.k,
        thought=config.thought,
        counter=token_counter,
        memory_renderer=memory_renderer,
    )
    if ctx.kind not in ("recent", "history", "summary"):
        raise NotImplementedError(
            f"Group {config.group!r} (kind={ctx.kind!r}) requires memory/verifier modules not yet integrated"
        )

    t0 = time.monotonic()
    meta = parse_game_metadata(gamefile, data_dir=data_dir)
    cfg_id = config.resolved_config_id
    run_key = f"{cfg_id}:{meta['task_id']}:r{config.repeat_id}"

    state = env.reset_task(gamefile)
    initial_obs = state["feedback"]
    room, task = split_initial_observation(initial_obs)
    plan = plan_fn(task)

    generator = Generator(llm, k=config.k, thought=config.thought)
    summarizer = Summarizer(llm) if ctx.kind == "summary" else None
    summary_text = ""
    observation = initial_obs
    admissible_before = list(state["admissible_commands"])
    history: list[Round] = []
    rows: list[dict[str, Any]] = []
    end_reason = "step_limit"

    for step_idx in range(1, config.max_steps + 1):
        if state["won"]:
            end_reason = "won"
            break

        last_round = history[-1] if history else None
        if ctx.kind == "summary":
            ctx_res = ctx.build(
                task=task,
                room=room,
                plan=plan,
                last=last_round,
                admissible=admissible_before,
                step=step_idx,
                summary=summary_text,
            )
        else:
            rounds_before = history[:-1]
            ctx_res = ctx.build(
                task=task,
                room=room,
                plan=plan,
                rounds=rounds_before,
                last=last_round,
                admissible=admissible_before,
                step=step_idx,
            )

        if before_llm_call is not None:
            before_llm_call("generate", ctx_res.prompt_tokens_est)

        # Let LLMError subclasses propagate so runner / caller can classify them.
        gen_res = generator.generate(
            ctx_res.messages,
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

        summary_failed = False
        summary_fail_reason: str | None = None
        summary_calls: list[dict[str, Any]] = []
        episode_over = bool(out["won"]) or bool(out["done"]) or step_idx >= config.max_steps
        if summarizer is not None and not episode_over:
            sum_res = summarizer.update(
                summary_text,
                task=task,
                plan=plan,
                step=step_idx,
                command=out["command"],
                feedback=out["feedback"],
                budget_tokens=summary_budget(config.budget_tokens),
                task_id=meta["task_id"],
                repeat_id=config.repeat_id,
            )
            summary_text = sum_res.text
            summary_failed = sum_res.failed
            summary_fail_reason = sum_res.reason
            summary_calls = list(sum_res.calls)

        step_calls = [*gen_res.calls, *summary_calls]
        step_acc = summarize_call_logs(step_calls)

        row: dict[str, Any] = {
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
            **ctx_res.to_log(),
            "llm_thought": gen_res.thought,
            "candidates": [c.to_dict() for c in gen_res.candidates],
            "candidates_normalized": [
                normalize_command(c.command) for c in gen_res.candidates
            ],
            "repaired": gen_res.repaired,
            "is_format_error": gen_res.format_error,
            "parse_errors": list(gen_res.errors),
            "llm_calls": step_calls,
            "prompt_tokens": step_acc["prompt_tokens"],
            "completion_tokens": step_acc["completion_tokens"],
            "cost_cny": step_acc["cost_yuan_nominal"],
            "cost_yuan_nominal": step_acc["cost_yuan_nominal"],
            "cost_yuan_actual": step_acc["cost_yuan_actual"],
            "cost_unknown": step_acc["cost_unknown"],
            "unknown_cost_calls": step_acc["unknown_cost_calls"],
            "failed_calls": step_acc["failed_calls"],
            "request_attempts": step_acc["request_attempts"],
        }
        if summarizer is not None:
            row["summary_in_prompt"] = ctx_res.part3_text
            row["summary_text"] = summary_text
            row["summary_failed"] = summary_failed
            row["summary_fail_reason"] = summary_fail_reason
        rows.append(row)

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
    ep_acc = summarize_call_logs(all_calls)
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
        "llm_calls": ep_acc["llm_calls"],
        "api_calls": ep_acc["api_calls"],
        "cache_hits": ep_acc["cache_hits"],
        "failed_calls": ep_acc["failed_calls"],
        "request_attempts": ep_acc["request_attempts"],
        "http_429_count": ep_acc["http_429_count"],
        "http_429_unknown": ep_acc["http_429_unknown"],
        "http_429_unknown_calls": ep_acc["http_429_unknown_calls"],
        "http_429_rate": ep_acc["http_429_rate"],
        "prompt_tokens": ep_acc["prompt_tokens"],
        "completion_tokens": ep_acc["completion_tokens"],
        "total_tokens": ep_acc["total_tokens"],
        "cost_yuan_nominal": ep_acc["cost_yuan_nominal"],
        "cost_yuan_actual": ep_acc["cost_yuan_actual"],
        "cost_unknown": ep_acc["cost_unknown"],
        "unknown_cost_calls": ep_acc["unknown_cost_calls"],
        "format_error_steps": sum(1 for row in rows if row["is_format_error"]),
        "repaired_steps": sum(1 for row in rows if row["repaired"]),
        "invalid_actions": sum(1 for row in rows if row["is_invalid_action"]),
        "truncated_steps": sum(1 for row in rows if row.get("context_truncated")),
        "summary_failed_steps": sum(1 for row in rows if row.get("summary_failed")),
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
    token_counter: Callable[[str], int] | None = None,
    memory_renderer: MemoryRenderer | None = None,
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
                token_counter=token_counter,
                memory_renderer=memory_renderer,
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
            "truncated_steps": 0,
            "summary_failed_steps": 0,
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
        "truncated_steps": sum(int(s.get("truncated_steps") or 0) for s in summaries),
        "summary_failed_steps": sum(int(s.get("summary_failed_steps") or 0) for s in summaries),
    }


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--groups",
        nargs="+",
        default=["M1", "M2"],
        choices=("M1", "M2", "M3"),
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
        default=DEFAULT_MAX_STEPS,
        help="Max environment steps per episode (default: %(default)s)",
    )
    parser.add_argument(
        "--budget-tokens",
        type=int,
        default=None,
        help="Optional part-3 token budget for context truncation (default: None = wide)",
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
        default=Path("logs/trial_m1m2_s100"),
        help="Directory for JSONL logs (default: logs/trial_m1m2_s100)",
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
    if args.budget_tokens is not None and args.budget_tokens <= 0:
        parser.error("--budget-tokens must be >= 1")

    data_dir = args.data_dir.expanduser().resolve()
    gamefiles = load_task_list(args.tasks, data_dir, split=args.split)
    summary_path = args.summary_out or (args.output_dir / "summary.jsonl")

    counter = get_counter()
    llm = LLMClient(token_counter=counter.count_messages)
    group_stats: dict[str, dict[str, Any]] = {}

    with AlfworldSlotEnv() as env:
        for group in args.groups:
            cfg = EpisodeConfig(
                group=group,
                max_steps=args.max_steps,
                budget_tokens=args.budget_tokens,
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
                token_counter=counter,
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
