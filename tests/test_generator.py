"""generator 单元测试（离线，用假 API）。运行：python -m pytest tests/test_generator.py -q"""

import json
from types import SimpleNamespace

import openai
import pytest

try:
    import httpx2 as httpx
except ImportError:  # pragma: no cover
    import httpx

from agent import llm_client as lc
from agent.generator import (
    FALLBACK_COMMAND,
    Generator,
    Summarizer,
    build_summary_messages,
    parse_candidates,
)
from agent.llm_client import AccountError, LLMClient
from agent.prompts import demo_messages


def reply(content, finish="stop", ct=20):
    return SimpleNamespace(
        id="r", model=lc.SNAPSHOT_MODEL,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, reasoning_content=None), finish_reason=finish)],
        usage=SimpleNamespace(prompt_tokens=500, completion_tokens=ct, completion_tokens_details=None),
    )


def cand_json(*cmds, thought="t"):
    d = {"candidates": [{"subgoal": "s", "command": c, "reason": "r"} for c in cmds]}
    if thought is not None:
        d = {"thought": thought, **d}
    return json.dumps(d)


class FakeAPI:
    def __init__(self, *outs):
        self.outs, self.calls = list(outs), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        o = self.outs.pop(0) if len(self.outs) > 1 else self.outs[0]
        if isinstance(o, Exception):
            raise o
        return reply(o) if isinstance(o, str) else o


def make(tmp_path, *outs):
    api = FakeAPI(*outs)
    return LLMClient(client=api, cache_dir=tmp_path, sleep=lambda s: None), api


MSGS = demo_messages("M1")


# ---------------- 解析 ----------------


def test_parse_ok_and_drop_missing_command():
    p = parse_candidates({"thought": " x ", "candidates": [{"command": " go to a 1 "}, {"subgoal": "no cmd"}, {"command": ""}]})
    assert p.error is None and p.thought == "x"
    assert [c.command for c in p.candidates] == ["go to a 1"]
    assert p.n_returned == 3 and p.n_dropped == 2


@pytest.mark.parametrize("parsed,err", [
    (None, "reply is not a JSON object"),
    ([], "reply is not a JSON object"),
    ({"thought": "x"}, "missing key candidates"),
    ({"candidates": []}, "candidates is empty"),
    ({"candidates": [{"reason": "r"}]}, "no candidate has a command"),
    ({"candidates": ["go to a 1"]}, "no candidate has a command"),
])
def test_parse_failures(parsed, err):
    assert err in parse_candidates(parsed).error


def test_parse_error_passthrough_and_k_truncation():
    assert parse_candidates(None, "Expecting value").error == "Expecting value"
    p = parse_candidates({"candidates": [{"command": f"c{i}"} for i in range(5)]}, k=3)
    assert [c.command for c in p.candidates] == ["c0", "c1", "c2"] and p.n_returned == 5


def test_non_string_fields_ignored():
    p = parse_candidates({"thought": 3, "candidates": [{"command": "go to a 1", "subgoal": 1, "reason": None}]})
    assert p.thought is None and p.candidates[0].subgoal is None


# ---------------- generate ----------------


def test_generate_success(tmp_path):
    llm, api = make(tmp_path, cand_json("go to cabinet 2"))
    g = Generator(llm).generate(MSGS, task_id="t", step=4)
    assert g.commands == ["go to cabinet 2"] and g.first_command == "go to cabinet 2"
    assert not g.format_error and not g.repaired and len(g.calls) == 1
    assert g.calls[0]["purpose"] == "generate" and api.calls[0]["temperature"] == 0.0
    log = g.to_log()
    assert log["candidates"][0] == {"subgoal": "s", "command": "go to cabinet 2", "reason": "r"}


def test_repair_then_success(tmp_path):
    llm, api = make(tmp_path, "not json", cand_json("go to cabinet 2"))
    g = Generator(llm).generate(MSGS, task_id="t", step=4)
    assert g.repaired and not g.format_error and g.commands == ["go to cabinet 2"]
    assert [c["purpose"] for c in g.calls] == ["generate", "repair"]
    assert g.calls[1]["retry_idx"] == 1
    last_two = api.calls[1]["messages"][-2:]
    assert last_two[0] == {"role": "assistant", "content": "not json"}
    assert last_two[1]["content"].startswith("Your previous reply could not be parsed:")


def test_repair_fails_gives_look(tmp_path):
    llm, api = make(tmp_path, "bad", "still bad")
    g = Generator(llm).generate(MSGS, task_id="t", step=4)
    assert g.format_error and g.repaired and g.commands == [] and g.first_command == FALLBACK_COMMAND
    assert len(api.calls) == 2 and len(g.errors) == 2


def test_empty_candidates_triggers_repair(tmp_path):
    llm, _ = make(tmp_path, json.dumps({"thought": "done", "candidates": []}), cand_json("look"))
    g = Generator(llm).generate(MSGS, task_id="t", step=4)
    assert g.repaired and g.commands == ["look"]
    assert g.errors == ["candidates is empty"]


def test_repair_message_without_thought(tmp_path):
    llm, api = make(tmp_path, "bad", cand_json("look", thought=None))
    g = Generator(llm, thought=False).generate(demo_messages("M1", 1, False), task_id="t", step=4)
    assert "with key candidates; each candidate has command" in api.calls[1]["messages"][-1]["content"]
    assert g.thought is None and g.commands == ["look"]


def test_k3_keeps_first_three(tmp_path):
    llm, _ = make(tmp_path, cand_json("a", "b", "c", "d"))
    g = Generator(llm, k=3).generate(demo_messages("M1", 3), task_id="t", step=4)
    assert g.commands == ["a", "b", "c"] and g.n_returned == 4


