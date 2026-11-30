"""C 主线离线评分：公开证据、分母和历史时点回归。"""
from copy import deepcopy
import importlib
import json
from pathlib import Path

import pytest

from agent.memory_contract import TaskSpec, empty_memory

TASK = TaskSpec("pick_heat_then_place_in_recep", "cup", "sidetable")


def module():
    return importlib.import_module("analysis.memory_mainline_metrics")


def goal(kind="take", obj=None, instance=None, status="todo", phase=1):
    return dict(id=f"{kind}{phase}", kind=kind, name=f"{kind} cup",
                object=obj, instance=instance, status=status)


def obj(location, states=()):
    return dict(location=location, states=list(states), last_seen=0,
                source="initial_observation")


def search(location="cabinet 1", step=0, opened=False, found=(), inside=True, placed=None):
    return dict(location=location, step=step, opened=opened, found=list(found),
                observed_inside=inside, last_placed_step=placed)


def truth(held=(), locations=None, **extra):
    data = dict(held_objects=list(held), object_locations=locations or {},
                at_receptacles=["cabinet 1"], opened_receptacles=[],
                clean_objects=[], hot_objects=[], cool_objects=[], toggled_objects=[])
    data.update(extra)
    return data


def episode(memories, events, *, initial="You are in the middle of a room.",
            initial_truth=None, updates=None, task=TASK, group="M4"):
    """人工构造、连续且逐字对应的回放前缀，不调用M5生成预期。"""
    rows = []
    records = [dict(event="initial", step=0, offline_ground_truth=True,
                    feedback=initial, truth=deepcopy(initial_truth or truth()))]
    observation = initial
    current_truth = deepcopy(initial_truth or truth())
    for index, ((command, feedback, after_truth), (before, after)) in enumerate(zip(events, memories), 1):
        update = dict(failed=False, reason=None, illegal_operations=[],
                      diagnostics={"operations_proposed": 0, "prompt_version": "memory-p3"})
        if updates: update = updates[index - 1]
        row = dict(step=index, command=command, observation=observation, feedback=feedback,
                   task_spec=task.to_dict(), task_type=task.task_type, group=group,
                   run_key="test:r0", config_id="test", task_id="test-task", split="train",
                   memory_before=deepcopy(before), memory_after=deepcopy(after),
                   memory_update=deepcopy(update), done=False, is_invalid_action=feedback == "Nothing happens.")
        rows.append(row)
        records.append(dict(event="step", step=index, command=command,
                            observation_before=observation, feedback=feedback,
                            offline_ground_truth=True, matches_log=True,
                            is_invalid_action=row["is_invalid_action"],
                            truth_before=deepcopy(current_truth), truth_after=deepcopy(after_truth)))
        current_truth = deepcopy(after_truth)
        observation = feedback
    report = dict(status="matched", replay_matched=True, expected_steps=len(rows),
                  matched_steps=len(rows), source_log_sha256="a" * 64,
                  gamefile_sha256="b" * 64, run_key="test:r0")
    return rows, records, report


def score(*args, **kwargs):
    rows, records, report = episode(*args, **kwargs)
    return module().evaluate_episode(rows, records, report)


def metric(result, kind):
    return result["metrics"][kind]


def test_todo_mug_binding_is_false_and_not_a_done_completion_claim():
    before = empty_memory([goal()])
    after = deepcopy(before)
    after["subgoals"][0]["object"] = "mug 1"
    result = score([(before, after)], [("look", "On the cabinet 1, you see a mug 1.",
                                     truth(locations={"mug 1": ["cabinet 1"]}))])
    assert metric(result, "binding_type")["incorrect"] == 1
    assert metric(result, "binding_instance")["incorrect"] == 1
    assert metric(result, "completion_evidence")["claims"] == 0
    assert result["critical_errors"]["first_step"] == 1


