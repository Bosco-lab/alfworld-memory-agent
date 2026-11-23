"""候选生成器与 M3 摘要器（负责人：B，任务 B09）。

对应方案 v7：3.3 ①⑤（候选生成、全部不可执行时重新生成）、3.4（候选输出格式、M4-SC、M3 摘要）、
3.5（按调用类型的参数、格式错误的处理）。

本模块不拼提示词：messages 由 prompts.py / context.py 生成后传进来。它只负责
"调用模型 → 解析 → 必要时修复重试"，并把每次调用的日志（llm_client 的 res.log）收集起来。

用法::

    from agent.generator import Generator, Summarizer, FALLBACK_COMMAND

    gen = Generator(llm, k=1, thought=True)            # 与 build_messages 的 k、thought 保持一致
    g = gen.generate(msgs, task_id=tid, repeat_id=0, step=6)
    g.commands          # 候选命令（按模型给出的顺序）；格式错误步为 []
    g.format_error      # 修复重试后仍失败：本步执行 FALLBACK_COMMAND（look）
    g.calls             # 本次生成的全部 LLM 调用日志（生成＋修复）
    g.to_log()          # 写进每步日志的字段

    # 验证器组：候选全部不可执行时重新生成 1 次（由验证器决定是否调用）
    if not g.repaired:
        g2 = gen.regenerate(msgs, g, task_id=tid, repeat_id=0, step=6)

    # M4-SC：同一提示 3 个样本（温度 0 / 0.7 / 0.7），每个样本各自做格式修复
    samples = gen.sample(msgs, task_id=tid, repeat_id=0, step=6)

    # M3 摘要：每步整段重写；失败时沿用上一份
    summ = Summarizer(llm)
    s = summ.update(prev_summary, task=task, plan=plan, step=6, command=cmd, feedback=fb, budget_tokens=550)
    s.text, s.failed, s.calls

格式错误的规则（3.5，所有组相同）：
- 回复无法解析，或没有任何带 command 的候选 → 附上修复说明，以 retry_idx=1 重试 1 次（计调用和费用，不计步数）；
- 仍然失败 → 本步执行 look，计 1 步和 1 次"格式错误步"，不计为无效动作；
- 缺少 command 的候选直接丢弃；
- 格式修复先于"全部不可执行时重新生成"，两者不叠加：用过修复的步不再重新生成，重新生成的调用也不再修复。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from agent.llm_client import ContentFilterError, InfraFailure, LLMClient, LLMResult
from agent.prompts import repair_message

FALLBACK_COMMAND = "look"  # 格式错误步执行的命令：总是可执行，不改变环境状态
SC_TEMPERATURES = (0.0, 0.7, 0.7)  # M4-SC：第 1 个样本与 M4 相同（温度 0），第 2、3 个为 0.7

# 重新生成时附在提示末尾的说明（3.3 ⑤）
REGENERATE_TEMPLATE = (
    "None of your candidate commands are admissible: {commands}. "
    "Choose again from the admissible commands listed above and copy them exactly. Reply with a JSON object."
)


# ---------------------------------------------------------------------------
# 候选
# ---------------------------------------------------------------------------


@dataclass
class Candidate:
    command: str
    subgoal: Optional[str] = None
    reason: Optional[str] = None

    def to_dict(self) -> dict:
        d = {"command": self.command}
        if self.subgoal is not None:
            d["subgoal"] = self.subgoal
        if self.reason is not None:
            d["reason"] = self.reason
        return d


@dataclass
class ParseOutcome:
    thought: Optional[str]
    candidates: list[Candidate]
    n_returned: int  # 模型返回的候选条数（含被丢弃的）
    n_dropped: int  # 缺少 command 被丢弃的条数
    error: Optional[str]  # None 表示解析成功且至少有一个带 command 的候选


def _opt_str(x: Any) -> Optional[str]:
    if not isinstance(x, str):
        return None
    return x.strip() or None


def parse_candidates(parsed: Any, parse_error: Optional[str] = None, k: Optional[int] = None) -> ParseOutcome:
    """从 res.parsed 里取出 thought 和候选。

    k 不为 None 时只保留前 k 个有效候选（模型多给的部分丢弃，n_returned 仍记录原始条数）。
    命令只去掉首尾空格；转小写、去句号等规范化由 env.py 统一做。
    """
    if parse_error:
        return ParseOutcome(None, [], 0, 0, parse_error)
    if not isinstance(parsed, dict):
        return ParseOutcome(None, [], 0, 0, "reply is not a JSON object")
    thought = _opt_str(parsed.get("thought"))
    raw = parsed.get("candidates")
    if not isinstance(raw, list):
        return ParseOutcome(thought, [], 0, 0, "missing key candidates (must be a list)")
    cands: list[Candidate] = []
    dropped = 0
    for c in raw:
        cmd = _opt_str(c.get("command")) if isinstance(c, dict) else None
        if cmd is None:
            dropped += 1
            continue
        cands.append(Candidate(cmd, _opt_str(c.get("subgoal")), _opt_str(c.get("reason"))))
    if not cands:
        err = "candidates is empty" if not raw else "no candidate has a command"
        return ParseOutcome(thought, [], len(raw), dropped, err)
    if k is not None:
        cands = cands[:k]
    return ParseOutcome(thought, cands, len(raw), dropped, None)


@dataclass
class GenerationResult:
    thought: Optional[str]
    candidates: list[Candidate]
    format_error: bool  # 修复后仍失败（本步执行 look）
    repaired: bool  # 用过格式修复（无论修复是否成功）
    purpose: str  # generate / regenerate
    sample_idx: int = 0
    temperature: float = 0.0
    n_returned: int = 0
    n_dropped: int = 0
    errors: list[str] = field(default_factory=list)  # 每次解析失败的原因
    calls: list[dict] = field(default_factory=list)  # 每次 LLM 调用的 res.log
    raw_replies: list[str] = field(default_factory=list)

    @property
    def commands(self) -> list[str]:
        return [c.command for c in self.candidates]

    @property
    def first_command(self) -> str:
        """无验证器的组发送的命令：第一个候选；格式错误步为 look。"""
        return self.candidates[0].command if self.candidates else FALLBACK_COMMAND

    def to_log(self) -> dict:
        return {
            "purpose": self.purpose,
            "sample_idx": self.sample_idx,
            "temperature": self.temperature,
            "thought": self.thought,
            "candidates": [c.to_dict() for c in self.candidates],
            "n_returned": self.n_returned,
            "n_dropped": self.n_dropped,
            "repaired": self.repaired,
            "format_error_step": self.format_error,
            "parse_errors": self.errors,
            "llm_calls": self.calls,
        }


class Generator:
    """thought＋K 个候选。k 和 thought 必须与生成 messages 时用的一致。"""

    def __init__(self, llm: LLMClient, k: int = 1, thought: bool = True):
        if k < 1:
            raise ValueError("k 必须 ≥ 1")
        self.llm, self.k, self.thought = llm, k, thought

    # ---------------- 公共接口 ----------------

    def generate(
        self,
        messages: list[dict],
        *,
        task_id: str,
        repeat_id: int = 0,
        step: int = 0,
        sample_idx: int = 0,
        temperature: Optional[float] = None,
    ) -> GenerationResult:
        """一次生成；解析失败时附上修复说明重试 1 次（retry_idx=1，沿用原调用的参数）。"""
        return self._run(messages, "generate", task_id, repeat_id, step, sample_idx, temperature, allow_repair=True)

    def regenerate(
        self,
        messages: list[dict],
        previous: GenerationResult,
        *,
        task_id: str,
        repeat_id: int = 0,
        step: int = 0,
        sample_idx: int = 0,
        temperature: Optional[float] = None,
    ) -> GenerationResult:
        """候选全部不可执行时重新生成 1 次（计调用、不计步数）。

        把上一次的候选附在提示末尾。不再做格式修复（两者不叠加）；previous 用过修复时不应调用。
        """
        if previous.repaired:
            raise ValueError("本步已经用过格式修复，按 3.5 不再重新生成")
        note = REGENERATE_TEMPLATE.format(commands=", ".join(previous.commands) or "(none)")
        msgs = list(messages) + [
            {"role": "assistant", "content": previous.raw_replies[-1] if previous.raw_replies else ""},
            {"role": "user", "content": note},
        ]
        return self._run(msgs, "regenerate", task_id, repeat_id, step, sample_idx, temperature, allow_repair=False)

    def sample(
        self,
        messages: list[dict],
        *,
        task_id: str,
        repeat_id: int = 0,
        step: int = 0,
        temperatures: Sequence[float] = SC_TEMPERATURES,
    ) -> list[GenerationResult]:
        """M4-SC：同一提示调用 len(temperatures) 次，sample_idx 依次为 0、1、2（seed 各不相同）。

        每个样本各自做格式修复；仍失败的样本 format_error=True，投票时应排除（由验证器 / 选择器处理）。
        sample_idx=0、温度 0 的样本与 M4 的同一步完全相同（同 seed、同参数），会共用缓存。
        """
        return [
            self.generate(messages, task_id=task_id, repeat_id=repeat_id, step=step, sample_idx=i, temperature=t)
            for i, t in enumerate(temperatures)
        ]

    # ---------------- 内部实现 ----------------

    def _call(self, msgs, purpose, task_id, repeat_id, step, sample_idx, temperature, retry_idx) -> LLMResult:
        return self.llm.chat(
            msgs, purpose=purpose, task_id=task_id, repeat_id=repeat_id, step=step,
            sample_idx=sample_idx, retry_idx=retry_idx, temperature=temperature,
        )

    def _run(self, messages, purpose, task_id, repeat_id, step, sample_idx, temperature, *, allow_repair) -> GenerationResult:
        temp = 0.0 if temperature is None else float(temperature)
        out = GenerationResult(None, [], False, False, purpose, sample_idx, temp)

        res = self._call(messages, purpose, task_id, repeat_id, step, sample_idx, temperature, 0)
        out.calls.append(res.log)
        out.raw_replies.append(res.content)
        p = parse_candidates(res.parsed, res.parse_error, self.k)

        if p.error and allow_repair:
            out.errors.append(p.error)
            out.repaired = True
            repair_msgs = list(messages) + [
                {"role": "assistant", "content": res.content},
                {"role": "user", "content": repair_message(p.error, self.thought)},
            ]
            res = self._call(repair_msgs, "repair", task_id, repeat_id, step, sample_idx, temperature, 1)
            out.calls.append(res.log)
            out.raw_replies.append(res.content)
            p = parse_candidates(res.parsed, res.parse_error, self.k)

        if p.error:
            out.errors.append(p.error)
            out.format_error = True
        out.thought = p.thought
        out.candidates = p.candidates
        out.n_returned, out.n_dropped = p.n_returned, p.n_dropped
        return out


# ---------------------------------------------------------------------------
# M3 摘要器
# ---------------------------------------------------------------------------

SUMMARY_SYSTEM = """\
You maintain a concise English summary of an agent's progress in a text-based household environment (ALFWorld). \
After every step you receive the task, the plan, the previous summary, the latest command and the environment feedback. \
Rewrite the whole summary so that it stays accurate.

