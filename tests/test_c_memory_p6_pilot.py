"""p3/p6 对照入口的离线边界；所有客户端均由无网络夹具代替。"""
from copy import deepcopy
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import signal

import pytest

from agent.llm_client import LLMResult
from agent.memory_ports import MemoryUpdate
from runner.run import RunnerReport


class Counter:
    def info(self):
        return {"name": "offline", "sha256": "offline"}
    def count_messages(self, messages):
        return 1


class Remote:
    def __init__(self, *, outputs=1000, unknown=False):
        self.calls = 0
        self.outputs = outputs
        self.unknown = unknown
    def run_metadata(self):
        return {"model": "offline"}
    def chat(self, messages, **kwargs):
        self.calls += 1
        log = {"purpose": kwargs.get("purpose"), "input_tokens": 1000,
               "output_tokens": self.outputs, "cached": False, "attempts": 1}
        if self.unknown:
            log.pop("output_tokens")
        return LLMResult(content='{"operations":[]}', parsed={"operations": []},
                         finish_reason="stop", log=log)


def prior(folder):
    folder.mkdir()
    begin = {"event": "request_started", "request_index": 1,
             "episode": "old", "purpose": "memory_update"}
    end = {**begin, "event": "request_finished", "input_tokens": 1000,
           "output_tokens": 1000, "cached": False, "attempts": 1,
           "cost_yuan_actual": .0022, "cost_yuan_nominal": .0022,
           "accounting_uncertain": False, "cumulative_cost_yuan_actual": .0022}
    ledger = folder / "ledger.jsonl"
    ledger.write_text(json.dumps(begin) + "\n" + json.dumps(end) + "\n")
    path = folder / "manifest.json"
    path.write_text(json.dumps({"status": "completed", "ledger_path": str(ledger),
        "totals": {"cost_yuan_actual": .0022, "accounting_uncertain": False}}))
    return path


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    assert importlib.util.find_spec("scripts.run_c_memory_p6_pilot") is not None, "缺少 p3/p6 对照入口"
    module = importlib.import_module("scripts.run_c_memory_p6_pilot")
    monkeypatch.setattr(module, "REGISTRY_DIR", tmp_path / "registry")
    monkeypatch.setattr(module.budget, "REGISTRY_DIR", module.REGISTRY_DIR)
    previous = tuple(prior(tmp_path / f"prior{i}") for i in range(4))
    monkeypatch.setattr(module, "REQUIRED_PRIOR_MANIFESTS", previous)
    monkeypatch.setattr(module, "SOURCE_MANIFEST", previous[0])
    monkeypatch.setattr(module, "MEMORY_PROMPT_VERSIONS", ("memory-p3", "memory-p6"))
    monkeypatch.setattr(module, "get_counter", lambda: Counter())
    # 原日志不进入团队仓库；用已入库的公开案例构造带散列的独立来源。
    fixture = json.loads(module.FIXTURE_FILE.read_text())
    cases = [c for c in fixture["cases"] if c["memory_prompt_version"] == "memory-p3"]
    first = cases[0]
    rows = [dict(schema_version="loop-memory-v1", step=step, split="train",
                 task_id="pick_heat_then_place_in_recep-Cup-None-SideTable-28/trial_fixture",
                 repeat_id=0, observation="Room. Your task is to: " + first["task"],
                 task_spec=first["task_spec"], plan=first["plan"], command="look",
                 feedback="visible", memory_before=deepcopy(first["memory_before"]))
            for step in range(1, 29)]
    for case in cases:
        rows[case["step"] - 1].update({key: case[key] for key in
            ("step", "task_spec", "plan", "command", "feedback", "memory_before")})
    lines = [(json.dumps(row) + "\n").encode() for row in rows]
    log = tmp_path / "source.jsonl"
    log.write_bytes(b"".join(lines))
    for case in cases:
        case["source"] = dict(path=str(log), line=case["step"],
            sha256=hashlib.sha256(log.read_bytes()).hexdigest(),
            line_sha256=hashlib.sha256(lines[case["step"] - 1]).hexdigest())
    fixture["cases"] = cases
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(fixture))
    monkeypatch.setattr(module, "FIXTURE_FILE", path)
    return module


