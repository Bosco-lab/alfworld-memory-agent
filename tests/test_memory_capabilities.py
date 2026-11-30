"""能力评分器必须抓住真实遗漏和副作用，准备模式不得执行模型。"""
from copy import deepcopy
import importlib
import importlib.util
import json
from pathlib import Path
import pytest
from agent.memory_contract import empty_memory
from agent.plan import build_plan

@pytest.fixture
def cap():
    assert importlib.util.find_spec("analysis.memory_capabilities") is not None, "缺少独立能力评分器"
    return importlib.import_module("analysis.memory_capabilities")

@pytest.fixture
def case():
    memory=empty_memory(build_plan("heat some cup and put it in sidetable.").subgoals)
    memory["at"]="cabinet 1"
    memory["searched"]=[{"location":"cabinet 1","step":2,"observed_inside":True,
                       "opened":True,"found":[],"last_placed_step":3}]
    memory["note"]={"a/b~c":9}
    return {"id":"close-known","family":"history_preservation","role":"synthetic_contract",
            "source":{"kind":"synthetic_contract","note":"手工合同用例"},
            "task":"heat some cup and put it in sidetable.","step":4,
            "command":"close cabinet 1","feedback":"You close the cabinet 1.",
            "memory_before":memory,"assertions":[
                {"id":"closed","dimension":"feedback_coverage","path":"/searched/0/opened","op":"equals","value":False},
                {"id":"history","dimension":"history_preservation","path":"/searched/0/observed_inside","op":"unchanged"},
                {"id":"time","dimension":"history_preservation","path":"/searched/0/step","op":"unchanged"},
                {"id":"placed","dimension":"history_preservation","path":"/searched/0/last_placed_step","op":"unchanged"},
                {"id":"extension","dimension":"history_preservation","path":"/note/a~1b~0c","op":"unchanged"}],
            "allowed_change_paths":["/searched/0/opened"]}

def correct(case):
    answer=deepcopy(case["memory_before"])
    answer["searched"][0]["opened"]=False
    return answer

def test_scores_correct_close_without_mutating_input(cap,case):
    original=deepcopy(case); answer=correct(case); original_answer=deepcopy(answer)
    result=cap.evaluate_case(case,answer)
    assert result["passed"] and all(x["passed"] for x in result["assertions"])
    assert not result["unexpected_changes"]
    assert case==original and answer==original_answer

def test_empty_patch_is_not_mistaken_for_success(cap,case):
    result=cap.evaluate_case(case,case["memory_before"])
    assert not result["passed"]
    assert [x["id"] for x in result["assertions"] if not x["passed"]]==["closed"]

@pytest.mark.parametrize("damage",["erase_seen","refresh_search","erase_placement","drop_extension","invent_object","wrong_binding"])
def test_detects_history_and_unrelated_damage(cap,case,damage):
    answer=correct(case)
    if damage=="erase_seen": answer["searched"][0]["observed_inside"]=False
    if damage=="refresh_search": answer["searched"][0]["step"]=4
    if damage=="erase_placement": answer["searched"][0]["last_placed_step"]=None
    if damage=="drop_extension": del answer["note"]
    if damage=="invent_object": answer["objects"]["cup 99"]={"location":None,"states":[],"last_seen":4,"source":"feedback"}
    if damage=="wrong_binding": answer["subgoals"][0].update(status="done",object="mug 1")
    result=cap.evaluate_case(case,answer)
    assert not result["passed"] and result["unexpected_changes"]

def test_allowed_path_prefix_is_segment_aware(cap,case):
    case["memory_before"]["note"]={"1":0,"10":0}
    case["assertions"]=[case["assertions"][0]]
    case["allowed_change_paths"]+=["/note/1"]
    answer=correct(case); answer["note"]["10"]=1
    result=cap.evaluate_case(case,answer)
    assert not result["passed"]
    assert any(x["path"]=="/note/10" for x in result["unexpected_changes"])

