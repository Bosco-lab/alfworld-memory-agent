"""C-port and real ALFWorld integration fixtures. Not performance experiments."""
from copy import deepcopy
from functools import partial
import json
import os
from pathlib import Path

import pytest

from agent.context import RenderedMemory
from agent.env import AlfworldSlotEnv
from agent.loop import EpisodeConfig
from agent.memory_contract import TaskSpec, empty_memory
from agent.memory_loop import run_memory_episode
from agent.memory_ports import MemoryUpdate, PlanResult, checked_update, render_checked
from test_decision import ScriptedLLM

ROOT = Path(__file__).resolve().parents[1]


class FixtureMemory:
    """Intentionally empty memory; verifies plumbing only, never a C replacement."""
    def __init__(self, mode):
        self.mode = mode
        self.updates = []

    def initialize(self, **kwargs):
        assert set(kwargs) == {"task", "plan", "initial_observation"}
        return empty_memory()

    def update(self, memory, **kwargs):
        assert set(kwargs) == {"task", "plan", "command", "feedback", "step", "task_id", "repeat_id"}
        self.updates.append(kwargs)
        calls = [] if self.mode == "M5" else [{"purpose": "memory_update", "cached": False,
                   "input_tokens": 3, "output_tokens": 1, "cost_yuan": 0.0,
                   "cost_yuan_nominal": 0.0, "fixture": True}]
        return MemoryUpdate(deepcopy(memory), calls)

    def render_memory(self, memory, budget_tokens, fmt, count):
        return RenderedMemory(json.dumps(memory), False, {"visible_paths": ["/memory"], "fixture": True})


def fixture_plan(task):
    assert "alarmclock" in task.lower() and "desklamp" in task.lower()
    return PlanResult(TaskSpec("look_at_obj_in_light", "alarmclock", lamp_type="desklamp"),
                      "Find an alarmclock and examine it with a desklamp.")


def data_dir():
    value = os.environ.get("ALFWORLD_DATA")
    if not value:
        pytest.skip("ALFWORLD_DATA not configured")
    return Path(value)


@pytest.mark.parametrize("group,k,samples", [("M4", 1, 1), ("M5", 1, 1),
                         ("M4-V", 3, 1), ("M5-V", 3, 1), ("M4-SC", 1, 3), ("M4-SC+V", 1, 3)])
def test_real_environment_scripted_11_step_episode(group, k, samples):
    source = [json.loads(s) for s in (ROOT / "logs/samples/handcoded_sample.jsonl").read_text().splitlines()]
    llm = ScriptedLLM([[row["command"]] for row in source for _ in range(samples)])
    backend = FixtureMemory(group[:2])
    with AlfworldSlotEnv() as env:
        result = run_memory_episode(env, llm, data_dir() / source[0]["gamefile"],
                    EpisodeConfig(group, k=k, max_steps=15), data_dir=data_dir(),
                    plan_fn=fixture_plan, memory_factory=lambda mode, client: backend,
                    counter=lambda text: len(text.split()))
    assert result.summary["won"] and result.summary["steps"] == 11
    assert [r["command"] for r in result.rows] == [r["command"] for r in source]
    assert len(backend.updates) == (10 if group[:2] == "M4" else 11)
    assert len(llm.requests) == samples * 11
    assert result.summary["llm_calls"] == 11 * samples + (10 if group[:2] == "M4" else 0)
    assert all(r["task_id"] == source[0]["task_id"] for r in result.rows)
    assert all("facts" not in r and "truth" not in r for r in result.rows)
    assert result.rows[0]["memory_before"] is not result.rows[0]["memory_after"]
    artifact_dir = os.environ.get("D_TEST_ARTIFACT_DIR")
    if artifact_dir:
        dest = Path(artifact_dir)
        dest.mkdir(parents=True, exist_ok=True)
        fixture_rows = [{**r, "evaluation_role": "scripted_interface_test_only"} for r in result.rows]
        (dest / f"{group}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in fixture_rows))
        (dest / f"{group}.summary.json").write_text(json.dumps({**result.summary,
            "evaluation_role": "scripted_interface_test_only", "real_api_requests": 0,
            "warning": "Recorded A commands, fixture memory and test counter; not an agent performance result."}, indent=2))


def test_mutating_updater_cannot_modify_previous_snapshot():
    class Mutating(FixtureMemory):
        def update(self, memory, **kwargs):
            memory["at"] = "cabinet 1"
            return MemoryUpdate(memory)
    original = empty_memory()
    result = checked_update(Mutating("M5"), original)
    assert original["at"] == "middle of room" and result.memory["at"] == "cabinet 1"


def test_failed_update_must_retain_memory():
    class Bad(FixtureMemory):
        def update(self, memory, **kwargs):
            memory["holding"] = "apple 1"
            return MemoryUpdate(memory, failed=True)
    with pytest.raises(ValueError, match="retain"):
        checked_update(Bad("M5"), empty_memory())


def test_rule_update_cannot_include_model_calls():
    class Bad(FixtureMemory):
        def update(self, memory, **kwargs):
            return MemoryUpdate(memory, [{"purpose": "memory_update"}])
    with pytest.raises(ValueError, match="must not call"):
        checked_update(Bad("M5"), empty_memory())


def test_renderer_budget_and_visibility_validation():
    with pytest.raises(ValueError, match="exceeds"):
        render_checked(FixtureMemory("M5"), empty_memory(), 1, "json", len)
    class Bad(FixtureMemory):
        def render_memory(self, *args):
            return RenderedMemory("{}", info={"visible_paths": "/objects"})
    with pytest.raises(ValueError, match="visible_paths"):
        render_checked(Bad("M5"), empty_memory(), None, "json", len)


def test_runner_accepts_memory_episode_hook(tmp_path):
    from runner.run import RunnerConfig, JobSpec, run_experiment
    from agent.llm_client import LLMClient
    source = [json.loads(s) for s in (ROOT / "logs/samples/handcoded_sample.jsonl").read_text().splitlines()]
    task_file = tmp_path / "one.txt"
    task_file.write_text(source[0]["task_id"] + "\n")
    # Metadata uses B's public model attributes; the transport stays a fixture.
    llm = ScriptedLLM([[r["command"]] for r in source])
    metadata_client = LLMClient(client=object(), cache_dir=tmp_path / "cache")
    for name in ("model", "base_url", "region", "key_alias"):
        setattr(llm, name, getattr(metadata_client, name))
    hook = partial(run_memory_episode, plan_fn=fixture_plan,
                   memory_factory=lambda mode, client: FixtureMemory(mode),
                   counter=lambda text: len(text.split()))
    config = RunnerConfig([JobSpec("fixture-M5-V", "M5-V", str(task_file), k=3, max_steps=15)],
                          output_dir=tmp_path / "run", workers=1, batch_size=1)
    report = run_experiment(config, llm, data_dir=data_dir(), episode_runner=hook)
    summaries = [json.loads(s) for s in (config.output_dir / "summary.jsonl").read_text().splitlines()]
    assert len(summaries) == 1 and summaries[0]["won"]
    assert len(llm.requests) == 11
