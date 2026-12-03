import json
import os
from pathlib import Path
import sys
import pytest
import yaml

from agent.loop import EpisodeConfig
from agent.verifier_settings import normalize_enabled_rules
from runner.run import JobSpec, load_runner_config

ROOT = Path(__file__).resolve().parents[1]


def config_file(tmp_path, rules_a=('R1', 'R3'), rules_b=('R2', 'R5'), *, max_steps=100):
    cfg = {'output_dir': str(tmp_path/'run'), 'workers': 1, 'jobs': [
        {'config_id': 'a', 'group': 'M4-V', 'task_file': 'configs/tasks/d_pilot1_train.txt',
         'k': 3, 'max_steps': max_steps, 'enabled_rules': list(rules_a)},
        {'config_id': 'b', 'group': 'M5-V', 'task_file': 'configs/tasks/d_pilot1_train.txt',
         'k': 3, 'max_steps': max_steps, 'enabled_rules': list(rules_b)}]}
    path = tmp_path/'cfg.yaml'
    path.write_text(yaml.safe_dump(cfg), encoding='utf-8')
    return path


@pytest.mark.parametrize('value', ['R1', ['R9'], ['R1', 'R1'], [True], {}])
def test_invalid_rules_are_rejected(value):
    with pytest.raises(ValueError):
        normalize_enabled_rules(value)


def test_empty_is_explicit_not_default():
    assert normalize_enabled_rules([]) == ()
    assert normalize_enabled_rules(None) is None
    assert normalize_enabled_rules(['R5', 'R1']) == ('R1', 'R5')
    assert EpisodeConfig('M5-V', enabled_rules=[]).enabled_rules == ()
    with pytest.raises(ValueError, match='not applicable'):
        JobSpec('x', 'M4', 'task.txt', enabled_rules=['R1'])


def test_yaml_reads_different_per_job_rules(tmp_path):
    cfg = load_runner_config(config_file(tmp_path))
    assert cfg.jobs[0].enabled_rules == ('R1', 'R3')
    assert cfg.jobs[1].enabled_rules == ('R2', 'R5')


def invoke_check(monkeypatch, capsys, path, *extra):
    from scripts import run_cd_experiment as entry
    def forbidden(*a, **kw):
        raise AssertionError('Check cannot construct the model client')
    monkeypatch.setattr(entry, 'LLMClient', forbidden)
    monkeypatch.setattr(sys, 'argv', ['run_cd_experiment.py', '--config', str(path), '--check', *extra])
    assert entry.main() == 0
    return json.loads(capsys.readouterr().out)


def test_cli_override_and_per_job_audit_metadata(tmp_path, monkeypatch, capsys):
    path = config_file(tmp_path)
    first = invoke_check(monkeypatch, capsys, path, '--verifier-version', 'verifier-v3')
    assert first['enabled_rules'] is None
    assert {x['group']: x['enabled_rules'] for x in first['group_verifier_versions'].values()} == {
        'M4-V': ['R1', 'R3'], 'M5-V': ['R2', 'R5']}
    second = invoke_check(monkeypatch, capsys, path, '--verifier-version', 'verifier-v3', '--enabled-rules', 'R2')
    assert second['enabled_rules'] == ['R2'] and first['output_dir'] != second['output_dir']
    third = invoke_check(monkeypatch, capsys, path, '--enabled-rules')
    assert third['enabled_rules'] == []
    assert all(x['enabled_rules'] == [] for x in third['group_verifier_versions'].values())


def test_frozen_profile_rejects_mismatched_yaml_rules(tmp_path, monkeypatch):
    from scripts import run_cd_experiment as entry
    path = config_file(tmp_path)
    monkeypatch.setattr(sys, 'argv', ['run_cd_experiment.py', '--config', str(path), '--check',
                                     '--verifier-profile', str(ROOT/'configs/verifier_final_v3_r2.json')])
    with pytest.raises(SystemExit) as exc:
        entry.main()
    assert exc.value.code == 2


def test_scheduler_copies_rules_to_episode_config(tmp_path, monkeypatch):
    from runner import run
    cfg = load_runner_config(config_file(tmp_path, (), ('R3',)))
    meta = {'task_id': 'fixture-task', 'split': 'train', 'task_type': 'pick_and_place_simple'}
    monkeypatch.setattr(run, 'load_task_list', lambda *a, **kw: [Path('fixture.z8')])
    monkeypatch.setattr(run, 'parse_game_metadata', lambda *a, **kw: meta)
    batches, _ = run.build_interleaved_schedule(cfg.jobs, tmp_path, batch_size=20)
    assert {b.items[0].episode_config.group: b.items[0].episode_config.enabled_rules for b in batches} == {
        'M4-V': (), 'M5-V': ('R3',)}


@pytest.mark.parametrize('rules', [(), ('R1', 'R3')])
def test_real_memory_loop_receives_episode_rule_subset(rules):
    data = os.environ.get('ALFWORLD_DATA')
    if not data:
        pytest.skip('ALFWORLD_DATA not configured')
    from agent.env import AlfworldSlotEnv
    from agent.context import get_counter
    from agent.experiment import make_episode_runner
    from tests.test_cd_integration import PurposeFixture
    rows = [json.loads(x) for x in (ROOT/'logs/samples/handcoded_sample.jsonl').read_text().splitlines()]
    client = PurposeFixture(rows)
    config = EpisodeConfig('M5-V', k=3, max_steps=2, enabled_rules=rules)
    with AlfworldSlotEnv() as env:
        result = make_episode_runner(counter=get_counter(), verifier_version='verifier-v3')(
            env, client, Path(data)/rows[0]['gamefile'], config, data_dir=data)
    assert result.summary['enabled_rules'] == list(rules)
    assert all(row['decision']['final_selection']['enabled_rules'] == list(rules) for row in result.rows)
    assert all(set(c['rules']) <= set(rules) for row in result.rows
               for c in row['decision']['final_selection']['scored_candidates'])