@pytest.mark.parametrize("mutation",["bad_escape","missing_unchanged","empty_assertions","unknown_operator","root_permission","unknown_role"])
def test_rejects_invalid_or_vacuous_cases(cap,case,mutation):
    if mutation=="bad_escape": case["assertions"][0]["path"]="/bad~2path"
    if mutation=="missing_unchanged": case["assertions"][1]["path"]="/missing"
    if mutation=="empty_assertions": case["assertions"]=[]
    if mutation=="unknown_operator": case["assertions"][0]["op"]="guess"
    if mutation=="root_permission": case["allowed_change_paths"]=[""]
    if mutation=="unknown_role": case["role"]="independent_test"
    with pytest.raises(ValueError): cap.validate_case(case)

def test_set_equality_allows_order_but_not_missing_or_duplicate_items(cap,case):
    case["memory_before"]["searched"][0]["found"]=["mug 1","mug 2"]
    case["assertions"]=[{"id":"contents","dimension":"event_consistency","path":"/searched/0/found","op":"set_equals","value":["mug 1","mug 2"]}]
    case["allowed_change_paths"]=["/searched/0/found"]
    answer=deepcopy(case["memory_before"]);answer["searched"][0]["found"].reverse()
    assert cap.evaluate_case(case,answer)["passed"]
    answer["searched"][0]["found"]=["mug 1"]
    assert not cap.evaluate_case(case,answer)["passed"]

def test_absence_length_and_missing_expected_value_are_distinct(cap,case):
    case["assertions"]=[
        {"id":"absent","dimension":"target_binding","path":"/objects/cup 99","op":"absent"},
        {"id":"empty","dimension":"event_consistency","path":"/failures","op":"length_equals","value":0}]
    assert cap.evaluate_case(case,case["memory_before"])["passed"]
    case["assertions"].append({"id":"not-null","dimension":"target_binding","path":"/objects/cup 99","op":"equals","value":None})
    assert not cap.evaluate_case(case,case["memory_before"])["passed"]

def test_invalid_memory_failed_update_or_illegal_edit_cannot_pass(cap,case):
    answer=correct(case)
    assert not cap.evaluate_case(case,answer,failed=True)["passed"]
    assert not cap.evaluate_case(case,answer,illegal_operations=[{"reason":"rejected"}])["passed"]
    del answer["holding"]
    result=cap.evaluate_case(case,answer)
    assert not result["passed"] and not result["valid_memory"]

def test_load_rejects_duplicate_case_identity_across_sources(cap,case,tmp_path):
    paths=[]
    for name in ("a","b"):
        path=tmp_path/(name+".json")
        path.write_text(json.dumps({"schema_version":"memory-capabilities-v1","description":"人工集","cases":[case]}))
        paths.append(path)
    with pytest.raises(ValueError): cap.load_cases(paths)

def test_data_fixture_contract_and_new_training_roles_are_separate(cap):
    root=Path(__file__).resolve().parents[1]
    cases=cap.load_cases(sorted((root/"examples/memory_capabilities").glob("*.json")))
    assert cases and len({x["id"] for x in cases})==len(cases)
    assert {x["role"] for x in cases}=={"synthetic_contract","historical_regression","new_train_probe"}

@pytest.fixture
def cli():
    assert importlib.util.find_spec("scripts.check_memory_capabilities") is not None, "缺少纯离线能力入口"
    return importlib.import_module("scripts.check_memory_capabilities")

def fixture_file(tmp_path,case):
    path=tmp_path/"cases.json"
    path.write_text(json.dumps({"schema_version":"memory-capabilities-v1","description":"离线入口夹具","cases":[case]}))
    return path

def forbid_remote(monkeypatch):
    import agent.llm_client
    import socket
    def forbidden(*a,**k): pytest.fail("离线准备或M5检查不得创建付费客户端或连接网络")
    monkeypatch.setattr(agent.llm_client.LLMClient,"__init__",forbidden)
    monkeypatch.setattr(socket.socket,"connect",forbidden)
    monkeypatch.setattr(socket,"create_connection",forbidden)

