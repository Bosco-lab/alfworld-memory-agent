"""Executable C/D interface; C supplies implementations, D checks boundaries."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Protocol

from agent.context import RenderedMemory
from agent.memory_contract import TaskSpec, validate_memory
from agent.memory_diagnostics import diagnose_memory
from agent.memory_feedback_diagnostics import diagnose_feedback


@dataclass(frozen=True)
class PlanResult:
    task_spec: TaskSpec
    plan_line: str
    subgoals: list[dict] = field(default_factory=list)


@dataclass
class MemoryUpdate:
    memory: dict
    calls: list[dict] = field(default_factory=list)
    failed: bool = False
    reason: str | None = None
    illegal_operations: list[dict] = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)


class MemoryBackend(Protocol):
    """One instance per episode, mode M4 (LLM) or M5 (rules).

    Only these arguments are available to C. No gamefile, traj_data, facts,
    expert policy or admissible command list is passed to the memory updater.
    """
    mode: str

    def initialize(self, *, task: str, plan: PlanResult, initial_observation: str) -> dict: ...

    def update(self, memory: dict, *, task: str, plan: PlanResult,
               command: str, feedback: str, step: int,
               task_id: str, repeat_id: int) -> MemoryUpdate: ...

    def render_memory(self, memory: dict, budget_tokens: int | None,
                      fmt: str, count) -> RenderedMemory: ...


def checked_update(backend: MemoryBackend, memory: dict, **kwargs) -> MemoryUpdate:
    """Copy at ownership boundary; reject interface bugs, never repair facts."""
    before = deepcopy(memory)
    result = backend.update(deepcopy(memory), **kwargs)
    if not isinstance(result, MemoryUpdate):
        raise TypeError("C update must return agent.memory_ports.MemoryUpdate")
    validate_memory(result.memory)
    if backend.mode == "M5" and result.calls:
        raise ValueError("M5 rule updates must not call a model")
    if any(call.get("purpose") != "memory_update" for call in result.calls):
        raise ValueError("Memory calls must use purpose=memory_update")
    if result.failed and result.memory != before:
        raise ValueError("Failed memory update must retain previous memory exactly")
    result = deepcopy(result)
    plan = kwargs.get("plan")
    result.diagnostics["consistency"] = diagnose_memory(
        result.memory, getattr(plan, "task_spec", None))
    result.diagnostics["feedback_consistency"] = diagnose_feedback(
        before, result.memory, command=kwargs.get("command"), feedback=kwargs.get("feedback"),
        update_failed=result.failed)
    return result


def render_checked(backend: MemoryBackend, memory, budget_tokens, fmt, count):
    result = backend.render_memory(deepcopy(memory), budget_tokens, fmt, count)
    if not isinstance(result, RenderedMemory):
        raise TypeError("C renderer must return agent.context.RenderedMemory")
    if not isinstance(result.text, str) or not result.text.strip():
        raise ValueError("C renderer must produce nonempty text")
    paths = result.info.get("visible_paths")
    if paths is not None and (not isinstance(paths, list) or
                              any(not isinstance(p, str) or not (p == "/memory" or p.startswith("/memory/"))
                                  for p in paths)):
        raise ValueError("visible_paths must contain complete /memory JSON Pointer paths only")
    if budget_tokens is not None and count(result.text) > budget_tokens:
        raise ValueError("Rendered memory exceeds budget")
    return result
