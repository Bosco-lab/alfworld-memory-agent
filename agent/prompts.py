"""提示词文本与 M1、M2 的最小拼接（负责人：B，任务 B04）。

对应方案 v7 第 3.4 节（每步提示词结构 ①–⑤、Plan 行、候选输出格式）和 3.5 节（格式修复说明）。
提示词正文一律用英文；命令语法按 ALFWorld 语法文件 alfred.twl2，放置命令为 ``move X to Y``。

本文件现在给 A 跑通 M1、M2 用。之后：
- ①–⑤ 的拼接和按 token 预算截断会搬进 ``context.py``（B05），本文件只保留提示词文本；
- 解析与格式修复重试会搬进 ``generator.py``（B09）；
- ``make_plan_line`` 是临时实现，C 的 ``plan.py`` 完成后以 ``plan.py`` 为准。

用法::

    from agent.prompts import build_messages, extract_commands
    msgs = build_messages(group="M1", task=..., room=..., plan=..., rounds=..., last=..., admissible=..., step=6)
    res = llm.chat(msgs, purpose="generate", task_id=tid, step=6)
    commands = extract_commands(res.parsed)   # 空列表 = 解析失败，走格式修复

演示与试调用::

    python -m agent.prompts            # 打印一份 M1 和 M2 的示例提示词
    python -m agent.prompts --call     # 用示例提示词真实调用 4 次（M1/M2 × K=1/3），约 0.001 元
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from typing import Any, Optional, Sequence

# ---------------------------------------------------------------------------
# ① 系统提示（各组逐字相同，只有输出格式说明随 K 和 thought 消融变化）
# ---------------------------------------------------------------------------

# 提示词版本：写进试跑汇总和日志，便于区分不同版本的结果。改动提示词文本时加一。
PROMPT_VERSION = "p3"

SYSTEM_RULES = """\
You are an agent acting in a text-based household environment (ALFWorld). \
You complete the task by issuing one text command per step. \
The episode ends as soon as the task is completed, or when the step limit is reached. \
If the episode is still going on, the task is not completed yet.

How the environment works:
- You start in the middle of a room. Use "go to <receptacle>" to move around.
- You only see what is inside a receptacle after you go to it. If it is closed, open it first.
- You can hold only one object at a time. To clean, heat, cool or place an object, \
pick it up first and go to the receptacle you need.
- To clean, heat or cool an object, keep holding it and use "clean/heat/cool <object> with <receptacle>" there. \
These commands do not work on an object that has been put inside the receptacle.
- Only objects whose name matches the type in the task count: for example, a mug is not a cup and a pan is not a pot.
- If a command is not valid, the environment replies "Nothing happens."
- Each step you are given the list of admissible commands. \
Choose your command from that list and copy it exactly.

Command syntax:
  go to <receptacle>                  move to a receptacle
  open <receptacle>                   open a receptacle
  close <receptacle>                  close a receptacle
  take <object> from <receptacle>     pick up an object from a receptacle
  move <object> to <receptacle>       put the object you hold in or on a receptacle
  use <object>                        use an object, e.g. turn on a lamp
  heat <object> with <receptacle>     heat an object, e.g. with a microwave
  cool <object> with <receptacle>     cool an object, e.g. with a fridge
  clean <object> with <receptacle>    clean an object, e.g. with a sinkbasin
  slice <object> with <object>        slice an object with a sharp object
  examine <something>                 examine a receptacle or an object
  inventory                           check what you are holding
  look                                look around your current location
