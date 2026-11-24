"""Dispatch A's M1-M3 and C/D memory groups through the same runner contract."""
from functools import partial
from agent.context import get_counter
from agent.loop import InputTokenSpikeError, run_episode
from agent.memory import create_memory_backend
from agent.memory_loop import run_memory_episode
from agent.memory_render import render_memory
from agent.plan import build_plan
from agent.verifier import RULES


def make_episode_runner(*, counter=None, guardrails=None, enabled_rules=RULES, omit=()):
    def before(purpose, estimated):
        if guardrails is None: return
        p999 = guardrails.input_token_p999.get(purpose)
        if p999 is not None:
            limit = p999 * guardrails.input_token_multiplier
            if estimated > limit:
                raise InputTokenSpikeError(purpose, estimated, limit)

    def factory(mode, llm):
        backend = create_memory_backend(mode,llm)
        if omit:
            backend.render_memory = partial(render_memory, omit=tuple(omit))
        return backend

    def run(env, llm, gamefile, config, *, data_dir=None):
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
        return run_memory_episode(env,llm,gamefile,config,data_dir=data_dir,
                                  plan_fn=build_plan,memory_factory=factory,counter=counter,
                                  enabled_rules=enabled_rules,before_llm_call=before)
    return run
