"""正式 C 离线入口的来源、恢复与分层回归。"""
from copy import deepcopy
import hashlib
import importlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_formal_entrypoint_exists():
    assert (ROOT / "scripts/score_c_formal.py").is_file(), "缺少正式离线评分入口"


@pytest.fixture
def api():
    return importlib.import_module("scripts.score_c_formal")


def sample(api, tmp_path):
    run = tmp_path / "run"; run.mkdir()
    data = tmp_path / "data"; data.mkdir()
    game = data / "game.tw-pddl"; game.write_text("game", encoding="utf8")
    spec = dict(config_id="condition", group="M4", split="valid_unseen",
                phase="must", repeat_ids=[0], repeats=1, budget_tokens=1700,
                max_steps=100, thought=True, k=1)
    meta = dict(prompt_version="p3", memory_prompt_version="memory-p3",
                memory_render_version="memory-render-v1", model="frozen-model",
                temperature=0, evaluation_role="formal", config=dict(jobs=[spec]))
    summary = dict(run_key="opaque-key-without-condition", config_id="condition",
                   group="M4", split="valid_unseen", repeat_id=0, task_id="task",
                   task_type="type", gamefile="game.tw-pddl", log_path="/other/machine/a.jsonl",
                   steps=1, won=False, phase="must")
    path=run / "condition" / "a.jsonl"; path.parent.mkdir(); path.write_text("{}\n")
    games={"game.tw-pddl":dict(task_id="task",task_type="type",split="valid_unseen",
                              sha256=api.digest(game))}
    return run,data,meta,summary,games


def test_strict_json_rejects_duplicates_and_nonfinite(api,tmp_path):
    p=tmp_path/"x.json"
    for text in ('{"a":1,"a":2}', '{"a":NaN}'):
        p.write_text(text)
        with pytest.raises(ValueError):api.read_json(p)


def test_jobs_use_explicit_native_identity_and_hashes(api,tmp_path):
    run,data,meta,s,games=sample(api,tmp_path)
    jobs=api.build_jobs([s],meta,run,data,games)
    assert len(jobs)==1
    assert jobs[0]["summary"]["run_key"]=="opaque-key-without-condition"
    assert jobs[0]["conditions"]["budget_tokens"]==1700
    assert jobs[0]["conditions"]["repeat_id"]==0
    assert jobs[0]["conditions"]["evaluation_role"]=="formal"
    assert jobs[0]["source_sha256"]==api.digest(run/"condition/a.jsonl")


@pytest.mark.parametrize("field,value",[
    ("repeat_id",3),("group","M5"),("split","train"),("task_id","wrong"),
    ("phase","should"),("config_id","../escape"),("budget_tokens",376)])
def test_jobs_reject_native_conflicts(api,tmp_path,field,value):
    run,data,meta,s,games=sample(api,tmp_path);s[field]=value
    with pytest.raises(ValueError):api.build_jobs([s],meta,run,data,games)


def test_jobs_reject_duplicate_identity_and_run_key(api,tmp_path):
    run,data,meta,s,games=sample(api,tmp_path)
    with pytest.raises(ValueError):api.build_jobs([s,s],meta,run,data,games)
    other=deepcopy(s);other["run_key"]="different"
    with pytest.raises(ValueError):api.build_jobs([s,other],meta,run,data,games)


def test_jobs_keep_repeat_schedules_separate(api,tmp_path):
    run,data,meta,s,games=sample(api,tmp_path)
    repeat=deepcopy(meta["config"]["jobs"][0]);repeat.update(phase="should",repeat_ids=[1,2],repeats=2)
    meta["config"]["jobs"].append(repeat)
    other=deepcopy(s);other.update(repeat_id=1,phase="should",run_key="other",log_path="b.jsonl")
    (run/"condition/b.jsonl").write_text("{}\n")
    jobs=api.build_jobs([s,other],meta,run,data,games)
    assert [j["conditions"]["repeat_id"] for j in jobs]==[0,1]


def test_jobs_reject_data_change_and_unsafe_log_symlink(api,tmp_path):
    run,data,meta,s,games=sample(api,tmp_path)
    (data/"game.tw-pddl").write_text("changed")
    with pytest.raises(ValueError):api.build_jobs([s],meta,run,data,games)
    games["game.tw-pddl"]["sha256"]=api.digest(data/"game.tw-pddl")
    path=run/"condition/a.jsonl";path.unlink()
    other=tmp_path/"outside.jsonl";other.write_text("{}")
    path.symlink_to(other)
    with pytest.raises(ValueError):api.build_jobs([s],meta,run,data,games)


