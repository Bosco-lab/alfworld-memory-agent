"""C 正式报告导出的分母、来源与隐私回归。"""
from copy import deepcopy
import importlib
from pathlib import Path

import pytest

from analysis.memory_mainline_metrics import KINDS
from scripts import score_c_formal as scorer

ROOT=Path(__file__).resolve().parents[1]


def test_report_entrypoint_exists():
    assert (ROOT/"scripts/report_c_formal.py").is_file(), "缺少正式报告导出入口"


@pytest.fixture
def api():
    return importlib.import_module("scripts.report_c_formal")


def episode(key="private-key",split="valid_seen",repeat=0):
    zero=dict(claims=0,evaluated=0,correct=0,incorrect=0,unevaluated=0,rate=None)
    metrics={k:dict(zero) for k in KINDS}
    metrics["fact_precision"]=dict(claims=3,evaluated=2,correct=1,incorrect=1,unevaluated=1,rate=.5)
    checks=[dict(kind="fact_precision",path="/holding",correct=True),
            dict(kind="fact_precision",path="/objects/cup 1/location",correct=False),
            dict(kind="fact_precision",path="/searched/bowl 1/found/cup 1",correct=None)]
    return dict(schema_version=scorer.VERSION,run_key=key,group="M5",split=split,config_id="private-config",
        task_id="private-task",source_log_sha256="source",gamefile_sha256="game",
        conditions=dict(group="M5",split=split,repeat_id=repeat,budget_tokens=1700,model="model",
            prompt_version="p3",memory_prompt_version=None,memory_render_version="memory-render-v1",
            temperature=0,temperature_status="verified_native_trajectory",thought=True,k=1,max_steps=100,
            evaluation_role=None,evaluation_role_status="not_recorded",verifier_version=None,
            verifier_status="not_applicable",enabled_rules=[]),
        scored_steps=1,metrics=metrics,updates=dict(logged_steps=2,skipped=1,expected=1,failed=0,model_updates=0,
            updates_with_illegal=0,illegal_operations=0,operations_proposed=0,
            unknown_operation_denominator_updates=0,failure_reasons={}),
        critical_errors=dict(first_step=1,step_numbers=[1],affected_steps=1,longest_consecutive_steps=1),
        public_evidence_coverage=dict(unsupported_steps=[],unsupported_fragments=[]),
        steps=[dict(step=1,skipped=None,checks=checks),dict(step=2,skipped="episode_over",checks=[])],
        outcome=dict(steps=2,won=False))


def bundle(tmp_path,episodes):
    src=tmp_path/"private";src.mkdir()
    hashes={name:scorer.digest(ROOT/name) for name in ("scripts/score_c_formal.py","analysis/memory_mainline_metrics.py","agent/replay.py")}
    jobs=[dict(run_key=e["run_key"],source_sha256=e["source_log_sha256"],game_sha256=e["gamefile_sha256"],
               conditions=e["conditions"]) for e in episodes]
    inputs=dict(jobs=jobs,source_sha256=hashes)
    fp=scorer.fingerprint(inputs)
    receipt=dict(fingerprint=fp,expected_episodes=len(episodes),source_sha256=hashes,
                 schema_version=scorer.RUNNER_VERSION,metric_version=scorer.VERSION,api_requests=0)
    index=[scorer.compact_episode(e) for e in episodes]
    for e in episodes:
        payload=dict(episode=e,replay_report=dict(status="matched",replay_matched=True))
        envelope=dict(fingerprint=fp,source_sha256=e["source_log_sha256"],game_sha256=e["gamefile_sha256"],
                      payload_sha256=scorer.fingerprint(payload),**payload)
        scorer.write_immutable(src/"episodes"/(scorer.fingerprint(e["run_key"])+".json.gz"),envelope)
    scorer.write_immutable(src/"inputs.json",inputs)
    scorer.write_immutable(src/"input_receipt.json",receipt)
    scorer.write_immutable(src/"episode_index.json.gz",index)
    scorer.write_immutable(src/"aggregate.json",scorer.aggregate(index,receipt))
    return src


