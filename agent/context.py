"""上下文构造器（负责人：B，任务 B05）。

对应方案 v7 第 3.4 节：每步提示词按 ①–⑤ 拼接，其中只有第③部分（记忆 / 上下文）随实验组变化、受 token 预算约束；
token 用同系列 Qwen3.5 开源模型的分词器在本地计数，实际费用以 API 返回的 usage 为准。

各组的第③部分与超出预算时的处理（3.4 的表）：

    组            第③部分                                        超出预算时
    M1            最近 3 轮（thought、命令、反馈）                 按整轮丢弃最早的轮次（不加标记）
    M2            从最近一轮往前，能完整放下的所有轮次（宽档＝完整历史） 丢弃最早的整轮，插入 "[N earlier steps omitted]"
    M3            英文摘要（由 generator.Summarizer 维护）          截断尾部并计数
    M4、M5        结构化记忆 JSON                                 按优先级截断（C 的渲染器负责）
    M4-NL、M5-NL  同一份记忆用固定模板渲染成英文句子               同上（C 的渲染器负责）

\"上一步\"始终只在第④部分出现，第③部分只放上一步之前的内容（组内已确定的方案甲）。
M1、M2 在宽档下生成的提示词与 prompts.build_messages 逐字相同（当前共用提示词版本 p3）。

用法::

    from agent.context import ContextBuilder

    ctx = ContextBuilder(group="M2", budget_tokens=1400)        # None = 宽档
    c = ctx.build(task=task, room=room, plan=plan,
                  rounds=history[:-1], last=history[-1] if history else None,
                  admissible=admissible, step=step)
    res = generator.generate(c.messages, task_id=..., step=step)
    row.update(c.to_log())                                      # 第③部分 token 数、是否截断、截掉几轮

    # M3：每步把 Summarizer 的结果传进来
    c = ContextBuilder(group="M3", budget_tokens=550).build(..., summary=summary_text)

    # M4 / M5：显式注入 C 已交付的渲染器；生产入口通过 render_checked 注入后端
    from agent.memory_render import render_memory
    c = ContextBuilder(group="M4", budget_tokens=900, memory_renderer=render_memory).build(..., memory=mem)

命令行::

    python -m agent.context                 # 下载 / 校验分词器，打印示例提示词各部分的 token 数
"""

from __future__ import annotations

import hashlib
import json
import os
import statistics
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol, Sequence

from agent.prompts import (
    PROMPT_VERSION,
    Round,
    assemble_user_message,
    render_history,
    render_round,
    system_prompt,
)

# ---------------------------------------------------------------------------
# 本地分词器（锁定版本）
# ---------------------------------------------------------------------------

TOKENIZER_REPO = "Qwen/Qwen3.5-9B"
TOKENIZER_REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"  # 2026-11-23 锁定的 Hugging Face 提交
TOKENIZER_FILE = "tokenizer.json"
TOKENIZER_SHA256 = "5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42"
# 一条 system＋一条 user 消息时，API 的 prompt_tokens 比两段正文的本地 token 数多出的固定开销（聊天模板）。
# 实测：示例提示词本地 902 / 907，API 921 / 926。
CHAT_OVERHEAD_TOKENS = 19


class TokenizerError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tokenizer_path() -> Path:
    """返回 tokenizer.json 的本地路径；没有就从 Hugging Face 下载锁定版本。

    - 环境变量 QWEN_TOKENIZER_PATH：直接用这个文件（例如组员共享的文件，网络不通时用）
    - 下载慢可以设 HF_ENDPOINT=https://hf-mirror.com
    """
    env = os.environ.get("QWEN_TOKENIZER_PATH")
    if env:
        p = Path(env).expanduser()
        if not p.is_file():
            raise TokenizerError(f"QWEN_TOKENIZER_PATH 指向的文件不存在：{p}")
        return p
    try:
        from huggingface_hub import hf_hub_download
    except ImportError as e:  # pragma: no cover
        raise TokenizerError("缺少 huggingface_hub：uv pip install huggingface_hub") from e
    try:
        return Path(hf_hub_download(TOKENIZER_REPO, TOKENIZER_FILE, revision=TOKENIZER_REVISION))
    except Exception as e:  # noqa: BLE001
        raise TokenizerError(
            f"下载分词器失败：{e}。可以设 HF_ENDPOINT=https://hf-mirror.com 后重试，"
            "或向组员要 tokenizer.json 并设 QWEN_TOKENIZER_PATH"
        ) from e


