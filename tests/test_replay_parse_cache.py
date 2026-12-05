import pytest

from eval.replay_parse_cache import cache_parser


def test_cached_tree_is_copied_before_every_use():
    calls=[]
    def parse(text,rule_name):
        calls.append((text,rule_name));return {'tree':[text,{'context':[]}],'rule':rule_name}
    cached=cache_parser(parse)
    first=cached('text',rule_name='symbols');first['tree'][1]['context'].append('mutated')
    second=cached('text',rule_name='symbols')
    assert second['tree'][1]['context']==[] and len(calls)==1
    assert second is not first


def test_all_positional_and_keyword_inputs_are_part_of_the_cache_key():
    calls=[]
    def parse(text,rule_name):calls.append(text);return [text,rule_name]
    cached=cache_parser(parse)
    assert cached('a',rule_name='x')==['a','x']
    assert cached('b',rule_name='x')==['b','x']
    assert cached('a',rule_name='y')==['a','y']
    assert len(calls)==3


def test_unhashable_inputs_use_original_parser_without_a_cache():
    calls=[]
    def parse(text,**kwargs):calls.append(1);return text.copy()
    cached=cache_parser(parse)
    assert cached(['a'])==['a'] and cached(['a'])==['a']
    assert len(calls)==2 and cached.cache_info().currsize==0


def test_exceptions_propagate_and_are_not_cached():
    calls=[]
    def parse(text):calls.append(1);raise ValueError('invalid grammar')
    cached=cache_parser(parse)
    for _ in range(2):
        with pytest.raises(ValueError,match='invalid grammar'):cached('bad')
    assert len(calls)==2


def test_cache_is_bounded():
    cached=cache_parser(lambda text:[text],maxsize=2)
    for text in ('a','b','c'):cached(text)
    assert cached.cache_info().currsize==2