@pytest.fixture
def setup(pilot, tmp_path, monkeypatch):
    names = ["pick_heat_then_place_in_recep-Cup-None-SideTable-28/trial_old",
             "pick_heat_then_place_in_recep-Apple-None-CounterTop-1/trial_new",
             "pick_clean_then_place_in_recep-Bowl-None-Microwave-23/trial_clean"]
    task_file = tmp_path / "tasks.txt"
    task_file.write_text("\n".join(names) + "\n")
    monkeypatch.setattr(pilot, "TASK_FILE", task_file)
    data = tmp_path / "data"
    for name in names:
        path = data / "json_2.1.1/train" / name / "game.tw-pddl"
        path.parent.mkdir(parents=True)
        path.write_text("离线路径夹具")
    root = tmp_path / "output"
    return data, root, names


def prepared(pilot, setup):
    data, root, _ = setup
    return pilot.prepare(data, root, Counter(), list(pilot.REQUIRED_PRIOR_MANIFESTS))


def install_offline(pilot, monkeypatch, *, outputs=1000, unknown=False):
    remotes, seen = [], []
    def factory(**kwargs):
        remote = Remote(outputs=outputs, unknown=unknown)
        remotes.append((Path(kwargs["cache_dir"]), remote))
        return remote
    def run(config, client, **kwargs):
        assert config.workers == config.batch_size == 1
        assert config.retry_infra is False and config.notify_webhook is None
        job = config.jobs[0]
        assert (job.group, job.k, job.thought, job.max_steps, job.budget_tokens) == ("M4-V", 3, True, 100, 300)
        assert kwargs["install_signal_handlers"] is False
        seen.append((config.output_dir, client, client.totals()["calls"]))
        client.chat([], purpose="action", task_id="offline", step=1)
        return RunnerReport(1, 0, 0, 0, 0, 0, 0, .0022, .0022, None, {}, {})
    monkeypatch.setattr(pilot, "LLMClient", factory)
    monkeypatch.setattr(pilot, "make_episode_runner", lambda **kwargs: None)
    monkeypatch.setattr(pilot, "run_experiment", run)
    return remotes, seen


def test_check_is_zero_api_and_creates_no_directory(pilot, setup, monkeypatch, capsys):
    data, root, names = setup
    monkeypatch.setattr(pilot, "LLMClient", lambda **kw: pytest.fail("check 不得创建客户端"))
    args = ["--check", "--data-dir", str(data), "--output-dir", str(root)]
    for path in pilot.REQUIRED_PRIOR_MANIFESTS:
        args += ["--prior-manifest", str(path)]
    assert pilot.main(args) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["api_requests"] == 0 and plan["max_episodes"] == 6
    assert plan["prior_cost_yuan_actual"] == pytest.approx(.0088)
    assert plan["remaining_threshold_yuan"] == pytest.approx(.9912)
    assert [e["task_id"] for e in plan["planned_episodes"]] == [n for n in names for _ in range(2)]
    assert [e["memory_prompt_version"] for e in plan["planned_episodes"]] == [
        "memory-p3", "memory-p6", "memory-p6", "memory-p3", "memory-p3", "memory-p6"]
    assert len(plan["probes"]) == 4
    assert not root.exists() and not pilot.REGISTRY_DIR.exists()


@pytest.mark.parametrize("count", [0, 1, 3])
def test_all_four_prior_manifests_must_be_explicit(pilot, setup, count):
    data, root, _ = setup
    with pytest.raises(ValueError):
        pilot.prepare(data, root, Counter(), list(pilot.REQUIRED_PRIOR_MANIFESTS)[:count])
    assert not root.exists()


@pytest.mark.parametrize("damage", ["duplicate", "wrong_type", "two_tasks"])
def test_task_list_is_exact_three_distinct_heat_heat_clean(pilot, setup, damage):
    data, root, names = setup
    if damage == "duplicate":
        names[1] = names[0]
    elif damage == "wrong_type":
        names[0], names[2] = names[2], names[0]
    else:
        names.pop()
    pilot.TASK_FILE.write_text("\n".join(names) + "\n")
    with pytest.raises(ValueError):
        pilot.prepare(data, root, Counter(), list(pilot.REQUIRED_PRIOR_MANIFESTS))


