"""Independent malformed-log and budget-selection tests; no model calls."""
import json
from copy import deepcopy

import pytest

from eval.context_audit import audit, budget_tiers, load_files, main


def history(group="M2", steps=3, task="task", **changes):
    rows = []
    for s in range(1, steps + 1):
        total = max(0, s - 2)
        kept = min(3, total) if group == "M1" else total
        row = dict(split="train", config_id=group, group=group, task_id=task, repeat_id=0,
                   step=s, won=False, done=s == steps, budget_tokens=None, prompt_version="p1",
                   context_kind="recent" if group == "M1" else "history", part3_tokens=100,
                   context_truncated=False, prompt_tokens_est=120,
                   history_rounds_total=total, history_rounds_in_prompt=kept,
                   history_rounds_omitted=total - kept,
                   llm_calls=[dict(purpose="generate", input_tokens=120)])
        row.update(changes)
        rows.append(row)
    return rows


def memory(steps=10, **changes):
    rows = history(group="M5", steps=steps, context_kind="memory", **changes)
    for row in rows:
        for key in list(row):
            if key.startswith("history_rounds_"):
                del row[key]
        row["part3_tokens"] = 40 if row["step"] < 10 else 200
    return rows


def summary():
    rows = history(group="M3", context_kind="summary")
    previous = ""
    for row, text in zip(rows, ("Holding mug.", "Mug is clean.", "Task done.")):
        row.update(summary_in_prompt=previous or "(none)", summary_text=text,
                   summary_tokens_raw=len((previous or "(none)").split()),
                   part3_tokens=len((previous or "(none)").split()), summary_failed=False)
        previous = text
    return rows


def test_m1_defined_window_is_not_truncation():
    report, _ = audit(history("M1", steps=8))
    assert report["context_complete"]
    assert report["groups"][0]["truncation_rate"] == 0


def test_first_generate_compared_without_double_counting_repair_or_summary():
    rows = summary()
    for row in rows:
        row["llm_calls"] += [dict(purpose="repair", input_tokens=200), dict(purpose="summary", input_tokens=900)]
        row["prompt_tokens"] = 1220
    report, _ = audit(rows)
    assert report["groups"][0]["prompt_exact_match_steps"] == 3


def test_summary_view_and_continuity_use_pre_step_not_post_step():
    report, views = audit(summary(), counter=lambda text: len(text.split()))
    assert report["context_complete"] and len(views) == 3
    assert views[1]["summary_in_prompt"] == "Holding mug."
    rows = summary()
    rows[1]["summary_in_prompt"] = rows[1]["summary_text"]
    assert any("previous summary_text" in x["error"] for x in audit(rows)[0]["issues"])


@pytest.mark.parametrize("field,value", [("part3_tokens", True), ("part3_tokens", -1),
    ("budget_tokens", 0), ("budget_tokens", True), ("context_truncated", "false"),
    ("summary_in_prompt", 1), ("summary_failed", 1), ("prompt_version", None)])
def test_bad_types_rejected(field, value):
    rows = summary()
    rows[0][field] = value
    assert audit(rows)[0]["issues"]


def test_missing_legacy_fields_are_unknown_and_strict_mode_fails(tmp_path):
    rows = history()
    for row in rows:
        del row["context_truncated"]
    report, _ = audit(rows)
    assert not report["context_complete"]
    assert report["groups"][0]["truncation_rate"] is None
    path = tmp_path / "old.jsonl"
    path.write_text("\n".join(map(json.dumps, rows)))
    assert main(["audit", str(path), "--require-context", "--out", str(tmp_path / "out")]) == 2


def test_partial_coverage_explicit():
    rows = history()
    del rows[0]["context_truncated"]
    group = audit(rows)[0]["groups"][0]
    assert group["truncation_observed_steps"] == 2 and group["truncation_coverage"] == 2 / 3


def test_budget_overflow_and_summary_failure_retention():
    rows = summary()
    rows[1].update(summary_failed=True, budget_tokens=1)
    errors = [x["error"] for x in audit(rows)[0]["issues"]]
    assert "part3_tokens exceeds budget_tokens" in errors
    assert "failed summary update did not preserve previous summary" in errors


def test_duplicate_and_after_terminal_steps_fail():
    rows = history()
    assert audit(rows + deepcopy(rows))[0]["issues"]


def test_m2_round_arithmetic_and_flag_checked():
    rows = history()
    rows[2]["history_rounds_omitted"] = 9
    assert audit(rows)[0]["issues"]
    rows = history(context_truncated=True)
    assert audit(rows)[0]["issues"]


def test_budget_formula_includes_m5_step10_not_step9():
    out = budget_tiers(history(steps=10), memory(), expected_tasks=["task"])
    assert (out["mid"], out["tight"], out["m2_steps"], out["m5_steps"]) == (100, 100, 10, 1)
    assert out["m2_episodes"] == out["m5_episodes"] == 1
    assert out["status"] == "candidate_pending_team_freeze"
    assert out["task_list_checked"]


@pytest.mark.parametrize("change", ["tasks", "repeat", "budget", "split", "group", "version", "incomplete"])
def test_budget_rejects_unpaired_or_wrong_inputs(change):
    m2, m5 = history(steps=10), memory()
    if change == "tasks":
        for r in m5:
            r["task_id"] = "other"
    elif change == "repeat":
        for r in m5:
            r["repeat_id"] = 1
    elif change == "version":
        for r in m5:
            r["prompt_version"] = "p2"
    elif change == "incomplete":
        m5[-1]["done"] = False
    else:
        field, value = {"budget": ("budget_tokens", 300), "split": ("split", "valid_unseen"),
                        "group": ("group", "M4")}[change]
        for r in m5:
            r[field] = value
    with pytest.raises(ValueError):
        budget_tiers(m2, m5)


def test_gate_needs_actual_max_steps_and_full_task_manifest():
    m2, m5 = history(steps=10), memory()
    m5[-1]["done"] = False
    assert budget_tiers(m2, m5, max_steps=10)["tight"] == 100
    with pytest.raises(ValueError, match="task list"):
        budget_tiers(m2, memory(), expected_tasks=["task", "missing"])
    with pytest.raises(ValueError):
        budget_tiers(m2, memory(steps=9))


def test_cli_summary_export_provenance_and_no_overwrite(tmp_path):
    src = tmp_path / "steps.jsonl"
    src.write_text("\n".join(map(json.dumps, summary())), encoding="utf-8")
    dest = tmp_path / "audit"
    assert main(["audit", str(src), "--require-context", "--out", str(dest)]) == 0
    assert (dest / "summary_view.jsonl").exists()
    assert len(json.loads((dest / "report.json").read_text())["sources"][0]["sha256"]) == 64
    with pytest.raises(SystemExit):
        main(["audit", str(src), "--out", str(dest)])
    with pytest.raises(ValueError, match="twice"):
        load_files([src, src])
