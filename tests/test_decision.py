"""D decision regressions through B's actual Generator, with no network."""
import json
from types import SimpleNamespace

import pytest

from agent.decision import decide_step, vote_samples, select_sc_with_verifier
from agent.generator import Candidate, GenerationResult, Generator
from agent.memory_contract import TaskSpec, empty_memory


TASK = TaskSpec("pick_and_place_simple", "apple", "countertop")
ALLOWED = ["look", "go to cabinet 1", "go to cabinet 2", "go to cabinet 3"]


def sample(command, idx=0, failed=False, repaired=False):
    return GenerationResult(None, [] if failed else [Candidate(command, None, None)],
                            failed, repaired, "generate", sample_idx=idx)


class ScriptedLLM:
    """No API client: deterministic response fixture, not a model experiment."""
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.requests = []

    def chat(self, messages, **kwargs):
        self.requests.append({"messages": messages, **kwargs})
        if not self.outputs:
            raise AssertionError("Unexpected extra model call")
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        parsed = None if output is None else {"candidates": [{"command": c} for c in output]}
        return SimpleNamespace(content=json.dumps(parsed), parsed=parsed,
                               parse_error="fixture malformed" if output is None else None,
                               log={**{k: v for k, v in kwargs.items() if k != "temperature"},
                                    "input_tokens": 10, "output_tokens": 2,
                                    "cost_yuan": 0.0, "cost_yuan_nominal": 0.0,
                                    "cached": False, "fixture": True})


def decide(outputs, group="M4-V", allowed=ALLOWED, **kwargs):
    llm = ScriptedLLM(outputs)
    g = Generator(llm, k=3 if group.endswith("-V") else 1)
    result = decide_step(g, [{"role": "user", "content": "JSON fixture"}], group=group,
                         task_id="fixture", step=2, admissible_commands=allowed,
                         task=TASK, memory=empty_memory(), **kwargs)
    return result, llm


def test_plain_sc_normalizes_majority_without_filtering():
    result, llm = decide([[" GO TO MISSING 1."], ["go to missing 1"], ["look"]], "M4-SC")
    assert result.command == "go to missing 1"  # invalid majority must NOT become look
    assert result.audit["sc"]["majority"] and len(llm.requests) == 3
    assert [r["temperature"] for r in llm.requests] == [0, .7, .7]
    assert [r["sample_idx"] for r in llm.requests] == [0, 1, 2]


def test_sc_no_majority_returns_sample_zero():
    s = [sample(c, i) for i, c in enumerate(ALLOWED[:3])]
    assert vote_samples(s)["command"] == "look"
    assert not vote_samples(s)["majority"]


def test_sc_failed_sample_zero_uses_first_nonfailed():
    s = [sample("", 0, True), sample("go to cabinet 1", 1), sample("look", 2)]
    assert vote_samples(s)["selected_sample_idx"] == 1


def test_sc_all_malformed_executes_look_without_regeneration():
    r, llm = decide([None] * 6, "M4-SC+V")
    assert r.command == "look" and r.format_error
    assert len(llm.requests) == 6 and not r.audit["regeneration_used"]


def test_scv_penalty_precedes_votes():
    memory = empty_memory()
    allowed = ["take apple 1 from cabinet 1", "take mug 1 from cabinet 1"]
    s = [sample(allowed[1], 0), sample(allowed[1], 1), sample(allowed[0], 2)]
    r = select_sc_with_verifier(s, allowed, TASK, memory)
    assert r["command"] == allowed[0] and r["selected_sample_idx"] == 2


def test_scv_votes_break_equal_penalties_and_deduplicate():
    r, _ = decide([[ALLOWED[1]], [ALLOWED[2]], [ALLOWED[2]]], "M4-SC+V")
    assert r.command == ALLOWED[2]
    assert len(r.audit["final_selection"]["scored_candidates"]) == 2
    assert r.audit["final_selection"]["counts"]["duplicate"] == 1


def test_scv_order_breaks_equal_votes():
    r, _ = decide([[ALLOWED[2]], [ALLOWED[1]], [ALLOWED[3]]], "M4-SC+V")
    assert r.command == ALLOWED[2]


def test_invalid_pool_regenerates_exactly_once():
    r, llm = decide([["bad 1", "bad 2"], ["go to cabinet 2"]])
    assert r.command == ALLOWED[2]
    assert [c["purpose"] for c in llm.requests] == ["generate", "regenerate"]
    assert len(r.audit["selection_rounds"]) == 2 and len(r.calls) == 2


def test_repaired_but_invalid_pool_goes_to_fallback_without_regen():
    r, llm = decide([None, ["bad"]], initial_receptacles=["cabinet 1"])
    assert r.command == ALLOWED[1]
    assert r.audit["regeneration_blocked"] == "format_repair_used"
    assert r.audit["fallback_rule"] == "F4"
    assert [c["purpose"] for c in llm.requests] == ["generate", "repair"]


def test_any_sc_sample_repair_blocks_step_regeneration():
    r, llm = decide([["bad"], None, ["worse"], ["worst"]], "M4-SC+V")
    assert len(llm.requests) == 4
    assert r.audit["regeneration_blocked"] == "format_repair_used"
    assert not r.audit["regeneration_used"]


def test_regeneration_invalid_falls_back():
    r, llm = decide([["bad"], ["worse"]])
    assert r.audit["fallback_rule"] is not None and len(llm.requests) == 2
    assert r.command in ALLOWED


def test_regeneration_malformed_follows_b_look_format_error_rule():
    r, llm = decide([["bad"], None])
    assert r.command == "look" and r.format_error and len(llm.requests) == 2


def test_scv_regeneration_uses_sample_zero_and_k_one():
    r, llm = decide([["bad0"], ["bad1"], ["bad2"], ["look", "go to cabinet 1"]], "M4-SC+V")
    assert len(llm.requests) == 4 and r.command == "look"
    assert "bad0" in llm.requests[-1]["messages"][-1]["content"]
    assert len(r.generations[-1].candidates) == 1


def test_all_format_failure_is_not_all_inadmissible():
    r, llm = decide([None, None])
    assert r.command == "look" and r.format_error
    assert len(llm.requests) == 2 and not r.audit["selection_rounds"]


def test_no_admissible_commands_returns_none_without_looping():
    r, llm = decide([["look"]], allowed=[])
    assert r.command is None and len(llm.requests) == 1


def test_infrastructure_error_propagates_instead_of_fabricating_action():
    with pytest.raises(TimeoutError):
        decide([TimeoutError("fixture")])


def test_decision_log_is_a_snapshot_and_calls_not_multiplied():
    r, _ = decide([["look"]])
    log = r.to_log()
    log["generations"][0]["llm_calls"].clear()
    assert len(r.calls) == 1


def test_group_k_mismatch_fails_before_call():
    llm = ScriptedLLM([])
    with pytest.raises(ValueError, match="requires"):
        decide_step(Generator(llm, k=1), [], group="M4-V", task_id="x", step=1,
                    admissible_commands=[], task=TASK, memory=empty_memory())
    assert not llm.requests