def test_prepare_exports_only_public_messages_and_no_execution(cli,case,tmp_path,monkeypatch):
    forbid_remote(monkeypatch)
    case["source"]["note"]="GOLD_SOURCE_SENTINEL"
    case["assertions"][0]["id"]="GOLD_ASSERTION_SENTINEL"
    path=fixture_file(tmp_path,case);out=tmp_path/"prepared"
    assert cli.main(["prepare-m4","--cases",str(path),"--output-dir",str(out),"--repeats","3"])==0
    manifest=json.loads((out/"manifest.json").read_text())
    rows=[json.loads(s) for s in (out/"requests.jsonl").read_text().splitlines()]
    assert manifest["model_execution_status"]=="not_run" and manifest["api_requests"]==0
    assert len(rows)==3 and {x["repeat_id"] for x in rows}=={0,1,2}
    assert all(x["messages"]==rows[0]["messages"] for x in rows)
    content=json.dumps([x["messages"] for x in rows])
    assert "GOLD_SOURCE_SENTINEL" not in content and "GOLD_ASSERTION_SENTINEL" not in content
    assert all(set(x["model_input"])=={"task","plan","memory","step","command","feedback"} for x in rows)

def test_m5_checks_real_rules_and_outputs_all_cases(cli,case,tmp_path,monkeypatch):
    forbid_remote(monkeypatch)
    path=fixture_file(tmp_path,case);out=tmp_path/"m5"
    assert cli.main(["m5","--cases",str(path),"--output-dir",str(out)])==0
    report=json.loads((out/"results.json").read_text())
    assert report["api_requests"]==0 and len(report["results"])==1
    assert report["results"][0]["evaluation"]["passed"]
    assert report["results"][0]["update"]["calls"]==[]

def test_m5_capability_failure_is_reported_not_omitted(cli,case,tmp_path,monkeypatch):
    forbid_remote(monkeypatch)
    # 人为设置与明确close反馈矛盾的期望，验证失败报告；不依赖待修的M5缺陷。
    case["assertions"][0]["value"]=True
    path=fixture_file(tmp_path,case);out=tmp_path/"gap"
    assert cli.main(["m5","--cases",str(path),"--output-dir",str(out)])==1
    report=json.loads((out/"results.json").read_text())
    assert len(report["results"])==1 and report["summary"]["failed"]==1

def test_nonempty_output_cannot_be_overwritten(cli,case,tmp_path):
    path=fixture_file(tmp_path,case);out=tmp_path/"existing";out.mkdir()
    marker=out/"keep.txt";marker.write_text("保留")
    assert cli.main(["validate","--cases",str(path),"--output-dir",str(out)])==2
    assert marker.read_text()=="保留"

def test_strict_json_types_and_duplicate_set_values_fail(cap,case):
    case["assertions"]=[{"id":"type","dimension":"history_preservation","path":"/note/a~1b~0c","op":"equals","value":True}]
    answer=deepcopy(case["memory_before"]);answer["note"]["a/b~c"]=1
    assert not cap.evaluate_case(case,answer)["passed"]
    case["assertions"]=[{"id":"set","dimension":"event_consistency","path":"/searched/0/found","op":"set_equals","value":["mug 1","mug 2"]}]
    answer=deepcopy(case["memory_before"]);answer["searched"][0]["found"]=["mug 1","mug 1"]
    assert not cap.evaluate_case(case,answer)["passed"]

def test_contains_requires_nonempty_text_evidence(cap,case):
    case["memory_before"]["note"]["condition"]="Nothing happens."
    case["assertions"]=[{"id":"failure-evidence","dimension":"event_consistency",
        "path":"/note/condition","op":"contains","value":"Nothing happens."}]
    case["allowed_change_paths"]=["/note/condition"]
    answer=deepcopy(case["memory_before"])
    answer["note"]["condition"]='{"feedback":"Nothing happens.","holding":"cup 1"}'
    assert cap.evaluate_case(case,answer)["passed"]
    answer["note"]["condition"]="missing feedback"
    assert not cap.evaluate_case(case,answer)["passed"]
    answer["note"]["condition"]=["Nothing happens."]
    assert not cap.evaluate_case(case,answer)["passed"]
    case["assertions"][0]["value"]=""
    with pytest.raises(ValueError): cap.validate_case(case)

def test_one_of_is_typed_nonempty_and_rejects_unlisted_binding(cap,case):
    case["assertions"]=[{"id":"binding","dimension":"target_binding","path":"/subgoals/0/object","op":"one_of","value":[None,"cup 1"]}]
    case["allowed_change_paths"]=["/subgoals/0/object"]
    answer=deepcopy(case["memory_before"])
    assert cap.evaluate_case(case,answer)["passed"]
    answer["subgoals"][0]["object"]="cup 1"
    assert cap.evaluate_case(case,answer)["passed"]
    answer["subgoals"][0]["object"]="mug 1"
    assert not cap.evaluate_case(case,answer)["passed"]
    case["assertions"][0]["value"]=[]
    with pytest.raises(ValueError):cap.validate_case(case)