def test_probe_sources_match_hashes_and_only_public_inputs_are_selected(pilot):
    probes = pilot.build_probes(pilot.FIXTURE_FILE)
    assert [p["probe_id"] for p in probes] == [f"p3-v1-step{n}" for n in (7, 12, 18, 28)]
    for p in probes:
        assert set(p) == {"probe_id", "task", "plan", "task_spec", "task_id", "repeat_id", "step",
                          "command", "feedback", "memory_before", "source"}
        assert isinstance(p["repeat_id"], int) and p["task_id"]
        assert "memory_after" not in p and "model_reply" not in p


@pytest.mark.parametrize("field", ["sha256", "line_sha256"])
def test_tampered_probe_source_is_rejected(pilot, tmp_path, field):
    fixture = json.loads(pilot.FIXTURE_FILE.read_text())
    fixture["cases"][0]["source"][field] = "0" * 64
    path = tmp_path / "damaged.json"
    path.write_text(json.dumps(fixture))
    with pytest.raises(ValueError):
        pilot.build_probes(path)


def test_each_probe_version_receives_independent_original_memory(pilot, setup, monkeypatch):
    plan = prepared(pilot, setup)
    original = deepcopy(plan["probes"])
    received = []
    class Backend:
        mode = "M4"
        def __init__(self, client, **kwargs):
            self.client = client
            self.version = kwargs["prompt_version"]
        def update(self, memory, **kwargs):
            received.append((self.version, deepcopy(memory), set(kwargs)))
            self.client.chat([], purpose="memory_update")
            memory["at"] = "cabinet 99"
            return MemoryUpdate(memory)
    monkeypatch.setattr(pilot, "ModelMemory", Backend)
    install_offline(pilot, monkeypatch)
    assert pilot.execute(plan, setup[0], setup[1], Counter()) == 0
    assert len(received) == 8
    for index, probe in enumerate(original):
        assert received[index * 2][1] == received[index * 2 + 1][1] == probe["memory_before"]
        assert received[index * 2][2] == {"task", "plan", "command", "feedback", "step", "task_id", "repeat_id"}
    assert plan["probes"] == original


def test_four_caches_share_one_ledger_and_failed_diagnostics_do_not_gate_episodes(pilot, setup, monkeypatch):
    plan = prepared(pilot, setup)
    remotes, seen = install_offline(pilot, monkeypatch)
    assert pilot.execute(plan, setup[0], setup[1], Counter()) == 0
    root = setup[1]
    assert {p for p, _ in remotes} == {
        root / "cache" / stage / version
        for stage in ("probes", "episodes") for version in ("memory-p3", "memory-p6")}
    assert len(seen) == 6 and len({id(c) for _, c, _ in seen}) == 1
    assert [calls for _, _, calls in seen] == list(range(8, 14))
    assert len({p for p, _, _ in seen}) == 6
    manifest = json.loads((root / "reports/manifest.json").read_text())
    assert manifest["status"] == "completed" and "api_requests" not in manifest
    assert manifest["totals"]["api_calls"] == 14
    assert manifest["totals"]["cost_yuan_actual"] == pytest.approx(.0308)
    assert manifest["cumulative_cost_yuan_actual"] == pytest.approx(.0396)
    assert len(manifest["probe_results"]) == 8
    assert all("feedback_consistency" in r["candidate"]["diagnostics"] for r in manifest["probe_results"])
    assert all("summary_path" in e and "log_paths" in e for e in manifest["episodes"])
    assert len((root / "reports/ledger.jsonl").read_text().splitlines()) == 28