class TokenCounter:
    """Qwen3.5 分词器计数。线程安全；同一段文本的计数会缓存。"""

    def __init__(self, path: Optional[str | Path] = None, *, verify: bool = True):
        try:
            from tokenizers import Tokenizer
        except ImportError as e:  # pragma: no cover
            raise TokenizerError("缺少 tokenizers：uv pip install tokenizers") from e
        p = Path(path) if path else tokenizer_path()
        self.path = p
        self.sha256 = _sha256(p)
        if verify and self.sha256 != TOKENIZER_SHA256:
            raise TokenizerError(
                f"tokenizer.json 的 sha256 不对：{self.sha256[:16]}…，应为 {TOKENIZER_SHA256[:16]}…。"
                "全组必须用同一个分词器，否则预算截断的位置会不同"
            )
        self._tok = Tokenizer.from_file(str(p))
        self._cache: dict[str, int] = {}
        self._lock = threading.Lock()

    def encode(self, text: str) -> list[int]:
        return self._tok.encode(text, add_special_tokens=False).ids

    def decode(self, ids: Sequence[int]) -> str:
        return self._tok.decode(list(ids))

    def count(self, text: str) -> int:
        with self._lock:
            n = self._cache.get(text)
        if n is None:
            n = len(self.encode(text))
            with self._lock:
                if len(self._cache) > 20000:
                    self._cache.clear()
                self._cache[text] = n
        return n

    __call__ = count

    def count_messages(self, messages: Sequence[dict]) -> int:
        """估计 API 的 prompt_tokens：各条正文 token 数＋聊天模板开销。可作为 LLMClient(token_counter=...)。"""
        return sum(self.count(str(m.get("content") or "")) for m in messages) + CHAT_OVERHEAD_TOKENS

    def info(self) -> dict:
        return {"repo": TOKENIZER_REPO, "revision": TOKENIZER_REVISION, "sha256": self.sha256}


_default_counter: Optional[TokenCounter] = None
_default_lock = threading.Lock()


def get_counter() -> TokenCounter:
    """进程内共用的分词器（第一次调用时加载）。"""
    global _default_counter
    with _default_lock:
        if _default_counter is None:
            _default_counter = TokenCounter()
        return _default_counter


# ---------------------------------------------------------------------------
# 预算档位（3.4）
# ---------------------------------------------------------------------------

SUMMARY_WIDE_LIMIT = 2048  # 宽档 M3 摘要上限（3.5：输出上限＝该档摘要上限＋256，宽档 2,304）


def summary_budget(budget_tokens: Optional[int]) -> int:
    """传给 Summarizer.update 的 budget_tokens：中、紧档用档位预算，宽档用 2048。"""
    return SUMMARY_WIDE_LIMIT if budget_tokens is None else int(budget_tokens)


def compute_budget_tiers(
    m2_wide_part3_tokens: Sequence[int],
    m5_memory_tokens_from_step10: Sequence[int],
    *,
    m2_episodes: Optional[int] = None,
    m5_episodes: Optional[int] = None,
) -> dict:
    """闸门第一段之后算中、紧两档（3.4）。

    中＝M2（宽档）每步第③部分 token 数的中位数，取整到 100；
    紧＝M5 记忆在第 10 步及以后各步序列化长度（token）中位数的一半。
    两档一次定下，之后不再根据任何组的成功率调整。返回值里附上参与计算的步数（和局数），写进闸门报告。
    """
    if not m2_wide_part3_tokens or not m5_memory_tokens_from_step10:
        raise ValueError("两组数据都不能为空")
    m2_med = statistics.median(m2_wide_part3_tokens)
    m5_med = statistics.median(m5_memory_tokens_from_step10)
    mid = max(100, int(round(m2_med / 100.0)) * 100)
    tight = max(1, int(round(m5_med / 2)))
    out = {
        "mid": mid,
        "tight": tight,
        "m2_median": m2_med,
        "m5_median": m5_med,
        "m2_steps": len(m2_wide_part3_tokens),
        "m5_steps": len(m5_memory_tokens_from_step10),
        "m2_episodes": m2_episodes,
        "m5_episodes": m5_episodes,
    }
    if tight >= mid:
        out["warning"] = "紧档不小于中档，请在冻结会上讨论"
    return out