def test_correct_type_alone_does_not_prove_an_instance_binding():
    before = empty_memory([goal()])
    after = deepcopy(before)
    after["subgoals"][0]["object"] = "cup 99"
    result = score([(before, after)], [("look", "Nothing happens.", truth())])
    assert metric(result, "binding_type")["correct"] == 1
    assert metric(result, "binding_instance")["unevaluated"] == 1
    assert metric(result, "binding_instance")["rate"] is None


def test_recall_includes_initial_observation_but_not_hidden_target_or_hidden_hot():
    before = empty_memory()
    t = truth(locations={"cup 1": ["cabinet 1"], "cup 2": ["cabinet 2"]}, hot_objects=["cup 1"])
    result = score([(before, before)], [("look", "Nothing happens.", t)],
                   initial="On the cabinet 1, you see a cup 1.", initial_truth=t)
    obligations = result["steps"][0]["public_evidence"]
    assert any(x["entity"] == "cup 1" and x["field"] == "location" for x in obligations)
    assert not any(x["entity"] == "cup 2" for x in obligations)
    assert not any(x["field"] == "hot" for x in obligations)
    assert metric(result, "key_recall")["incorrect"] >= 1


def test_failed_feedback_echo_does_not_make_an_unseen_instance_observed():
    before = empty_memory([goal(obj="cup 9")])
    result = score([(before, before)], [("take cup 9 from cabinet 1",
                   "You cannot take cup 9.", truth())])
    assert "cup 9" not in result["steps"][0]["public_entities"]
    assert metric(result, "binding_instance")["unevaluated"] == 1


def test_skipped_terminal_snapshot_is_not_scored_as_after_state():
    before = empty_memory()
    updates = [dict(failed=False, reason=None, illegal_operations=[],
                    diagnostics={"skipped": "episode_over"})]
    result = score([(before, before)], [("take cup 1 from cabinet 1",
                   "You pick up the cup 1 from the cabinet 1.",
                   truth(held=["cup 1"], locations={"cup 1": ["hand"]}))], updates=updates)
    assert result["updates"]["skipped"] == 1
    assert result["updates"]["expected"] == 0
    assert result["scored_steps"] == 0
    assert metric(result, "fact_precision")["claims"] == 0


def test_failed_update_stays_in_failure_denominator_and_is_scored():
    before = empty_memory()
    upd = dict(failed=True, reason="Invalid JSON", illegal_operations=[], diagnostics={})
    result = score([(before, before)], [("look", "Nothing happens.", truth())], updates=[upd])
    assert result["updates"]["expected"] == 1
    assert result["updates"]["failed"] == 1
    assert result["updates"]["failure_rate"] == 1
    assert result["scored_steps"] == 1
    assert result["updates"]["unknown_operation_denominator_updates"] == 1
    assert result["updates"]["illegal_operation_rate"] is None


def test_empty_operations_are_not_an_update_failure_and_zero_denominator_is_null():
    m = empty_memory()
    result = score([(m, m)], [("look", "Nothing happens.", truth())])
    assert result["updates"]["failed"] == 0
    assert result["updates"]["operations_proposed"] == 0
    assert result["updates"]["illegal_operation_rate"] is None


def test_illegal_operation_and_update_rates_have_distinct_denominators():
    m = empty_memory()
    upd = dict(failed=False, reason=None, illegal_operations=[{"reason": "invalid path"}],
               diagnostics={"operations_proposed": 4})
    result = score([(m, m), (m, m)], [("look", "Nothing happens.", truth())] * 2,
                   updates=[upd, dict(failed=False, reason=None, illegal_operations=[],
                                      diagnostics={"operations_proposed": 6})])
    assert result["updates"]["illegal_operation_rate"] == .1
    assert result["updates"]["updates_with_illegal_rate"] == .5
    assert result["updates"]["illegal_operations"] == 1


