"""三版本固定输入验证入口的离线保护；不读取项目密钥、不发送网络请求。"""
import importlib
import importlib.util
import json
import os
from copy import deepcopy
from pathlib import Path

import pytest
# B客户端顶层会调用load_dotenv；离线测试导入时也必须禁用，而不只在fixture中禁用。
_dotenv_setting = os.environ.get("PYTHON_DOTENV_DISABLED")
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
try:
    from agent.llm_client import LLMResult, RequestError
    from agent.memory_ports import MemoryUpdate
finally:
    if _dotenv_setting is None:
        os.environ.pop("PYTHON_DOTENV_DISABLED", None)
    else:
        os.environ["PYTHON_DOTENV_DISABLED"] = _dotenv_setting


class Counter:
    def count_messages(self, messages):
        return 1000

    def info(self):
        return {"fixture": "offline"}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    assert importlib.util.find_spec("scripts.run_c_memory_delta_v2_validation"), "缺少独立v2验证入口"
    module = importlib.import_module("scripts.run_c_memory_delta_v2_validation")
    prior_paths = []
    for index in range(6):
        folder = tmp_path / f"prior-{index}"
        folder.mkdir()
        context = {"request_index": 1, "episode": "old", "purpose": "memory_update",
                   "task_id": "old", "step": 1, "repeat_id": 0, "sample_idx": 0, "retry_idx": 0}
        events = [dict(context, event="request_started"),
                  dict(context, event="request_finished", input_tokens=1000, output_tokens=1000,
                       cached=False, attempts=1, accounting_uncertain=False,
                       cost_yuan_actual=.0022, cost_yuan_nominal=.0022,
                       cumulative_cost_yuan_actual=.0022)]
        ledger = folder / "ledger.jsonl"
        ledger.write_text("".join(json.dumps(row) + "\n" for row in events))
        path = folder / "manifest.json"
        path.write_text(json.dumps({"status": "completed",
            "totals": {"cost_yuan_actual": .0022, "accounting_uncertain": False},
            "ledger_path": str(ledger), "prior_manifests": [str(p) for p in prior_paths]}))
        prior_paths.append(path)
    monkeypatch.setattr(module, "REQUIRED_PRIOR_MANIFESTS", tuple(prior_paths))
    monkeypatch.setattr(module.budget, "REGISTRY_DIR", tmp_path / "registry")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **kw: None)
    return module, prior_paths, tmp_path / "output"


class Remote:
    def __init__(self, variant, *, unknown=False, payload=None):
        self.variant, self.unknown, self.requests = variant, unknown, []
        self.payload = payload

    def run_metadata(self):
        return {"model": "offline"}

    def chat(self, messages, **kwargs):
        self.requests.append((deepcopy(messages), dict(kwargs)))
        payload = self.payload
        if payload is None:
            payload = ({"operations": []} if self.variant == "memory-p3" else
                       {"schema_version": ("memory-delta-draft-v2"
                           if self.variant == "memory-delta-candidate-v2"
                           else "memory-delta-draft-v1"), "fact_delta": [], "goal_delta": []})
        log = dict(kwargs, cached=False, attempts=1, input_tokens=1000, output_tokens=50,
                   cost_yuan=.0003, cost_yuan_nominal=.0003)
        if self.unknown:
            log.pop("input_tokens")
        return LLMResult(content=json.dumps(payload), parsed=payload, finish_reason="stop", log=log)


def install_remotes(module, monkeypatch, *, unknown=False):
    remotes = []
    def factory(**kwargs):
        remote = Remote(Path(kwargs["cache_dir"]).name, unknown=unknown)
        remotes.append(remote)
        return remote
    monkeypatch.setattr(module, "LLMClient", factory)
    return remotes


def test_entry_exists_before_execution():
    assert importlib.util.find_spec("scripts.run_c_memory_delta_v2_validation"), "缺少独立v2验证入口"


def test_prepare_freezes_120_rotating_requests_without_gold(harness):
    module, priors, root = harness
    plan = module.prepare(root, Counter(), priors)
    assert plan["max_requests"] == 120 and plan["case_count"] == 40
    assert plan["assertion_count"] == 515
    assert plan["prior_cost_yuan_actual"] == pytest.approx(.0132)
    assert plan["remaining_threshold_yuan"] == pytest.approx(1.9868)
    assert [row["variant"] for row in plan["requests"][:9]] == [
        "memory-p3", "memory-delta-candidate-v1", "memory-delta-candidate-v2",
        "memory-delta-candidate-v1", "memory-delta-candidate-v2", "memory-p3",
        "memory-delta-candidate-v2", "memory-p3", "memory-delta-candidate-v1"]
    for index in range(0, 120, 3):
        rows = plan["requests"][index:index + 3]
        assert len({row["variant"] for row in rows}) == 3
        assert rows[0]["public_input"] == rows[1]["public_input"] == rows[2]["public_input"]
        assert len({row["task_id"] for row in rows}) == 1
    for row in plan["requests"]:
        assert set(row["public_input"]) == {"task", "memory_before", "step", "command", "feedback"}
        assert row["task_id"] == row["case_id"] and row["repeat_id"] == 0
        assert row["reservation"]["transport_attempts_upper_bound"] == 6
        assert row["reservation"]["max_output_tokens"] == 1024
    assert set(plan["token_statistics"]) == {
        "memory-p3", "memory-delta-candidate-v1", "memory-delta-candidate-v2"}
    assert not root.exists() and not module.budget.REGISTRY_DIR.exists()