# ---------------------------------------------------------------------------
# 组与第③部分
# ---------------------------------------------------------------------------

PART3_LABEL = {
    "recent": "History",
    "history": "History",
    "summary": "Summary",
    "memory": "Memory (JSON)",
    "memory_nl": "Memory",
}
_BASE_KIND = {"M1": "recent", "M2": "history", "M3": "summary", "M4": "memory", "M5": "memory"}
EMPTY_PART3 = "(none)"
M1_ROUNDS = 3


def part3_kind(group: str) -> str:
    """组名 → 第③部分的种类。M4-V、M4-SC、M4-K3、M5-V、消融变体等按前缀归类；以 -NL 结尾的是模板句。"""
    if group in _BASE_KIND:
        return _BASE_KIND[group]
    base = group.split("-")[0]
    if base not in _BASE_KIND:
        raise ValueError(f"未知的组：{group!r}")
    if group.upper().endswith("-NL"):
        if base not in ("M4", "M5"):
            raise ValueError(f"只有 M4、M5 有 NL 版本：{group!r}")
        return "memory_nl"
    return _BASE_KIND[base]


# ---------------------------------------------------------------------------
# 记忆渲染接口（C 实现）
# ---------------------------------------------------------------------------


@dataclass
class RenderedMemory:
    text: str
    truncated: bool = False
    info: dict = field(default_factory=dict)  # 例如截掉了哪些条目，C 自定


class MemoryRenderer(Protocol):
    def __call__(self, memory: Any, budget_tokens: Optional[int], fmt: str, count: Callable[[str], int]) -> RenderedMemory:
        """fmt 为 \"json\" 或 \"nl\"；budget_tokens 为 None 表示宽档。

        必须保证 count(text) ≤ budget_tokens；超出时按 3.4 的优先级截断：
        手持物 → 当前子目标及相关物体 → 失败记录 → 最近的搜索记录 → 其余物体。
        """
        ...


class MemoryRendererMissing(NotImplementedError):
    pass


def placeholder_memory_renderer(memory: Any, budget_tokens: Optional[int], fmt: str, count: Callable[[str], int]) -> RenderedMemory:
    """保留旧调用兼容的占位实现；生产记忆组须显式注入 C 的渲染器。"""
    if fmt != "json":
        raise MemoryRendererMissing("NL 渲染需要显式传入 C 的 render_memory")
    text = json.dumps(memory, ensure_ascii=False)
    if budget_tokens is not None and count(text) > budget_tokens:
        raise MemoryRendererMissing("记忆超出预算，按优先级截断需要显式传入 C 的 render_memory")
    return RenderedMemory(text, False, {"renderer": "placeholder"})


# ---------------------------------------------------------------------------
# 结果
# ---------------------------------------------------------------------------


@dataclass
class ContextResult:
    messages: list[dict]
    group: str
    kind: str
    budget_tokens: Optional[int]
    part3_text: str
    part3_tokens: int
    truncated: bool
    rounds_total: Optional[int] = None  # 只对 M1、M2
    rounds_kept: Optional[int] = None
    rounds_omitted: Optional[int] = None
    summary_tokens_raw: Optional[int] = None  # 只对 M3：截断前的摘要 token 数
    memory_info: Optional[dict] = None  # 只对 M4、M5
    prompt_tokens_est: int = 0  # 按本地分词器估计的 API prompt_tokens

    def to_log(self) -> dict:
        """写进每步日志的\"上下文\"字段（方案 4.4）。"""
        d = {
            "context_kind": self.kind,
            "budget_tokens": self.budget_tokens,
            "part3_tokens": self.part3_tokens,
            "context_truncated": self.truncated,
            "prompt_tokens_est": self.prompt_tokens_est,
            "prompt_version": PROMPT_VERSION,
        }
        if self.rounds_total is not None:
            d.update(history_rounds_total=self.rounds_total, history_rounds_in_prompt=self.rounds_kept,
                     history_rounds_omitted=self.rounds_omitted)
        if self.summary_tokens_raw is not None:
            d.update(summary_tokens_raw=self.summary_tokens_raw)
        if self.memory_info is not None:
            d.update(memory_render=self.memory_info)
        return d