def test_missing_location_projection_is_unevaluated_not_false():
    m = empty_memory()
    m["objects"]["cup 1"] = obj("cabinet 1")
    t = truth()
    del t["object_locations"]
    result = score([(m, m)], [("look", "Nothing happens.", t)], initial_truth=t)
    claims = [x for x in result["steps"][0]["checks"] if x["path"] == "/objects/cup 1/location"]
    assert claims and all(x["correct"] is None for x in claims)


def test_movable_container_projection_is_not_used_as_negative_evidence():
    m = empty_memory()
    m["objects"]["apple 1"] = obj("bowl 1")
    result = score([(m, m)], [("look", "Nothing happens.", truth())])
    claim = next(x for x in result["steps"][0]["checks"] if x["path"] == "/objects/apple 1/location")
    assert claim["correct"] is None


def test_holding_null_is_a_false_claim_when_a_real_object_is_held():
    m = empty_memory()
    t = truth(held=["cup 1"], locations={"cup 1": ["hand"]})
    result = score([(m, m)], [("look", "Nothing happens.", t)], initial_truth=t)
    claim = next(x for x in result["steps"][0]["checks"] if x["path"] == "/holding")
    assert claim["correct"] is False


def test_historical_take_done_remains_supported_after_putting_object_down():
    a = empty_memory([goal(status="todo")])
    b = deepcopy(a)
    b["holding"] = "cup 1"
    b["objects"]["cup 1"] = obj("hand")
    b["subgoals"][0].update(object="cup 1", status="done")
    c = deepcopy(b)
    c["holding"] = None
    c["objects"]["cup 1"]["location"] = "sidetable 1"
    t0 = truth(locations={"cup 1": ["cabinet 1"]})
    t1 = truth(held=["cup 1"], locations={"cup 1": ["hand"]})
    t2 = truth(locations={"cup 1": ["sidetable 1"]})
    result = score([(a, b), (b, c)], [
        ("take cup 1 from cabinet 1", "You pick up the cup 1 from the cabinet 1.", t1),
        ("move cup 1 to sidetable 1", "You move the cup 1 to the sidetable 1.", t2)],
        initial="On the cabinet 1, you see a cup 1.", initial_truth=t0)
    assert metric(result, "completion_evidence")["correct"] == 2


def test_done_without_binding_reports_missing_fields_and_unevaluated_evidence():
    m = empty_memory([goal(kind="heat", status="done")])
    result = score([(m, m)], [("look", "Nothing happens.", truth())])
    assert metric(result, "binding_completeness")["incorrect"] == 2
    assert metric(result, "completion_evidence")["unevaluated"] == 1


def test_two_object_todo_bindings_cannot_reuse_same_object():
    tsk = TaskSpec("pick_two_obj_and_place", "cup", "sidetable")
    m = empty_memory([goal(kind="find", obj="cup 1", phase=1),
                      goal(kind="find", obj="cup 1", phase=2)])
    result = score([(m, m)], [("look", "Nothing happens.",
                   truth(locations={"cup 1": ["cabinet 1"]}))],
                   initial="On the cabinet 1, you see a cup 1.", task=tsk)
    assert metric(result, "binding_constraints")["incorrect"] >= 1


def test_correct_search_history_is_preserved_on_close_and_correction_is_not_penalized():
    a = empty_memory()
    a["searched"] = [search(step=0, opened=True, found=["cup 1"])]
    a["objects"]["cup 1"] = obj("cabinet 1")
    b = deepcopy(a)
    b["searched"][0].update(opened=False, step=1, observed_inside=False)
    t = truth(locations={"cup 1": ["cabinet 1"]})
    result = score([(a, b)], [("close cabinet 1", "You close the cabinet 1.", t)],
                   initial="The cabinet 1 is open. In it, you see a cup 1.",
                   initial_truth=truth(locations={"cup 1": ["cabinet 1"]}, opened_receptacles=["cabinet 1"]))
    assert metric(result, "history_preservation")["incorrect"] >= 2
    corrupted = deepcopy(a)
    corrupted["searched"][0]["step"] = 99
    repaired = deepcopy(a)
    repaired["searched"][0]["opened"] = False
    result2 = score([(corrupted, repaired)], [("close cabinet 1", "You close the cabinet 1.", t)],
                    initial="The cabinet 1 is open. In it, you see a cup 1.",
                    initial_truth=truth(locations={"cup 1": ["cabinet 1"]}, opened_receptacles=["cabinet 1"]))
    assert metric(result2, "history_preservation")["incorrect"] == 0


