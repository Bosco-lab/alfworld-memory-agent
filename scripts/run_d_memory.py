"""Opt-in C/D integration entry point using A's scheduler and B's client.

No fake backend fallback. --check validates imports/config without API calls.
"""
from functools import partial
from dataclasses import asdict
import argparse
import importlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.decision import GROUP_K
from agent.llm_client import LLMClient
from agent.context import get_counter
from agent.memory_loop import run_memory_episode
from runner.run import load_runner_config, run_experiment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--budget-tokens", type=int)
    parser.add_argument("--data-dir", default=os.environ.get("ALFWORLD_DATA"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    config = load_runner_config(args.config)
    if config.notify_webhook:
        parser.error("This local entry point disables outbound group notifications.")
    if args.budget_tokens is not None and args.budget_tokens <= 0:
        parser.error("budget-tokens must be positive")
    for job in config.jobs:
        if job.group not in {"M4", "M5", "M4-V", "M5-V", "M4-SC", "M4-SC+V"}:
            parser.error("Use A's entry point for M1/M2; this entry handles memory groups.")
        if job.k != GROUP_K[job.group]:
            parser.error(f"{job.group} requires k={GROUP_K[job.group]}")
    try:
        build_plan = getattr(importlib.import_module("agent.plan"), "build_plan")
        create_backend = getattr(importlib.import_module("agent.memory"), "create_memory_backend")
    except (ImportError, AttributeError) as exc:
        parser.error("C implementation not installed: expected agent.plan.build_plan and "
                     "agent.memory.create_memory_backend. See docs/CD_integration_v1.md. " + str(exc))
    if args.check:
        print("C imports and group config OK. API requests: 0. Backend behavior still needs tests.")
        return 0
    if not args.data_dir:
        parser.error("Set ALFWORLD_DATA or --data-dir")
    # The budget participates in config_id so resumes cannot mix different budgets.
    for job in config.jobs:
        if args.budget_tokens is not None:
            job.budget_tokens = args.budget_tokens
        job.config_id += f"-b{job.budget_tokens}" if job.budget_tokens is not None else "-wide"
    counter = get_counter()
    hook = partial(run_memory_episode, plan_fn=build_plan, memory_factory=create_backend,
                   counter=counter)
    report = run_experiment(config, LLMClient(token_counter=counter.count_messages), data_dir=args.data_dir,
                            token_counter=counter,
                            episode_runner=hook, install_signal_handlers=True)
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