# ---------------------------------------------------------------------------
# 构造器
# ---------------------------------------------------------------------------

_UNSET = object()


class ContextBuilder:
    def __init__(
        self,
        group: str,
        budget_tokens: Optional[int] = None,
        *,
        k: int = 1,
        thought: bool = True,
        counter: Optional[Callable[[str], int]] = None,
        memory_renderer: Optional[MemoryRenderer] = None,
    ):
        if budget_tokens is not None and budget_tokens <= 0:
            raise ValueError("budget_tokens 必须为正数；宽档传 None")
        self.group = group
        self.kind = part3_kind(group)
        self.budget = budget_tokens
        self.k, self.thought = k, thought
        self._counter = counter
        self.memory_renderer = memory_renderer or placeholder_memory_renderer
        self._system = system_prompt(k, thought)

    @property
    def count(self) -> Callable[[str], int]:
        if self._counter is None:
            self._counter = get_counter()
        return self._counter

    # ---------------- 公共接口 ----------------

    def build(
        self,
        *,
        task: str,
        room: str,
        plan: str,
        rounds: Sequence[Round] = (),
        last: Optional[Round],
        admissible: Sequence[str],
        step: int,
        summary: Any = _UNSET,
        memory: Any = _UNSET,
    ) -> ContextResult:
        """rounds 是上一步之前的轮次（M1、M2 用）；summary 只给 M3；memory 只给 M4、M5 系列。"""
        res = self._part3(rounds, summary, memory)
        user = assemble_user_message(
            task=task, room=room, plan=plan, part3_label=PART3_LABEL[self.kind], part3_body=res.part3_text,
            last=last, admissible=admissible, step=step,
        )
        res.messages = [{"role": "system", "content": self._system}, {"role": "user", "content": user}]
        res.prompt_tokens_est = self.count(self._system) + self.count(user) + CHAT_OVERHEAD_TOKENS
        return res

    # ---------------- 第③部分 ----------------

    def _result(self, text: str, truncated: bool, **kw: Any) -> ContextResult:
        return ContextResult([], self.group, self.kind, self.budget, text, self.count(text), truncated, **kw)

    def _part3(self, rounds: Sequence[Round], summary: Any, memory: Any) -> ContextResult:
        if self.kind in ("recent", "history"):
            if summary is not _UNSET or memory is not _UNSET:
                raise ValueError(f"{self.group} 不使用 summary / memory")
            return self._rounds(list(rounds))
        if self.kind == "summary":
            if summary is _UNSET:
                raise ValueError("M3 必须传 summary（第一步传空字符串）")
            return self._summary(summary)
        if memory is _UNSET:
            raise ValueError(f"{self.group} 必须传 memory")
        return self._memory(memory)

    def _rounds(self, rounds: list[Round]) -> ContextResult:
        n = len(rounds)
        if self.kind == "recent":
            kept = rounds[-M1_ROUNDS:]
            render = lambda ks: "\n\n".join(render_round(r) for r in ks) if ks else EMPTY_PART3  # noqa: E731
            text = render(kept)
            while self.budget is not None and kept and self.count(text) > self.budget:
                kept = kept[1:]  # 按整轮丢弃最早的轮次
                text = render(kept)
            n_kept = len(kept)
            # M1 只看最近 3 轮是组的定义，不算\"截断\"；只有因预算丢弃轮次时才算
            truncated = n_kept < min(n, M1_ROUNDS)
        else:
            n_kept = n
            text = render_history(rounds, "M2", None)
            if self.budget is not None and self.count(text) > self.budget:
                n_kept = self._fit_history(rounds)
                text = render_history(rounds, "M2", n_kept)
            truncated = n_kept < n
        if self.budget is not None and self.count(text) > self.budget:
            raise ValueError(f"预算 {self.budget} 太小，连省略标记都放不下")
        return self._result(text, truncated, rounds_total=n, rounds_kept=n_kept, rounds_omitted=n - n_kept)

    def _fit_history(self, rounds: list[Round]) -> int:
        """M2：从最近一轮往前，能完整放下的最多轮数（含省略标记）。"""
        per = [self.count(render_round(r)) for r in rounds]
        kept, total = 0, 0
        for c in reversed(per):  # 先按各轮 token 之和估计
            if total + c > self.budget:
                break
            total += c
            kept += 1
        fits = lambda m: self.count(render_history(rounds, "M2", m)) <= self.budget  # noqa: E731
        while kept > 0 and not fits(kept):  # 拼接后（含标记和分隔）再精确校正
            kept -= 1
        while kept < len(rounds) and fits(kept + 1):
            kept += 1
        return kept

    def _summary(self, summary: Optional[str]) -> ContextResult:
        text = (summary or "").strip() or EMPTY_PART3
        raw = self.count(text)
        truncated = False
        if self.budget is not None and raw > self.budget:
            text = self._cut_tail(text, self.budget)
            truncated = True
        return self._result(text, truncated, summary_tokens_raw=raw)

    def _cut_tail(self, text: str, budget: int) -> str:
        counter = self.count
        if isinstance(counter, TokenCounter):
            ids = counter.encode(text)
            n = budget
            cut = counter.decode(ids[:n]).rstrip()
            while n > 0 and counter.count(cut) > budget:  # 解码后重新分词可能多出 1–2 个 token
                n -= 1
                cut = counter.decode(ids[:n]).rstrip()
            return cut
        # 测试用的简易计数器：按词截断
        words = text.split(" ")
        while words and counter(" ".join(words)) > budget:
            words.pop()
        return " ".join(words)

    def _memory(self, memory: Any) -> ContextResult:
        fmt = "nl" if self.kind == "memory_nl" else "json"
        if memory is None:
            if self.budget is not None and self.count(EMPTY_PART3) > self.budget:
                raise ValueError(f"预算 {self.budget} 太小，连空记忆标记都放不下")
            return self._result(EMPTY_PART3, False, memory_info={"empty": True})
        r = self.memory_renderer(memory, self.budget, fmt, self.count)
        text = r.text.strip() or EMPTY_PART3
        if self.budget is not None and self.count(text) > self.budget:
            raise ValueError(f"记忆渲染器返回的文本超出预算 {self.budget}（{self.count(text)} token），这是渲染器的 bug")
        return self._result(text, r.truncated, memory_info=dict(r.info))


