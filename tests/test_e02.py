"""Statistical edge cases, independent exact expectations and reproducible sampling."""
import json
from copy import deepcopy

import pytest

from analysis.triage import triage
from eval.gate_subset import TASK_TYPES, main as gate_main, select_tasks, task_type
from eval.make_tables import generate, latex_escape
from eval.statistics import compare_rows, holm_adjust, paired_comparison, pass_metrics, stability_rows


def row(task="t",config="M1",won=True,repeat=0,**extras):
    result=dict(split="train",config_id=config,group=config,task_id=task,repeat_id=repeat,
                won=won,steps=5 if won else 50,end_reason="won" if won else "step_limit",
                total_tokens=100,invalid_actions=0,format_error_steps=0,
                cost_yuan_actual=0,cost_yuan_nominal=.001)
    result.update(extras)
    return result


def test_holm_matches_manual_calculation_and_keeps_order():
    assert holm_adjust([.01,.04,.03])==pytest.approx([.03,.06,.06])
    assert holm_adjust([])==[]
    with pytest.raises(ValueError):
        holm_adjust([float("nan")])


def test_mcnemar_exact_six_discordant_gains():
    result=paired_comparison([0]*6,[1]*6,n_resamples=100)
    assert result["mcnemar_exact_p"]==.03125
    assert result["bootstrap_ci"]==[1,1]
    assert result["success_rate_difference"]==1


def test_bootstrap_preserves_pairing_and_handles_no_discordance():
    outcomes=[0,1]*5
    result=paired_comparison(outcomes,outcomes,n_resamples=100)
    assert result["bootstrap_ci"]==[0,0]
    assert result["mcnemar_exact_p"]==1
    assert result["baseline_only_success"]==result["treatment_only_success"]==0


def test_seeded_bootstrap_reproducible():
    args=([0,1,1,0],[1,1,0,1])
    assert paired_comparison(*args,seed=7,n_resamples=100)==paired_comparison(*args,seed=7,n_resamples=100)


@pytest.mark.parametrize("a,b", [([],[]),([1],[0,1]),([2],[1])])
def test_invalid_paired_data(a,b):
    with pytest.raises(ValueError):
        paired_comparison(a,b,n_resamples=100)


def test_unpaired_tasks_are_not_silently_dropped():
    with pytest.raises(ValueError,match="unpaired"):
        compare_rows([row("a"),row("b","M2")],[("M1","M2")],split="train")


def test_content_filter_excludes_task_across_arms_and_repeats():
    rows=[row("a"),row("a","M2"),row("b"),row("b","M2"),
          row("b","M2",False,repeat=1,status="content_filter")]
    result=compare_rows(rows,[("M1","M2")],split="train",n_resamples=100)
    assert result["content_filter_exclusions"]==["b"]
    assert result["comparisons"][0]["n_tasks"]==1


def test_repeats_are_not_pooled_as_independent_tasks():
    rows=[row("a",config,won=(repeat==0),repeat=repeat) for config in ("M1","M2") for repeat in range(3)]
    result=compare_rows(rows,[("M1","M2")],split="train",repeat_id=0,n_resamples=100)
    assert result["comparisons"][0]["n_tasks"]==1


def test_pass_estimators_match_combinatorics():
    result=pass_metrics(5,3,2)
    assert result["pass_at_k"]==.9
    assert result["pass_power_k"]==.3
    assert pass_metrics(3,3,3)["pass_power_k"]==1
    assert pass_metrics(3,2,3)["pass_at_k"]==1
    assert pass_metrics(3,2,3)["pass_power_k"]==0


def test_stability_reports_insufficient_repeats():
    result=stability_rows([row(repeat=0),row(repeat=1)],split="train",k=3)
    assert result["groups"]==[]
    assert result["insufficient_repeats"][0]["available_repeats"]==2
    with pytest.raises(ValueError):
        stability_rows([],split="train",k=0)


def inventory():
    return [f"{kind}-Mug-None-Desk-{i}/trial_{i}" for kind in TASK_TYPES for i in range(15)]


def test_balanced_subset_order_independent_and_exclusions_respected():
    tasks=inventory()
    excluded=set(tasks[::15])
    selected=select_tasks(tasks,excluded,10,42)
    assert len(selected)==len(set(selected))==60
    assert not set(selected)&excluded
    assert selected==select_tasks(list(reversed(tasks)),excluded,10,42)
    assert all(sum(task_type(t)==kind for t in selected)==10 for kind in TASK_TYPES)


def test_subset_refuses_unknown_exclusions_and_insufficient_strata():
    with pytest.raises(ValueError,match="absent"):
        select_tasks(inventory(),{"unknown"})
    with pytest.raises(ValueError,match="Insufficient"):
        select_tasks(inventory(),set(),16)


def test_gate_manifest_records_hashes_without_loading_game(tmp_path):
    data=tmp_path/"data"
    tasks=inventory()
    for task in tasks:
        game=data/"json_2.1.1/train"/task/"game.tw-pddl"
        game.parent.mkdir(parents=True)
        game.write_text("dummy game; sampler must not inspect outcomes")
    excluded=tmp_path/"exclude.txt"
    excluded.write_text(tasks[0]+"\n")
    out=tmp_path/"gate"
    gate_main(["--data-dir",str(data),"--exclude",str(excluded),"--out",str(out)])
    manifest=json.loads((out/"manifest.json").read_text())
    assert manifest["selected_count"]==60
    assert all(len(t["game_sha256"])==64 for t in manifest["tasks"])
    assert manifest["status"]=="candidate_pending_team_confirmation"


def test_tables_and_evidence_tags(tmp_path):
    rows=[row("a"),row("b",won=False,invalid_actions=2)]
    original=deepcopy(rows)
    result=generate(rows,tmp_path/"tables","Training smoke test; not formal evaluation")
    assert result["groups"][0]["success_rate"]==.5
    assert (tmp_path/"tables/overview.png").is_file()
    assert (tmp_path/"tables/overall.tex").is_file()
    queue=triage(rows)["review_queue"]
    assert len(queue)==1
    assert "step_limit_reached" in queue[0]["tags"]
    assert queue[0]["root_cause"]=="not_determined"
    assert rows==original
    assert latex_escape("M4_V&50%") == r"M4\_V\&50\%"
