"""单轮真实入口的离线保护：固定输入、费用预留和执行隔离。"""
import importlib
import importlib.util
import json
from copy import deepcopy
from pathlib import Path

import pytest
from agent.llm_client import LLMResult, RequestError
from agent.memory_ports import MemoryUpdate


class Counter:
    def count_messages(self, messages):
        return 1000

    def info(self):
        return {"fixture": "offline"}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    assert importlib.util.find_spec("scripts.run_c_memory_delta_validation"), "缺少独立delta验证执行器"
    module = importlib.import_module("scripts.run_c_memory_delta_validation")
    prior_paths = []
    for index in range(5):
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
    return module, prior_paths, tmp_path / "output"


class Remote:
    def __init__(self, variant, *, unknown=False):
        self.variant, self.unknown, self.requests = variant, unknown, []

    def run_metadata(self):
        return {"model": "offline"}

    def chat(self, messages, **kwargs):
        self.requests.append((deepcopy(messages), dict(kwargs)))
        payload = ({"operations": []} if self.variant == "memory-p6" else
                   {"fact_delta": [], "goal_delta": []})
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


def test_prepare_freezes_80_alternating_requests_without_gold_inputs(harness):
    module, priors, root = harness
    plan = module.prepare(root, Counter(), priors)
    assert plan["max_requests"] == 80 and plan["case_count"] == 40
    assert plan["prior_cost_yuan_actual"] == pytest.approx(.011)
    assert plan["remaining_threshold_yuan"] == pytest.approx(1.989)
    assert [r["variant"] for r in plan["requests"][:4]] == [
        "memory-p6", "memory-delta-candidate-v1", "memory-delta-candidate-v1", "memory-p6"]
    for row in plan["requests"]:
        assert set(row["public_input"]) == {"task", "memory_before", "step", "command", "feedback"}
        assert row["task_id"] == row["case_id"] and row["repeat_id"] == 0
        assert row["reservation"]["transport_attempts_upper_bound"] == 6
    assert not root.exists()


@pytest.mark.parametrize("count", range(5))
def test_every_historical_manifest_is_required(harness, count):
    module, priors, root = harness
    with pytest.raises(ValueError):
        module.prepare(root, Counter(), priors[:count])


def test_check_has_no_client_or_directory_side_effect(harness, monkeypatch, capsys):
    module, priors, root = harness
    monkeypatch.setattr(module, "get_counter", Counter)
    monkeypatch.setattr(module, "LLMClient", lambda **kw: pytest.fail("check不得创建客户端"))
    args = ["--check", "--output-dir", str(root)]
    for path in priors:
        args.extend(["--prior-manifest", str(path)])
    assert module.main(args) == 0
    assert json.loads(capsys.readouterr().out)["api_requests"] == 0
    assert not root.exists() and not module.budget.REGISTRY_DIR.exists()


def test_reservation_refuses_before_remote_and_before_started_record(harness, tmp_path):
    module, _, _ = harness
    remote = Remote("memory-p6")
    ledger = tmp_path / "reserved.jsonl"
    client = module.ReservedLedgerClient(remote, ledger, counter=Counter(), threshold_yuan=.001)
    with pytest.raises(RequestError):
        client.chat([{"role": "user", "content": "JSON"}], purpose="memory_update", task_id="case")
    assert client.stop_reason == "budget_reservation"
    assert remote.requests == [] and ledger.read_text() == ""
    assert client.totals()["cost_yuan_actual"] == 0


def test_execute_preserves_pairing_inputs_and_original_scores(harness, monkeypatch):
    module, priors, root = harness
    plan = module.prepare(root, Counter(), priors)
    remotes = install_remotes(module, monkeypatch)
    assert module.execute(plan, root, Counter()) == 0
    manifest = json.loads((root / "reports/manifest.json").read_text())
    results = json.loads((root / "reports/probes.json").read_text())["results"]
    assert manifest["status"] == "completed" and len(results) == 80
    assert manifest["totals"]["calls"] == 80
    assert manifest["candidate_gate_passed"] is False
    assert all(row["evaluation"]["case_id"] == row["case_id"] for row in results)
    assert sum(v["total"] for v in manifest["summaries"].values()) == 80
    assert module.budget.audit_prior_manifests(priors + [root / "reports/manifest.json"])[
        "cost_yuan_actual"] == pytest.approx(.035)
    by_variant = {r.variant: r for r in remotes}
    for index in range(40):
        left = by_variant["memory-p6"].requests[index]
        right = by_variant["memory-delta-candidate-v1"].requests[index]
        assert left[0][1:] == right[0][1:]
        assert left[1] == right[1]
        assert "allowed_change_paths" not in json.dumps(left[0])
        assert "assertions" not in json.dumps(left[0])


def test_illegal_operation_is_forwarded_to_frozen_scorer(harness):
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


@pytest.mark.parametrize("damage", ["output", "source", "prior", "registry"])
def test_changes_after_prepare_reject_before_client(harness, monkeypatch, damage):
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
    else:
        module.budget.REGISTRY_DIR.mkdir()
        (module.budget.REGISTRY_DIR / "registry.json").write_text(json.dumps({"manifests": []}))
    with pytest.raises(ValueError):
        module.execute(plan, root, Counter())
    if damage == "output":
        assert (root / "old.txt").read_text() == "preserve"
    else:
        assert not root.exists()


def test_shared_budget_lock_blocks_before_output(harness, monkeypatch):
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


def test_unknown_cost_stops_next_request_and_is_not_success(harness, monkeypatch):
    module, priors, root = harness
    plan = module.prepare(root, Counter(), priors)
    install_remotes(module, monkeypatch, unknown=True)
    assert module.execute(plan, root, Counter()) == 1
    manifest = json.loads((root / "reports/manifest.json").read_text())
    assert manifest["status"] == "stopped"
    assert manifest["totals"]["calls"] == 1 and manifest["totals"]["accounting_uncertain"]
    assert manifest["stop_reason"] == "accounting_uncertain"
    assert manifest["candidate_gate_passed"] is False


def test_delta_entry_exists_before_paid_validation():
    assert importlib.util.find_spec("scripts.run_c_memory_delta_validation") is not None, (
        "缺少独立delta验证执行器")