def test_unknown_feedback_is_reported_and_not_treated_as_complete_evidence():
    m = empty_memory()
    result = score([(m, m)], [("look", "A novel unseen feedback sentence.", truth())])
    assert result["public_evidence_coverage"]["unsupported_steps"] == [1]


@pytest.mark.parametrize("damage", ["status", "step", "feedback", "truth_chain", "memory_chain"])
def test_replay_or_input_chain_mismatch_refuses_scoring(damage):
    m = empty_memory()
    rows, replay, report = episode([(m, m), (m, m)], [("look", "Nothing happens.", truth())] * 2)
    if damage == "status": report["status"] = "diverged"
    elif damage == "step": replay[1]["step"] = 8
    elif damage == "feedback": replay[1]["feedback"] = "Different."
    elif damage == "truth_chain": replay[2]["truth_before"]["held_objects"] = ["mug 1"]
    elif damage == "memory_chain": rows[1]["memory_before"]["holding"] = "mug 1"
    with pytest.raises(ValueError):
        module().evaluate_episode(rows, replay, report)


def test_critical_error_first_step_and_run_counts_are_explicit():
    a = empty_memory([goal()])
    b = deepcopy(a); b["subgoals"][0]["object"] = "mug 1"
    result = score([(a, a), (a, b), (b, b)], [("look", "Nothing happens.", truth())] * 3)
    assert result["critical_errors"]["first_step"] == 2
    assert result["critical_errors"]["step_numbers"] == [2, 3]
    assert result["critical_errors"]["longest_consecutive_steps"] == 2


def test_aggregate_uses_counts_and_reports_affected_episodes():
    m = empty_memory()
    good = score([(m, m)], [("look", "Nothing happens.", truth())])
    bad = deepcopy(m); bad["holding"] = "cup 1"
    wrong = score([(m, bad)], [("look", "Nothing happens.", truth())])
    summary = module().summarize_episodes([good, wrong])
    assert summary["episodes"] == 2
    assert summary["episodes_with_critical_error"] == 1
    assert summary["metrics"]["fact_precision"]["evaluated"] == 2
    assert summary["metrics"]["fact_precision"]["rate"] == .5


def test_input_not_mutated_and_result_is_strict_json():
    m = empty_memory()
    args = episode([(m, m)], [("look", "Nothing happens.", truth())])
    before = deepcopy(args)
    result = module().evaluate_episode(*args)
    assert args == before
    json.dumps(result, allow_nan=False)
    args[0][0]["memory_after"]["extra"] = float("nan")
    with pytest.raises(ValueError):
        module().evaluate_episode(*args)


def test_legacy_summary_preserves_original_observation_policy_exactly():
    from analysis.memory_accuracy import evaluate_memory, summarize_memory_checks
    m = empty_memory([goal("find", obj="cup 1", status="done")])
    rows, replay, report = episode([(m, m)], [("look", "cup 1 is mentioned in an unsupported sentence.", truth())])
    expected = summarize_memory_checks([evaluate_memory(
        m, replay[1]["truth_after"], TASK, observed_targets={"cup 1"},
        semantic_observed_targets={"cup 1"}, replay_steps=replay[1:])])
    result = module().evaluate_episode(rows, replay, report)
    assert result["legacy_v1"]["summary"] == expected


