# 新版本必须经过真实后端和入口选择，离线夹具只替代远程模型。
from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import pytest

import agent.memory as memory_module
from agent.memory import ModelMemory, RuleMemory, create_memory_backend
from agent.memory_contract import empty_memory
from agent.memory_patch import apply_operations
from agent.plan import build_plan
from agent.experiment import make_episode_runner


class PatchClient:
    def __init__(self, parsed):
        self.parsed = parsed
        self.requests = []

    def chat(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        return SimpleNamespace(parsed=self.parsed, parse_error=None, truncated=False,
                               log={'purpose': 'memory_update'})


def call(backend, memory, plan):
    return backend.update(memory, task='put a hot cup in countertop.', plan=plan,
                          command='inventory', feedback='You are not carrying anything.',
                          step=7, task_id='SEED_ONLY', repeat_id=0)


@pytest.mark.parametrize('version', ['memory-p3', 'memory-p4'])
def test_selected_prompt_is_used_without_rule_correction(version, monkeypatch):
    plan = build_plan('put a hot cup in countertop.')
    m = empty_memory(plan.subgoals)
    before = deepcopy(m)
    client = PatchClient({'operations': [{'op': 'set', 'path': '/subgoals/2/status', 'value': 'done'}]})
    backend = ModelMemory(client, prompt_version=version)
    def forbidden(*args, **kwargs):
        raise AssertionError('M4 不得调用 M5 修正错误信念')
    monkeypatch.setattr(memory_module, 'apply_feedback', forbidden)
    result = call(backend, m, plan)
    assert result.memory['subgoals'][2]['status'] == 'done'
    assert m == before and not result.failed and len(client.requests) == 1
    messages, request = client.requests[0]
    assert request['purpose'] == 'memory_update' and 'SEED_ONLY' not in str(messages)
    assert json.dumps(before, ensure_ascii=False) in messages[1]['content']
    assert result.diagnostics['prompt_version'] == version
    if version == 'memory-p3':
        assert messages[0]['content'] == memory_module.MEMORY_SYSTEM
    else:
        assert messages[0]['content'].startswith(memory_module.MEMORY_SYSTEM)
        assert len(messages[0]['content']) > len(memory_module.MEMORY_SYSTEM)


def test_p4_malformed_output_keeps_memory_and_version():
    plan = build_plan('put a hot cup in countertop.')
    m = empty_memory(plan.subgoals)
    client = PatchClient({'bad': []})
    result = call(ModelMemory(client, prompt_version='memory-p4'), m, plan)
    assert result.failed and result.memory == m
    assert result.diagnostics['prompt_version'] == 'memory-p4'


@pytest.mark.parametrize('kwargs', [
    {'prompt_version': 'memory-p99'}, {'renderer_version': 'memory-render-v99'}])
def test_unknown_backend_version_fails_before_api(kwargs):
    client = PatchClient({'operations': []})
    with pytest.raises(ValueError):
        create_memory_backend('M4', client, **kwargs)
    assert not client.requests


def test_p4_switch_example_resets_new_target_and_preserves_old_heat():
    plan = build_plan('put a hot cup in countertop.')
    m = empty_memory(plan.subgoals)
    m['objects'] = {
        'cup 1': {'location': 'microwave 1', 'states': ['hot'], 'last_seen': 5, 'source': 'feedback'},
        'cup 2': {'location': 'countertop 1', 'states': [], 'last_seen': 6, 'source': 'feedback'}}
    m['searched'] = [{'location': 'countertop 1', 'step': 6, 'observed_inside': True,
                     'opened': None, 'found': ['cup 2'], 'last_placed_step': None}]
    for goal in m['subgoals'][:3]:
        goal.update(status='done', object='cup 1')
    m['subgoals'][2]['instance'] = 'microwave 1'
    client = PatchClient({'operations': []})
    call(ModelMemory(client, prompt_version='memory-p4'), m, plan)
    text = client.requests[0][0][0]['content']
    start = text.index('{"operations":[', text.index('SWITCH TARGET EXAMPLE'))
    example, _ = json.JSONDecoder().raw_decode(text[start:])
    after, rejected = apply_operations(m, example['operations'], step=7)
    assert not rejected and after['holding'] == 'cup 2'
    assert after['objects']['cup 1'] == m['objects']['cup 1']
    assert after['objects']['cup 2']['location'] == 'hand'
    assert after['objects']['cup 2']['states'] == []
    assert after['searched'][0]['found'] == [] and after['searched'][0]['step'] == 6
    assert [g['object'] for g in after['subgoals'][:3]] == ['cup 2'] * 3
    assert after['subgoals'][2]['status'] == 'todo'
    assert after['subgoals'][2]['instance'] is None


def test_cli_check_separates_versioned_outputs_without_constructing_client(monkeypatch, capsys):
    from scripts import run_cd_experiment as entry
    class Counter:
        def info(self): return {'fixture': True}
    monkeypatch.setattr(entry, 'get_counter', lambda: Counter())
    def forbidden(*args, **kwargs):
        raise AssertionError('检查模式不能创建 API 客户端')
    monkeypatch.setattr(entry, 'LLMClient', forbidden)
    records = []
    for prompt, renderer in [('memory-p3', 'memory-render-v1'), ('memory-p4', 'memory-render-v2')]:
        monkeypatch.setattr(sys, 'argv', ['run_cd_experiment', '--config',
            'configs/cd_memory_dev3_s100.yaml', '--check', '--memory-prompt-version', prompt,
            '--memory-renderer-version', renderer])
        assert entry.main() == 0
        result = json.loads(capsys.readouterr().out)
        assert result['api_requests'] == 0 and result['prompt_version'] == 'p3'
        assert result['memory_prompt_version'] == prompt
        assert result['memory_renderer_version'] == renderer
        assert all(prompt in job and renderer in job for job in result['config_ids'])
        records.append(result)
    assert records[0]['output_dir'] != records[1]['output_dir']
    assert records[0]['config_ids'] != records[1]['config_ids']


@pytest.mark.parametrize('group', ['M4', 'M5'])
def test_new_versions_reach_real_loop_and_terminal_metadata(group):
    from agent.env import AlfworldSlotEnv
    from agent.context import get_counter
    from agent.loop import EpisodeConfig
    from tests.test_cd_integration import PurposeFixture
    data = os.environ.get('ALFWORLD_DATA')
    if not data: pytest.skip('需要本地 ALFWorld 数据')
    root = Path(__file__).resolve().parents[1]
    source = [json.loads(s) for s in (root/'logs/samples/handcoded_sample.jsonl').read_text().splitlines()]
    llm = PurposeFixture(source)
    runner = make_episode_runner(counter=get_counter(), memory_prompt_version='memory-p4',
                                 memory_renderer_version='memory-render-v2')
    with AlfworldSlotEnv() as env:
        result = runner(env, llm, Path(data)/source[0]['gamefile'],
                        EpisodeConfig(group, max_steps=3, budget_tokens=300), data_dir=data)
    assert len(result.rows) == 3
    for row in result.rows:
        assert row['prompt_version'] == 'p3' and row['part3_tokens'] <= 300
        diagnostic = row['memory_update']['diagnostics']
        assert diagnostic['renderer_version'] == 'memory-render-v2'
        assert diagnostic['prompt_version'] == ('memory-p4' if group == 'M4' else None)
    if group == 'M4':
        assert result.rows[-1]['memory_update']['diagnostics']['skipped'] == 'episode_over'
    assert result.summary['memory_renderer_version'] == 'memory-render-v2'


@pytest.mark.parametrize('prompt,renderer', [
    ('memory-p3', 'memory-render-v1'), ('memory-p4', 'memory-render-v2')])
def test_resuming_legacy_output_cannot_delete_versioned_logs(tmp_path, monkeypatch, capsys, prompt, renderer):
    from scripts import run_cd_experiment as entry
    from runner.run import prepare_resume_state
    import yaml
    legacy = tmp_path / 'legacy-run'
    config = tmp_path / 'run.yaml'
    config.write_text(yaml.safe_dump({
        'output_dir': str(legacy), 'jobs': [
            {'config_id': 'fixture', 'group': 'M4', 'k': 1, 'task_file': 'unused.txt'}]}))
    class Counter:
        def info(self): return {'fixture': True}
    monkeypatch.setattr(entry, 'get_counter', lambda: Counter())
    monkeypatch.setattr(sys, 'argv', ['run_cd_experiment', '--config', str(config), '--check',
        '--memory-prompt-version', prompt, '--memory-renderer-version', renderer])
    assert entry.main() == 0
    output = Path(json.loads(capsys.readouterr().out)['output_dir'])
    output.mkdir(parents=True)
    log = output / 'new-run.jsonl'
    log.write_text('{"offline_fixture": true}\n')
    legacy.mkdir(exist_ok=True)
    prepare_resume_state(legacy, retry_infra=True)
    assert log.exists(), '旧运行的恢复清理不能删除新版日志'
    assert log.read_text() == '{"offline_fixture": true}\n'