def test_export_fact_categories_restore_counts_and_keep_null(api,tmp_path):
    src=bundle(tmp_path,[episode()])
    out=tmp_path/"public";result=api.export_results(src,out,expected_episodes=1)
    assert result["verified_shards"]==1
    rows=api.read_csv(out/"fact_precision_by_category.csv")
    assert len(rows)==6
    assert sum(int(r["claims"]) for r in rows)==3
    assert sum(int(r["evaluated"]) for r in rows)==2
    assert sum(int(r["correct"]) for r in rows)==1
    assert sum(int(r["incorrect"]) for r in rows)==1
    assert sum(int(r["unevaluated"]) for r in rows)==1
    updates=api.read_csv(out/"updates_by_condition.csv")
    assert updates[0]["illegal_operation_rate"]=="null"
    assert updates[0]["operation_rate_status"]=="not_applicable"
    for p in out.iterdir():
        assert "private-task" not in p.read_text(encoding="utf-8-sig")
        assert "private-key" not in p.read_text(encoding="utf-8-sig")
        assert str(src) not in p.read_text(encoding="utf-8-sig")


def test_only_matched_two_split_conditions_are_pooled(api,tmp_path):
    eps=[episode("private-key-a","valid_seen"),episode("private-key-b","valid_unseen"),episode("private-key-c","valid_unseen",1)]
    src=bundle(tmp_path,eps);out=tmp_path/"public"
    api.export_results(src,out,expected_episodes=3)
    result=scorer.read_json(out/"aggregate.json")
    assert len(result["groups"])==3
    assert len(result["pooled_groups"])==1
    pooled=result["pooled_groups"][0]
    assert pooled["conditions"]["split"]=="all_available" and pooled["episodes"]==2
    assert pooled["conditions"]["repeat_id"]==0
    assert pooled["metrics"]["fact_precision"]["claims"]==6


@pytest.mark.parametrize("damage",["aggregate","index","payload","extra_shard","inputs"])
def test_export_rejects_inconsistent_sources_before_output(api,tmp_path,damage):
    src=bundle(tmp_path,[episode()])
    if damage=="aggregate":
        p=src/"aggregate.json";value=scorer.read_json(p);value["inventory"]["episodes"]=999
    elif damage=="index":
        p=src/"episode_index.json.gz";value=scorer.read_json(p);value[0]["scored_steps"]=999
    elif damage=="payload":
        p=next((src/"episodes").glob("*.gz"));value=scorer.read_json(p);value["episode"]["steps"][0]["checks"][0]["correct"]=False
    elif damage=="extra_shard":
        scorer.write_immutable(src/"episodes/extra.json.gz",{});p=None
    else:
        p=src/"inputs.json";value=scorer.read_json(p);value["jobs"][0]["source_sha256"]="other"
    if p:
        p.unlink();scorer.write_immutable(p,value)
    out=tmp_path/"public"
    with pytest.raises(ValueError):api.export_results(src,out,expected_episodes=1)
    assert not out.exists()


def test_classification_rejects_unrecognized_fact_path(api):
    with pytest.raises(ValueError):api.fact_category("/new_schema/field")


def test_export_never_overwrites_directory(api,tmp_path):
    src=bundle(tmp_path,[episode()]);out=tmp_path/"public";out.mkdir()
    with pytest.raises(FileExistsError):api.export_results(src,out,expected_episodes=1)


def test_fact_path_categories_match_frozen_precision_checks(api):
    expected={"/holding":"holding","/at":"at","/objects/cup 1/location":"object_location",
              "/objects/cup 1/states/hot":"object_state","/searched/microwave 1/opened":"searched_opened",
              "/searched/countertop 1/found/cup 1":"searched_found"}
    assert {p:api.fact_category(p) for p in expected}==expected


def test_no_pooling_across_model_conditions(api,tmp_path):
    a=episode("private-a","valid_seen");b=episode("private-b","valid_unseen")
    b["conditions"]["model"]="different-model"
    src=bundle(tmp_path,[a,b]);out=tmp_path/"public"
    api.export_results(src,out,expected_episodes=2)
    assert scorer.read_json(out/"aggregate.json")["pooled_groups"]==[]


def test_export_binds_conditions_to_original_input_jobs(api,tmp_path):
    src=bundle(tmp_path,[episode()])
    p=src/"episode_index.json.gz";index=scorer.read_json(p);index[0]["conditions"]["repeat_id"]=2
    p.unlink();scorer.write_immutable(p,index)
    p=next((src/"episodes").glob("*.gz"));saved=scorer.read_json(p)
    saved["episode"]["conditions"]["repeat_id"]=2
    saved["payload_sha256"]=scorer.fingerprint(dict(episode=saved["episode"],replay_report=saved["replay_report"]))
    p.unlink();scorer.write_immutable(p,saved)
    p=src/"aggregate.json";p.unlink()
    scorer.write_immutable(p,scorer.aggregate(index,scorer.read_json(src/"input_receipt.json")))
    with pytest.raises(ValueError):api.export_results(src,tmp_path/"public",expected_episodes=1)
