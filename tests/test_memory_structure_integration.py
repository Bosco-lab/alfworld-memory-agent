"""无网络验证p6路由、终步与E版本隔离；不评价模型语义。"""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys

import pytest

from agent.context import get_counter
from agent.env import AlfworldSlotEnv
from agent.experiment import make_episode_runner
from agent.loop import EpisodeConfig
from eval.run_audit import audit
from tests.test_cd_integration import PurposeFixture

ROOT = Path(__file__).resolve().parents[1]


def test_p6_cli_check_uses_sibling_directory_without_api(tmp_path, monkeypatch, capsys):
    from scripts import run_cd_experiment as entry
    import yaml

    config = tmp_path / "run.yaml"
    config.write_text(yaml.safe_dump({
        "output_dir": str(tmp_path / "legacy"),
        "jobs": [{"config_id": "fixture", "group": "M4", "k": 1, "task_file": "unused.txt"}],
    }))

    class Counter:
        def info(self):
            return {"offline_fixture": True}

    def no_client(*args, **kwargs):
        raise AssertionError("预检不得创建API客户端")

    monkeypatch.setattr(entry, "get_counter", lambda: Counter())
    monkeypatch.setattr(entry, "LLMClient", no_client)
    results = []
    for version in ("memory-p3", "memory-p6"):
        monkeypatch.setattr(sys, "argv", ["run_cd_experiment", "--config", str(config),
                                        "--check", "--memory-prompt-version", version])
        assert entry.main() == 0
        record = json.loads(capsys.readouterr().out)
        assert record["api_requests"] == 0
        assert record["memory_prompt_version"] == version
        assert Path(record["output_dir"]).parent == tmp_path
        assert version in record["output_dir"]
        assert all(version in cid for cid in record["config_ids"])
        results.append(record)
    assert results[0]["output_dir"] != results[1]["output_dir"]
    assert results[0]["config_ids"] != results[1]["config_ids"]


@pytest.mark.parametrize("group", ["M4", "M5"])
def test_p6_scripted_episode_preserves_terminal_calls_and_e_versions(group):
    data = os.environ.get("ALFWORLD_DATA")
    if not data:
        pytest.skip("需要本地ALFWorld数据")
    source = [json.loads(line) for line in
              (ROOT / "logs/samples/handcoded_sample.jsonl").read_text().splitlines()]
    client = PurposeFixture(source)
    runner = make_episode_runner(counter=get_counter(), memory_prompt_version="memory-p6")
    config = EpisodeConfig(group, max_steps=3, budget_tokens=300)
    with AlfworldSlotEnv() as env:
        result = runner(env, client, Path(data) / source[0]["gamefile"], config, data_dir=data)

    expected_version = "memory-p6" if group == "M4" else None
    assert len(result.rows) == 3
    assert result.summary["memory_prompt_version"] == expected_version
    assert sum(c["purpose"] == "memory_update" for c in client.calls) == (2 if group == "M4" else 0)
    for row in result.rows:
        assert row["memory_update"]["diagnostics"]["prompt_version"] == expected_version
        assert row["memory_update"]["diagnostics"]["renderer_version"] == "memory-render-v1"
    if group == "M4":
        assert result.rows[-1]["memory_update"]["diagnostics"]["skipped"] == "episode_over"
        assert "feedback_consistency" not in result.rows[-1]["memory_update"]["diagnostics"]
        assert all("feedback_consistency" in r["memory_update"]["diagnostics"] for r in result.rows[:-1])

    # 元数据来自本测试的实际配置；模型为脚本响应，不能当成真实模型成绩。
    metadata = {
        "prompt_version": "p3", "model": "scripted-no-api", "thought": config.thought,
        "k": config.k, "max_steps": config.max_steps, "budget_tokens": config.budget_tokens,
        "temperature": 0.0, "memory_prompt_version": expected_version,
        "memory_render_version": "memory-render-v1",
    }
    report = audit(result.rows, metadata, required_prompt="p3")
    assert report["configuration_complete"], report
    assert not report["issues"] and not report["missing_fields"]

    if group == "M4":
        mixed = deepcopy(result.rows)
        mixed[1]["memory_update"]["diagnostics"]["prompt_version"] = "memory-p3"
        assert not audit(mixed, metadata)["configuration_complete"]
