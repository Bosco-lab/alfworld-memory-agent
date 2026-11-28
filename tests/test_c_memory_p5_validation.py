"""p5 验证入口的离线边界：旧费用不可遗漏、局部输入不串联、闸门不绕过。"""
from copy import deepcopy
import importlib
import importlib.util
import json
from pathlib import Path
import pytest
from agent.llm_client import LLMResult, RequestError
from agent.memory_contract import empty_memory
from agent.memory_ports import MemoryUpdate
from agent.plan import build_plan
from scripts.run_c_memory_pilot import LedgerClient


@pytest.fixture
def validation(tmp_path, monkeypatch):
    assert importlib.util.find_spec("scripts.run_c_memory_p5_validation") is not None, "缺少 p5 验证入口"
    module = importlib.import_module("scripts.run_c_memory_p5_validation")
    monkeypatch.setattr(module, "REGISTRY_DIR", tmp_path / "budget-registry", raising=False)
    return module


class Remote:
    def __init__(self):
        self.calls = 0
    def chat(self, *args, **kwargs):
        self.calls += 1
        return LLMResult(content="{}", finish_reason="stop", log={
            "input_tokens": 1000, "output_tokens": 1000, "cached": False,
            "attempts": 1, "cost_yuan": .0022, "cost_yuan_nominal": .0022})


@pytest.mark.parametrize("threshold", [0, -1, float("nan"), float("inf"), True])
def test_rejects_invalid_remaining_threshold(tmp_path, threshold):
    with pytest.raises(ValueError):
        LedgerClient(Remote(), tmp_path / "ledger.jsonl", threshold_yuan=threshold)
    assert not (tmp_path / "ledger.jsonl").exists()


def test_remaining_threshold_stops_new_calls_without_charging_prior_cost(tmp_path):
    remote = Remote()
    client = LedgerClient(remote, tmp_path / "ledger.jsonl", threshold_yuan=.002)
    client.chat([])
    with pytest.raises(RequestError):
        client.chat([])
    assert remote.calls == 1
    assert client.totals()["cost_yuan_actual"] == pytest.approx(.0022)


def prior(tmp_path, name="old", actual=.0022):
    folder = tmp_path / name
    folder.mkdir()
    begin = {"event": "request_started", "request_index": 1, "episode": "old", "purpose": "memory_update"}
    end = {**begin, "event": "request_finished", "input_tokens": 1000, "output_tokens": 1000,
           "cached": False, "attempts": 1, "cost_yuan_actual": actual,
           "cost_yuan_nominal": actual, "accounting_uncertain": False,
           "cumulative_cost_yuan_actual": actual}
    ledger = folder / "ledger.jsonl"
    ledger.write_text(json.dumps(begin) + "\n" + json.dumps(end) + "\n")
    path = folder / "manifest.json"
    path.write_text(json.dumps({"status": "completed", "ledger_path": str(ledger),
                               "totals": {"cost_yuan_actual": actual, "accounting_uncertain": False}}))
    return path


def test_prior_manifests_accumulate_and_reject_duplicate_ledger(validation, tmp_path):
    a, b = prior(tmp_path, "a"), prior(tmp_path, "b")
    checked = validation.audit_prior_manifests([a, b])
    assert checked["cost_yuan_actual"] == pytest.approx(.0044)
    with pytest.raises(ValueError):
        validation.audit_prior_manifests([a, a])


@pytest.mark.parametrize("mutation", ["pending", "wrong_total", "unknown", "running", "duplicate_end"])
def test_prior_evidence_rejects_incomplete_or_unreconciled_cost(validation, tmp_path, mutation):
    p = prior(tmp_path)
    m = json.loads(p.read_text()); ledger = p.parent / "ledger.jsonl"
    events = [json.loads(s) for s in ledger.read_text().splitlines()]
    if mutation == "pending": events.pop()
    if mutation == "wrong_total": m["totals"]["cost_yuan_actual"] = .001
    if mutation == "unknown": events[-1]["accounting_uncertain"] = True
    if mutation == "running": m["status"] = "starting"
    if mutation == "duplicate_end": events.append(events[-1])
    ledger.write_text("".join(json.dumps(e) + "\n" for e in events))
    p.write_text(json.dumps(m))
    with pytest.raises(ValueError): validation.audit_prior_manifests([p])