def test_m5_null_prompt_and_unrecorded_role_are_explicit(api,tmp_path):
    run,data,meta,s,games=sample(api,tmp_path)
    s["group"]="M5";meta["config"]["jobs"][0]["group"]="M5"
    meta["memory_prompt_version"]=None;meta.pop("evaluation_role")
    result=api.build_jobs([s],meta,run,data,games)[0]
    assert result["conditions"]["memory_prompt_version"] is None
    assert result["conditions"]["evaluation_role"] is None
    assert result["conditions"]["evaluation_role_status"]=="not_recorded"


def test_immutable_write_and_gzip_round_trip(api,tmp_path):
    p=tmp_path/"report.json.gz"
    value={"unicode":"中文","nested":[None,True,2]}
    api.write_immutable(p,value)
    original=p.read_bytes()
    assert api.read_json(p)==value
    api.write_immutable(p,value)
    assert p.read_bytes()==original
    with pytest.raises(ValueError):api.write_immutable(p,{"changed":True})
    assert p.read_bytes()==original


def metric_episode(group="M4",repeat=0,budget=1700,split="valid_unseen"):
    from analysis.memory_mainline_metrics import KINDS
    metric=dict(claims=1,evaluated=1,correct=1,incorrect=0,unevaluated=0,rate=1)
    updates=dict(logged_steps=1,skipped=0,expected=1,failed=0,model_updates=0,
                 updates_with_illegal=0,illegal_operations=0,operations_proposed=0,
                 unknown_operation_denominator_updates=0,failure_reasons={})
    return dict(run_key=f"{group}/{repeat}/{budget}/{split}",group=group,split=split,
                task_id="private",config_id="same",scored_steps=1,
                metrics={k:deepcopy(metric) for k in KINDS},updates=updates,
                critical_errors=dict(first_step=None,affected_steps=0,longest_consecutive_steps=0,step_numbers=[]),
                public_evidence_coverage=dict(unsupported_steps=[],unsupported_fragments=[]),
                conditions=dict(group=group,split=split,budget_tokens=budget,repeat_id=repeat,
                    evaluation_role="formal",evaluation_role_status="recorded",model="m",
                    prompt_version="p3",memory_prompt_version="memory-p3",memory_render_version="v1",
                    temperature=0,thought=True,k=1,max_steps=100,verifier_version="v3"))


def test_aggregation_separates_repeats_budgets_splits_and_versions(api):
    rows=[metric_episode(),metric_episode(repeat=1),metric_episode(budget=None),
          metric_episode(split="valid_seen")]
    changed=metric_episode(group="M5");changed["conditions"]["memory_prompt_version"]=None
    rows.append(changed)
    result=api.aggregate(rows,{"fingerprint":"fp"})
    assert len(result["groups"])==5
    assert result["inventory"]["episodes"]==5
    assert "private" not in json.dumps(result)
    assert all(g["metrics"]["fact_precision"]["evaluated"]==1 for g in result["groups"])
    assert all(g["updates"]["illegal_operation_rate"] is None for g in result["groups"])


def test_aggregation_uses_counts_not_mean_rates(api):
    a=metric_episode();b=metric_episode();b["run_key"]="b"
    b["metrics"]["fact_precision"].update(claims=9,evaluated=9,correct=0,incorrect=9,rate=0)
    result=api.aggregate([a,b],{})
    assert result["groups"][0]["metrics"]["fact_precision"]["rate"]==0.1
    with pytest.raises(ValueError):api.aggregate([a,a],{})


def test_missing_metadata_temperature_waits_for_native_call_audit(api,tmp_path):
    run,data,meta,s,games=sample(api,tmp_path);meta.pop("temperature")
    job=api.build_jobs([s],meta,run,data,games)[0]
    assert job["conditions"]["temperature"] is None
    assert job["conditions"]["temperature_status"]=="pending_native_trajectory_audit"


