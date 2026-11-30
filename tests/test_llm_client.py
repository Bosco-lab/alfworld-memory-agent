"""llm_client 单元测试：用假的 API 客户端，不联网、不花钱。

运行：python -m pytest tests/test_llm_client.py -q
"""

from types import SimpleNamespace

import openai
import pytest

try:  # 新版 openai SDK 依赖 httpx2，旧版依赖 httpx，两者接口相同
    import httpx2 as httpx
except ImportError:  # pragma: no cover
    import httpx

from agent import llm_client as lc
from agent.llm_client import (
    AccountError,
    ContentFilterError,
    InfraFailure,
    LLMClient,
    ModelMismatch,
    RateLimiter,
    RequestError,
    ThinkingDetected,
    make_seed,
)

JSON_MSGS = [{"role": "user", "content": 'Reply in JSON: {"ok": true}'}]


def fake_response(content='{"ok": true}', model=lc.SNAPSHOT_MODEL, finish="stop", reasoning=None, reasoning_tokens=None, pt=20, ct=5):
    details = None if reasoning_tokens is None else SimpleNamespace(reasoning_tokens=reasoning_tokens)
    return SimpleNamespace(
        id="req-1",
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, reasoning_content=reasoning), finish_reason=finish)],
        usage=SimpleNamespace(prompt_tokens=pt, completion_tokens=ct, completion_tokens_details=details),
    )


class FakeAPI:
    """按顺序返回 / 抛出预设结果，并记录每次请求的参数。"""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes) or [fake_response()]
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        out = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(out, Exception):
            raise out
        return out


def make_client(tmp_path, *outcomes, **kw):
    api = FakeAPI(*outcomes)
    return LLMClient(client=api, cache_dir=tmp_path, sleep=lambda s: None, **kw), api


def http_error(cls, status, code=""):
    req = httpx.Request("POST", "https://example.invalid")
    resp = httpx.Response(status, request=req)
    return cls(f"{status} {code}", response=resp, body={"code": code} if code else None)


# ---------------- seed ----------------


def test_seed_is_deterministic_and_in_range():
    a = make_seed("t1", 0, 3, "generate", 0, 0)
    assert a == make_seed("t1", 0, 3, "generate", 0, 0)
    assert 0 <= a < 2**31


@pytest.mark.parametrize("field", ["task_id", "repeat_id", "step", "purpose", "sample_idx", "retry_idx"])
def test_seed_changes_with_each_field(field):
    base = dict(task_id="t1", repeat_id=0, step=3, purpose="generate", sample_idx=0, retry_idx=0)
    other = dict(base)
    other[field] = "t2" if field == "task_id" else ("summary" if field == "purpose" else 1)
    assert make_seed(**base) != make_seed(**other)


# ---------------- 请求参数 ----------------


def test_request_params_are_explicit(tmp_path):
    llm, api = make_client(tmp_path)
    llm.chat(JSON_MSGS, purpose="generate", task_id="t", step=2)
    kw = api.calls[0]
    assert kw["model"] == lc.SNAPSHOT_MODEL
    assert kw["extra_body"] == {"enable_thinking": False}
    assert kw["temperature"] == 0.0 and kw["top_p"] == 0.8 and kw["presence_penalty"] == 0.0
    assert kw["max_completion_tokens"] == 1024
    assert kw["response_format"] == {"type": "json_object"}
    assert kw["seed"] == make_seed("t", 0, 2, "generate", 0, 0)


def test_summary_is_plain_text_and_requires_max_tokens(tmp_path):
    llm, api = make_client(tmp_path, fake_response(content="a summary"))
    with pytest.raises(ValueError):
        llm.chat([{"role": "user", "content": "summarize"}], purpose="summary", task_id="t")
    r = llm.chat([{"role": "user", "content": "summarize"}], purpose="summary", task_id="t", max_completion_tokens=806)
    assert "response_format" not in api.calls[0]
    assert api.calls[0]["max_completion_tokens"] == 806
    assert r.parsed is None and r.parse_error is None


def test_json_mode_requires_json_word(tmp_path):
    llm, _ = make_client(tmp_path)
    with pytest.raises(ValueError):
        llm.chat([{"role": "user", "content": "hello"}], purpose="generate", task_id="t")


def test_unknown_purpose(tmp_path):
    llm, _ = make_client(tmp_path)
    with pytest.raises(ValueError):
        llm.chat(JSON_MSGS, purpose="nope", task_id="t")


# ---------------- 解析与日志 ----------------


