"""context 单元测试（离线）。运行：python -m pytest tests/test_context.py -q

大部分测试用简易计数器（按空格数词），不需要分词器；最后几项用真实 Qwen3.5 分词器，
本机没有缓存过分词器时自动跳过（第一次运行 python -m agent.context 会下载并缓存）。
"""

import json

import pytest

from agent import context as C
from agent.context import (
    ContextBuilder,
    MemoryRendererMissing,
    RenderedMemory,
    compute_budget_tiers,
    part3_kind,
    summary_budget,
)
from agent.prompts import (
    DEMO_ADMISSIBLE,
    DEMO_LAST,
    DEMO_OBS,
    Round,
    build_messages,
    make_plan_line,
    render_round,
    split_initial_observation,
)

ROOM, TASK = split_initial_observation(DEMO_OBS)
BASE = dict(task=TASK, room=ROOM, plan=make_plan_line(TASK), last=DEMO_LAST, admissible=DEMO_ADMISSIBLE, step=9)


def words(s: str) -> int:
    return len(s.split())


def rounds(n, extra=""):
    return [Round(i, f"go to cabinet {i}", f"You arrive at cabinet {i}. On the cabinet {i}, you see nothing.{extra}",
                  f"thought number {i}") for i in range(1, n + 1)]


def builder(group, budget=None, **kw):
    return ContextBuilder(group, budget, counter=words, **kw)


# ---------------- 组 → 第③部分 ----------------


@pytest.mark.parametrize("group,kind", [
    ("M1", "recent"), ("M2", "history"), ("M3", "summary"), ("M4", "memory"), ("M5", "memory"),
    ("M4-V", "memory"), ("M5-V", "memory"), ("M4-SC", "memory"), ("M4-K3", "memory"), ("M4-SC+V", "memory"),
    ("M4-NL", "memory_nl"), ("M5-NL", "memory_nl"),
])
def test_part3_kind(group, kind):
    assert part3_kind(group) == kind


@pytest.mark.parametrize("bad", ["M9", "X", "M2-NL", "M1-NL"])
def test_part3_kind_unknown(bad):
    with pytest.raises(ValueError):
        part3_kind(bad)


# ---------------- 宽档与 prompts.build_messages 逐字相同 ----------------


@pytest.mark.parametrize("group", ["M1", "M2"])
@pytest.mark.parametrize("n", [0, 1, 3, 7])
def test_wide_identical_to_prompts(group, n):
    rs = rounds(n)
    c = builder(group).build(rounds=rs, **BASE)
    assert c.messages == build_messages(group=group, k=1, thought=True, rounds=rs, **BASE)


@pytest.mark.parametrize("k,thought", [(3, True), (1, False)])
def test_wide_identical_k_thought(k, thought):
    rs = rounds(4)
    c = builder("M2", k=k, thought=thought).build(rounds=rs, **BASE)
    assert c.messages == build_messages(group="M2", k=k, thought=thought, rounds=rs, **BASE)


def test_first_step_none():
    c = builder("M2").build(rounds=[], **{**BASE, "last": None, "step": 1})
    assert "History:\n(none)" in c.messages[1]["content"] and "Last step: none" in c.messages[1]["content"]


# ---------------- M1 ----------------


def test_m1_keeps_last_three_not_truncated():
    c = builder("M1").build(rounds=rounds(6), **BASE)
    assert (c.rounds_total, c.rounds_kept, c.rounds_omitted) == (6, 3, 3)
    assert c.truncated is False  # 只看 3 轮是 M1 的定义，不算截断
    assert "Step 4" in c.part3_text and "Step 3" not in c.part3_text and "omitted" not in c.part3_text


def test_m1_budget_drops_earliest_whole_rounds():
    per = words(render_round(rounds(1)[0]))
    c = builder("M1", per * 2).build(rounds=rounds(6), **BASE)
    assert c.part3_tokens <= per * 2 and c.rounds_kept == 2 and c.truncated
    assert "Step 5" in c.part3_text and "Step 6" in c.part3_text and "Step 4" not in c.part3_text


# ---------------- M2 ----------------


def test_m2_budget_keeps_suffix_with_marker():
    rs = rounds(10)
    per = words(render_round(rs[0]))
    c = builder("M2", per * 4 + 5).build(rounds=rs, **BASE)
    assert c.part3_tokens <= per * 4 + 5 and c.truncated
    assert c.part3_text.startswith(f"[{c.rounds_omitted} earlier steps omitted]")
    assert "Step 10" in c.part3_text and f"Step {10 - c.rounds_kept}\n" not in c.part3_text
    assert c.rounds_kept + c.rounds_omitted == 10


