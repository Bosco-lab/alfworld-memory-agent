"""真实试跑入口的离线边界：费用、停止条件和可复现编排。"""
import importlib
import importlib.util
import json
from pathlib import Path
import pytest
from agent.llm_client import LLMResult, RequestError, ThinkingDetected


@pytest.fixture
def pilot():
    assert importlib.util.find_spec("scripts.run_c_memory_pilot") is not None, "缺少真实试跑编排入口"
    return importlib.import_module("scripts.run_c_memory_pilot")


@pytest.fixture
def task_data(tmp_path, monkeypatch, pilot):
    names = ["pick_and_place_simple-Laptop-None-Bed-302/trial_1",
             "pick_clean_then_place_in_recep-Bowl-None-Microwave-23/trial_2",
             "pick_heat_then_place_in_recep-Cup-None-SideTable-28/trial_3"]
    task_file = tmp_path / "tasks.txt"
    task_file.write_text("\n".join(names) + "\n")
    monkeypatch.setattr(pilot, "TASK_FILE", task_file)
    data = tmp_path / "data"
    for name in names:
        path = data / "json_2.1.1" / "train" / name / "game.tw-pddl"
        path.parent.mkdir(parents=True)
        path.write_text("离线任务路径夹具")
    return data, names


class Replies:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        answer = next(self.replies)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def run_metadata(self):
        return {"model": "离线夹具"}


def result(inputs=1000, outputs=1000, cached=False, attempts=1):
    nominal = inputs * 0.2 / 1_000_000 + outputs * 2 / 1_000_000
    return LLMResult(content='{"private":"禁止账本记录提示或回复"}', finish_reason="stop",
                     log={"input_tokens": inputs, "output_tokens": outputs,
                          "cached": cached, "attempts": attempts,
                          "cost_yuan": 0 if cached else nominal,
                          "cost_yuan_nominal": nominal})


def request(client):
    return client.chat([{"role": "user", "content": "秘密提示"}],
                       purpose="memory_update", task_id="task", step=4)


