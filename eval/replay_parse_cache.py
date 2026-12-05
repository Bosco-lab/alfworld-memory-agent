"""Worker-local cache of pure TextWorld parsing, never states or transitions.

Every caller receives a deep copy. Mutable context attached during rendering
cannot pollute a cached tree or another step. Nothing is changed on disk.
"""
from copy import deepcopy
from functools import lru_cache,wraps


def cache_parser(parser, *, maxsize=4096):
    @lru_cache(maxsize=maxsize)
    def parsed(args,kwargs):
        return parser(*args,**dict(kwargs))

    @wraps(parser)
    def copied(*args,**kwargs):
        key=(args,tuple(sorted(kwargs.items())))
        try:hash(key)
        except TypeError:return parser(*args,**kwargs)
        return deepcopy(parsed(*key))

    copied._e_cached_parser=True
    copied.cache_info=parsed.cache_info
    return copied


def install():
    """Only call inside an isolated E replay worker before creating its env."""
    import textworld.logic as logic
    import textworld.envs.pddl.textgen as textgen
    for module in (logic,textgen):
        parser=module._parse_and_convert
        if not getattr(parser,'_e_cached_parser',False):
            module._parse_and_convert=cache_parser(parser)
