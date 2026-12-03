"""D's decision layer over B's Generator; no environment or hidden-state reads.

DecisionResult.calls is the ONLY flattened call list to use for accounting.
Nested generation logs are audit copies, not additional calls.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Sequence

from agent.env import normalize_command
from agent.generator import GenerationResult, Generator
from agent.verifier import RULES, VERIFIER_VERSIONS, choose_fallback, select_action

GROUP_K = {"M1": 1, "M2": 1, "M3": 1, "M4": 1, "M5": 1,
           "M4-V": 3, "M5-V": 3, "M4-SC": 1, "M4-SC+V": 1,
           "M4-NL": 1, "M5-NL": 1, "M4-K3": 3}


def _sample_votes(samples: Sequence[GenerationResult]) -> list[dict]:
    if len(samples) != 3 or [s.sample_idx for s in samples] != [0, 1, 2]:
        raise ValueError("SC requires exactly three samples in order 0, 1, 2")
    return [{"sample_idx": s.sample_idx,
             "command": normalize_command(s.first_command)}
            for s in samples if not s.format_error and s.candidates]


def vote_samples(samples: Sequence[GenerationResult]) -> dict:
    """Plain SC: two equal votes win; otherwise earliest nonfailed sample.

    Deliberately no admissibility check. An inadmissible majority is executed
    and counted as invalid by A, preserving the SC vs SC+V comparison.
    """
    votes = _sample_votes(samples)
    counts = Counter(v["command"] for v in votes)
    majority = next((c for c, n in counts.items() if n >= 2), None)
    command = majority or (votes[0]["command"] if votes else "look")
    chosen = next((v["sample_idx"] for v in votes if v["command"] == command), None)
    return {"schema_version": "sc-v1", "command": command,
            "status": "selected" if votes else "format_error",
            "votes": votes, "vote_counts": dict(counts),
            "majority": majority is not None, "unanimous": len(votes) == 3 and len(counts) == 1,
            "failed_sample_indices": [s.sample_idx for s in samples if s.format_error],
            "selected_sample_idx": chosen,
            "changed_from_sample0": command != normalize_command(samples[0].first_command)}


def select_sc_with_verifier(samples, admissible_commands, task, memory, **kwargs):
    votes = _sample_votes(samples)
    # Candidate indices refer to votes; sample_idx is retained explicitly below.
    selected = select_action([v["command"] for v in votes], admissible_commands,
                             task, memory, **kwargs)
    counts = Counter(v["command"] for v in votes)
    for row in selected["scored_candidates"]:
        row["votes"] = counts[row["command"]]
        row["first_sample_idx"] = votes[row["candidate_index"]]["sample_idx"]
    if selected["scored_candidates"]:
        best = min(selected["scored_candidates"],
                   key=lambda r: (r["penalty"], -r["votes"], r["first_sample_idx"]))
        selected.update(command=best["command"], selected_index=best["candidate_index"],
                        selected_sample_idx=best["first_sample_idx"],
                        changed_from_first=best["command"] != votes[0]["command"])
    selected.update(votes=votes, vote_counts=dict(counts),
                    changed_from_sample0=(selected["command"] != normalize_command(samples[0].first_command)
                                          if selected["command"] else None))
    return selected


@dataclass
class DecisionResult:
    command: str | None
    thought: str | None
    format_error: bool
    generations: list[GenerationResult] = field(default_factory=list)
    audit: dict[str, Any] = field(default_factory=dict)

    @property
    def calls(self):
        return [deepcopy(c) for g in self.generations for c in g.calls]

    @property
    def repaired(self):
        return any(g.repaired for g in self.generations)

    def to_log(self):
        return {"schema_version": "decision-v1", "command": self.command,
                "format_error_step": self.format_error, "repaired": self.repaired,
                "generations": [deepcopy(g.to_log()) for g in self.generations],
                **deepcopy(self.audit)}


def decide_step(generator: Generator, messages, *, group, task_id, step,
                admissible_commands, repeat_id=0, task=None, memory=None,
                history=(), initial_receptacles=(), visible_paths=None,
                enabled_rules=RULES, verifier_version="verifier-v1") -> DecisionResult:
    """One decision, including at most one verifier regeneration.

    C updates memory only AFTER the caller executes this result once. B owns
    sampling seeds, format repair, API retries and cache. This module owns
    selection. Any repaired SC sample disables regeneration for the whole step.
    """
    if group not in GROUP_K:
        raise ValueError(f"Unsupported decision group: {group}")
    if verifier_version not in VERIFIER_VERSIONS:
        raise ValueError("Unknown verifier version")
    if generator.k != GROUP_K[group]:
        raise ValueError(f"{group} requires Generator(k={GROUP_K[group]})")
    verifier = group.endswith("-V") or group == "M4-SC+V"
    if verifier and (task is None or memory is None):
        raise ValueError("Verifier groups require TaskSpec and full memory-v1")
    ids = dict(task_id=task_id, repeat_id=repeat_id, step=step)
    sc = group in {"M4-SC", "M4-SC+V"}
    generations = (generator.sample(messages, **ids) if sc
                   else [generator.generate(messages, **ids)])
    kwargs = dict(history=history, initial_receptacles=initial_receptacles,
                  visible_paths=visible_paths, enabled_rules=enabled_rules,
                  verifier_version=verifier_version)
    rounds = []
    audit = {"group": group, "selection_rounds": rounds,
             "regeneration_used": False, "regeneration_blocked": None,
             "fallback_rule": None}
    if verifier and verifier_version != "verifier-v1":
        audit["verifier_version"] = verifier_version

    if sc:
        vote = vote_samples(generations)
        audit["sc"] = vote
        if not verifier or vote["status"] == "format_error":
            idx = vote["selected_sample_idx"]
            return DecisionResult(vote["command"], generations[idx].thought if idx is not None else None,
                                  vote["status"] == "format_error", generations, audit)
        selected = select_sc_with_verifier(generations, admissible_commands, task, memory, **kwargs)
    else:
        g = generations[0]
        if g.format_error or not verifier:
            return DecisionResult(normalize_command(g.first_command), g.thought,
                                  g.format_error, generations, audit)
        selected = select_action(g.commands, admissible_commands, task, memory, **kwargs)
    rounds.append(deepcopy(selected))
    format_error = False
    if selected["status"] == "needs_regeneration":
        # A global no-stacking rule is stricter than B's per-result check.
        if any(g.repaired for g in generations):
            audit["regeneration_blocked"] = "format_repair_used"
            fallback = choose_fallback(task, memory, admissible_commands,
                                       history=history, initial_receptacles=initial_receptacles)
            selected = {**selected, **fallback,
                        "status": "fallback" if fallback["command"] else "no_safe_fallback",
                        "regeneration_requested": False}
        else:
            regen = generator.regenerate(messages, generations[0], **ids)
            generations.append(regen)
            audit["regeneration_used"] = True
            if regen.format_error:
                # B defines malformed regeneration as a format-error look step.
                selected = {"status": "format_error", "command": "look", "fallback_rule": None}
                format_error = True
            else:
                selected = select_action(regen.commands, admissible_commands, task, memory,
                                         regeneration_attempt=1, **kwargs)
            rounds.append(deepcopy(selected))
    audit["final_selection"] = deepcopy(selected)
    audit["fallback_rule"] = selected.get("fallback_rule")
    audit["changed_from_initial_first"] = (
        selected["command"] != normalize_command(generations[0].first_command)
        if selected["command"] else None)
    selected_generation = generations[-1] if audit["regeneration_used"] else generations[0]
    if sc and not audit["regeneration_used"]:
        selected_generation = next((g for g in generations if not g.format_error and
                                   normalize_command(g.first_command) == selected["command"]), generations[0])
    return DecisionResult(selected["command"], selected_generation.thought, format_error,
                          generations, audit)
