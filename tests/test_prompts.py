"""prompts 单元测试（离线，不调用 API）。运行：python -m pytest tests/test_prompts.py -q"""

from types import SimpleNamespace

import pytest

from agent import prompts as P
from agent.llm_client import LLMClient


# ---------------- ① 系统提示 ----------------


def test_system_prompt_mentions_json_and_move():
    s = P.system_prompt()
    assert "JSON" in s  # 百炼 JSON 模式要求提示里出现 JSON 字样
    assert "move <object> to <receptacle>" in s
    assert "help" not in s.lower().split()


def test_prompt_version_is_p3():
    # B11 第 1 轮（11/26）：p1 → p3（p2 是 11/23 撤回的试改，名字不再用）。
    # 只补环境规则：不写死步数（并入 C/D 的 p1-limit）、加工时拿在手里、物体类型要和任务一致。
    r = P.SYSTEM_RULES
    assert P.PROMPT_VERSION == "p3"
    assert "after 50 steps" not in r
    assert "when the step limit is reached" in r
    assert "If the episode is still going on, the task is not completed yet." in r
    assert "keep holding it" in r
    assert "These commands do not work on an object that has been put inside the receptacle." in r
    assert "a mug is not a cup and a pan is not a pot" in r
    # 撤回的 p2 里的句子不能回来
    assert "Do not put the object inside first" not in r
    assert "exactly the type named in the task" not in r
    assert "Never return an empty candidates list" not in P.output_format(1)


def test_rules_identical_across_variants():
    variants = [P.system_prompt(k, t) for k in (1, 3) for t in (True, False)]
    assert all(v.startswith(P.SYSTEM_RULES) for v in variants)
    assert len(set(variants)) == 4


def test_output_format_variants():
    assert "exactly 1 candidate" in P.output_format(1)
    assert "exactly 3 different" in P.output_format(3)
    no_t = P.output_format(1, thought=False)
    assert "thought" not in no_t and "subgoal" not in no_t and "reason" not in no_t
    s = P.output_format(1)
    assert s.index('"thought"') < s.index('"subgoal"') < s.index('"command"') < s.index('"reason"')


def test_repair_message_matches_plan_text():
    m = P.repair_message("Expecting value: line 1 column 1")
    assert m == (
        "Your previous reply could not be parsed: Expecting value: line 1 column 1. Reply again with only a JSON "
        "object with keys thought and candidates; each candidate has subgoal, command and reason. "
        "Do not add any other text."
    )


# ---------------- ② 任务与 Plan ----------------


def test_split_initial_observation():
    room, task = P.split_initial_observation(P.DEMO_OBS)
    assert task == "put a clean mug in diningtable."
    assert room.startswith("You are in the middle of a room.")
    assert "Welcome" not in room and "Your task" not in room


@pytest.mark.parametrize(
    "task,kind,plan",
    [
        ("put a clean mug in diningtable.", "clean", "1) find a mug  2) clean it with a sinkbasin  3) put it in a diningtable"),
        ("clean some lettuce and put it in fridge.", "clean", None),
        ("put a hot apple in fridge.", "heat", "1) find a apple  2) heat it with a microwave  3) put it in a fridge"),
        ("cool some pan and put it in stoveburner.", "cool", None),
        ("put two pencil in drawer.", "two", None),
        ("find two cd and put them in safe.", "two", None),
        ("look at bowl under the desklamp.", "look", "1) find a bowl  2) take it  3) find the desklamp  4) use the desklamp while holding it"),
        ("examine the pen with the floorlamp.", "look", None),
        ("put a pen in drawer.", "place", "1) find a pen  2) put it in a drawer"),
        ("put some spraybottle on toilet.", "place", None),
    ],
)
def test_classify_and_plan(task, kind, plan):
    assert P.classify_task(task)[0] == kind
    if plan:
        assert P.make_plan_line(task) == plan