@pytest.mark.parametrize("stop", ["threshold", "unknown"])
def test_budget_or_unknown_cost_stops_before_next_probe_and_episode(pilot, setup, monkeypatch, stop):
    plan = prepared(pilot, setup)
    remotes, seen = install_offline(pilot, monkeypatch, outputs=500000 if stop == "threshold" else 1000,
                                   unknown=stop == "unknown")
    assert pilot.execute(plan, setup[0], setup[1], Counter()) == 1
    manifest = json.loads((setup[1] / "reports/manifest.json").read_text())
    assert sum(remote.calls for _, remote in remotes) == 1 and seen == []
    assert manifest["stop_reason"] == ("budget_threshold" if stop == "threshold" else "accounting_uncertain")
    assert len(manifest["probe_results"]) == 1


def test_register_happens_before_any_client_is_created(pilot, setup, monkeypatch):
    plan = prepared(pilot, setup)
    events = []
    def factory(**kwargs):
        registry = json.loads((pilot.REGISTRY_DIR / "registry.json").read_text())
        assert str(setup[1] / "reports/manifest.json") in registry["manifests"]
        assert (setup[1] / "reports/manifest.json").exists()
        events.append("client")
        return Remote()
    install_offline(pilot, monkeypatch)
    monkeypatch.setattr(pilot, "LLMClient", factory)
    assert pilot.execute(plan, setup[0], setup[1], Counter()) == 0
    assert len(events) == 4


def test_budget_lock_blocks_before_output_or_client(pilot, setup, monkeypatch):
    import fcntl
    plan = prepared(pilot, setup)
    pilot.REGISTRY_DIR.mkdir()
    monkeypatch.setattr(pilot, "LLMClient", lambda **kw: pytest.fail("锁失败不得创建客户端"))
    with (pilot.REGISTRY_DIR / "budget.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError):
            pilot.execute(plan, setup[0], setup[1], Counter())
    assert not setup[1].exists()


def test_nonempty_output_is_rejected_at_execute(pilot, setup, monkeypatch):
    plan = prepared(pilot, setup)
    setup[1].mkdir()
    saved = setup[1] / "old.txt"
    saved.write_text("保留")
    monkeypatch.setattr(pilot, "LLMClient", lambda **kw: pytest.fail("非空目录不得创建客户端"))
    with pytest.raises(ValueError):
        pilot.execute(plan, setup[0], setup[1], Counter())
    assert saved.read_text() == "保留"


def test_changed_source_after_prepare_rejects_before_client(pilot, setup, monkeypatch):
    plan = prepared(pilot, setup)
    pilot.TASK_FILE.write_text(pilot.TASK_FILE.read_text() + "# changed\n")
    monkeypatch.setattr(pilot, "LLMClient", lambda **kw: pytest.fail("源码变化不得创建客户端"))
    with pytest.raises(ValueError, match="源文件"):
        pilot.execute(plan, setup[0], setup[1], Counter())
    assert not setup[1].exists()


def test_changed_prior_evidence_same_total_is_rejected(pilot, setup):
    plan = prepared(pilot, setup)
    path = pilot.REQUIRED_PRIOR_MANIFESTS[0]
    path.write_text(path.read_text() + "\n")
    with pytest.raises(ValueError):
        pilot.execute(plan, setup[0], setup[1], Counter())
    assert not setup[1].exists()


def test_signal_stops_next_probe_and_restores_handlers(pilot, setup, monkeypatch):
    plan = prepared(pilot, setup)
    previous = signal.getsignal(signal.SIGTERM)
    remotes, seen = install_offline(pilot, monkeypatch)
    original_chat = Remote.chat
    def chat(self, *args, **kwargs):
        result = original_chat(self, *args, **kwargs)
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        return result
    monkeypatch.setattr(Remote, "chat", chat)
    assert pilot.execute(plan, setup[0], setup[1], Counter()) == 1
    manifest = json.loads((setup[1] / "reports/manifest.json").read_text())
    assert manifest["stop_reason"] == "interrupted"
    assert sum(remote.calls for _, remote in remotes) == 1 and not seen
    assert signal.getsignal(signal.SIGTERM) == previous


def test_p6_entry_exists_before_any_paid_run():
    assert importlib.util.find_spec('scripts.run_c_memory_p6_pilot') is not None, '缺少 p3/p6 对照入口'