@pytest.mark.parametrize("budget", [6, 20, 37, 55, 90, 140, 400])
@pytest.mark.parametrize("n", [1, 5, 12])
def test_m2_fits_and_is_maximal(budget, n):
    rs = rounds(n, extra=" x" * 3)
    c = builder("M2", budget).build(rounds=rs, **BASE)
    assert c.part3_tokens <= budget
    if c.rounds_kept < n:  # 多放一轮就会超预算
        from agent.prompts import render_history
        assert words(render_history(rs, "M2", c.rounds_kept + 1)) > budget


def test_m2_budget_too_small_for_marker():
    with pytest.raises(ValueError):
        builder("M2", 2).build(rounds=rounds(5), **BASE)


def test_m2_no_truncation_when_fits():
    c = builder("M2", 10_000).build(rounds=rounds(5), **BASE)
    assert not c.truncated and c.rounds_omitted == 0


# ---------------- M3 ----------------


def test_m3_summary_inserted():
    c = builder("M3", 50).build(summary="Holding nothing. Cabinet 1 is empty.", **BASE)
    u = c.messages[1]["content"]
    assert "Summary:\nHolding nothing. Cabinet 1 is empty." in u and "History:" not in u
    assert not c.truncated and c.summary_tokens_raw == c.part3_tokens


def test_m3_summary_cut_tail():
    s = " ".join(f"w{i}" for i in range(100))
    c = builder("M3", 30).build(summary=s, **BASE)
    assert c.truncated and c.part3_tokens <= 30 and s.startswith(c.part3_text) and c.summary_tokens_raw == 100


@pytest.mark.parametrize("s", ["", "   ", None])
def test_m3_empty_summary(s):
    assert builder("M3", 50).build(summary=s, **BASE).part3_text == "(none)"


def test_m3_requires_summary():
    with pytest.raises(ValueError):
        builder("M3", 50).build(**BASE)


# ---------------- M4 / M5 ----------------

MEM = {"at": "cabinet 1", "holding": None, "objects": {}, "searched": [], "subgoals": [], "failures": []}


def test_m4_placeholder_wide_json():
    c = builder("M4").build(memory=MEM, **BASE)
    assert json.loads(c.part3_text) == MEM and "Memory (JSON):\n" in c.messages[1]["content"]
    assert c.memory_info == {"renderer": "placeholder"}


def test_placeholder_over_budget_and_nl_not_supported():
    with pytest.raises(MemoryRendererMissing):
        builder("M4", 3).build(memory=MEM, **BASE)
    with pytest.raises(MemoryRendererMissing):
        builder("M4-NL").build(memory=MEM, **BASE)


def test_custom_renderer_called_with_fmt_and_budget():
    seen = {}

    def render(memory, budget, fmt, count):
        seen.update(budget=budget, fmt=fmt)
        return RenderedMemory("You are at cabinet 1.", True, {"dropped": ["objects"]})

    c = builder("M5-NL", 40, memory_renderer=render).build(memory=MEM, **BASE)
    assert seen == {"budget": 40, "fmt": "nl"}
    assert c.truncated and c.to_log()["memory_render"] == {"dropped": ["objects"]}
    assert "Memory:\nYou are at cabinet 1." in c.messages[1]["content"]


def test_renderer_exceeding_budget_is_error():
    bad = lambda m, b, f, cnt: RenderedMemory("a " * 100)  # noqa: E731
    with pytest.raises(ValueError):
        builder("M4", 10, memory_renderer=bad).build(memory=MEM, **BASE)


def test_memory_required_and_none():
    with pytest.raises(ValueError):
        builder("M4").build(**BASE)
    assert builder("M4").build(memory=None, **BASE).part3_text == "(none)"


def test_wrong_inputs_for_group():
    with pytest.raises(ValueError):
        builder("M2").build(rounds=[], summary="x", **BASE)


# ---------------- 验收：各组第③部分都不超过预算 ----------------