# ---------------------------------------------------------------------------
# 命令行：python -m agent.context
# ---------------------------------------------------------------------------


def _main() -> int:
    from agent.prompts import DEMO_ADMISSIBLE, DEMO_LAST, DEMO_OBS, DEMO_ROUNDS, make_plan_line, split_initial_observation

    c = get_counter()
    print(f"分词器 {TOKENIZER_REPO}@{TOKENIZER_REVISION[:10]}｜sha256 {c.sha256[:16]}…（已校验）｜{c.path}")
    room, task = split_initial_observation(DEMO_OBS)
    kw = dict(task=task, room=room, plan=make_plan_line(task), rounds=DEMO_ROUNDS, last=DEMO_LAST,
              admissible=DEMO_ADMISSIBLE, step=4)
    for group, budget in (("M1", None), ("M2", None), ("M2", 60)):
        r = ContextBuilder(group, budget).build(**kw)
        print(f"[{group} 预算 {budget or '宽'}] 第③部分 {r.part3_tokens} token｜截断 {r.truncated}｜"
              f"保留 {r.rounds_kept}/{r.rounds_total} 轮｜整条提示约 {r.prompt_tokens_est} token")
    r = ContextBuilder("M3", 20).build(**{k: v for k, v in kw.items() if k != "rounds"},
                                       summary="Searched countertop 1 (bread 1, knife 1) and cabinet 1 (empty). "
                                               "No mug found yet. Plan: find a mug (in progress).")
    print(f"[M3 预算 20] 摘要 {r.summary_tokens_raw} → {r.part3_tokens} token｜截断 {r.truncated}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
