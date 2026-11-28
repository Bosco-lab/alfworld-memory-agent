"""B05 contract tests using C's real renderer and the pinned local tokenizer."""
from copy import deepcopy
from functools import partial
import json
from pathlib import Path

import pytest

from agent.context import ContextBuilder, get_counter
from agent.decision import GROUP_K
from agent.memory import ModelMemory, RuleMemory
from agent.memory_contract import TaskSpec
from agent.memory_ports import render_checked
from agent.memory_render import render_memory
from agent.prompts import PROMPT_VERSION

ROOT = Path(__file__).resolve().parents[1]
GROUPS = ('M4', 'M5', 'M4-V', 'M5-V', 'M4-SC', 'M4-SC+V', 'M4-K3', 'M4-NL', 'M5-NL')
BASE = dict(task='clean some mug and put it in diningtable.', room='You see a countertop 1.',
            plan='Find, take, clean and place the target.', last=None,
            admissible=['look', 'inventory'], step=1)


class NoModelCalls:
    def chat(self, *args, **kwargs):
        pytest.fail('Rendering must not call a model')


def resolve_memory_path(memory, path):
    value = memory
    assert path == '/memory' or path.startswith('/memory/')
    for token in path.split('/')[2:]:
        token = token.replace('~1', '/').replace('~0', '~')
        value = value[int(token)] if isinstance(value, list) else value[token]
    return value


@pytest.mark.parametrize('group', GROUPS)
@pytest.mark.parametrize('version', ['memory-render-v1', 'memory-render-v2'])
def test_real_backend_context_contract(group, version):
    count = get_counter()
    fmt = 'nl' if group.endswith('-NL') else 'json'
    for path in sorted((ROOT / 'examples/memory').glob('*.json')):
        fixture = json.loads(path.read_text())
        memory = fixture['memory']
        before = deepcopy(memory)
        backend = (ModelMemory(NoModelCalls(), renderer_version=version) if group.startswith('M4')
                   else RuleMemory(renderer_version=version))
        backend.task_spec = TaskSpec(**fixture['task'])
        full = render_memory(memory, None, fmt, count, renderer_version=version,
                             task_spec=backend.task_spec)
        full_tokens = count(full.text)
        wide = None
        for budget in (None, 40, 100, 300, 600):
            seen = []

            def checked_renderer(mem, b, f, counter):
                seen.append((b, f, counter))
                return render_checked(backend, mem, b, f, counter)

            ctx = ContextBuilder(group, budget, k=GROUP_K[group], counter=count,
                                 memory_renderer=checked_renderer)
            result = ctx.build(memory=memory, **BASE)
            assert seen == [(budget, fmt, count)]
            assert memory == before
            assert result.part3_tokens == count(result.part3_text)
            assert result.prompt_tokens_est == count.count_messages(result.messages)
            assert result.truncated == (budget is not None and full_tokens > budget)
            if budget is None:
                wide = result
                assert result.part3_text == full.text
                if fmt == 'json':
                    assert json.loads(result.part3_text) == memory
            else:
                assert result.part3_tokens <= budget
                # Only part 3 changes when the budget changes.
                assert result.messages[0] == wide.messages[0]
                assert result.messages[1]['content'].replace(result.part3_text, '<VIEW>', 1) == (
                    wide.messages[1]['content'].replace(wide.part3_text, '<VIEW>', 1))
            info = result.memory_info
            assert info['renderer'] == version and info['format'] == fmt
            assert 'visible_paths' in info
            for visible in info['visible_paths']:
                resolve_memory_path(memory, visible)
            log = result.to_log()
            assert log['memory_render'] == info
            assert log['prompt_version'] == PROMPT_VERSION == 'p3'
            assert log['budget_tokens'] == budget
            assert log['context_truncated'] == result.truncated


@pytest.mark.parametrize('version', ['memory-render-v1', 'memory-render-v2'])
def test_real_backend_ablation_preserves_memory_and_hides_paths(version):
    fixture = json.loads((ROOT / 'examples/memory/clean_before_processing.json').read_text())
    memory = fixture['memory']
    before = deepcopy(memory)
    backend = RuleMemory(renderer_version=version, omit=('searched', 'failures'))
    backend.task_spec = TaskSpec(**fixture['task'])
    for group in ('M5', 'M5-NL'):
        result = ContextBuilder(group, 100, counter=get_counter(),
                                memory_renderer=partial(render_checked, backend)).build(memory=memory, **BASE)
        assert memory == before
        assert result.part3_tokens <= 100
        assert result.memory_info['omitted_fields'] == ['searched', 'failures']
        assert all(p != '/memory' and not p.startswith(('/memory/searched', '/memory/failures'))
                   for p in result.memory_info['visible_paths'])


def test_full_json_nl_ratio_for_published_fixtures():
    count = get_counter()
    for path in sorted((ROOT / 'examples/memory').glob('*.json')):
        memory = json.loads(path.read_text())['memory']
        j = render_memory(memory, None, 'json', count)
        n = render_memory(memory, None, 'nl', count)
        ratio = count(n.text) / count(j.text)
        assert 0.8 <= ratio <= 1.25
        assert n.info['nl_json_token_ratio'] == ratio


@pytest.mark.parametrize('group', ['M4', 'M5-NL'])
def test_missing_memory_marker_must_fit_budget(group):
    count = get_counter()
    marker_tokens = count('(none)')
    with pytest.raises(ValueError, match='预算'):
        ContextBuilder(group, marker_tokens - 1, counter=count).build(memory=None, **BASE)
    result = ContextBuilder(group, marker_tokens, counter=count).build(memory=None, **BASE)
    assert result.part3_text == '(none)' and result.part3_tokens == marker_tokens
    assert result.memory_info == {'empty': True}
