"""D integration loop using A's environment/runner, B's context/generator, C ports.

This is an opt-in episode_runner for A's runner. A's M1/M2 loop is unchanged.
No placeholder C implementation is silently used in real experiments.
"""
from __future__ import annotations

from copy import deepcopy
from functools import partial
import re
import time

from agent.context import ContextBuilder, get_counter
from agent.decision import GROUP_K, decide_step
from agent.env import normalize_command, parse_game_metadata
from agent.generator import Generator
from agent.loop import EpisodeResult
from agent.memory_contract import validate_memory
from agent.memory_ports import MemoryUpdate, PlanResult, checked_update, render_checked
from agent.prompts import Round, split_initial_observation
from agent.verifier import RULES, detect_inconsistency, record_transition


def run_memory_episode(env, llm, gamefile, config, *, data_dir=None,
                       plan_fn, memory_factory, budget_tokens=None, counter=None,
                       enabled_rules=RULES, before_llm_call=None):
    """Compatible with runner.run.run_experiment(episode_runner=partial(...)).

    C provides build_plan(task)->PlanResult and create_memory_backend(mode,llm).
    counter=None uses B's pinned tokenizer. Injected counters are tests only.
    """
    if config.group not in {"M4", "M5", "M4-V", "M5-V", "M4-SC", "M4-SC+V", "M4-NL", "M5-NL", "M4-K3"}:
        raise ValueError(f"Memory loop does not support {config.group}")
    if config.k != GROUP_K[config.group] or config.max_steps <= 0:
        raise ValueError("Invalid K or step limit for memory group")
    if budget_tokens is None:
        budget_tokens = config.budget_tokens
    elif config.budget_tokens is not None and budget_tokens != config.budget_tokens:
        raise ValueError("Conflicting budget in config and caller")
    if before_llm_call is not None:
        count = counter or get_counter()
        original_llm = llm
        class GuardedClient:
            def chat(self, messages, **kwargs):
                before_llm_call(kwargs.get("purpose", "generate"),
                                sum(count(m["content"]) for m in messages) + 19)
                return original_llm.chat(messages, **kwargs)
        llm = GuardedClient()
    t0 = time.monotonic()
    meta = parse_game_metadata(gamefile, data_dir=data_dir)
    cfg_id = config.resolved_config_id
    run_key = f"{cfg_id}:{meta['task_id']}:r{config.repeat_id}"
    state = env.reset_task(gamefile)
    initial_obs = state["feedback"]
    room, task = split_initial_observation(initial_obs)
    plan = plan_fn(task)  # Only the visible task instruction; never its path.
    if not isinstance(plan, PlanResult) or not plan.plan_line.strip():
        raise TypeError("C build_plan(task) must return a nonempty PlanResult")
    mode = config.group[:2]
    backend = memory_factory(mode, llm)
    if backend.mode != mode:
        raise ValueError("Memory backend mode does not match experiment group")
    memory = deepcopy(backend.initialize(task=task, plan=deepcopy(plan), initial_observation=initial_obs))
    validate_memory(memory)
    ctx = ContextBuilder(config.group, budget_tokens=budget_tokens, k=config.k,
                         thought=config.thought, counter=counter,
                         memory_renderer=partial(render_checked, backend))
    generator = Generator(llm, k=config.k, thought=config.thought)
    receptacles = list(dict.fromkeys(re.findall(r"\b[a-z][a-z0-9_]* [1-9][0-9]*\b", room)))
    history, transitions, rows = [], [], []
    end_reason = "step_limit"
    for step in range(1, config.max_steps + 1):
        if state["won"] or state["done"]:
            end_reason = "won" if state["won"] else "done"
            break
        before = deepcopy(memory)
        admissible = list(state["admissible_commands"])
        context = ctx.build(task=task, room=room, plan=plan.plan_line,
                            last=history[-1] if history else None,
                            admissible=admissible, step=step, memory=before)
        decision = decide_step(generator, context.messages, group=config.group,
                               task_id=meta["task_id"], repeat_id=config.repeat_id, step=step,
                               admissible_commands=admissible, task=plan.task_spec, memory=before,
                               history=transitions, initial_receptacles=receptacles,
                               visible_paths=(context.memory_info or {}).get("visible_paths"),
                               enabled_rules=enabled_rules)
        if decision.command is None:
            raise RuntimeError("No executable fallback; refusing to send None to environment")
        out = env.step(decision.command)
        episode_over = bool(out["won"]) or bool(out["done"]) or step == config.max_steps
        if mode == "M4" and episode_over:
            # Match latest A M3: no paid update when no next decision exists.
            update = MemoryUpdate(deepcopy(before), diagnostics={"skipped": "episode_over"})
        else:
            update = checked_update(backend, before, task=task, plan=deepcopy(plan),
                                    command=out["command"], feedback=out["feedback"], step=step,
                                    task_id=meta["task_id"], repeat_id=config.repeat_id)
        memory = update.memory
        transitions.append(record_transition(out["command"], before, memory, step))
        transitions = transitions[-5:]
        history.append(Round(step, out["command"], out["feedback"], decision.thought))
        calls = decision.calls + deepcopy(update.calls)
        initial_generations = [g for g in decision.generations if g.purpose == "generate"]
        candidates = [c.to_dict() for g in initial_generations for c in g.candidates]
        rows.append({
            "schema_version": "loop-memory-v1", "log_source": "agent_memory_loop",
            "run_key": run_key, "config_id": cfg_id, "group": config.group,
            **meta, "repeat_id": config.repeat_id, "step": step, "timestamp": int(time.time()),
            "observation": state["feedback"], "admissible_commands_before": admissible,
            "raw_command": out["raw_command"], "command": out["command"],
            "feedback": out["feedback"], "admissible_commands": list(out["admissible_commands"]),
            "won": bool(out["won"]), "done": bool(out["done"]),
            "is_invalid_action": False if decision.format_error else bool(out["is_invalid_action"]),
            "at": before["at"], "holding": before["holding"],
            "inconsistency": detect_inconsistency(before, admissible),
            "task_spec": plan.task_spec.to_dict(), "plan": plan.plan_line,
            "memory_before": before, "memory_after": deepcopy(memory),
            "memory_update": {"failed": update.failed, "reason": update.reason,
                              "illegal_operations": deepcopy(update.illegal_operations),
                              "diagnostics": deepcopy(update.diagnostics)},
            "decision": decision.to_log(), "llm_thought": decision.thought,
            "candidates": candidates,
            "candidates_normalized": [normalize_command(c["command"]) for c in candidates],
            "repaired": decision.repaired, "is_format_error": decision.format_error,
            "parse_errors": [e for g in decision.generations for e in g.errors],
            "llm_calls": calls,
            "prompt_tokens": sum(int(c.get("input_tokens") or 0) for c in calls),
            "completion_tokens": sum(int(c.get("output_tokens") or 0) for c in calls),
            "cost_cny": sum(float(c.get("cost_yuan_nominal") or 0) for c in calls),
            "cost_yuan_nominal": sum(float(c.get("cost_yuan_nominal") or 0) for c in calls),
            "cost_yuan_actual": sum(float(c.get("cost_yuan") or 0) for c in calls),
            **context.to_log(),
        })
        state = out
        if out["won"] or out["done"]:
            end_reason = "won" if out["won"] else "done"
            break
    calls = [c for row in rows for c in row["llm_calls"]]
    prompt = sum(r["prompt_tokens"] for r in rows)
    completion = sum(r["completion_tokens"] for r in rows)
    return EpisodeResult(rows, {
        "run_key": run_key, "config_id": cfg_id, "group": config.group, **meta,
        "repeat_id": config.repeat_id, "won": bool(state["won"]), "steps": len(rows),
        "end_reason": end_reason, "llm_calls": len(calls),
        "api_calls": sum(not c.get("cached", False) for c in calls),
        "cache_hits": sum(bool(c.get("cached")) for c in calls),
        "prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion,
        "cost_yuan_nominal": sum(r["cost_yuan_nominal"] for r in rows),
        "cost_yuan_actual": sum(r["cost_yuan_actual"] for r in rows),
        "format_error_steps": sum(r["is_format_error"] for r in rows),
        "repaired_steps": sum(r["repaired"] for r in rows),
        "invalid_actions": sum(r["is_invalid_action"] for r in rows),
        "memory_update_failures": sum(r["memory_update"]["failed"] for r in rows),
        "illegal_memory_operations": sum(len(r["memory_update"]["illegal_operations"]) for r in rows),
        "budget_tokens": budget_tokens, "elapsed_s": round(time.monotonic() - t0, 3),
    })
