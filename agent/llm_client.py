"""百炼 API 客户端（负责人：B）。

对应方案 v7：3.5（解码参数、seed、缓存）、4.4（日志字段）、5.7（异常处理与暂停规则）、6.4（API 使用规范）。

用法（其他模块只需要这一个入口）::

    from agent.llm_client import LLMClient

    llm = LLMClient()                                   # 从环境变量 / .env 读取 Key
    res = llm.chat(messages, purpose="generate",
                   task_id="pick_and_place-xxx", repeat_id=0, step=3)
    res.content        # 模型原始回复（字符串）
    res.parsed         # JSON 模式下解析好的对象；解析失败为 None
    res.parse_error    # 解析失败的原因；成功为 None
    res.truncated      # finish_reason == "length"
    res.log            # 写入每步日志的 LLM 调用字段（4.4）

attempts 记录当前逻辑调用的传输尝试次数；http_429_count 记录其中 HTTP 429 的次数。
两项在缓存命中时均为 0，已知异常通过异常日志提供这两个字段。

调用用途 purpose 与默认参数（3.5 的表）：

    generate / regenerate / repair   JSON 模式，max_completion_tokens=1024
    memory_update                    JSON 模式，max_completion_tokens=1024
    summary                          纯文本，max_completion_tokens 必须由调用方传入（该档摘要上限＋256）
    consistency                      纯文本，256（A 的每日一致性检查，调用时传 use_cache=False）

所有调用都显式传入：enable_thinking=false、temperature=0（可覆盖，M4-SC 第 2、3 个样本传 0.7）、
top_p=0.8、presence_penalty=0、seed（按 3.5 的规则计算）。

异常（runner 按类别处理，5.7）::

    AccountError        欠费、Key 无效、模型不可用      → 立即暂停运行器
    InfraFailure        429 / 5xx / 超时，重试 5 次仍失败 → 记为基础设施失败，事后补跑（同一 seed）
    RequestError        请求参数错误                    → 按 bug 处理：暂停、修复后补跑
    ContentFilterError  内容审核拦截，已重试 1 次仍失败  → 该任务在所有组中一并剔除
    ThinkingDetected    返回了思考内容                  → 暂停全部运行
    ModelMismatch       返回的模型名不是请求的快照      → 暂停全部运行

只有 HTTP 200 且回复无法解析时才是 Agent 的格式错误：不抛异常，看 res.parse_error。

环境变量（可以写在仓库根目录的 .env 里，.env 不提交）::

    DASHSCOPE_API_KEY    必填
    DASHSCOPE_BASE_URL   选填，默认为本项目业务空间的北京地域地址
    LLM_MODEL            选填，默认快照 qwen3.5-flash-2026-02-23
    LLM_KEY_ALIAS        选填，Key 的别名（如 B-dev），写进日志，不写 Key 本身
    LLM_REGION           选填，默认 cn-beijing
    LLM_CACHE_DIR        选填，默认 cache/llm
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

try:  # .env 是可选的；装了 python-dotenv 才会自动读取
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

import openai
from openai import OpenAI

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

SNAPSHOT_MODEL = "qwen3.5-flash-2026-02-23"  # 正式实验、闸门、调参、冒烟一律用快照
DEV_MODEL = "qwen3.5-flash"  # 冻结后个人开发调试用（自动更新版本）
DEFAULT_BASE_URL = "https://ws-39icbt326xynjhbs.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
DEFAULT_REGION = "cn-beijing"

# 北京地域标价，元 / 百万 token（6.3）。快照不支持上下文缓存，输入全部按原价计。
PRICE_INPUT_PER_M = 0.2
PRICE_OUTPUT_PER_M = 2.0

# 令牌桶默认值（6.4）：每秒不超过 8 次请求、1.4 万 token。
# 注意：令牌桶只在同一进程内共享。如果 runner 用多进程，每个进程的速率要除以进程数。
DEFAULT_RPS = 8.0
DEFAULT_TPS = 14_000.0

MAX_ATTEMPTS = 5  # 暂时性错误最多尝试 5 次（5.7）
BACKOFF_BASE_S = 2.0
BACKOFF_CAP_S = 60.0
REQUEST_TIMEOUT_S = 120.0

SEED_MOD = 2**31  # 百炼 seed 取值范围 [0, 2^31 - 1]


@dataclass(frozen=True)
class PurposeDefaults:
    json_mode: bool
    max_completion_tokens: Optional[int]  # None 表示必须由调用方传入


PURPOSES: dict[str, PurposeDefaults] = {
    "generate": PurposeDefaults(json_mode=True, max_completion_tokens=1024),
    "regenerate": PurposeDefaults(json_mode=True, max_completion_tokens=1024),
    "repair": PurposeDefaults(json_mode=True, max_completion_tokens=1024),
    "memory_update": PurposeDefaults(json_mode=True, max_completion_tokens=1024),
    "summary": PurposeDefaults(json_mode=False, max_completion_tokens=None),
    "consistency": PurposeDefaults(json_mode=False, max_completion_tokens=256),
}

# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class LLMError(Exception):
    """所有 llm_client 异常的基类。log 里是这次调用已知的字段，runner 可以直接写进日志。"""

    category = "unknown"

    def __init__(self, message: str, log: Optional[dict] = None):
        super().__init__(message)
        self.log = log or {}


class AccountError(LLMError):
    category = "account"


class InfraFailure(LLMError):
    category = "infra"


class RequestError(LLMError):
    category = "request"


class ContentFilterError(LLMError):
    category = "content_filter"


class ThinkingDetected(LLMError):
    category = "thinking"


class ModelMismatch(LLMError):
    category = "model_mismatch"


_CATEGORY_TO_EXC = {
    "account": AccountError,
    "request": RequestError,
    "content_filter": ContentFilterError,
}

# ---------------------------------------------------------------------------
# seed、哈希与缓存键
# ---------------------------------------------------------------------------


def make_seed(task_id: str, repeat_id: int, step: int, purpose: str, sample_idx: int = 0, retry_idx: int = 0) -> int:
    """seed = int(sha256(task_id|repeat_id|step|用途|sample_idx|retry_idx) 的前 8 字节) mod 2^31（3.5）。

    与配置、启动时间和机器都无关：断点续跑时同一次调用得到同一个 seed；
    提示词相同的步可以跨配置共用 seed（M4-SC 的第 1 个样本与 M4 相同）。
    """
    s = f"{task_id}|{repeat_id}|{step}|{purpose}|{sample_idx}|{retry_idx}"
    return int.from_bytes(hashlib.sha256(s.encode("utf-8")).digest()[:8], "big") % SEED_MOD


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def prompt_hash(messages: list[dict]) -> str:
    return hashlib.sha256(_canonical(messages).encode("utf-8")).hexdigest()[:16]


def cache_key(model: str, messages: list[dict], params: dict, seed: int) -> str:
    """缓存键 = 哈希（快照名，完整 messages，全部解码参数，seed）（3.5）。"""
    payload = {"model": model, "messages": messages, "params": params, "seed": seed}
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def rough_token_count(messages: list[dict]) -> int:
    """粗略估计输入 token 数，只用于令牌桶预扣；调用后按实际 usage 多退少补。

    context.py 有本地分词器后，可以通过 LLMClient(token_counter=...) 换成精确计数。
    """
    n = 0
    for m in messages:
        text = m.get("content") or ""
        if not isinstance(text, str):
            text = _canonical(text)
        ascii_chars = sum(1 for ch in text if ord(ch) < 128)
        n += ascii_chars // 4 + (len(text) - ascii_chars) + 4
    return n


def cost_yuan(input_tokens: int, output_tokens: int) -> float:
    return input_tokens / 1e6 * PRICE_INPUT_PER_M + output_tokens / 1e6 * PRICE_OUTPUT_PER_M


# ---------------------------------------------------------------------------
# 令牌桶
# ---------------------------------------------------------------------------


class RateLimiter:
    """两个令牌桶：请求数 / 秒、token 数 / 秒。线程安全。"""

    def __init__(self, rps: float = DEFAULT_RPS, tps: float = DEFAULT_TPS, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.rps, self.tps = float(rps), float(tps)
        self._req = self.rps  # 当前可用量，容量 = 1 秒的量
        self._tok = self.tps
        self._clock, self._sleep = clock, sleep
        self._last = clock()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = self._clock()
        dt = now - self._last
        self._last = now
        self._req = min(self.rps, self._req + dt * self.rps)
        self._tok = min(self.tps, self._tok + dt * self.tps)

    def acquire(self, tokens: int) -> None:
        tokens = min(max(int(tokens), 0), int(self.tps))  # 单次超过容量时按容量算，避免永远等不到
        while True:
            with self._lock:
                self._refill()
                if self._req >= 1 and self._tok >= tokens:
                    self._req -= 1
                    self._tok -= tokens
                    return
                wait = max((1 - self._req) / self.rps, (tokens - self._tok) / self.tps, 0.001)
            self._sleep(wait)

    def adjust(self, delta_tokens: int) -> None:
        """按实际用量多退少补：delta > 0 表示还要多扣，< 0 表示退回。允许暂时为负。"""
        with self._lock:
            self._tok = min(self.tps, self._tok - delta_tokens)


# ---------------------------------------------------------------------------
# 错误分类
# ---------------------------------------------------------------------------


def _error_code(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    body = getattr(exc, "body", None)
    if not code and isinstance(body, dict):
        code = body.get("code")
        inner = body.get("error")
        if not code and isinstance(inner, dict):
            code = inner.get("code")
    return str(code or "")


def classify_error(exc: Exception) -> str:
    """把 API 异常分成 5.7 的四类：account / transient / request / content_filter。"""
    timeout_types = tuple(t for t in (getattr(openai, "APITimeoutError", None), getattr(openai, "APIConnectionError", None)) if t)
    if timeout_types and isinstance(exc, timeout_types):
        return "transient"
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return "transient"

    status = getattr(exc, "status_code", None)
    if status is None:
        return "request"  # 不是 HTTP 错误，多半是代码 bug
    code = _error_code(exc).lower()
    msg = str(exc).lower()

    if "arrearage" in code or "arrearage" in msg or "insufficient_quota" in code:
        return "account"
    if "data_inspection" in code or "datainspection" in code or "data_inspection" in msg:
        return "content_filter"
    if status in (401, 403, 404):
        return "account"
    if status == 429 or status >= 500 or status == 408:
        return "transient"
    return "request"


# ---------------------------------------------------------------------------
# 结果
# ---------------------------------------------------------------------------


@dataclass
class LLMResult:
    content: str
    finish_reason: str
    parsed: Any = None
    parse_error: Optional[str] = None
    log: dict = field(default_factory=dict)

    @property
    def truncated(self) -> bool:
        return self.finish_reason == "length"

    @property
    def cached(self) -> bool:
        return bool(self.log.get("cached"))


def _parse_json(content: str) -> tuple[Any, Optional[str]]:
    try:
        return json.loads(content.strip()), None
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


class LLMClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        key_alias: Optional[str] = None,
        region: Optional[str] = None,
        cache_dir: Optional[str | Path] = None,
        rps: float = DEFAULT_RPS,
        tps: float = DEFAULT_TPS,
        token_counter: Callable[[list[dict]], int] = rough_token_count,
        output_reserve: int = 256,
        client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.model = model or os.environ.get("LLM_MODEL") or SNAPSHOT_MODEL
        self.base_url = base_url or os.environ.get("DASHSCOPE_BASE_URL") or DEFAULT_BASE_URL
        self.key_alias = key_alias or os.environ.get("LLM_KEY_ALIAS") or "unknown"
        self.region = region or os.environ.get("LLM_REGION") or DEFAULT_REGION
        self.cache_dir = Path(cache_dir or os.environ.get("LLM_CACHE_DIR") or "cache/llm")
        self.token_counter = token_counter
        self.output_reserve = output_reserve
        self.limiter = RateLimiter(rps, tps, sleep=sleep)
        self._sleep = sleep
        # 只有请求的是带日期的快照名时才严格核对返回的模型名
        self.strict_model = self.model != DEV_MODEL

        if client is not None:
            self.client = client
        else:
            key = api_key or os.environ.get("DASHSCOPE_API_KEY")
            if not key:
                raise AccountError("没有找到 DASHSCOPE_API_KEY：请设置环境变量，或写进仓库根目录的 .env")
            # max_retries=0：重试由本模块按 5.7 统一处理，不让 SDK 自己重试
            self.client = OpenAI(api_key=key, base_url=self.base_url, max_retries=0, timeout=REQUEST_TIMEOUT_S)

        self._stats_lock = threading.Lock()
        self._stats: dict[str, dict[str, float]] = {}

    # ---------------- 公共接口 ----------------

    def chat(
        self,
        messages: list[dict],
        *,
        purpose: str,
        task_id: str,
        repeat_id: int = 0,
        step: int = 0,
        sample_idx: int = 0,
        retry_idx: int = 0,
        temperature: Optional[float] = None,
        max_completion_tokens: Optional[int] = None,
        json_mode: Optional[bool] = None,
        use_cache: bool = True,
    ) -> LLMResult:
        if purpose not in PURPOSES:
            raise ValueError(f"未知的调用用途 {purpose!r}，可选：{sorted(PURPOSES)}")
        d = PURPOSES[purpose]
        json_mode = d.json_mode if json_mode is None else json_mode
        max_out = max_completion_tokens if max_completion_tokens is not None else d.max_completion_tokens
        if max_out is None:
            raise ValueError(f"{purpose} 调用必须显式传入 max_completion_tokens（摘要为该档摘要上限＋256）")
        if json_mode and not any("json" in str(m.get("content", "")).lower() for m in messages):
            # 百炼要求 JSON 模式的提示里出现 json 字样，否则直接报错
            raise ValueError("JSON 模式的提示词里必须出现 'JSON' 字样")

        params = {
            "temperature": 0.0 if temperature is None else float(temperature),
            "top_p": 0.8,
            "presence_penalty": 0.0,  # 覆盖百炼对 Qwen3.5 非思考模式的默认值 1.5
            "max_completion_tokens": int(max_out),
            "response_format": "json_object" if json_mode else "text",
            "enable_thinking": False,
        }
        seed = make_seed(task_id, repeat_id, step, purpose, sample_idx, retry_idx)
        key = cache_key(self.model, messages, params, seed)

        log: dict[str, Any] = {
            "purpose": purpose,
            "task_id": task_id,
            "repeat_id": repeat_id,
            "step": step,
            "sample_idx": sample_idx,
            "retry_idx": retry_idx,
            "prompt_hash": prompt_hash(messages),
            "seed": seed,
            "params": params,
            "model_requested": self.model,
            "key_alias": self.key_alias,
            "region": self.region,
            "cache_key": key,
        }

        if use_cache:
            hit = self._cache_read(key)
            if hit is not None:
                return self._finish(hit, log, json_mode, cached=True, latency=0.0, attempts=0, http_429_count=0)

        record, latency, attempts, http_429_count = self._call_api(messages, params, seed, log)
        if use_cache:
            self._cache_write(key, record)
        return self._finish(record, log, json_mode, cached=False, latency=latency,
                            attempts=attempts, http_429_count=http_429_count)

    def stats(self) -> dict:
        """按调用用途汇总的调用数、缓存命中、token 和费用（E 的费用汇总可以直接读这里）。"""
        with self._stats_lock:
            per = {k: dict(v) for k, v in self._stats.items()}
        total: dict[str, float] = {}
        for v in per.values():
            for k, x in v.items():
                total[k] = total.get(k, 0) + x
        return {"by_purpose": per, "total": total}

    def run_metadata(self) -> dict:
        """写进每次运行元数据的 API 相关字段（4.4）。"""
        return {
            "model": self.model,
            "base_url": self.base_url,
            "region": self.region,
            "key_alias": self.key_alias,
            "decode_defaults": {"temperature": 0.0, "top_p": 0.8, "presence_penalty": 0.0, "enable_thinking": False},
            "purpose_defaults": {k: asdict(v) for k, v in PURPOSES.items()},
            "rate_limit": {"rps": self.limiter.rps, "tps": self.limiter.tps},
            "openai_sdk": getattr(openai, "__version__", "unknown"),
            "python": sys.version.split()[0],
        }

    # ---------------- 内部实现 ----------------

    def _call_api(self, messages: list[dict], params: dict, seed: int, log: dict) -> tuple[dict, float, int, int]:
        kwargs = dict(
            model=self.model,
            messages=messages,
            temperature=params["temperature"],
            top_p=params["top_p"],
            presence_penalty=params["presence_penalty"],
            max_completion_tokens=params["max_completion_tokens"],
            seed=seed,
            extra_body={"enable_thinking": False},
        )
        if params["response_format"] == "json_object":
            kwargs["response_format"] = {"type": "json_object"}

        est = self.token_counter(messages) + min(self.output_reserve, params["max_completion_tokens"])
        attempts = 0
        http_429_count = 0
        content_retry_used = False
        while True:
            attempts += 1
            self.limiter.acquire(est)
            t0 = time.monotonic()
            try:
                resp = self.client.chat.completions.create(**kwargs)
                latency = time.monotonic() - t0
                break
            except Exception as e:  # noqa: BLE001
                self.limiter.adjust(-est)  # 失败的请求不占 token 额度
                if getattr(e, "status_code", None) == 429:
                    http_429_count += 1
                cat = classify_error(e)
                fail_log = {
                    **log,
                    "attempts": attempts,
                    "http_429_count": http_429_count,
                    "error_category": cat,
                    "error": f"{type(e).__name__}: {e}",
                    "failed": True,
                    "usage_unknown": True,
                    "cached": False,
                }
                if cat == "transient":
                    if attempts >= MAX_ATTEMPTS:
                        raise InfraFailure(f"连续 {attempts} 次暂时性错误：{e}", fail_log) from e
                    delay = min(BACKOFF_BASE_S * 2 ** (attempts - 1), BACKOFF_CAP_S) * random.uniform(0.5, 1.5)
                    self._sleep(delay)
                    continue
                if cat == "content_filter" and not content_retry_used:
                    content_retry_used = True  # 内容审核拦截时重试一次（5.7）
                    continue
                raise _CATEGORY_TO_EXC.get(cat, RequestError)(str(e), fail_log) from e

        choice = resp.choices[0]
        msg = choice.message
        usage = resp.usage
        details = getattr(usage, "completion_tokens_details", None)
        reasoning_tokens = int(getattr(details, "reasoning_tokens", 0) or 0) if details is not None else 0
        reasoning_text = getattr(msg, "reasoning_content", None)
        record = {
            "content": msg.content or "",
            "finish_reason": choice.finish_reason,
            "model_returned": resp.model,
            "request_id": getattr(resp, "id", None),
            "input_tokens": int(usage.prompt_tokens),
            "output_tokens": int(usage.completion_tokens),
            "reasoning_tokens": reasoning_tokens,
            "has_reasoning_content": bool(reasoning_text),
        }
        self.limiter.adjust(record["input_tokens"] + record["output_tokens"] - est)

        rejection_log = {
            **log, **record, "attempts": attempts, "http_429_count": http_429_count,
            "failed": True, "usage_unknown": False, "cached": False,
        }
        # 暂停规则 ①：非思考调用返回了思考内容
        if record["has_reasoning_content"] or reasoning_tokens > 0:
            raise ThinkingDetected("返回了思考内容：请立即暂停全部运行并检查 enable_thinking", rejection_log)
        # 锁定版本：返回的模型名必须是请求的快照
        if self.strict_model and resp.model != self.model:
            raise ModelMismatch(f"请求 {self.model}，返回 {resp.model}", rejection_log)
        return record, latency, attempts, http_429_count

    def _finish(self, record: dict, log: dict, json_mode: bool, *, cached: bool, latency: float,
                attempts: int, http_429_count: int) -> LLMResult:
        nominal = cost_yuan(record["input_tokens"], record["output_tokens"])
        log.update(record)
        log.update(
            {
                "cached": cached,
                "latency_s": round(latency, 3),
                "attempts": attempts,
                "http_429_count": http_429_count,
                # 缓存命中时仍记录原调用的 usage（计入 token 指标），但不计入实际费用（3.5）
                "cost_yuan_nominal": nominal,
                "cost_yuan": 0.0 if cached else nominal,
                "ts": time.time(),
            }
        )
        parsed, err = _parse_json(record["content"]) if json_mode else (None, None)
        self._record_stats(log)
        return LLMResult(content=record["content"], finish_reason=record["finish_reason"], parsed=parsed, parse_error=err, log=log)

    def _record_stats(self, log: dict) -> None:
        with self._stats_lock:
            s = self._stats.setdefault(log["purpose"], {"calls": 0, "api_calls": 0, "cache_hits": 0, "input_tokens": 0, "output_tokens": 0, "cost_yuan": 0.0, "cost_yuan_nominal": 0.0, "truncated": 0})
            s["calls"] += 1
            s["cache_hits" if log["cached"] else "api_calls"] += 1
            s["input_tokens"] += log["input_tokens"]
            s["output_tokens"] += log["output_tokens"]
            s["cost_yuan"] += log["cost_yuan"]
            s["cost_yuan_nominal"] += log["cost_yuan_nominal"]
            s["truncated"] += log["finish_reason"] == "length"

    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / key[:2] / f"{key}.json"

    def _cache_read(self, key: str) -> Optional[dict]:
        p = self._cache_path(key)
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            return None  # 损坏的缓存当作没命中，重新调用后覆盖

    def _cache_write(self, key: str, record: dict) -> None:
        p = self._cache_path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        # 先写临时文件再改名，避免并发或中途终止时留下半个文件
        fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False)
        os.replace(tmp, p)


# ---------------------------------------------------------------------------
# 冒烟测试：python -m agent.llm_client --n 100
# ---------------------------------------------------------------------------


def _smoke(n: int) -> int:
    cache = Path(tempfile.mkdtemp(prefix="llm_smoke_"))
    llm = LLMClient(cache_dir=cache)
    print(f"模型 {llm.model}｜地域 {llm.region}｜Key 别名 {llm.key_alias}")
    fails: list[str] = []

    # 1. 连续 n 次调用：无思考内容、模型名正确、JSON 可解析（B 11/20 的验收标准）
    bad_json = 0
    for i in range(n):
        msgs = [{"role": "user", "content": f'Smoke test {i}. Reply in JSON: {{"n": {i}, "ok": true}}'}]
        try:
            r = llm.chat(msgs, purpose="generate", task_id="smoke", step=i)
        except LLMError as e:
            fails.append(f"第 {i} 次调用：{type(e).__name__}: {e}")
            break
        bad_json += r.parse_error is not None
        print(f"\r  连续调用 {i + 1}/{n}", end="", flush=True)
    print()
    if bad_json:
        fails.append(f"JSON 解析失败 {bad_json} 次")

    # 2. 缓存：同一调用第二次应命中缓存、实际费用为 0
    msgs = [{"role": "user", "content": 'Reply in JSON: {"cache": true}'}]
    a = llm.chat(msgs, purpose="generate", task_id="smoke-cache")
    b = llm.chat(msgs, purpose="generate", task_id="smoke-cache")
    if a.cached or not b.cached or b.log["cost_yuan"] != 0 or b.content != a.content:
        fails.append("缓存行为不对")

    # 3. 不同 sample_idx 的 seed 和缓存键都不同
    c = llm.chat(msgs, purpose="generate", task_id="smoke-cache", sample_idx=1, temperature=0.7)
    if c.cached or c.log["seed"] == a.log["seed"]:
        fails.append("不同 sample_idx 命中了同一缓存或 seed 相同")

    # 4. 输出上限生效：max_completion_tokens 很小时 finish_reason 应为 length
    long_msgs = [{"role": "user", "content": "Write a 300-word story about a kitchen."}]
    t = llm.chat(long_msgs, purpose="summary", task_id="smoke-len", max_completion_tokens=16)
    if not t.truncated:
        fails.append(f"max_completion_tokens 没有生效：finish_reason={t.finish_reason}")

    st = llm.stats()["total"]
    print(f"API 调用 {int(st['api_calls'])} 次，缓存命中 {int(st['cache_hits'])} 次；"
          f"输入 {int(st['input_tokens'])}、输出 {int(st['output_tokens'])} token；实际费用约 {st['cost_yuan']:.4f} 元")
    if fails:
        print("未通过：")
        for f in fails:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="llm_client 冒烟测试（会真实调用 API，100 次约 0.003 元）")
    ap.add_argument("--n", type=int, default=100, help="连续调用次数")
    sys.exit(_smoke(ap.parse_args().n))