def test_parse_success_and_log_fields(tmp_path):
    llm, _ = make_client(tmp_path, key_alias="B-dev")
    r = llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert r.parsed == {"ok": True} and r.parse_error is None and not r.truncated
    for k in ["purpose", "prompt_hash", "seed", "params", "input_tokens", "output_tokens", "finish_reason",
              "latency_s", "request_id", "model_returned", "cached", "attempts", "key_alias", "cost_yuan"]:
        assert k in r.log, k
    assert r.log["key_alias"] == "B-dev"
    assert r.log["cost_yuan"] == pytest.approx(20 / 1e6 * 0.2 + 5 / 1e6 * 2)


def test_parse_failure_is_not_exception(tmp_path):
    llm, _ = make_client(tmp_path, fake_response(content="not json"))
    r = llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert r.parsed is None and r.parse_error


def test_truncated_flag(tmp_path):
    llm, _ = make_client(tmp_path, fake_response(content='{"a":', finish="length"))
    r = llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert r.truncated and r.parse_error


# ---------------- 缓存 ----------------


def test_cache_hit_keeps_usage_but_zero_cost(tmp_path):
    llm, api = make_client(tmp_path)
    a = llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    b = llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert len(api.calls) == 1
    assert not a.cached and b.cached
    assert b.log["input_tokens"] == a.log["input_tokens"]
    assert b.log["cost_yuan"] == 0 and b.log["cost_yuan_nominal"] > 0
    s = llm.stats()["total"]
    assert s["api_calls"] == 1 and s["cache_hits"] == 1


@pytest.mark.parametrize("change", [{"sample_idx": 1}, {"repeat_id": 1}, {"retry_idx": 1}, {"temperature": 0.7}])
def test_cache_miss_when_seed_or_params_change(tmp_path, change):
    llm, api = make_client(tmp_path)
    llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    llm.chat(JSON_MSGS, purpose="generate", task_id="t", **change)
    assert len(api.calls) == 2


def test_cache_bypass(tmp_path):
    llm, api = make_client(tmp_path)
    llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    r = llm.chat(JSON_MSGS, purpose="generate", task_id="t", use_cache=False)
    assert len(api.calls) == 2 and not r.cached


def test_cache_survives_new_client(tmp_path):
    llm1, _ = make_client(tmp_path)
    llm1.chat(JSON_MSGS, purpose="generate", task_id="t")
    llm2, api2 = make_client(tmp_path)
    assert llm2.chat(JSON_MSGS, purpose="generate", task_id="t").cached
    assert api2.calls == []


# ---------------- 暂停规则 ----------------


def test_thinking_content_raises(tmp_path):
    llm, _ = make_client(tmp_path, fake_response(reasoning="let me think"))
    with pytest.raises(ThinkingDetected) as ei:
        llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert ei.value.log["failed"] is True
    assert ei.value.log["cached"] is False
    assert ei.value.log["usage_unknown"] is False
    assert ei.value.log["attempts"] == 1
    assert ei.value.log["input_tokens"] > 0


def test_reasoning_tokens_raise(tmp_path):
    llm, _ = make_client(tmp_path, fake_response(reasoning_tokens=12))
    with pytest.raises(ThinkingDetected):
        llm.chat(JSON_MSGS, purpose="generate", task_id="t")


def test_thinking_response_not_cached(tmp_path):
    llm, _ = make_client(tmp_path, fake_response(reasoning="x"), fake_response())
    with pytest.raises(ThinkingDetected):
        llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert not llm.chat(JSON_MSGS, purpose="generate", task_id="t").cached


def test_model_mismatch(tmp_path):
    llm, _ = make_client(tmp_path, fake_response(model="qwen3.5-flash-2026-05-01"))
    with pytest.raises(ModelMismatch) as ei:
        llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert ei.value.log["failed"] is True
    assert ei.value.log["cached"] is False
    assert ei.value.log["usage_unknown"] is False
    assert ei.value.log["attempts"] == 1
    assert ei.value.log["input_tokens"] > 0


def test_dev_model_not_strict(tmp_path):
    llm, _ = make_client(tmp_path, fake_response(model="qwen3.5-flash-2026-05-01"), model=lc.DEV_MODEL)
    llm.chat(JSON_MSGS, purpose="generate", task_id="t")


# ---------------- 错误分类与重试 ----------------


