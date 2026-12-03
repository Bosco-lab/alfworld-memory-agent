"""Dispatch A's M1-M3 and C/D memory groups through the same runner contract."""
from agent.context import get_counter
from agent.loop import InputTokenSpikeError, run_episode
from agent.memory import create_memory_backend, MEMORY_PROMPT_VERSIONS, MEMORY_RENDERER_VERSIONS
from agent.memory_loop import run_memory_episode
from agent.plan import build_plan
from agent.verifier import RULES, VERIFIER_VERSIONS


def make_episode_runner(*, counter=None, guardrails=None, enabled_rules=RULES, omit=(),
                        memory_prompt_version="memory-p3", memory_renderer_version="memory-render-v1",
                        verifier_version="verifier-v1"):
    if verifier_version not in VERIFIER_VERSIONS:
        raise ValueError(f"Unknown verifier version: {verifier_version}")
    if memory_prompt_version not in MEMORY_PROMPT_VERSIONS:
        raise ValueError(f"Unknown memory prompt version: {memory_prompt_version}")
    if memory_renderer_version not in MEMORY_RENDERER_VERSIONS:
        raise ValueError(f"Unknown memory renderer version: {memory_renderer_version}")
    def before(purpose, estimated):
        if guardrails is None: return
        p999 = guardrails.input_token_p999.get(purpose)
        if p999 is not None:
            limit = p999 * guardrails.input_token_multiplier
            if estimated > limit:
                raise InputTokenSpikeError(purpose, estimated, limit)

    def factory(mode, llm):
        return create_memory_backend(mode, llm, prompt_version=memory_prompt_version,
                                     renderer_version=memory_renderer_version, omit=omit)

    def run(env, llm, gamefile, config, *, data_dir=None):
        active_rules = config.enabled_rules if config.enabled_rules is not None else enabled_rules
        if config.group in {"M1","M2","M3"}:
            if config.group != "M3":
                return run_episode(env,llm,gamefile,config,data_dir=data_dir,
                                   token_counter=counter,before_llm_call=before)
            summaries = {}
            class SummaryRecordingClient:
                def chat(self, messages, **kwargs):
                    response = llm.chat(messages, **kwargs)
                    if kwargs.get("purpose") == "summary":
                        summaries[kwargs["step"]] = response.content.strip()
                    return response
            result = run_episode(env,SummaryRecordingClient(),gamefile,config,data_dir=data_dir,
                                 token_counter=counter,before_llm_call=before)
            previous = ""
            for row in result.rows:
                row["summary_before"] = previous
                updated = row["step"] in summaries and not row["summary_failed"]
                if updated:
                    previous = summaries[row["step"]]
                row["summary_after"] = previous
                row["summary_updated"] = updated
            return result
        result = run_memory_episode(env,llm,gamefile,config,data_dir=data_dir,
                                  plan_fn=build_plan,memory_factory=factory,counter=counter,
                                  enabled_rules=active_rules,before_llm_call=before,
                                  verifier_version=verifier_version)
        prompt_version = memory_prompt_version if config.group.startswith("M4") else None
        for row in result.rows:
            # 终步跳过更新时仍登记版本，不改变记忆和决策。
            diagnostic = row["memory_update"]["diagnostics"]
            diagnostic.setdefault("prompt_version", prompt_version)
            diagnostic["renderer_version"] = memory_renderer_version
        result.summary.update(memory_prompt_version=prompt_version,
                              memory_renderer_version=memory_renderer_version)
        if config.group.endswith("-V") or config.group == "M4-SC+V":
            result.summary.update(verifier_version=verifier_version, enabled_rules=list(active_rules))
        return result
    return run
