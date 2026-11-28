"""评分入口仅使用已验证的当前步骤以前的回放证据。"""
from copy import deepcopy
import json
import sys

from agent.memory_contract import empty_memory
from agent.plan import build_plan
from scripts import score_memory_logs


def test_script_passes_replay_prefix_and_keeps_legacy_report_schema(tmp_path, monkeypatch):
    plan = build_plan("put a apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    take = next(g for g in memory["subgoals"] if g["kind"] == "take")
    take.update(status="done", object="apple 1")
    before = {"held_objects": [], "object_locations": {"apple 1": ["countertop 1"]},
              "clean_objects": [], "hot_objects": [], "cool_objects": [], "toggled_objects": [],
              "at_receptacles": [], "opened_receptacles": []}
    after = deepcopy(before)
    after["held_objects"] = ["apple 1"]
    after["object_locations"]["apple 1"] = ["hand"]
    rows, facts = [], []
    for index, command, first, last in [(1, "look", before, before),
                                        (2, "take apple 1 from countertop 1", before, after)]:
        rows.append({"step": index, "command": command, "feedback": "You see an apple 1.",
                     "observation": "You see an apple 1.", "gamefile": "fixture/game.tw-pddl",
                     "task_id": "fixture", "task_type": plan.task_spec.task_type, "split": "train",
                     "admissible_commands_before": [command], "admissible_commands": ["look"],
                     "won": False, "done": False, "is_invalid_action": False,
                     "memory_after": memory, "memory_update": {"diagnostics": {}},
                     "task_spec": plan.task_spec.to_dict(), "run_key": "fixture"})
        facts.append({"event": "step", "step": index, "command": command,
                      "matches_log": True, "offline_ground_truth": True, "is_invalid_action": False,
                      "truth_before": first, "truth_after": last})
    path, output = tmp_path / "log.jsonl", tmp_path / "score.json"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    # 替代真实环境回放这一外部边界；评分逻辑和文件读写仍执行真实实现。
    monkeypatch.setattr(score_memory_logs, "replay_trajectory",
                        lambda *args: (facts, {"status": "matched", "source_log_sha256": "fixture"}))
    monkeypatch.setattr(sys, "argv", ["score_memory_logs", str(path), "--data-dir", str(tmp_path),
                                     "--output", str(output)])
    score_memory_logs.main()
    report = json.loads(output.read_text())
    steps = report["episodes"][0]["steps"]
    assert steps[0]["semantic"]["counts"]["subgoal_completion_evaluated"] == 1
    assert steps[0]["semantic"]["counts"]["subgoal_completion_correct"] == 0
    assert steps[1]["semantic"]["counts"]["subgoal_completion_correct"] == 1
    assert report["schema_version"] == "memory-accuracy-v1" and report["api_requests"] == 0
    assert report["semantic_version"] == "memory-semantics-v1"


def test_script_initial_observation_supports_find_without_changing_old_recall(tmp_path, monkeypatch):
    plan = build_plan("put a apple in cabinet.")
    memory = empty_memory(plan.subgoals)
    find = next(g for g in memory["subgoals"] if g["kind"] == "find")
    find.update(status="done", object="apple 1")
    actual = {"held_objects": [], "object_locations": {"apple 1": ["cabinet 1"]},
              "clean_objects": [], "hot_objects": [], "cool_objects": [], "toggled_objects": [],
              "at_receptacles": [], "opened_receptacles": []}
    row = {"step": 1, "command": "look", "feedback": "You are facing cabinet 1.",
           "observation": "On cabinet 1, you see an apple 1.", "gamefile": "fixture/game.tw-pddl",
           "task_id": "fixture", "task_type": plan.task_spec.task_type, "split": "train",
           "admissible_commands_before": ["look"], "admissible_commands": ["look"],
           "won": False, "done": False, "is_invalid_action": False,
           "memory_after": memory, "memory_update": {"diagnostics": {}},
           "task_spec": plan.task_spec.to_dict(), "run_key": "fixture"}
    # 已匹配的原日志含完整初始观察，简化的回放导出缺少初始观察字段。
    facts = [{"event": "step", "step": 1, "command": "look", "matches_log": True,
              "offline_ground_truth": True, "is_invalid_action": False,
              "truth_before": actual, "truth_after": actual, "feedback": row["feedback"]}]
    path, output = tmp_path / "initial.jsonl", tmp_path / "score.json"
    path.write_text(json.dumps(row) + "\n")
    monkeypatch.setattr(score_memory_logs, "replay_trajectory",
                        lambda *args: (facts, {"status": "matched", "source_log_sha256": "fixture"}))
    monkeypatch.setattr(sys, "argv", ["score_memory_logs", str(path), "--data-dir", str(tmp_path),
                                     "--output", str(output)])
    score_memory_logs.main()
    check = json.loads(output.read_text())["episodes"][0]["steps"][0]
    assert check["semantic"]["counts"]["subgoal_completion_correct"] == 1
    assert check["counts"]["key_recall_denominator"] == 1