def test_prior_manifest_cannot_omit_its_predecessors(validation, tmp_path):
    a, b = prior(tmp_path, "a"), prior(tmp_path, "b")
    m = json.loads(b.read_text()); m["prior_manifests"] = [str(a)]; b.write_text(json.dumps(m))
    with pytest.raises(ValueError): validation.audit_prior_manifests([b])
    assert validation.audit_prior_manifests([a, b])["cost_yuan_actual"] == pytest.approx(.0044)


@pytest.fixture
def probes(validation):
    task = "heat some cup and put it in sidetable."
    memory = empty_memory(build_plan(task).subgoals)
    memory["at"] = "cabinet 1"
    return [{"probe_id": "heat_seen", "task": task, "task_id": "heat-task", "step": 2,
             "repeat_id": 0, "command": "open cabinet 1", "feedback": "You see a mug 1.",
             "memory_before": memory, "source": {"step": 2}}]


def test_negative_probe_requires_world_facts_and_cleared_target_goals(validation, probes):
    probe = probes[0]
    memory = deepcopy(probe["memory_before"])
    memory["objects"]["mug 1"] = {"location": "cabinet 1", "states": [], "last_seen": 2, "source": "feedback"}
    memory["searched"] = [{"location": "cabinet 1", "step": 2, "observed_inside": True,
                            "opened": True, "found": ["mug 1"], "last_placed_step": None}]
    assert validation.evaluate_probe(probe, MemoryUpdate(memory))["passed"]
    memory["subgoals"][0].update(status="done", object="mug 1")
    assert not validation.evaluate_probe(probe, MemoryUpdate(memory))["passed"]
    memory = deepcopy(probe["memory_before"])
    assert not validation.evaluate_probe(probe, MemoryUpdate(memory))["passed"]


def test_probe_versions_receive_independent_identical_inputs(validation, probes, tmp_path, monkeypatch):
    received = []
    class Backend:
        def __init__(self, client, *, prompt_version): self.version = prompt_version
        def update(self, memory, **kwargs):
            received.append((self.version, deepcopy(memory), kwargs))
            memory["at"] = "mutated"
            return MemoryUpdate(memory)
    monkeypatch.setattr(validation, "ModelMemory", Backend)
    client = type("Client", (), {"stop_reason": None, "episode": None})()
    report = validation.run_probes(probes, client, tmp_path / "probes.json")
    assert len(report) == 2
    assert [r[0] for r in received] == ["memory-p4", "memory-p5"]
    assert received[0][1] == received[1][1] == probes[0]["memory_before"]
    assert received[0][2] == received[1][2]
    assert received[0][2]["plan"].task_spec.object_type == "cup"
    assert report[0]["evaluation_role"] == "local_memory_update_probe"
    assert not validation.probe_gate_passed(report)


def test_gate_requires_all_six_distinct_p5_cases(validation):
    records = [{"probe_id": p, "prompt_version": "memory-p5", "evaluation": {"passed": True}}
               for p in ("heat_seen", "heat_take", "heat_heat", "heat_place", "heat_recover", "clean_positive")]
    assert validation.probe_gate_passed(records)
    assert not validation.probe_gate_passed(records[:-1])
    records[0]["evaluation"]["passed"] = False
    assert not validation.probe_gate_passed(records)