The summary must cover:
1. Where each task-relevant object was last seen, with the step number.
2. Object states: clean, hot, cool, and which object is being held.
3. Receptacles already searched (a closed receptacle counts only after it was opened) and what was seen inside.
4. The status of each plan step (done / in progress / todo).
5. Failed commands and the condition at that time (for example, "not at sinkbasin 1").

Rules:
- Update information only from the feedback. Issuing a command does not mean it succeeded.
- Keep unknown things unknown. Not seeing an object once does not mean it does not exist.
- If space is short, keep information in this order and drop the rest: \
the held object; the current plan step and its related objects; failed commands; the most recent searches; other objects.
- Write plain text only, no JSON and no markdown headings."""


@dataclass
class SummaryResult:
    text: str  # 本步之后的摘要；失败时等于上一份
    failed: bool  # 触到输出上限或调用失败，已沿用上一份
    reason: Optional[str] = None  # length / infra / content_filter
    calls: list[dict] = field(default_factory=list)

    def to_log(self) -> dict:
        return {"summary_failed": self.failed, "summary_fail_reason": self.reason, "llm_calls": self.calls}


def build_summary_messages(
    prev_summary: Optional[str], *, task: str, plan: str, step: int, command: str, feedback: str, budget_tokens: int
) -> list[dict]:
    words = int(budget_tokens * 0.75)
    user = "\n\n".join([
        f"Task: {task}",
        f"Plan: {plan}",
        "Previous summary:\n" + (prev_summary.strip() if prev_summary and prev_summary.strip() else "(none yet)"),
        f"Step {step}\nCommand: {command}\nFeedback: {feedback}",
        f"Write the updated summary. Keep it under {budget_tokens} tokens (about {words} words).",
    ])
    return [{"role": "system", "content": SUMMARY_SYSTEM}, {"role": "user", "content": user}]


class Summarizer:
    """M3：每步整段重写摘要。输出上限 = 该档摘要上限＋256（3.5），触到上限即算摘要失败。"""

    MARGIN = 256

    def __init__(self, llm: LLMClient):
        self.llm = llm

    def update(
        self,
        prev_summary: Optional[str],
        *,
        task: str,
        plan: str,
        step: int,
        command: str,
        feedback: str,
        budget_tokens: int,
        task_id: str,
        repeat_id: int = 0,
    ) -> SummaryResult:
        """step 是刚执行完的那一步。失败时返回上一份摘要（空则为 ""）。

        账号级错误、思考内容、模型名不符、请求参数错误照常抛出（runner 暂停）；
        暂时性错误重试耗尽、内容审核拦截按"调用失败"处理：沿用上一份并计数（3.4）。
        """
        if budget_tokens <= 0:
            raise ValueError("budget_tokens 必须为正数（宽档用 2048）")
        prev = prev_summary or ""
        msgs = build_summary_messages(prev, task=task, plan=plan, step=step, command=command,
                                      feedback=feedback, budget_tokens=budget_tokens)
        try:
            res = self.llm.chat(msgs, purpose="summary", task_id=task_id, repeat_id=repeat_id, step=step,
                                max_completion_tokens=budget_tokens + self.MARGIN)
        except InfraFailure as e:
            return SummaryResult(prev, True, "infra", [e.log])
        except ContentFilterError as e:
            return SummaryResult(prev, True, "content_filter", [e.log])
        if res.truncated:
            return SummaryResult(prev, True, "length", [res.log])
        text = res.content.strip()
        if not text:
            return SummaryResult(prev, True, "empty", [res.log])
        return SummaryResult(text, False, None, [res.log])


# ---------------------------------------------------------------------------
# 冒烟测试：python -m agent.generator --call（真实调用 API，约 0.002 元）
# ---------------------------------------------------------------------------


def _smoke() -> int:
    from agent.prompts import DEMO_ADMISSIBLE, DEMO_LAST, clean_admissible, demo_messages, make_plan_line

    llm = LLMClient()
    adm = set(clean_admissible(DEMO_ADMISSIBLE))
    ok = True
    for k, thought in ((1, True), (3, True), (1, False)):
        g = Generator(llm, k=k, thought=thought).generate(demo_messages("M1", k, thought), task_id=f"gen-smoke-k{k}-{thought}", step=4)
        good = not g.format_error and len(g.commands) == k and all(c in adm for c in g.commands) and (g.thought is None) != thought
        ok &= good
        print(f"[K={k} thought={thought}] {'通过' if good else '未通过'}｜{g.commands}｜thought={g.thought!r}")
    samples = Generator(llm, k=1).sample(demo_messages("M1"), task_id="gen-smoke-sc", step=4)
    seeds = [s.calls[0]["seed"] for s in samples]
    good = len(set(seeds)) == 3 and all(not s.format_error for s in samples)
    ok &= good
    print(f"[SC×3] {'通过' if good else '未通过'}｜{[s.first_command for s in samples]}｜温度 {[s.temperature for s in samples]}")
    task = "put a clean mug in diningtable."
    s = Summarizer(llm).update(None, task=task, plan=make_plan_line(task), step=3, command=DEMO_LAST.command,
                               feedback=DEMO_LAST.feedback, budget_tokens=550, task_id="gen-smoke-summary")
    good = not s.failed and "cabinet 1" in s.text
    ok &= good
    print(f"[摘要] {'通过' if good else '未通过'}｜输出 {s.calls[0]['output_tokens']} token\n{s.text}")
    print(f"实际费用约 {llm.stats()['total']['cost_yuan']:.4f} 元")
    print("全部通过" if ok else "有未通过的项")
    return 0 if ok else 1


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="generator 冒烟测试")
    ap.add_argument("--call", action="store_true", help="真实调用 API")
    if not ap.parse_args().call:
        print("加 --call 运行真实 API 冒烟测试")
        raise SystemExit(0)
    raise SystemExit(_smoke())
