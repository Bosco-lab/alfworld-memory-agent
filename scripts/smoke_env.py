"""Run handcoded expert and/or random baseline episodes and write JSONL logs.

Usage examples:
    python scripts/smoke_env.py --policy both --episodes 1 --output-dir logs/samples
    python scripts/smoke_env.py --policy handcoded --episodes 20 --output-dir logs/handcoded
    python scripts/smoke_env.py --policy random --episodes 20 --output-dir logs/random
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

# Allow running directly via `python scripts/smoke_env.py` from repo root.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.env import AlfworldSlotEnv, parse_game_metadata

SCHEMA_VERSION = "ae-sample-v2-draft"


def list_train_games(data_dir: Path) -> list[Path]:
    """Return sorted training game.tw-pddl files under ``json_2.1.1/train``."""
    train_root = data_dir / "json_2.1.1" / "train"
    games = sorted(train_root.glob("*/*/game.tw-pddl"))
    if not games:
        raise FileNotFoundError(
            f"No game.tw-pddl found under {train_root}. Check ALFWORLD_DATA."
        )
    return games


def run_episode(
    env: AlfworldSlotEnv,
    gamefile: Path,
    policy: str,
    *,
    data_dir: Path,
    max_steps: int = 50,
    rng: random.Random | None = None,
    config_id: str | None = None,
    repeat_id: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run one episode with ``handcoded`` or ``random`` policy and return JSONL rows."""
    if policy not in ("handcoded", "random"):
        raise ValueError(f"Unsupported policy: {policy!r}")
    if policy == "random" and rng is None:
        rng = random.Random(42)

    meta = parse_game_metadata(gamefile, data_dir=data_dir)
    cfg = config_id or policy
    run_key = f"{cfg}:{meta['task_id']}:r{repeat_id}"

    state = env.reset_task(gamefile)
    observation = state["feedback"]
    admissible_before = state["admissible_commands"]
    rows: list[dict[str, Any]] = []
    end_reason = "step_limit"

    for step_idx in range(1, max_steps + 1):
        if state["won"]:
            end_reason = "won"
            break
        if not admissible_before:
            end_reason = "no_admissible_commands"
            break

        if policy == "handcoded":
            plan = state.get("expert_plan") or []
            if not plan:
                raise RuntimeError(f"Empty expert_plan at step {step_idx} for {meta['task_id']}")
            raw_cmd = plan[0]
        else:
            raw_cmd = rng.choice(admissible_before)

        ts = int(time.time())
        state = env.step(raw_cmd)

        rows.append(
            {
                "schema_version": SCHEMA_VERSION,
                "log_source": "environment_capture",
                "run_key": run_key,
                "config_id": cfg,
                "group": policy,
                "split": meta["split"],
                "task_id": meta["task_id"],
                "task_type": meta["task_type"],
                "repeat_id": repeat_id,
                "gamefile": meta["gamefile"],
                "step": step_idx,
                "observation": observation,
                "admissible_commands_before": admissible_before,
                "at": None,
                "holding": None,
                "timestamp": ts,
                "raw_command": state["raw_command"],
                "command": state["command"],
                "feedback": state["feedback"],
                "admissible_commands": state["admissible_commands"],
                "won": state["won"],
                "done": state["done"],
                "is_invalid_action": state["is_invalid_action"],
                "inconsistency": {"holding": None, "location": None, "open": None},
                "llm_thought": None,
                "candidates": [],
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cost_cny": 0.0,
                "is_format_error": None,
            }
        )

        observation = state["feedback"]
        admissible_before = state["admissible_commands"]
        if state["won"]:
            end_reason = "won"
            break
        if state["done"]:
            end_reason = "done"
            break

    summary = {
        "run_key": run_key,
        "policy": policy,
        "task_id": meta["task_id"],
        "task_type": meta["task_type"],
        "gamefile": meta["gamefile"],
        "steps": len(rows),
        "won": bool(rows[-1]["won"]) if rows else False,
        "end_reason": end_reason,
    }
    return rows, summary


def write_jsonl_atomic(rows: list[dict[str, Any]], dest: Path) -> None:
    """Write JSONL rows to ``dest.tmp`` and atomically rename to ``dest``."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp_path, dest)


def run_policy_batch(
    games: list[Path],
    policy: str,
    *,
    data_dir: Path,
    output_dir: Path,
    episodes: int,
    start_index: int,
    max_steps: int,
    seed: int,
) -> list[dict[str, Any]]:
    """Run ``episodes`` episodes for a policy using a single reused slot."""
    include_expert = policy == "handcoded"
    rng = random.Random(seed) if policy == "random" else None
    summaries: list[dict[str, Any]] = []
    skipped = 0

    with AlfworldSlotEnv(include_expert=include_expert) as env:
        idx = start_index
        while len(summaries) < episodes and idx < len(games):
            game = games[idx]
            idx += 1
            try:
                rows, summary = run_episode(
                    env,
                    game,
                    policy,
                    data_dir=data_dir,
                    max_steps=max_steps,
                    rng=rng,
                    config_id=policy,
                )
            except Exception as exc:
                if policy == "handcoded":
                    # Proposal v7.0: skip known buggy training games in HandCodedTWAgent.
                    skipped += 1
                    print(
                        f"[skip handcoded error] {game.parent.name}: {type(exc).__name__}: {exc}",
                        file=sys.stderr,
                    )
                    continue
                raise

            if episodes == 1:
                out_file = output_dir / f"{policy}_sample.jsonl"
            else:
                safe_id = summary["task_id"].replace("/", "__")
                out_file = output_dir / policy / f"{safe_id}_r0.jsonl"
            write_jsonl_atomic(rows, out_file)
            summary["log_path"] = out_file.as_posix()
            summaries.append(summary)
            print(
                f"[{policy}] task={summary['task_id']} steps={summary['steps']} "
                f"won={summary['won']} end={summary['end_reason']} -> {out_file.as_posix()}"
            )

    if len(summaries) < episodes:
        raise RuntimeError(
            f"Completed only {len(summaries)}/{episodes} {policy} episodes (skipped {skipped})."
        )
    return summaries


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--policy",
        choices=("handcoded", "random", "both"),
        default="both",
        help="Policy to run (default: both)",
    )
    parser.add_argument("--episodes", type=int, default=1, help="Episodes per policy (default: 1)")
    parser.add_argument("--max-steps", type=int, default=50, help="Max steps per episode (default: 50)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for random policy (default: 42)")
    parser.add_argument("--game-index", type=int, default=0, help="Starting index in sorted train games")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=os.environ.get("ALFWORLD_DATA"),
        help="ALFWorld data root (defaults to $ALFWORLD_DATA)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("logs/samples"),
        help="Directory for output JSONL logs (default: logs/samples)",
    )
    args = parser.parse_args()

    if not args.data_dir:
        parser.error("Set ALFWORLD_DATA or pass --data-dir")

    data_dir = args.data_dir.expanduser().resolve()
    games = list_train_games(data_dir)
    policies = ("handcoded", "random") if args.policy == "both" else (args.policy,)

    for policy in policies:
        run_policy_batch(
            games,
            policy,
            data_dir=data_dir,
            output_dir=args.output_dir,
            episodes=args.episodes,
            start_index=args.game_index,
            max_steps=args.max_steps,
            seed=args.seed,
        )


if __name__ == "__main__":
    main()