@pytest.mark.parametrize("group", ["M1", "M2", "M3", "M4", "M5", "M4-NL", "M5-NL", "M4-V"])
@pytest.mark.parametrize("budget", [40, 120, 400])
def test_part3_within_budget_all_groups(group, budget):
    def render(memory, b, fmt, count):  # 模拟 C 的渲染器：逐条截到预算内
        items = [f"item{i} " * 3 for i in range(60)]
        while items and count(" ".join(items)) > b:
            items.pop()
        return RenderedMemory(" ".join(items), True)

    kw = {"rounds": rounds(20)} if group in ("M1", "M2") else {"summary": "s " * 500} if group == "M3" else {"memory": MEM}
    c = builder(group, budget, memory_renderer=render).build(**kw, **BASE)
    assert c.part3_tokens <= budget


# ---------------- 日志、档位、参数 ----------------


def test_to_log_fields():
    log = builder("M2", 40).build(rounds=rounds(8), **BASE).to_log()
    for k in ["context_kind", "budget_tokens", "part3_tokens", "context_truncated", "prompt_tokens_est",
              "prompt_version", "history_rounds_total", "history_rounds_in_prompt", "history_rounds_omitted"]:
        assert k in log


def test_budget_must_be_positive():
    with pytest.raises(ValueError):
        ContextBuilder("M2", 0, counter=words)


def test_summary_budget():
    assert summary_budget(None) == 2048 and summary_budget(550) == 550


def test_compute_budget_tiers():
    t = compute_budget_tiers([1320, 1410, 1480, 1390], list(range(800, 1001)), m2_episodes=20, m5_episodes=20)
    assert t["mid"] == 1400 and t["tight"] == 450 and t["m2_steps"] == 4 and "warning" not in t
    assert compute_budget_tiers([120], [900])["warning"]
    with pytest.raises(ValueError):
        compute_budget_tiers([], [1])


# ---------------- 真实分词器（本机缓存过才跑） ----------------


def _cached_tokenizer():
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return None
    p = try_to_load_from_cache(C.TOKENIZER_REPO, C.TOKENIZER_FILE, revision=C.TOKENIZER_REVISION)
    return p if isinstance(p, str) else None


real = pytest.mark.skipif(_cached_tokenizer() is None, reason="本机没有缓存 Qwen3.5 分词器（运行 python -m agent.context 下载）")


@pytest.fixture(scope="module")
def counter():
    return C.TokenCounter(_cached_tokenizer())


@real
def test_real_tokenizer_matches_api_usage(counter):
    from agent.prompts import demo_messages, SYSTEM_RULES
    # B04 真实试跑时 API 返回的 prompt_tokens（提示词 p1）：M1 K=1 为 921，K=3 为 926。
    # 提示词改成 p3 之后，把系统提示换回 p1 原文再数，保留这条用真实 API 校准过的检查。
    added = [
        "\n- To clean, heat or cool an object, keep holding it and use "
        "\"clean/heat/cool <object> with <receptacle>\" there. "
        "These commands do not work on an object that has been put inside the receptacle.",
        "\n- Only objects whose name matches the type in the task count: "
        "for example, a mug is not a cup and a pan is not a pot.",
    ]
    p1_rules = SYSTEM_RULES.replace(
        "The episode ends as soon as the task is completed, or when the step limit is reached. "
        "If the episode is still going on, the task is not completed yet.",
        "The episode ends when the task is completed or after 50 steps.",
    )
    for line in added:
        assert line in p1_rules
        p1_rules = p1_rules.replace(line, "")
    for k, expected in [(1, 921), (3, 926)]:
        msgs = demo_messages("M1", k)
        msgs[0]["content"] = msgs[0]["content"].replace(SYSTEM_RULES, p1_rules)
        assert SYSTEM_RULES not in msgs[0]["content"]
        assert counter.count_messages(msgs) == expected


@real
@pytest.mark.parametrize("budget", [100, 300, 700])
def test_real_tokenizer_m2_and_m3_within_budget(counter, budget):
    rs = rounds(25, extra=" On it you see a mug 1, a plate 2, and a spatula 3.")
    c = ContextBuilder("M2", budget, counter=counter).build(rounds=rs, **BASE)
    assert c.part3_tokens <= budget and c.truncated
    s = ContextBuilder("M3", budget, counter=counter).build(summary=" ".join(r.feedback for r in rs), **BASE)
    assert s.part3_tokens <= budget and s.truncated


@real
def test_wrong_tokenizer_file_rejected(tmp_path):
    p = tmp_path / "tokenizer.json"
    p.write_text("{}", encoding="utf-8")
    with pytest.raises(C.TokenizerError):
        C.TokenCounter(p)
