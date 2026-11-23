"""Experiment runner package for concurrent multi-config ALFWorld execution."""

from __future__ import annotations

from typing import Any

__all__ = [
    "Batch",
    "GuardrailsConfig",
    "JobSpec",
    "RunnerConfig",
    "RunnerReport",
    "TaskItem",
    "build_interleaved_schedule",
    "load_runner_config",
    "prepare_resume_state",
    "run_experiment",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from runner import run

        return getattr(run, name)
    raise AttributeError(f"module 'runner' has no attribute {name!r}")