def test_transient_then_success(tmp_path):
    llm, api = make_client(tmp_path, http_error(openai.RateLimitError, 429), http_error(openai.InternalServerError, 500), fake_response())
    r = llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert r.log["attempts"] == 3 and len(api.calls) == 3
    assert api.calls[0]["seed"] == api.calls[2]["seed"]  # 重试沿用同一 seed
    assert r.log["http_429_count"] == 1

    replay = llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert replay.cached and replay.log["attempts"] == replay.log["http_429_count"] == 0
    assert len(api.calls) == 3


def test_transient_exhausted_is_infra_failure(tmp_path):
    llm, api = make_client(tmp_path, http_error(openai.RateLimitError, 429))
    with pytest.raises(InfraFailure) as ei:
        llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert len(api.calls) == lc.MAX_ATTEMPTS
    assert ei.value.log["error_category"] == "transient"
    assert ei.value.log["attempts"] == lc.MAX_ATTEMPTS
    assert ei.value.log["http_429_count"] == lc.MAX_ATTEMPTS
    assert ei.value.log["failed"] is True
    assert ei.value.log["cached"] is False
    assert ei.value.log["usage_unknown"] is True
    assert "cost_yuan" not in ei.value.log


@pytest.mark.parametrize("response,exception", [
    (fake_response(reasoning="x"), ThinkingDetected),
    (fake_response(model="qwen3.5-flash-2026-05-01"), ModelMismatch),
])
def test_429_before_guardrail_rejection_is_logged(tmp_path, response, exception):
    llm, api = make_client(tmp_path, http_error(openai.RateLimitError, 429), response)
    with pytest.raises(exception) as err:
        llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert len(api.calls) == err.value.log["attempts"] == 2
    assert err.value.log["http_429_count"] == 1


def test_429_before_nonretryable_error_is_logged(tmp_path):
    llm, api = make_client(
        tmp_path, http_error(openai.RateLimitError, 429),
        http_error(openai.BadRequestError, 400, "InvalidParameter"),
    )
    with pytest.raises(RequestError) as err:
        llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert len(api.calls) == err.value.log["attempts"] == 2
    assert err.value.log["http_429_count"] == 1


def test_timeout_is_transient(tmp_path):
    req = httpx.Request("POST", "https://example.invalid")
    llm, _ = make_client(tmp_path, openai.APITimeoutError(request=req), fake_response())
    result = llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert result.log["attempts"] == 2
    assert result.log["http_429_count"] == 0


@pytest.mark.parametrize(
    "exc,expected",
    [
        (lambda: http_error(openai.AuthenticationError, 401, "InvalidApiKey"), AccountError),
        (lambda: http_error(openai.BadRequestError, 400, "Arrearage"), AccountError),
        (lambda: http_error(openai.NotFoundError, 404, "model_not_found"), AccountError),
        (lambda: http_error(openai.BadRequestError, 400, "InvalidParameter"), RequestError),
    ],
)
def test_non_retryable_errors(tmp_path, exc, expected):
    llm, api = make_client(tmp_path, exc())
    with pytest.raises(expected) as ei:
        llm.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert len(api.calls) == 1
    assert ei.value.log["failed"] is True
    assert ei.value.log["cached"] is False
    assert ei.value.log["usage_unknown"] is True
    assert ei.value.log["attempts"] == 1


def test_content_filter_retries_once(tmp_path):
    err = http_error(openai.BadRequestError, 400, "data_inspection_failed")
    llm, api = make_client(tmp_path, err, fake_response())
    assert llm.chat(JSON_MSGS, purpose="generate", task_id="t").parsed == {"ok": True}
    llm2, api2 = make_client(tmp_path / "b", err)
    with pytest.raises(ContentFilterError):
        llm2.chat(JSON_MSGS, purpose="generate", task_id="t")
    assert len(api2.calls) == 2


def test_missing_key_is_account_error(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    with pytest.raises(AccountError):
        LLMClient(cache_dir=tmp_path)


# ---------------- 令牌桶 ----------------


def test_rate_limiter_enforces_rps():
    t = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        t[0] += s

    rl = RateLimiter(rps=2, tps=1e9, clock=lambda: t[0], sleep=sleep)
    for _ in range(6):
        rl.acquire(1)
    # 容量 2，之后每 0.5 秒放行 1 次：6 次至少用 2 秒
    assert t[0] == pytest.approx(2.0, abs=0.01)


def test_rate_limiter_enforces_tps():
    t = [0.0]

    def sleep(s):
        t[0] += s

    rl = RateLimiter(rps=1e9, tps=1000, clock=lambda: t[0], sleep=sleep)
    for _ in range(3):
        rl.acquire(1000)
    assert t[0] == pytest.approx(2.0, abs=0.01)
