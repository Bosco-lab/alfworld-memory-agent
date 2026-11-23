"""300-episode single-process memory leak check using AlfworldSlotEnv (Member A).

Reuses one ``AlfworldSlotEnv`` instance across episodes with a deterministic random
policy (0 LLM API calls, 0 RMB cost) and verifies that resident memory (RSS)
growth after closing stays within the 200 MB limit (Proposal / Stage 6 gate).
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import psutil

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.env import AlfworldSlotEnv  # noqa: E402


def rss_mb(process: psutil.Process) -> float:
    """Return current process resident set size in MiB."""
    return process.memory_info().rss / (1024 * 1024)


def discover_train_games(data_dir: Path) -> list[Path]:
    """Return sorted ``game.tw-pddl`` files under ``json_2.1.1/train``."""
    train_root = data_dir / "json_2.1.1" / "train"
    if not train_root.is_dir():
        raise FileNotFoundError(f"Training data directory not found: {train_root}")
    games = sorted(train_root.glob("*/*/game.tw-pddl"))
    if not games:
        raise FileNotFoundError(f"No game.tw-pddl files found under {train_root}")
    return games


def run_memory_test(
    *,
    data_dir: Path,
    episodes: int = 300,
    max_steps: int = 30,
    seed: int = 42,
    max_growth_mb: float = 200.0,
    report_every: int = 50,
) -> tuple[float, float, float, float]:
    """Run ``episodes`` reused-slot random rollouts and return (start, end, delta, peak)."""
    games = discover_train_games(data_dir)
    rng = random.Random(seed)
    proc = psutil.Process(os.getpid())

    t0 = time.monotonic()
    env = AlfworldSlotEnv(games[0])
    rss_start = rss_mb(proc)
    peak_rss = rss_start
    print(f"Initial RSS (after first slot init): {rss_start:.1f} MB | train_games={len(games)}")

    try:
        for i in range(episodes):
            state = env.reset_task(games[i % len(games)])
            for _step in range(max_steps):
                admissible = state["admissible_commands"]
                if state["done"] or not admissible:
                    break
                cmd = rng.choice(admissible)
                state = env.step(cmd)

            rss_now = rss_mb(proc)
            if rss_now > peak_rss:
                peak_rss = rss_now

            if (i + 1) % report_every == 0 or (i + 1) == episodes:
                print(
                    f"Episode {i + 1}/{episodes} | Current RSS: {rss_now:.1f} MB | "
                    f"Delta: {rss_now - rss_start:+.1f} MB | Peak Delta: {peak_rss - rss_start:+.1f} MB"
                )
    finally:
        env.close()

    rss_end = rss_mb(proc)
    if rss_end > peak_rss:
        peak_rss = rss_end
    delta = rss_end - rss_start
    peak_delta = peak_rss - rss_start
    elapsed = time.monotonic() - t0
    print(
        f"Final RSS: {rss_end:.1f} MB | Total Growth: {delta:+.1f} MB | "
        f"Peak Growth: {peak_delta:+.1f} MB | Elapsed: {elapsed:.1f}s"
    )
    if delta > max_growth_mb:
        print(
            f"FAILED: Memory growth {delta:.1f} MB exceeded {max_growth_mb:.1f} MB limit.",
            file=sys.stderr,
        )
    else:
        print(f"PASSED: Memory growth is within {max_growth_mb:.1f} MB limit.")
    return rss_start, rss_end, delta, peak_rss


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=os.environ.get("ALFWORLD_DATA"),
        help="ALFWorld data root (defaults to $ALFWORLD_DATA)",
    )
    parser.add_argument("--episodes", type=int, default=300, help="Number of episodes to run")
    parser.add_argument("--max-steps", type=int, default=30, help="Max steps per episode")
    parser.add_argument("--seed", type=int, default=42, help="Random policy seed")
    parser.add_argument(
        "--max-growth-mb",
        type=float,
        default=200.0,
        help="Maximum allowed RSS growth in MiB",
    )
    parser.add_argument(
        "--report-every",
        type=int,
        default=50,
        help="Print RSS summary every N episodes",
    )
    args = parser.parse_args(argv)

    if not args.data_dir:
        parser.error("Set ALFWORLD_DATA or pass --data-dir")
    if args.episodes < 1:
        parser.error("--episodes must be >= 1")
    if args.max_steps < 1:
        parser.error("--max-steps must be >= 1")
    if args.report_every < 1:
        parser.error("--report-every must be >= 1")
    if args.max_growth_mb <= 0:
        parser.error("--max-growth-mb must be > 0")

    _, _, delta, _ = run_memory_test(
        data_dir=args.data_dir,
        episodes=args.episodes,
        max_steps=args.max_steps,
        seed=args.seed,
        max_growth_mb=args.max_growth_mb,
        report_every=args.report_every,
    )
    return 0 if delta <= args.max_growth_mb else 1


if __name__ == "__main__":
    raise SystemExit(_main())
