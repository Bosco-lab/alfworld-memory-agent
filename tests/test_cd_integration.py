"""Latest A runner + real C/D implementations; scripted API transport only."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import pytest

from agent.env import AlfworldSlotEnv
from agent.context import get_counter
from agent.experiment import make_episode_runner
from agent.loop import EpisodeConfig, InputTokenSpikeError
from runner.run import GuardrailsConfig

ROOT=Path(__file__).resolve().parents[1]


class PurposeFixture:
    def __init__(self, source):
        self.source=source
        self.calls=[]
    def chat(self,messages,**kwargs):
        purpose=kwargs['purpose']
        self.calls.append(kwargs)
        if purpose=='memory_update':parsed={'operations':[]};content=json.dumps(parsed)
        elif purpose=='summary':parsed=None;content='Scripted integration fixture summary.'
        else:
            parsed={'candidates':[{'command':self.source[kwargs['step']-1]['command']}]}
            content=json.dumps(parsed)
        return SimpleNamespace(parsed=parsed,content=content,parse_error=None,truncated=False,
            log={'purpose':purpose,'cached':False,'input_tokens':20,'output_tokens':5,
                 'cost_yuan':0.,'cost_yuan_nominal':0.,'fixture':True})


@pytest.mark.parametrize('group,k,samples',[
    ('M1',1,1),('M2',1,1),('M3',1,1),('M4',1,1),('M5',1,1),
    ('M4-V',3,1),('M5-V',3,1),('M4-SC',1,3),
    ('M4-NL',1,1),('M5-NL',1,1),('M4-SC+V',1,3),('M4-K3',3,1)])
def test_full_episode_all_groups_real_backends(group,k,samples):
    data=os.environ.get('ALFWORLD_DATA')
    if not data:pytest.skip('ALFWORLD_DATA not configured')
    source=[json.loads(s) for s in (ROOT/'logs/samples/handcoded_sample.jsonl').read_text().splitlines()]
    llm=PurposeFixture(source)
    counter=get_counter()
    run=make_episode_runner(counter=counter)
    with AlfworldSlotEnv() as env:
        result=run(env,llm,Path(data)/source[0]['gamefile'],EpisodeConfig(group,k=k,budget_tokens=300,max_steps=15),data_dir=data)
    assert result.summary['won'] and len(result.rows)==11
    assert all(r['part3_tokens']<=300 for r in result.rows)
    updates=sum(c['purpose']=='memory_update' for c in llm.calls)
    summaries=sum(c['purpose']=='summary' for c in llm.calls)
    assert updates==(10 if group.startswith('M4') else 0)
    assert summaries==(10 if group=='M3' else 0)
    if group=='M3':
        assert result.rows[0]['summary_before']==''
        assert result.rows[1]['summary_before']=='Scripted integration fixture summary.'
        assert not result.rows[-1]['summary_updated']
    if group.startswith('M5'):
        final=result.rows[-1]['memory_after']
        assert final['holding']=='alarmclock 2'
        assert 'on' in final['objects']['desklamp 1']['states']
        assert next(g for g in final['subgoals'] if g['kind']=='inspect_light')['status']=='done'
    assert len(llm.calls)==11*samples+updates+summaries


def test_memory_generation_guard_stops_before_api():
    data=os.environ.get('ALFWORLD_DATA')
    if not data:pytest.skip('ALFWORLD_DATA not configured')
    source=[json.loads(s) for s in (ROOT/'logs/samples/handcoded_sample.jsonl').read_text().splitlines()]
    llm=PurposeFixture(source)
    guard=GuardrailsConfig(input_token_p999={'generate':1})
    run=make_episode_runner(counter=get_counter(),guardrails=guard)
    with AlfworldSlotEnv() as env,pytest.raises(InputTokenSpikeError):
        run(env,llm,Path(data)/source[0]['gamefile'],EpisodeConfig('M5'),data_dir=data)
    assert not llm.calls

def test_b08_m4_failure_is_counted_separately_in_runner_and_eval(tmp_path):
    import math

    from agent.llm_client import InfraFailure
    from eval.cli import aggregate, trajectory_summary, validate
    from eval.memory_audit import audit
    from runner.run import JobSpec, RunnerConfig, run_experiment

    data = os.environ.get('ALFWORLD_DATA')
    if not data:
        pytest.skip('ALFWORLD_DATA not configured')
    source = [json.loads(s) for s in (ROOT / 'logs/samples/handcoded_sample.jsonl').read_text().splitlines()]

    class TimeoutMemory(PurposeFixture):
        def chat(self, messages, **kwargs):
            if kwargs['purpose'] == 'memory_update':
                raise InfraFailure('offline timeout', {
                    'purpose': 'memory_update', 'failed': True, 'usage_unknown': True,
                    'cached': False, 'attempts': 5,
                })
            reply = super().chat(messages, **kwargs)
            cached = kwargs['step'] == 2
            reply.log.update(cached=cached, attempts=0 if cached else 2,
                             cost_yuan=0.0 if cached else 0.00014, cost_yuan_nominal=0.00014)
            return reply

    task_file = tmp_path / 'tasks.txt'
    task_file.write_text(source[0]['task_id'] + '\n')
    cfg = RunnerConfig(jobs=[JobSpec(config_id='M4', group='M4', task_file=str(task_file),
                                    split=source[0]['split'], max_steps=2)],
                       output_dir=tmp_path / 'run', workers=1, batch_size=1)
    counter = get_counter()
    result = run_experiment(cfg, TimeoutMemory(source), data_dir=data, token_counter=counter,
                            episode_runner=make_episode_runner(counter=counter))
    assert result.completed == 1 and result.unknown_cost_calls == 1
    assert math.isclose(result.total_actual_cost_yuan, 0.00014)

    summary = json.loads((cfg.output_dir / 'summary.jsonl').read_text())
    trace = [json.loads(line) for line in next((cfg.output_dir / 'M4').glob('*.jsonl')).read_text().splitlines()]
    assert not validate([summary], 'summary')
    assert not validate(trace, 'trajectory')
    assert trace[0]['memory_update']['failed'] is True
    assert trace[1]['memory_update']['diagnostics']['skipped'] == 'episode_over'
    expected = dict(llm_calls=2, api_calls=1, cache_hits=1, failed_calls=1,
                    request_attempts=7, unknown_cost_calls=1, cost_unknown=True,
                    cost_yuan_actual=0.00014)
    assert {key: summary[key] for key in expected} == expected
    rebuilt = trajectory_summary(trace, max_steps=2)[0]
    assert {key: rebuilt[key] for key in expected if key != 'cost_yuan_actual'} == {
        key: value for key, value in expected.items() if key != 'cost_yuan_actual'
    }
    assert rebuilt['cost_yuan_actual'] is None
    assert rebuilt['cost_yuan_actual_lower_bound'] == expected['cost_yuan_actual']
    report = aggregate([summary])[0]
    assert report['cost_unknown'] is True
    assert report['recorded_attempt_cost_yuan_actual'] is None
    assert report['recorded_attempt_cost_yuan_actual_lower_bound'] == expected['cost_yuan_actual']
    assert report['recorded_attempt_failed_calls'] == 1
    assert report['recorded_attempt_request_attempts'] == 7
    memory_report = audit(trace)
    assert not memory_report['issues']
    group = memory_report['groups'][0]
    assert group['counts']['logical_calls'] == 2
    assert group['counts']['failed_calls'] == 1
    assert group['actual_cost_yuan'] is None
    assert group['actual_cost_yuan_lower_bound'] == 0.00014
    assert group['request_attempts'] == 7