def test_check_never_constructs_client_or_creates_output(validation, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(validation, "get_counter", lambda: object())
    monkeypatch.setattr(validation, "prepare", lambda *args: {"status": "ready", "api_requests": 0})
    monkeypatch.setattr(validation, "LLMClient", lambda **kwargs: pytest.fail("check cannot create client"))
    root = tmp_path / "output"
    assert validation.main(["--check", "--data-dir", str(tmp_path), "--output-dir", str(root)]) == 0
    assert json.loads(capsys.readouterr().out)["api_requests"] == 0
    assert not root.exists()


def test_positive_clean_probe_requires_tool_and_preserves_historical_progress(validation):
    plan = build_plan("clean some bowl and put it in microwave.")
    before = empty_memory(plan.subgoals)
    before["holding"] = "bowl 1"
    before["objects"]["bowl 1"] = {"location": "hand", "states": [], "last_seen": 3, "source": "feedback"}
    for goal in before["subgoals"][:2]: goal.update(status="done", object="bowl 1")
    probe = {"probe_id": "clean_positive", "memory_before": before, "step": 5}
    answer = deepcopy(before)
    answer["objects"]["bowl 1"].update(states=["clean"], last_seen=5)
    answer["subgoals"][2].update(status="done", object="bowl 1", instance="sinkbasin 1")
    assert validation.evaluate_probe(probe, MemoryUpdate(answer))["passed"]
    answer["subgoals"][2]["instance"] = None
    assert not validation.evaluate_probe(probe, MemoryUpdate(answer))["passed"]


def test_recovery_probe_does_not_require_invented_new_search_listing(validation):
    before = empty_memory(build_plan("heat some cup and put it in sidetable.").subgoals)
    before["objects"]["mug 1"] = {"location": "sidetable 1", "states": ["hot"], "last_seen": 35, "source": "feedback"}
    before["searched"] = [{"location": "sidetable 1", "step": 34, "observed_inside": True,
                            "opened": None, "found": [], "last_placed_step": 35}]
    probe = {"probe_id": "heat_recover", "memory_before": before, "step": 36}
    assert validation.evaluate_probe(probe, MemoryUpdate(deepcopy(before)))["passed"]


def test_build_probes_uses_public_initial_task_and_fixed_historical_before_state(validation, tmp_path):
    episodes = []
    for index, task, obj, steps in ((3, "heat some cup and put it in sidetable.", "cup", 36),
                                     (2, "clean some bowl and put it in microwave.", "bowl", 5)):
        plan = build_plan(task)
        rows = [{"schema_version": "loop-memory-v1", "step": step, "task_id": f"task-{index}",
                 "task_spec": plan.task_spec.to_dict(), "repeat_id": 0, "run_key": f"run-{index}",
                 "observation": "Room. Your task is to: " + task, "command": "look", "feedback": "visible feedback",
                 "memory_before": empty_memory(plan.subgoals)} for step in range(1, steps + 1)]
        for probe_id, task_index, step, command in validation.PROBE_SPECS:
            if task_index == index: rows[step - 1]["command"] = command
        log = tmp_path / f"task{index}.jsonl"
        log.write_text("".join(json.dumps(r) + "\n" for r in rows))
        episodes.append({"task_index": index, "task_id": f"task-{index}", "memory_prompt_version": "memory-p3",
                         "memory_renderer_version": "memory-render-v1", "status": "finished",
                         "run_result": {"completed": 1}, "log_paths": [str(log)]})
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"episodes": episodes}))
    results = validation.build_probes(manifest)
    assert [(r["probe_id"], r["step"]) for r in results] == [
        ("heat_seen", 2), ("heat_take", 30), ("heat_heat", 33),
        ("heat_place", 35), ("heat_recover", 36), ("clean_positive", 5)]
    assert results[0]["task"] == "heat some cup and put it in sidetable."
    assert results[-1]["task"] == "clean some bowl and put it in microwave."
    assert all(len(r["source"]["log_sha256"]) == 64 for r in results)
    assert all("memory_after" not in r for r in results)


def test_failed_probe_gate_prevents_all_environment_runs(validation, probes, tmp_path, monkeypatch):
    class EmptyReply(Remote):
        def chat(self, *args, **kwargs):
            result = super().chat(*args, **kwargs)
            result.content = '{"operations":[]}'
            result.parsed = {"operations": []}
            return result
    monkeypatch.setattr(validation, "LLMClient", lambda **kwargs: EmptyReply())
    monkeypatch.setattr(validation, "run_experiment", lambda *args, **kwargs: pytest.fail("未通过探针不得跑端到端"))
    old = prior(tmp_path, "prior")
    plan = {"remaining_threshold_yuan": .9978, "prior_cost_yuan_actual": .0022, "prior_manifests": [str(old)],
            "probes": probes, "planned_episodes": [{"episode_id": "must-not-run"}], "api_requests": 0}
    counter = type("Counter", (), {"count_messages": lambda self, value: 1})()
    root = tmp_path / "output"
    assert validation.execute(plan, tmp_path, root, counter, episodes=True) == 1
    manifest = json.loads((root / "reports/manifest.json").read_text())
    assert manifest["probe_gate_passed"] is False and manifest["episodes"] == []
    assert "api_requests" not in manifest
    assert manifest["totals"]["api_calls"] == 2
    assert manifest["cumulative_cost_yuan_actual"] == pytest.approx(.0066)