def test_non_json_memory_returns_failed_score_and_does_not_crash(cap,case):
    answer=correct(case); answer["note"]["bad"]=float("nan")
    result=cap.evaluate_case(case,answer)
    assert not result["passed"] and not result["valid_memory"]
    assert len(result["assertions"])==len(case["assertions"])

def test_evaluation_does_not_alias_caller_memory(cap,case):
    case["assertions"]=[{"id":"objects","dimension":"history_preservation","path":"/objects","op":"unchanged"}]
    answer=correct(case);result=cap.evaluate_case(case,answer)
    result["assertions"][0]["actual"]["mug 99"]={}
    assert "mug 99" not in answer["objects"]

def fixture_cases():
    from analysis.memory_capabilities import load_cases
    root=Path(__file__).resolve().parents[1]
    return load_cases(sorted((root/"examples/memory_capabilities").glob("*.json")))

@pytest.mark.parametrize("sample",fixture_cases(),ids=lambda c:c["id"])
def test_existing_m5_public_updates_and_recovery(cap,sample,monkeypatch):
    forbid_remote(monkeypatch)
    from agent.memory import RuleMemory
    from agent.memory_ports import checked_update
    update=checked_update(RuleMemory(),sample["memory_before"],task=sample["task"],
        plan=build_plan(sample["task"]),step=sample["step"],command=sample["command"],
        feedback=sample["feedback"],task_id=sample["id"],repeat_id=0)
    result=cap.evaluate_case(sample,update.memory,failed=update.failed,illegal_operations=update.illegal_operations)
    assert result["passed"],result
    assert not update.calls

def test_allowed_fixture_changes_have_explicit_value_constraints(cap):
    for sample in fixture_cases():
        assertions=[a for a in sample["assertions"] if a["op"] in {"equals","set_equals","unchanged","one_of","contains"}]
        for path in sample["allowed_change_paths"]:
            parts=cap.pointer_parts(path)
            covered=any(parts[:len(cap.pointer_parts(a["path"]))]==cap.pointer_parts(a["path"])
                        for a in assertions)
            # 新failure记录用三个独立字段及精确键数约束，允许condition带上下文。
            children={cap.pointer_parts(a["path"])[-1] for a in assertions
                      if len(cap.pointer_parts(a["path"]))==len(parts)+1
                      and cap.pointer_parts(a["path"])[:-1]==parts}
            bounded=any(a["op"]=="length_equals" and a["path"]==path and a["value"]==len(children)
                        for a in sample["assertions"])
            assert covered or (bool(children) and bounded),(sample["id"],path)

def test_take_goal_corruption_cannot_hide_inside_allowed_paths(cap,monkeypatch):
    forbid_remote(monkeypatch)
    from agent.memory import RuleMemory
    from agent.memory_ports import checked_update
    sample=next(c for c in fixture_cases() if c["id"]=="contract-07-take-field-linkage")
    update=checked_update(RuleMemory(),sample["memory_before"],task=sample["task"],
        plan=build_plan(sample["task"]),step=sample["step"],command=sample["command"],
        feedback=sample["feedback"],task_id=sample["id"],repeat_id=0)
    assert cap.evaluate_case(sample,update.memory)["passed"]
    for index in (0,2):
        corrupted=deepcopy(update.memory)
        corrupted["subgoals"][index].update(object="mug 99",instance="fridge 99")
        assert not cap.evaluate_case(sample,corrupted)["passed"]

@pytest.mark.parametrize("invalid",[{1:[1]},{"1":(1,)}])
def test_python_values_cannot_be_silently_normalized_to_json(cap,case,invalid):
    case["memory_before"]["note"]={"1":[1]}
    case["assertions"]=[{"id":"extension","dimension":"history_preservation","path":"/note","op":"unchanged"}]
    answer=deepcopy(case["memory_before"]);answer["note"]=invalid
    result=cap.evaluate_case(case,answer)
    assert not result["passed"] and not result["valid_memory"]