@pytest.mark.parametrize("omitted", range(6))
def test_each_of_six_priors_is_mandatory(harness, omitted):
    module, priors, root = harness
    with pytest.raises(ValueError):
        module.prepare(root, Counter(), priors[:omitted] + priors[omitted + 1:])


def test_duplicate_prior_is_rejected(harness):
    module, priors, root = harness
    with pytest.raises(ValueError):
        module.prepare(root, Counter(), priors + [priors[-1]])


def test_check_never_loads_dotenv_client_or_output(harness, monkeypatch, capsys):
    import dotenv
    module, priors, root = harness
    monkeypatch.setattr(module, "get_counter", Counter)
    monkeypatch.setattr(module, "LLMClient", lambda **kw: pytest.fail("check不得创建客户端"))
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **kw: pytest.fail("check不得读取.env"))
    args = ["--check", "--output-dir", str(root)]
    for path in priors:
        args.extend(["--prior-manifest", str(path)])
    assert module.main(args) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["api_requests"] == 0 and plan["max_requests"] == 120
    assert not root.exists() and not module.budget.REGISTRY_DIR.exists()


def test_reservation_stops_before_remote_or_ledger_start(harness, tmp_path):
    module, _, _ = harness
    remote = Remote("memory-p3")
    ledger = tmp_path / "reserved.jsonl"
    client = module.ReservedLedgerClient(remote, ledger, counter=Counter(), threshold_yuan=.001)
    with pytest.raises(RequestError):
        client.chat([{"role": "user", "content": "JSON"}], purpose="memory_update", task_id="case")
    assert client.stop_reason == "budget_reservation"
    assert remote.requests == [] and ledger.read_text() == ""
    assert client.totals()["cost_yuan_actual"] == 0


def test_execute_keeps_all_cases_despite_capability_failures_and_audits_cost(harness, monkeypatch):
    module, priors, root = harness
    plan = module.prepare(root, Counter(), priors)
    remotes = install_remotes(module, monkeypatch)
    assert module.execute(plan, root, Counter()) == 0
    manifest = json.loads((root / "reports/manifest.json").read_text())
    results = json.loads((root / "reports/probes.json").read_text())["results"]
    assert manifest["status"] == "completed" and len(results) == 120
    assert manifest["totals"]["calls"] == manifest["totals"]["api_calls"] == 120
    assert manifest["candidate_gate_passed"] is False
    assert all(row["evaluation"]["case_id"] == row["case_id"] for row in results)
    assert sum(v["total"] for v in manifest["summaries"].values()) == 120
    assert all(set(row).issuperset({"candidate", "evaluation", "raw_content", "response_log",
                                  "reservation", "case_id", "variant"}) for row in results)
    assert module.budget.audit_prior_manifests(priors + [root / "reports/manifest.json"])[
        "cost_yuan_actual"] == pytest.approx(.0492)
    assert len(set(manifest["cache_dirs"].values())) == 3
    by_variant = {remote.variant: remote for remote in remotes}
    assert all(len(remote.requests) == 40 for remote in remotes)
    for index in range(40):
        requests = [by_variant[variant].requests[index] for variant in module.VARIANTS]
        assert requests[0][1] == requests[1][1] == requests[2][1]
        for messages, kwargs in requests:
            assert kwargs["purpose"] == "memory_update" and kwargs["repeat_id"] == 0
            assert "allowed_change_paths" not in json.dumps(messages)
            assert "assertions" not in json.dumps(messages)
        # 三个公开输入同源；新版可以带公开TaskSpec，不假定用户消息逐字相同。
        public = plan["requests"][index * 3]["public_input"]
        expected = module.build_memory_messages(public["task"], module.build_plan(public["task"]),
            public["memory_before"], public["step"], public["command"], public["feedback"],
            prompt_version="memory-p3")
        assert requests[0][0] == expected


def test_v2_prepare_and_execute_do_not_mutate_v1_globals(harness, monkeypatch):
    from scripts import run_c_memory_delta_validation as original
    module, priors, root = harness
    before = (original.VERSION, original.CANDIDATE, original.VARIANTS,
              original.REQUIRED_PRIOR_MANIFESTS, original.prepare, original.build_messages)
    plan = module.prepare(root, Counter(), priors)
    install_remotes(module, monkeypatch)
    assert module.execute(plan, root, Counter()) == 0
    after = (original.VERSION, original.CANDIDATE, original.VARIANTS,
             original.REQUIRED_PRIOR_MANIFESTS, original.prepare, original.build_messages)
    assert before == after