def test_fee_threshold_stops_next_call_and_preserves_minimal_ledger(pilot, tmp_path):
    remote = Replies(result(outputs=500000), result())
    client = pilot.LedgerClient(remote, tmp_path / "ledger.jsonl")
    client.episode = "episode-1"
    request(client)
    with pytest.raises(RequestError):
        request(client)
    records = [json.loads(s) for s in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert [r["event"] for r in records] == ["request_started", "request_finished"]
    assert records[1]["purpose"] == "memory_update" and records[1]["step"] == 4
    assert records[1]["episode"] == "episode-1"
    assert remote.calls == 1 and client.totals()["cost_yuan_actual"] == pytest.approx(1.0002)
    assert "秘密提示" not in json.dumps(records, ensure_ascii=False)
    assert "private" not in json.dumps(records, ensure_ascii=False)


def test_cache_has_nominal_cost_but_no_actual_cost(pilot, tmp_path):
    client = pilot.LedgerClient(Replies(result(cached=True, attempts=0)), tmp_path / "ledger.jsonl")
    request(client)
    total = client.totals()
    assert total["cost_yuan_actual"] == 0 and total["cost_yuan_nominal"] == pytest.approx(0.0022)
    assert total["cache_hits"] == 1 and total["api_calls"] == 0


def test_known_exception_usage_is_counted_then_globally_stopped(pilot, tmp_path):
    error = ThinkingDetected("敏感异常原文", {"input_tokens": 1000, "output_tokens": 1000, "attempts": 1})
    remote = Replies(error, result())
    client = pilot.LedgerClient(remote, tmp_path / "ledger.jsonl")
    with pytest.raises(RequestError):
        request(client)
    with pytest.raises(RequestError):
        request(client)
    assert remote.calls == 1
    assert client.totals()["cost_yuan_actual"] == pytest.approx(0.0022)
    assert not client.totals()["accounting_uncertain"]
    assert "敏感异常原文" not in (tmp_path / "ledger.jsonl").read_text()


@pytest.mark.parametrize("reply", [RuntimeError("敏感未知错误"), result(attempts=2),
    LLMResult(content="", finish_reason="stop", log={"cached": False, "attempts": 1})])
def test_unknown_fee_or_retries_stop_all_further_calls(pilot, tmp_path, reply):
    remote = Replies(reply, result())
    client = pilot.LedgerClient(remote, tmp_path / "ledger.jsonl")
    with pytest.raises(RequestError):
        request(client)
    with pytest.raises(RequestError):
        request(client)
    assert remote.calls == 1
    assert client.totals()["accounting_uncertain"] is True


def test_started_event_is_persisted_before_remote_call(pilot, tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    class Interrupt:
        def chat(self, *args, **kwargs):
            assert json.loads(ledger.read_text())["event"] == "request_started"
            raise KeyboardInterrupt()
    client = pilot.LedgerClient(Interrupt(), ledger)
    with pytest.raises(KeyboardInterrupt):
        request(client)
    events = [json.loads(s) for s in ledger.read_text().splitlines()]
    assert events[-1]["event"] == "request_failed"
    assert client.totals()["accounting_uncertain"]


def test_check_resolves_three_tasks_nine_ordered_episodes_without_client(pilot, task_data, tmp_path, monkeypatch, capsys):
    data, names = task_data
    def forbidden(**kwargs):
        raise AssertionError("check 不得实例化付费客户端")
    monkeypatch.setattr(pilot, "LLMClient", forbidden)
    root = tmp_path / "output"
    assert pilot.main(["--check", "--data-dir", str(data), "--output-dir", str(root)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["api_requests"] == 0 and report["max_episodes"] == 9
    assert report["tokenizer"]["sha256"] == "5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42"
    assert [e["task_id"] for e in report["episodes"]] == [name for name in names for _ in range(3)]
    assert [(e["memory_prompt_version"], e["memory_renderer_version"]) for e in report["episodes"][:3]] == [
        ("memory-p3", "memory-render-v1"), ("memory-p4", "memory-render-v1"), ("memory-p4", "memory-render-v2")]
    assert not root.exists()


def test_nonempty_root_is_never_resumed_or_overwritten(pilot, task_data, tmp_path, monkeypatch):
    data, _ = task_data
    root = tmp_path / "output"
    root.mkdir()
    saved = root / "ledger.jsonl"
    saved.write_text("历史记录")
    monkeypatch.setattr(pilot, "LLMClient", lambda **kwargs: pytest.fail("非空目录不得创建客户端"))
    assert pilot.main(["--data-dir", str(data), "--output-dir", str(root)]) == 2
    assert saved.read_text() == "历史记录"


def test_real_runner_keeps_shared_cost_when_exception_summary_is_zero(pilot, task_data, tmp_path, monkeypatch):
    from agent.loop import EpisodeResult
    from agent.llm_client import SNAPSHOT_MODEL
    data, _ = task_data
    root = tmp_path / "output"
    observed, constructed = [], []
    remote = Replies(result(outputs=300000), result(outputs=300000), result())
    def factory(**kwargs):
        constructed.append(kwargs)
        return remote
    def hook_factory(**versions):
        def episode(env, llm, gamefile, config, *, data_dir):
            observed.append((config, versions, llm))
            request(llm)
            request(llm)
            request(llm)
            return EpisodeResult(rows=[], summary={"won": True})
        return episode
    class Env:
        def close(self):
            pass
    real_run = pilot.run_experiment
    def local_run(config, llm, **kwargs):
        assert config.workers == config.batch_size == 1
        assert config.retry_infra is False and config.notify_webhook is None
        return real_run(config, llm, env_factory=Env, **kwargs)
    monkeypatch.setattr(pilot, "LLMClient", factory)
    monkeypatch.setattr(pilot, "make_episode_runner", hook_factory)
    monkeypatch.setattr(pilot, "run_experiment", local_run)
    assert pilot.main(["--data-dir", str(data), "--output-dir", str(root)]) == 1
    manifest = json.loads((root / "reports" / "manifest.json").read_text())
    assert len(constructed) == len(observed) == 1
    assert constructed[0]["model"] == SNAPSHOT_MODEL
    assert Path(constructed[0]["cache_dir"]) == root / "cache"
    assert observed[0][0].k == 3 and observed[0][0].thought is True
    assert observed[0][0].max_steps == 100 and observed[0][0].budget_tokens == 300
    assert manifest["totals"]["cost_yuan_actual"] == pytest.approx(1.2004)
    assert manifest["episodes"][0]["run_result"]["total_actual_cost_yuan"] == pytest.approx(1.2004)
    assert manifest["episodes"][0]["cost_yuan_actual"] == pytest.approx(1.2004)
    assert remote.calls == 2
    assert len(list((root / "reports").glob("ledger.jsonl"))) == 1


def test_all_nine_runs_share_one_client_and_use_sibling_outputs(pilot, task_data, tmp_path, monkeypatch):
    from runner.run import RunnerReport
    data, _ = task_data
    seen = []
    remote = Replies(*(result() for _ in range(9)))
    monkeypatch.setattr(pilot, "LLMClient", lambda **kwargs: remote)
    monkeypatch.setattr(pilot, "make_episode_runner", lambda **kwargs: None)
    def run(config, llm, **kwargs):
        seen.append((config.output_dir, llm))
        request(llm)
        return RunnerReport(1, 0, 0, 0, 0, 0, 0, 0.0022, 0.0022, None, {}, {})
    monkeypatch.setattr(pilot, "run_experiment", run)
    root = tmp_path / "output"
    assert pilot.main(["--data-dir", str(data), "--output-dir", str(root)]) == 0
    assert len(seen) == 9 and len({id(client) for _, client in seen}) == 1
    assert len({p for p, _ in seen}) == 9 and {p.parent for p, _ in seen} == {root}
    manifest = json.loads((root / "reports" / "manifest.json").read_text())
    assert manifest["totals"]["api_calls"] == 9
    assert manifest["totals"]["cost_yuan_actual"] == pytest.approx(0.0198)
    assert all(e["status"] == "finished" for e in manifest["episodes"])


def test_pilot_entry_exists_before_any_paid_run():
    assert importlib.util.find_spec("scripts.run_c_memory_pilot") is not None, "缺少真实试跑入口"

def test_signal_stops_next_call_and_restores_previous_handler(pilot, task_data, tmp_path, monkeypatch):
    import signal
    from runner.run import RunnerReport
    data, _ = task_data
    root = tmp_path / "output"
    remote = Replies(result())
    previous = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(pilot, "LLMClient", lambda **kwargs: remote)
    monkeypatch.setattr(pilot, "make_episode_runner", lambda **kwargs: None)
    def run(config, llm, **kwargs):
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler), "入口尚未注册中断停机处理"
        handler(signal.SIGTERM, None)
        with pytest.raises(RequestError):
            request(llm)
        return RunnerReport(0, 0, 0, 0, 0, 0, 0, 0, 0, None, {}, {})
    monkeypatch.setattr(pilot, "run_experiment", run)
    assert pilot.main(["--data-dir", str(data), "--output-dir", str(root)]) == 1
    manifest = json.loads((root / "reports" / "manifest.json").read_text())
    assert manifest["stop_reason"] == "interrupted"
    assert remote.calls == 0
    assert signal.getsignal(signal.SIGTERM) == previous


def test_execution_manifest_does_not_inherit_check_zero_api_claim(pilot, task_data, tmp_path, monkeypatch):
    from runner.run import RunnerReport
    data, _ = task_data
    root = tmp_path / "output"
    monkeypatch.setattr(pilot, "LLMClient", lambda **kwargs: Replies(result()))
    monkeypatch.setattr(pilot, "make_episode_runner", lambda **kwargs: None)
    def run(config, llm, **kwargs):
        request(llm)
        return RunnerReport(1, 0, 0, 0, 0, 0, 0, 0.0022, 0.0022, "测试暂停", {}, {})
    monkeypatch.setattr(pilot, "run_experiment", run)
    assert pilot.main(["--data-dir", str(data), "--output-dir", str(root)]) == 1
    manifest = json.loads((root / "reports" / "manifest.json").read_text())
    assert "api_requests" not in manifest
    assert manifest["totals"]["api_calls"] == 1