def test_current_found_membership_obligation_is_removed_after_known_take():
    a = empty_memory()
    b = deepcopy(a)
    b["holding"] = None
    b["objects"]["cup 1"] = obj("sidetable 1")
    c = deepcopy(b)
    c["holding"] = "cup 1"; c["objects"]["cup 1"]["location"] = "hand"
    result = score([(a, b), (b, c)], [
        ("move cup 1 to sidetable 1", "You move the cup 1 to the sidetable 1.",
         truth(locations={"cup 1": ["sidetable 1"]})),
        ("take cup 1 from sidetable 1", "You pick up the cup 1 from the sidetable 1.",
         truth(held=["cup 1"], locations={"cup 1": ["hand"]}))])
    assert not any(e["kind"] == "found_member" and e["field"] == "cup 1"
                   for e in result["steps"][-1]["public_evidence"])


def test_wrong_type_binding_and_successful_action_evidence_remain_separate():
    a = empty_memory([goal()])
    b = deepcopy(a)
    b["subgoals"][0].update(object="mug 1", status="done")
    b["holding"] = "mug 1"; b["objects"]["mug 1"] = obj("hand")
    result = score([(a, b)], [("take mug 1 from cabinet 1",
        "You pick up the mug 1 from the cabinet 1.",
        truth(held=["mug 1"], locations={"mug 1": ["hand"]}))],
        initial="On the cabinet 1, you see a mug 1.",
        initial_truth=truth(locations={"mug 1": ["cabinet 1"]}))
    assert metric(result, "binding_type")["incorrect"] == 1
    assert metric(result, "binding_instance")["incorrect"] == 1
    assert metric(result, "completion_evidence")["correct"] == 1


@pytest.mark.parametrize("damage", ["nonterminal", "reason", "bool", "failed", "illegal", "changed"])
def test_skip_cannot_hide_invalid_updates(damage):
    m = empty_memory()
    upd = dict(failed=False, reason=None, illegal_operations=[],
               diagnostics={"skipped": "episode_over"})
    rows, records, report = episode([(m, m)], [("look", "Nothing happens.", truth())], updates=[upd])
    if damage == "nonterminal":
        rows, records, report = episode([(m, m), (m, m)],
            [("look", "Nothing happens.", truth())] * 2, updates=[upd, upd])
    elif damage == "reason": rows[0]["memory_update"]["diagnostics"]["skipped"] = "arbitrary"
    elif damage == "bool": rows[0]["memory_update"]["diagnostics"]["skipped"] = True
    elif damage == "failed": rows[0]["memory_update"]["failed"] = True
    elif damage == "illegal": rows[0]["memory_update"]["illegal_operations"] = [{"reason": "bad"}]
    elif damage == "changed": rows[0]["memory_after"]["holding"] = "cup 1"
    with pytest.raises(ValueError):
        module().evaluate_episode(rows, records, report)


def test_updated_m5_last_step_is_scored_normally():
    m = empty_memory()
    result = score([(m, m)], [("look", "Nothing happens.", truth())], group="M5")
    assert result["scored_steps"] == 1
    assert result["updates"]["operation_rate_status"] == "not_applicable"


def cli():
    return importlib.import_module("scripts.score_c_mainline")