@pytest.mark.parametrize("damage", ["output", "source", "prior", "registry", "plan"])
def test_changed_plan_or_inputs_rejected_under_lock_before_client(harness, monkeypatch, damage):
    module, priors, root = harness
    plan = module.prepare(root, Counter(), priors)
    monkeypatch.setattr(module, "LLMClient", lambda **kw: pytest.fail("变化后不得创建客户端"))
    if damage == "output":
        root.mkdir()
        (root / "old.txt").write_text("preserve")
    elif damage == "source":
        monkeypatch.setattr(module, "source_hashes", lambda: {"changed": "hash"})
    elif damage == "prior":
        priors[-1].write_text(priors[-1].read_text() + "\n")
    elif damage == "registry":
        module.budget.REGISTRY_DIR.mkdir()
        (module.budget.REGISTRY_DIR / "registry.json").write_text(json.dumps({"manifests": []}))
    else:
        plan["requests"][0]["public_input"]["command"] = "different command"
    with pytest.raises(ValueError):
        module.execute(plan, root, Counter())
    if damage == "output":
        assert (root / "old.txt").read_text() == "preserve"
    else:
        assert not root.exists()


def test_existing_history_output_is_rejected_even_without_client(harness, monkeypatch):
    module, priors, _ = harness
    monkeypatch.setattr(module, "LLMClient", lambda **kw: pytest.fail("不得重跑旧输出"))
    with pytest.raises(ValueError):
        module.prepare(priors[-1].parent, Counter(), priors)


def test_shared_lock_blocks_before_output(harness, monkeypatch):
    import fcntl
    module, priors, root = harness
    plan = module.prepare(root, Counter(), priors)
    module.budget.REGISTRY_DIR.mkdir()
    monkeypatch.setattr(module, "LLMClient", lambda **kw: pytest.fail("锁失败不得创建客户端"))
    with (module.budget.REGISTRY_DIR / "budget.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError):
            module.execute(plan, root, Counter())
    assert not root.exists()


def test_unknown_cost_stops_after_first_request_and_fails_gate(harness, monkeypatch):
    module, priors, root = harness
    plan = module.prepare(root, Counter(), priors)
    remotes = install_remotes(module, monkeypatch, unknown=True)
    assert module.execute(plan, root, Counter()) == 1
    manifest = json.loads((root / "reports/manifest.json").read_text())
    assert manifest["status"] == "stopped"
    assert manifest["totals"]["calls"] == 1 and manifest["totals"]["accounting_uncertain"]
    assert sum(len(remote.requests) for remote in remotes) == 1
    assert manifest["stop_reason"] == "accounting_uncertain"
    assert manifest["candidate_gate_passed"] is False


def test_legal_wrong_mug_goal_remains_model_error_not_program_repair(harness):
    from scripts.c_memory_delta_candidate_v2 import update_candidate
    module, _, _ = harness
    case = next(case for case in module.load_cases(module.FIXTURE_FILES)
                if module.build_plan(case["task"]).task_spec.object_type == "cup")
    memory = deepcopy(case["memory_before"])
    goal = memory["subgoals"][0]
    payload = {"schema_version": "memory-delta-draft-v2", "fact_delta": [], "goal_delta": [
        {"goal_id": goal["id"], "target_instance": "mug 1",
         "tool_or_destination_instance": None, "status": "done"}]}
    remote = Remote("memory-delta-candidate-v2", payload=payload)
    update = update_candidate(remote, memory, task=case["task"], plan=module.build_plan(case["task"]),
        command=case["command"], feedback=case["feedback"], step=case["step"],
        task_id=case["id"], repeat_id=0)
    assert update.memory["subgoals"][0]["object"] == "mug 1"
    assert update.memory["subgoals"][0]["status"] == "done"
    assert update.illegal_operations == []
    scored = module.score_update(case, update)
    assert scored["passed"] is False


def test_illegal_entries_remain_part_of_score(harness):
    module, _, _ = harness
    case = deepcopy(module.load_cases(module.FIXTURE_FILES)[0])
    case["assertions"] = [{"id": "stable-at", "dimension": "history_preservation",
                          "path": "/at", "op": "unchanged"}]
    case["allowed_change_paths"] = []
    update = MemoryUpdate(deepcopy(case["memory_before"]), illegal_operations=[{"reason": "rejected"}])
    result = module.score_update(case, update)
    assert result["passed"] is False and result["illegal_operations"] == [{"reason": "rejected"}]
    update.illegal_operations = []
    assert module.score_update(case, update)["passed"] is True


@pytest.mark.parametrize("change,expected", [
    ("baseline_failure", True), ("candidate_failure", False),
    ("incomplete", False), ("stopped", False),
])
def test_gate_requires_all_40_candidate_cases_not_baseline_success(harness, change, expected):
    module, _, _ = harness
    rows = [{"variant": variant, "evaluation": {"passed": variant == "memory-delta-candidate-v2"}}
            for _ in range(40) for variant in module.VARIANTS]
    reason = None
    if change == "candidate_failure":
        rows[-1]["evaluation"]["passed"] = False
    elif change == "incomplete":
        rows.pop()
    elif change == "stopped":
        reason = "accounting_uncertain"
    assert module.candidate_gate(rows, reason) is expected