def test_clean_before_place():
    # "put a clean mug ..." 也能被 place 的句式 "put a (\w+) in" 部分匹配吗？顺序保证先判为 clean
    assert P.classify_task("put a clean mug in sinkbasin.")[0] == "clean"


def test_unknown_task():
    with pytest.raises(ValueError):
        P.classify_task("do something weird.")


# ---------------- ③ 历史 ----------------


def rounds(n):
    return [P.Round(i, f"go to cabinet {i}", f"You arrive at cabinet {i}.", f"t{i}") for i in range(1, n + 1)]


def test_m1_keeps_last_three_without_marker():
    h = P.render_history(rounds(6), "M1")
    assert "Step 4" in h and "Step 6" in h and "Step 3" not in h
    assert "omitted" not in h


def test_m2_full_history():
    h = P.render_history(rounds(6), "M2")
    assert "Step 1" in h and "Step 6" in h and "omitted" not in h


def test_m2_truncated_has_marker():
    h = P.render_history(rounds(6), "M2", max_rounds=2)
    assert h.startswith("[4 earlier steps omitted]")
    assert "Step 5" in h and "Step 4" not in h


def test_m2_max_rounds_larger_than_history():
    assert "omitted" not in P.render_history(rounds(2), "M2", max_rounds=5)


def test_empty_history():
    assert P.render_history([], "M1") == "(none)"


def test_other_groups_rejected():
    with pytest.raises(ValueError):
        P.render_history(rounds(2), "M4")


def test_round_without_thought():
    assert "Thought" not in P.render_round(P.Round(1, "look", "Nothing happens."))


# ---------------- ④⑤ 与整体 ----------------


def test_user_message_sections_and_help_removed():
    msgs = P.demo_messages("M1")
    assert [m["role"] for m in msgs] == ["system", "user"]
    u = msgs[1]["content"]
    order = ["Task:", "Initial observation:", "Plan:", "History:", "Last step (step 3)", "Admissible commands:", "step 4"]
    pos = [u.index(s) for s in order]
    assert pos == sorted(pos)
    assert "\nhelp\n" not in u and not u.endswith("help")
    assert "open cabinet 1" in u  # 上一步命令在第④部分


def test_first_step_message():
    room, task = P.split_initial_observation(P.DEMO_OBS)
    u = P.build_user_message(group="M1", task=task, room=room, plan=P.make_plan_line(task),
                             rounds=[], last=None, admissible=["go to cabinet 1"], step=1)
    assert "Last step: none" in u and "History:\n(none)" in u


# ---------------- 解析 ----------------


def test_extract_commands():
    parsed = {"thought": "x", "candidates": [{"subgoal": "a", "command": " go to cabinet 2 ", "reason": "r"},
                                             {"subgoal": "a", "reason": "no command"},
                                             {"command": "go to sinkbasin 1"}]}
    assert P.extract_commands(parsed) == ["go to cabinet 2", "go to sinkbasin 1"]
    assert P.extract_thought(parsed) == "x"


@pytest.mark.parametrize("bad", [None, [], "text", {}, {"candidates": "x"}, {"candidates": [{"command": ""}]}])
def test_extract_commands_failure(bad):
    assert P.extract_commands(bad) == []


# ---------------- 与 llm_client 配合 ----------------


def test_messages_accepted_by_llm_client(tmp_path):
    resp = SimpleNamespace(
        id="r", model="qwen3.5-flash-2026-02-23",
        choices=[SimpleNamespace(message=SimpleNamespace(
            content='{"thought": "t", "candidates": [{"subgoal": "find a mug", "command": "go to cabinet 2", "reason": "r"}]}',
            reasoning_content=None), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=500, completion_tokens=40, completion_tokens_details=None),
    )
    api = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: resp)))
    llm = LLMClient(client=api, cache_dir=tmp_path, sleep=lambda s: None)
    for g in ("M1", "M2"):
        r = llm.chat(P.demo_messages(g), purpose="generate", task_id="demo", step=4)
        assert P.extract_commands(r.parsed) == ["go to cabinet 2"]
