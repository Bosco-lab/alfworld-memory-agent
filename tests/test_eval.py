"""Evaluation tests use independent expected results and malformed/retry logs."""
import json
from copy import deepcopy

import pytest

from eval.cli import aggregate, main, read_jsonl, trajectory_summary, validate


def episode(task="t", **changes):
    row = dict(split="train", config_id="M1", group="M1", task_id=task,
               repeat_id=0, won=True, steps=4, end_reason="won", total_tokens=120,
               prompt_tokens=100, completion_tokens=20, cost_yuan_nominal=.002,
               cost_yuan_actual=0, llm_calls=4, api_calls=0, cache_hits=4,
               invalid_actions=0, format_error_steps=0, repaired_steps=0)
    row.update(changes)
    return row


def trace():
    call1 = dict(purpose="generate", cached=False, input_tokens=100, output_tokens=20,
                 cost_yuan=.002, cost_yuan_nominal=.002)
    call2 = dict(purpose="repair", cached=True, input_tokens=120, output_tokens=30,
                 cost_yuan=0, cost_yuan_nominal=.003)
    return [dict(split="train", config_id="M1", group="M1", task_id="t", repeat_id=0,
                 step=1, observation="initial", command="look", feedback="room", won=False,
                 done=False, is_invalid_action=False, prompt_tokens=220, completion_tokens=50,
                 cost_yuan_actual=.002, cost_yuan_nominal=.005,
                 generation=dict(format_error_step=True, parse_errors=["bad json", "missing candidates"],
                                 llm_calls=[call1, call2]))]


def test_paired_outcomes_cache_and_cost():
    rows = [episode("a"), episode("b", won=False, end_reason="step_limit", steps=50,
                                 total_tokens=240, prompt_tokens=220, cost_yuan_actual=.004)]
    result = aggregate(rows)[0]
    assert result["success_rate"] == .5
    assert result["avg_steps"] == 27
    assert result["avg_total_tokens"] == 180
    assert result["total_cost_yuan_actual"] == .004
    assert result["total_cost_yuan_nominal"] == .004


def test_infra_retry_does_not_lower_success_rate_or_count_twice():
    rows = [episode("a", status="infra_failure", won=False, steps=0, cost_yuan_actual=.01), episode("a"),
            episode("b", status="infra_failure", won=False, steps=0)]
    result = aggregate(rows)[0]
    assert result["episodes"] == 1
    assert result["success_rate"] == 1
    assert result["excluded_episodes"] == 1
    assert result["recorded_attempt_cost_yuan_actual"] == .01


def test_missing_cost_is_unknown_not_zero():
    row = episode()
    del row["cost_yuan_actual"]
    assert aggregate([row])[0]["total_cost_yuan_actual"] is None


def test_same_task_in_different_split_stays_separate():
    assert len(aggregate([episode(), episode(split="valid_unseen")])) == 2


def test_incomplete_fragment_is_not_a_failed_episode():
    summary = trajectory_summary(trace())[0]
    assert summary["status"] == "incomplete"
    assert aggregate([summary])[0]["episodes"] == 0
    assert trajectory_summary(trace(), max_steps=1)[0]["status"] == "completed"


def test_repair_and_cache_are_counted_per_call_not_step():
    summary = trajectory_summary(trace(), max_steps=1)[0]
    assert summary["llm_calls"] == 2
    assert summary["api_calls"] == 1
    assert summary["cache_hits"] == 1
    assert summary["generation_parse_success_rate"] == 0
    assert summary["format_error_steps"] == 1
    assert summary["invalid_actions"] == 0
    assert not validate(trace(), "trajectory")


def test_top_level_calls_not_double_counted_with_nested_copy():
    rows = trace()
    rows[0]["llm_calls"] = deepcopy(rows[0]["generation"]["llm_calls"])
    assert trajectory_summary(rows)[0]["llm_calls"] == 2


def test_unrecorded_parse_errors_do_not_imply_perfect_parsing():
    rows = trace()
    del rows[0]["generation"]["parse_errors"]
    summary = trajectory_summary(rows, max_steps=1)[0]
    assert summary["generation_parse_success_rate"] is None
    assert aggregate([summary])[0]["generation_parse_success_rate"] is None


@pytest.mark.parametrize("change,expected", [
    ({"step": 2}, "non-contiguous"),
    ({"is_invalid_action": True}, "fallback"),
    ({"cost_yuan_actual": .1}, "differs from sum"),
    ({"task_id": {}}, "invalid task_id"),
])
def test_corrupt_logs_are_rejected(change, expected):
    rows = trace()
    rows[0].update(change)
    assert any(expected in item["error"] for item in validate(rows, "trajectory"))


def test_summary_duplicate_is_reported():
    assert any("duplicate" in i["error"] for i in validate([episode(), episode()], "summary"))


def test_malformed_json_prevents_partial_result_and_keeps_source(tmp_path):
    path = tmp_path / "summary.jsonl"
    original = json.dumps(episode()) + "\n{broken\n"
    path.write_text(original)
    output = tmp_path / "report"
    assert main(["summarize", str(path), "--kind", "summary", "--out", str(output)]) == 2
    assert "groups" not in json.loads((output / "report.json").read_text())
    assert path.read_text() == original


def test_cli_csv_and_bom_input(tmp_path):
    path = tmp_path / "summary.jsonl"
    path.write_text(json.dumps(episode()) + "\n", encoding="utf-8-sig")
    assert not read_jsonl(path)[1]
    assert main(["summarize", str(path), "--kind", "summary", "--out", str(tmp_path / "out")]) == 0
    assert "success_rate" in (tmp_path / "out/groups.csv").read_text(encoding="utf-8-sig")


def test_non_finite_json_is_rejected(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"extra": NaN}\n')
    assert read_jsonl(path)[1]


def test_prior_report_is_preserved(tmp_path):
    path = tmp_path / "summary.jsonl"
    path.write_text(json.dumps(episode()) + "\n")
    out = tmp_path / "out"
    out.mkdir()
    prior = out / "groups.csv"
    prior.write_text("previous report\n")
    with pytest.raises(SystemExit) as exc:
        main(["summarize", str(path), "--kind", "summary", "--out", str(out)])
    assert exc.value.code == 2
    assert prior.read_text() == "previous report\n"