def test_cli_replays_before_scoring_and_records_hashes(tmp_path, monkeypatch):
    import hashlib
    m = empty_memory()
    rows, records, report = episode([(m, m)], [("look", "Nothing happens.", truth())])
    rows[0]["schema_version"] = "loop-memory-v1"
    source = tmp_path / "one.jsonl"
    source.write_text(json.dumps(rows[0]) + "\n")
    report["source_log_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    called = []
    def replay(path, data_dir):
        called.append((path, data_dir))
        return records, report
    monkeypatch.setattr(cli(), "replay_trajectory", replay)
    output = tmp_path / "report.json"
    assert cli().main([str(source), "--data-dir", str(tmp_path), "--output", str(output)]) == 0
    result = json.loads(output.read_text())
    assert called == [(source.resolve(), tmp_path.resolve())]
    assert result["api_requests"] == 0
    assert result["episodes"][0]["source_log_sha256"] == report["source_log_sha256"]
    assert result["source_hashes"]
    assert result["summary"]["episodes"] == 1


def test_cli_divergent_replay_refuses_to_write_a_report(tmp_path, monkeypatch):
    source = tmp_path / "bad.jsonl"
    source.write_text(json.dumps({"schema_version": "loop-memory-v1"}) + "\n")
    monkeypatch.setattr(cli(), "replay_trajectory", lambda *_: ([], {"status": "diverged"}))
    output = tmp_path / "report.json"
    with pytest.raises(ValueError):
        cli().main([str(source), "--data-dir", str(tmp_path), "--output", str(output)])
    assert not output.exists()


def test_cli_refuses_duplicate_inputs_before_replay(tmp_path, monkeypatch):
    source = tmp_path / "a.jsonl"; source.write_text("{}\n")
    monkeypatch.setattr(cli(), "replay_trajectory", lambda *_: pytest.fail("不应重放重复输入"))
    with pytest.raises(ValueError):
        cli().main([str(source), str(source), "--data-dir", str(tmp_path),
                    "--output", str(tmp_path / "out.json")])


def test_cli_never_overwrites_input_or_existing_report(tmp_path, monkeypatch):
    source = tmp_path / "a.jsonl"; source.write_text("{}\n")
    monkeypatch.setattr(cli(), "replay_trajectory", lambda *_: pytest.fail("不得先重放"))
    with pytest.raises(FileExistsError):
        cli().main([str(source), "--data-dir", str(tmp_path), "--output", str(source)])
    assert source.read_text() == "{}\n"


@pytest.mark.parametrize("complete_initial", [False, True])
def test_placement_counts_found_once_for_full_or_partial_knowledge(complete_initial):
    a = empty_memory()
    a["holding"] = "cup 1"; a["objects"]["cup 1"] = obj("hand")
    if complete_initial:
        a["searched"] = [search("sidetable 1", opened=None, found=[])]
    b = deepcopy(a)
    b["holding"] = None; b["objects"]["cup 1"]["location"] = "sidetable 1"
    b["searched"] = [search("sidetable 1", step=0 if complete_initial else 1,
                            opened=None, found=["cup 1"], inside=complete_initial, placed=1)]
    initial = ("On the sidetable 1, you see nothing." if complete_initial else
               "Looking quickly around you, you see a sidetable 1.")
    result = score([(a, b)], [("move cup 1 to sidetable 1",
                   "You move the cup 1 to the sidetable 1.",
                   truth(locations={"cup 1": ["sidetable 1"]}))], initial=initial,
                   initial_truth=truth(held=["cup 1"], locations={"cup 1": ["hand"]}))
    found_checks = [c for c in result["steps"][0]["checks"]
                    if c["kind"] == "key_recall" and
                    (c["source"]["kind"] == "found_member" or c["source"]["field"] == "found")]
    assert len(found_checks) == 1
    assert found_checks[0]["correct"] is True
    assert found_checks[0]["source"]["kind"] == ("searched" if complete_initial else "found_member")


def test_complete_contents_replace_all_partial_membership_evidence():
    a = empty_memory()
    a["holding"] = "cup 1"; a["objects"]["cup 1"] = obj("hand")
    b = deepcopy(a)
    b["holding"] = None; b["objects"]["cup 1"]["location"] = "sidetable 1"
    b["searched"] = [search("sidetable 1", step=1, opened=None, inside=False,
                            found=["cup 1"], placed=1)]
    c = deepcopy(b)
    c["searched"][0].update(step=2, observed_inside=True)
    t = truth(locations={"cup 1": ["sidetable 1"]})
    result = score([(a, b), (b, c)], [
        ("move cup 1 to sidetable 1", "You move the cup 1 to the sidetable 1.", t),
        ("look", "On the sidetable 1, you see a cup 1.", t)],
        initial="Looking quickly around you, you see a sidetable 1.",
        initial_truth=truth(held=["cup 1"], locations={"cup 1": ["hand"]}))
    before, after = result["steps"]
    assert any(e["kind"] == "found_member" for e in before["public_evidence"])
    assert not any(e["kind"] == "found_member" for e in after["public_evidence"])
    found_checks = [x for x in after["checks"] if x["kind"] == "key_recall"
                    and (x["source"]["field"] == "found" or x["source"]["kind"] == "found_member")]
    assert len(found_checks) == 1


@pytest.mark.parametrize("destination", ["bowl 1", "countertop 1"])
def test_missing_placement_projection_does_not_disprove_completion_or_binding(destination):
    task = TaskSpec("pick_and_place_simple", "apple", destination.rsplit(" ", 1)[0])
    a = empty_memory([goal("place", obj="apple 1", instance=destination)])
    a["holding"] = "apple 1"; a["objects"]["apple 1"] = obj("hand")
    b = deepcopy(a)
    b["holding"] = None; b["objects"]["apple 1"]["location"] = destination
    b["subgoals"][0]["status"] = "done"
    result = score([(a, b)], [(f"move apple 1 to {destination}",
        f"You move the apple 1 to the {destination}.", truth(locations={"apple 1": []}))],
        initial=f"Looking quickly around you, you see a {destination}.",
        initial_truth=truth(held=["apple 1"], locations={"apple 1": ["hand"]}), task=task)
    assert metric(result, "binding_instance")["unevaluated"] == 1
    assert metric(result, "completion_evidence")["unevaluated"] == 1
    assert metric(result, "binding_instance")["incorrect"] == 0
    assert metric(result, "completion_evidence")["incorrect"] == 0
    assert result["legacy_v1"]["summary"]["semantic"]["counts"]["subgoal_completion_correct"] == 0
    assert result["legacy_v1"]["summary"]["semantic"]["counts"]["subgoal_completion_evaluated"] == 1


def test_later_retake_invalidates_even_an_unprojected_earlier_placement():
    task = TaskSpec("pick_and_place_simple", "apple", "bowl")
    a = empty_memory([goal("place", obj="apple 1", instance="bowl 1")])
    a["holding"] = "apple 1"; a["objects"]["apple 1"] = obj("hand")
    b = deepcopy(a)
    b["holding"] = None; b["objects"]["apple 1"]["location"] = "bowl 1"
    b["subgoals"][0]["status"] = "done"
    c = deepcopy(b)
    c["holding"] = "apple 1"; c["objects"]["apple 1"]["location"] = "hand"
    result = score([(a, b), (b, c)], [
        ("move apple 1 to bowl 1", "You move the apple 1 to the bowl 1.", truth(locations={"apple 1": []})),
        ("take apple 1 from bowl 1", "You pick up the apple 1 from the bowl 1.",
         truth(held=["apple 1"], locations={"apple 1": ["hand"]}))],
        initial="Looking quickly around you, you see a bowl 1.",
        initial_truth=truth(held=["apple 1"], locations={"apple 1": ["hand"]}), task=task)
    completion = [x for x in result["steps"][-1]["checks"] if x["kind"] == "completion_evidence"]
    assert completion[0]["correct"] is False


def test_missing_location_does_not_hide_known_missing_processing_state():
    task = TaskSpec("pick_heat_then_place_in_recep", "apple", "bowl")
    a = empty_memory([goal("place", obj="apple 1", instance="bowl 1")])
    a["holding"] = "apple 1"; a["objects"]["apple 1"] = obj("hand")
    b = deepcopy(a)
    b["holding"] = None; b["objects"]["apple 1"]["location"] = "bowl 1"
    b["subgoals"][0]["status"] = "done"
    result = score([(a, b)], [("move apple 1 to bowl 1",
        "You move the apple 1 to the bowl 1.", truth(locations={"apple 1": []}))],
        initial="Looking quickly around you, you see a bowl 1.",
        initial_truth=truth(held=["apple 1"], locations={"apple 1": ["hand"]}), task=task)
    assert metric(result, "completion_evidence")["incorrect"] == 1