Objects and receptacles always include their number, e.g. "mug 1", "cabinet 2". \
To place an object, use "move", not "put"."""


def output_format(k: int = 1, thought: bool = True) -> str:
    """输出 JSON 的字段说明。字段顺序固定为 thought、subgoal、command、reason（3.4）。"""
    if k < 1:
        raise ValueError("k 必须 ≥ 1")
    if thought:
        schema = (
            '{"thought": "<brief reasoning about the current situation>", '
            '"candidates": [{"subgoal": "<the plan step you are working on>", '
            '"command": "<the next command>", "reason": "<why this command>"}]}'
        )
        notes = ["Keep the thought short: one to three sentences."]
    else:
        schema = '{"candidates": [{"command": "<the next command>"}]}'
        notes = []
    if k == 1:
        notes.append("Give exactly 1 candidate.")
    else:
        notes.append(f"Give exactly {k} different candidate commands, best first.")
    notes.append("Each command must be copied exactly from the admissible commands.")
    return "Output format:\nReply with only a JSON object and no other text, in this format:\n" + schema + "\n" + "\n".join(notes)


def system_prompt(k: int = 1, thought: bool = True) -> str:
    return SYSTEM_RULES + "\n\n" + output_format(k, thought)


def repair_message(error: str, thought: bool = True) -> str:
    """格式修复说明（3.5 原文）。附在原提示之后，以 retry_idx=1 重试 1 次。"""
    if thought:
        return (
            f"Your previous reply could not be parsed: {error}. Reply again with only a JSON object "
            "with keys thought and candidates; each candidate has subgoal, command and reason. "
            "Do not add any other text."
        )
    return (
        f"Your previous reply could not be parsed: {error}. Reply again with only a JSON object "
        "with key candidates; each candidate has command. Do not add any other text."
    )


# ---------------------------------------------------------------------------
# ② 任务与 Plan
# ---------------------------------------------------------------------------

_TASK_RE = re.compile(r"Your task is to:\s*(.+?)\s*$", re.S)


def split_initial_observation(obs: str) -> tuple[str, str]:
    """把 ALFWorld 的初始观测拆成（房间描述，任务指令）。"""
    m = _TASK_RE.search(obs)
    if not m:
        raise ValueError("初始观测里没有找到 'Your task is to:'")
    task = m.group(1).strip()
    room = obs[: m.start()]
    room = room.replace("-= Welcome to TextWorld, ALFRED! =-", "").strip()
    return room, task


# 临时实现：按 3.4 的句式与顺序识别任务类型并生成 Plan 行。C 的 plan.py 完成后以 plan.py 为准。
_PLAN_PATTERNS: list[tuple[str, list[str]]] = [
    ("clean", [r"^put a clean (\w+) in (\w+)\.$", r"^clean some (\w+) and put it in (\w+)\.$"]),
    ("heat", [r"^put a hot (\w+) in (\w+)\.$", r"^heat some (\w+) and put it in (\w+)\.$"]),
    ("cool", [r"^put a cool (\w+) in (\w+)\.$", r"^cool some (\w+) and put it in (\w+)\.$"]),
    ("two", [r"^put two (\w+) in (\w+)\.$", r"^find two (\w+) and put them in (\w+)\.$"]),
    ("look", [r"^look at (\w+) under the (\w+)\.$", r"^examine the (\w+) with the (\w+)\.$"]),
    ("place", [r"^put a (\w+) in (\w+)\.$", r"^put some (\w+) on (\w+)\.$"]),
]

_PLAN_TEMPLATES = {
    "place": "1) find a {o}  2) put it in a {r}",
    "look": "1) find a {o}  2) take it  3) find the {r}  4) use the {r} while holding it",
    "clean": "1) find a {o}  2) clean it with a sinkbasin  3) put it in a {r}",
    "heat": "1) find a {o}  2) heat it with a microwave  3) put it in a {r}",
    "cool": "1) find a {o}  2) cool it with a fridge  3) put it in a {r}",
    "two": "1) find the first {o}  2) put it in a {r}  3) find the second {o}  4) put it in the same {r} as the first one",
}


def classify_task(task: str) -> tuple[str, str, str]:
    """返回（任务类型，物体类型，容器或台灯类型）。按 3.4 的顺序取第一个命中的句式。"""
    t = task.strip().lower()
    for kind, pats in _PLAN_PATTERNS:
        for p in pats:
            m = re.match(p, t)
            if m:
                return kind, m.group(1), m.group(2)
    raise ValueError(f"无法识别任务类型：{task!r}")


def make_plan_line(task: str) -> str:
    kind, o, r = classify_task(task)
    return _PLAN_TEMPLATES[kind].format(o=o, r=r)


# ---------------------------------------------------------------------------
# ③ 历史（M1、M2）、④ 上一步与反馈、⑤ 可执行命令
# ---------------------------------------------------------------------------


@dataclass
class Round:
    """一轮：第 step 步的 thought、发出的命令和环境反馈。"""

    step: int
    command: str
    feedback: str
    thought: Optional[str] = None


def render_round(r: Round) -> str:
    lines = [f"Step {r.step}"]
    if r.thought:
        lines.append(f"Thought: {r.thought}")
    lines.append(f"Command: {r.command}")
    lines.append(f"Feedback: {r.feedback}")
    return "\n".join(lines)


def render_history(rounds: Sequence[Round], group: str, max_rounds: Optional[int] = None) -> str:
    """第③部分。rounds 是上一步之前的所有轮次（上一步本身在第④部分）。

    M1：只保留最近 3 轮，不加省略标记。
    M2：保留最近 max_rounds 轮（None 为完整历史，即宽档）；有省略时在开头插入 "[N earlier steps omitted]"。
        中、紧档按 token 预算截断由 context.py 实现，这里先按轮数截断。
    """
    rounds = list(rounds)
    if group == "M1":
        kept, omitted = rounds[-3:], 0
    elif group == "M2":
        if max_rounds is None:
            kept = rounds
        else:
            kept = rounds[max(len(rounds) - max_rounds, 0) :] if max_rounds > 0 else []
        omitted = len(rounds) - len(kept)
    else:
        raise ValueError(f"本文件只支持 M1、M2，收到 {group!r}；其他组的第③部分在 context.py 里实现")
    parts = []
    if omitted:
        parts.append(f"[{omitted} earlier steps omitted]")
    parts.extend(render_round(r) for r in kept)
    return "\n\n".join(parts) if parts else "(none)"


def clean_admissible(admissible: Sequence[str]) -> list[str]:
    """第⑤部分：去掉 help，保持环境给出的顺序。"""
    return [c for c in admissible if c.strip().lower() != "help"]


def build_user_message(
    *,
    group: str,
    task: str,
    room: str,
    plan: str,
    rounds: Sequence[Round],
    last: Optional[Round],
    admissible: Sequence[str],
    step: int,
    max_rounds: Optional[int] = None,
) -> str:
    """拼接 ②③④⑤。step 是本步要决定的命令的步号（从 1 开始）。"""
    return assemble_user_message(
        task=task, room=room, plan=plan,
        part3_label="History", part3_body=render_history(rounds, group, max_rounds),
        last=last, admissible=admissible, step=step,
    )


def assemble_user_message(
    *,
    task: str,
    room: str,
    plan: str,
    part3_label: str,
    part3_body: str,
    last: Optional[Round],
    admissible: Sequence[str],
    step: int,
) -> str:
    """按 ②③④⑤ 的顺序拼出 user 消息。第③部分的标题和正文由调用方给出（context.py 用它支持所有组）。"""
    sections = [
        f"Task: {task}",
        f"Initial observation: {room}",
        f"Plan: {plan}",
        f"{part3_label}:\n" + part3_body,
    ]
    if last is None:
        sections.append("Last step: none (this is the first step).")
    else:
        sections.append(f"Last step (step {last.step})\nCommand: {last.command}\nFeedback: {last.feedback}")
    sections.append("Admissible commands:\n" + "\n".join(clean_admissible(admissible)))
    sections.append(f"Now choose the command for step {step}. Reply with a JSON object.")
    return "\n\n".join(sections)


def build_messages(*, group: str, k: int = 1, thought: bool = True, **kwargs: Any) -> list[dict]:
    """返回可直接传给 LLMClient.chat 的 messages。kwargs 见 build_user_message。"""
    return [
        {"role": "system", "content": system_prompt(k, thought)},
        {"role": "user", "content": build_user_message(group=group, **kwargs)},
    ]


# ---------------------------------------------------------------------------
# 最小解析（generator.py 完成后以其为准）
# ---------------------------------------------------------------------------


def extract_commands(parsed: Any) -> list[str]:
    """从解析好的 JSON 里取出候选命令（按顺序）。缺少 command 的候选直接丢弃（3.5）。

    返回空列表表示应按解析失败处理：附上 repair_message 重试 1 次，仍失败则本步执行 look。
    """
    if not isinstance(parsed, dict):
        return []
    cands = parsed.get("candidates")
    if not isinstance(cands, list):
        return []
    out = []
    for c in cands:
        if isinstance(c, dict) and isinstance(c.get("command"), str) and c["command"].strip():
            out.append(c["command"].strip())
    return out


def extract_thought(parsed: Any) -> Optional[str]:
    if isinstance(parsed, dict) and isinstance(parsed.get("thought"), str):
        return parsed["thought"].strip() or None
    return None


# ---------------------------------------------------------------------------
# 演示：方案第 01 节的例子（"put a clean mug in diningtable."）
# ---------------------------------------------------------------------------

DEMO_OBS = (
    "-= Welcome to TextWorld, ALFRED! =-\n\n"
    "You are in the middle of a room. Looking quickly around you, you see a cabinet 4, a cabinet 3, "
    "a cabinet 2, a cabinet 1, a countertop 1, a diningtable 1, a fridge 1, a microwave 1, "
    "a sinkbasin 1, and a stoveburner 1.\n\n"
    "Your task is to: put a clean mug in diningtable."
)
DEMO_ROUNDS = [
    Round(1, "go to countertop 1", "You arrive at countertop 1. On the countertop 1, you see a bread 1, and a knife 1.",
          "I need to find a mug. Countertops often have mugs."),
    Round(2, "go to cabinet 1", "You arrive at cabinet 1. The cabinet 1 is closed.",
          "No mug on countertop 1. Try cabinet 1."),
]
DEMO_LAST = Round(3, "open cabinet 1", "You open the cabinet 1. The cabinet 1 is open. In it, you see nothing.")
DEMO_ADMISSIBLE = [
    "close cabinet 1", "examine cabinet 1", "go to cabinet 2", "go to cabinet 3", "go to cabinet 4",
    "go to countertop 1", "go to diningtable 1", "go to fridge 1", "go to microwave 1",
    "go to sinkbasin 1", "go to stoveburner 1", "help", "inventory", "look",
]


def demo_messages(group: str = "M1", k: int = 1, thought: bool = True) -> list[dict]:
    room, task = split_initial_observation(DEMO_OBS)
    return build_messages(
        group=group, k=k, thought=thought, task=task, room=room, plan=make_plan_line(task),
        rounds=DEMO_ROUNDS, last=DEMO_LAST, admissible=DEMO_ADMISSIBLE, step=4,
    )


def _main() -> int:
    ap = argparse.ArgumentParser(description="打印示例提示词；加 --call 会真实调用 API")
    ap.add_argument("--call", action="store_true", help="用示例提示词调用 4 次（M1/M2 × K=1/3）")
    args = ap.parse_args()

    if not args.call:
        for group in ("M1", "M2"):
            print(f"{'=' * 30} {group}，K=1 {'=' * 30}")
            for m in demo_messages(group):
                print(f"--- {m['role']} ---\n{m['content']}\n")
        return 0

    from agent.llm_client import LLMClient  # 只有 --call 才需要 API

    llm = LLMClient()
    admissible = set(clean_admissible(DEMO_ADMISSIBLE))
    ok = True
    for group in ("M1", "M2"):
        for k in (1, 3):
            res = llm.chat(demo_messages(group, k), purpose="generate", task_id=f"prompt-demo-{group}-k{k}", step=4)
            cmds = extract_commands(res.parsed)
            valid = [c for c in cmds if c in admissible]
            good = len(cmds) == k and len(valid) == k and len(set(cmds)) == k
            ok &= good
            print(f"[{group} K={k}] {'通过' if good else '未通过'}｜候选 {cmds}｜可执行 {len(valid)}/{len(cmds)}｜"
                  f"输入 {res.log['input_tokens']}、输出 {res.log['output_tokens']} token")
            if res.parse_error:
                print("  解析失败：", res.parse_error, "\n  原始回复：", res.content[:300])
            else:
                print("  thought：", extract_thought(res.parsed))
    st = llm.stats()["total"]
    print(f"实际费用约 {st['cost_yuan']:.4f} 元")
    print("全部通过" if ok else "有未通过的项，请把输出发给 B")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