def test_resume_rejects_changed_payload_even_if_header_matches(api,tmp_path):
    p=tmp_path/"x.json.gz"
    job=dict(summary=dict(run_key="k"),source_sha256="source",game_sha256="game")
    payload=dict(episode=dict(run_key="k"),replay_report=dict(status="matched",replay_matched=True))
    envelope=dict(fingerprint="one",source_sha256="source",game_sha256="game",
                  payload_sha256=api.fingerprint(payload),**payload)
    envelope["episode"]["forged"]="changed"
    api.write_immutable(p,envelope)
    with pytest.raises(ValueError):api.load_completed(p,job,"one")


def checkpoint(api):
    summary=dict(run_key="k",config_id="c",group="M4",split="valid_seen",task_id="t",
                 task_type="type",gamefile="g",repeat_id=0,steps=3,won=False)
    conditions=dict(group="M4",split="valid_seen",repeat_id=0,temperature=None,
                    temperature_status="pending_native_trajectory_audit")
    job=dict(summary=summary,conditions=conditions,source_sha256="source",game_sha256="game")
    episode={k:summary[k] for k in ("run_key","config_id","group","split","task_id")}
    episode.update(source_log_sha256="source",gamefile_sha256="game",scored_steps=2,
                   conditions=dict(conditions,temperature=0,temperature_status="verified_native_trajectory"),
                   outcome=dict(steps=3,won=False),updates=dict(logged_steps=3,expected=2,skipped=1),
                   steps=[dict(step=1,skipped=None),dict(step=2,skipped=None),dict(step=3,skipped="episode_over")])
    report={k:summary[k] for k in ("run_key","split","task_id","task_type","gamefile")}
    report.update(status="matched",replay_matched=True,source_log_sha256="source",
                  gamefile_sha256="game",gamefile_checksum_verified=True,
                  expected_steps=3,executed_steps=3,matched_steps=3,
                  recorded_final_won=False,replayed_final_won=False)
    envelope=dict(fingerprint="one",source_sha256="source",game_sha256="game",
                  episode=episode,replay_report=report)
    envelope["payload_sha256"]=api.fingerprint(dict(episode=episode,replay_report=report))
    return job,envelope


def test_resume_checks_full_fingerprint_and_inner_identity(api,tmp_path):
    job,envelope=checkpoint(api);p=tmp_path/"x.json.gz"
    api.write_immutable(p,envelope)
    assert api.load_completed(p,job,"one")["episode"]["run_key"]=="k"
    with pytest.raises(ValueError):api.load_completed(p,job,"two")
    job["summary"]["run_key"]="other"
    with pytest.raises(ValueError):api.load_completed(p,job,"one")


@pytest.mark.parametrize("damage",["group","repeat","steps","truth_steps","outcome","source","game","condition","payload"])
def test_resume_rejects_semantic_header_mutations(api,tmp_path,damage):
    job,envelope=checkpoint(api)
    if damage=="group":envelope["episode"]["group"]="M5"
    if damage=="repeat":envelope["episode"]["conditions"]["repeat_id"]=2
    if damage=="steps":envelope["episode"]["scored_steps"]=999
    if damage=="truth_steps":envelope["replay_report"]["matched_steps"]=0
    if damage=="outcome":envelope["episode"]["outcome"]["won"]=True
    if damage=="source":envelope["episode"]["source_log_sha256"]="other"
    if damage=="game":envelope["replay_report"]["gamefile_sha256"]="other"
    if damage=="condition":envelope["episode"]["conditions"]["group"]="M5"
    if damage=="payload":envelope["episode"]["steps"].pop()
    envelope["payload_sha256"]=api.fingerprint(dict(episode=envelope["episode"],replay_report=envelope["replay_report"]))
    p=tmp_path/"x.json.gz";api.write_immutable(p,envelope)
    with pytest.raises(ValueError):api.load_completed(p,job,"one")


def test_verifier_version_comes_from_group_registry(api,tmp_path):
    run,data,meta,s,games=sample(api,tmp_path)
    meta["config"]["jobs"][0]["group"]="M4-V";s["group"]="M4-V"
    meta["group_verifier_versions"]={"condition":dict(group="M4-V",verifier_version="verifier-v3",enabled_rules=["R1"])}
    values=api.build_jobs([s],meta,run,data,games)[0]["conditions"]
    assert values["verifier_version"]=="verifier-v3" and values["enabled_rules"]==["R1"]
    assert values["verifier_status"]=="recorded"
    meta["group_verifier_versions"]["condition"]["group"]="M5-V"
    with pytest.raises(ValueError):api.build_jobs([s],meta,run,data,games)