@pytest.mark.parametrize("damage", ["empty_goals", "drop_unrelated_search", "rewrite_unrelated_search", "invent_object", "change_failures"])
def test_probe_rejects_removed_goal_contract_or_unrelated_search_changes(validation, probes, damage):
    probe = deepcopy(probes[0])
    unchanged = {"location": "microwave 1", "step": 1, "observed_inside": True,
                 "opened": True, "found": [], "last_placed_step": None}
    probe["memory_before"]["searched"] = [unchanged]
    answer = deepcopy(probe["memory_before"])
    answer["objects"]["mug 1"] = {"location": "cabinet 1", "states": [], "last_seen": 2, "source": "feedback"}
    answer["searched"].append({"location": "cabinet 1", "step": 2, "observed_inside": True,
                               "opened": True, "found": ["mug 1"], "last_placed_step": None})
    if damage == "invent_object": answer["objects"]["cup 99"] = deepcopy(answer["objects"]["mug 1"])
    if damage == "change_failures": answer["failures"].append({"command": "look", "step": 1, "condition": "invented"})
    if damage == "empty_goals": answer["subgoals"] = []
    if damage == "drop_unrelated_search": answer["searched"].pop(0)
    if damage == "rewrite_unrelated_search": answer["searched"][0]["opened"] = False
    assert not validation.evaluate_probe(probe, MemoryUpdate(answer))["passed"]


def test_registry_check_is_read_only_and_requires_all_registered_cost(validation, tmp_path):
    old = prior(tmp_path, "old")
    validation.check_registry([old])
    assert not validation.REGISTRY_DIR.exists()
    validation.REGISTRY_DIR.mkdir()
    another = prior(tmp_path, "previous-p5")
    (validation.REGISTRY_DIR / "registry.json").write_text(json.dumps({"manifests": [str(another)]}))
    with pytest.raises(ValueError): validation.check_registry([old])
    validation.check_registry([old, another])


def test_registry_records_before_client_and_blocks_fresh_directory_omission(validation, probes, tmp_path, monkeypatch):
    old = prior(tmp_path, "old")
    root = tmp_path / "run1"
    constructed = []
    def factory(**kwargs):
        registry = json.loads((validation.REGISTRY_DIR / "registry.json").read_text())
        assert str(root / "reports/manifest.json") in registry["manifests"]
        assert (root / "reports/manifest.json").is_file()
        constructed.append(True)
        return Remote()
    monkeypatch.setattr(validation, "LLMClient", factory)
    plan = {"remaining_threshold_yuan": .9978, "prior_cost_yuan_actual": .0022,
            "prior_manifests": [str(old)], "probes": probes, "planned_episodes": []}
    counter = type("Counter", (), {"count_messages": lambda self, value: 1})()
    validation.execute(plan, tmp_path, root, counter)
    fresh = tmp_path / "run2"
    with pytest.raises(ValueError): validation.execute(plan, tmp_path, fresh, counter)
    assert len(constructed) == 1 and not fresh.exists()


def test_parallel_validation_cannot_acquire_shared_budget_lock(validation, tmp_path, monkeypatch):
    import fcntl
    old = prior(tmp_path, "old")
    validation.REGISTRY_DIR.mkdir()
    monkeypatch.setattr(validation, "LLMClient", lambda **kwargs: pytest.fail("并行锁未取得时不得创建客户端"))
    with (validation.REGISTRY_DIR / "budget.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError):
            validation.execute({"prior_manifests": [str(old)]}, tmp_path, tmp_path / "blocked", object())
    assert not (tmp_path / "blocked").exists()