def test_truncated_reply_is_repaired(tmp_path):
    llm, _ = make(tmp_path, reply('{"thought": "x", "cand', finish="length"), cand_json("look"))
    g = Generator(llm).generate(MSGS, task_id="t", step=4)
    assert g.repaired and g.commands == ["look"]


def test_fatal_errors_propagate(tmp_path):
    req = httpx.Request("POST", "https://x.invalid")
    err = openai.AuthenticationError("401", response=httpx.Response(401, request=req), body=None)
    llm, _ = make(tmp_path, err)
    with pytest.raises(AccountError):
        Generator(llm).generate(MSGS, task_id="t", step=4)


# ---------------- regenerate ----------------


def test_regenerate(tmp_path):
    llm, api = make(tmp_path, cand_json("go to cabinet 9"), cand_json("go to cabinet 2"))
    gen = Generator(llm)
    g = gen.generate(MSGS, task_id="t", step=4)
    g2 = gen.regenerate(MSGS, g, task_id="t", step=4)
    assert g2.purpose == "regenerate" and g2.commands == ["go to cabinet 2"]
    assert g2.calls[0]["purpose"] == "regenerate"
    assert "go to cabinet 9" in api.calls[1]["messages"][-1]["content"]
    assert g2.calls[0]["seed"] != g.calls[0]["seed"]


def test_regenerate_does_not_repair(tmp_path):
    llm, api = make(tmp_path, cand_json("x"), "bad")
    gen = Generator(llm)
    g2 = gen.regenerate(MSGS, gen.generate(MSGS, task_id="t", step=4), task_id="t", step=4)
    assert g2.format_error and not g2.repaired and len(api.calls) == 2


def test_no_regenerate_after_repair(tmp_path):
    llm, _ = make(tmp_path, "bad", cand_json("x"))
    gen = Generator(llm)
    g = gen.generate(MSGS, task_id="t", step=4)
    with pytest.raises(ValueError):
        gen.regenerate(MSGS, g, task_id="t", step=4)


# ---------------- sample（M4-SC） ----------------


def test_sample_three(tmp_path):
    llm, api = make(tmp_path, cand_json("a"), cand_json("b"), cand_json("c"))
    ss = Generator(llm).sample(MSGS, task_id="t", step=4)
    assert [s.first_command for s in ss] == ["a", "b", "c"]
    assert [kw["temperature"] for kw in api.calls] == [0.0, 0.7, 0.7]
    assert len({kw["seed"] for kw in api.calls}) == 3
    assert [s.sample_idx for s in ss] == [0, 1, 2]


def test_sample0_shares_cache_with_m4(tmp_path):
    llm, api = make(tmp_path, cand_json("a"), cand_json("b"), cand_json("c"))
    gen = Generator(llm)
    gen.generate(MSGS, task_id="t", step=4)  # M4 的同一步
    ss = gen.sample(MSGS, task_id="t", step=4)
    assert ss[0].calls[0]["cached"] and len(api.calls) == 3


def test_sample_each_repairs(tmp_path):
    llm, _ = make(tmp_path, cand_json("a"), "bad", cand_json("b"), cand_json("c"))
    ss = Generator(llm).sample(MSGS, task_id="t", step=4)
    assert [s.repaired for s in ss] == [False, True, False]
    assert ss[1].calls[1]["sample_idx"] == 1 and ss[1].calls[1]["retry_idx"] == 1


# ---------------- 摘要 ----------------

SUM_KW = dict(task="put a clean mug in diningtable.", plan="1) find a mug", step=3,
              command="open cabinet 1", feedback="You open the cabinet 1.", task_id="t")


def test_summary_messages():
    m = build_summary_messages(None, budget_tokens=400, **{k: v for k, v in SUM_KW.items() if k != "task_id"})
    assert m[0]["role"] == "system" and "failed commands" in m[0]["content"].lower()
    u = m[1]["content"]
    assert "(none yet)" in u and "Step 3" in u and "under 400 tokens" in u
    assert "json" not in u.lower()


def test_summary_success_and_params(tmp_path):
    llm, api = make(tmp_path, "You opened cabinet 1 at step 3; it is empty.")
    s = Summarizer(llm).update("old", budget_tokens=550, **SUM_KW)
    assert not s.failed and s.text.startswith("You opened")
    assert api.calls[0]["max_completion_tokens"] == 550 + 256
    assert "response_format" not in api.calls[0]
    assert s.calls[0]["purpose"] == "summary"


def test_summary_length_keeps_previous(tmp_path):
    llm, _ = make(tmp_path, reply("very long ...", finish="length"))
    s = Summarizer(llm).update("old summary", budget_tokens=100, **SUM_KW)
    assert s.failed and s.reason == "length" and s.text == "old summary"


def test_summary_infra_failure_keeps_previous(tmp_path):
    req = httpx.Request("POST", "https://x.invalid")
    err = openai.RateLimitError("429", response=httpx.Response(429, request=req), body=None)
    llm, api = make(tmp_path, err)
    s = Summarizer(llm).update(None, budget_tokens=100, **SUM_KW)
    assert s.failed and s.reason == "infra" and s.text == "" and len(api.calls) == lc.MAX_ATTEMPTS


def test_summary_empty_reply(tmp_path):
    llm, _ = make(tmp_path, "   ")
    assert Summarizer(llm).update("old", budget_tokens=100, **SUM_KW).reason == "empty"


def test_summary_budget_must_be_positive(tmp_path):
    llm, _ = make(tmp_path, "x")
    with pytest.raises(ValueError):
        Summarizer(llm).update("old", budget_tokens=0, **SUM_KW)
