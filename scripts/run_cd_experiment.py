"""Unified entry for A/B/C/D: main eight groups plus explicitly named ablations."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent.context import get_counter
from agent.decision import GROUP_K
from agent.experiment import make_episode_runner
from agent.llm_client import LLMClient
from agent.verifier import RULES
from runner.run import load_runner_config,run_experiment


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',required=True)
    p.add_argument('--data-dir',default=os.environ.get('ALFWORLD_DATA'))
    p.add_argument('--check',action='store_true')
    p.add_argument('--filter-only',action='store_true')
    p.add_argument('--omit-memory',nargs='*',choices=['searched','failures'],default=[])
    args=p.parse_args()
    cfg=load_runner_config(args.config)
    if cfg.notify_webhook:p.error('This local entry point disables outbound notifications.')
    for job in cfg.jobs:
        if job.group not in GROUP_K or job.k!=GROUP_K[job.group]:
            p.error(f'Invalid group/K: {job.group}/{job.k}')
        suffix=f'-b{job.budget_tokens}' if job.budget_tokens is not None else '-wide'
        if args.filter_only:suffix+='-filteronly'
        if args.omit_memory:suffix+='-omit-'+'-'.join(sorted(set(args.omit_memory)))
        job.config_id+=suffix
    counter=get_counter()
    if args.check:
        print(json.dumps({'status':'ready','groups':[j.group for j in cfg.jobs],
                          'tokenizer':counter.info(),'api_requests':0},ensure_ascii=False,indent=2))
        return 0
    if not args.data_dir:p.error('Set ALFWORLD_DATA or --data-dir')
    hook=make_episode_runner(counter=counter,guardrails=cfg.guardrails,
                             enabled_rules=() if args.filter_only else RULES,omit=args.omit_memory)
    result=run_experiment(cfg,LLMClient(token_counter=counter.count_messages),data_dir=args.data_dir,
                          token_counter=counter,episode_runner=hook,install_signal_handlers=True)
    print(json.dumps(asdict(result),ensure_ascii=False,indent=2))
    return int(bool(result.global_pause_reason or result.paused_configs or result.paused_phases or result.infra_failures))


if __name__=='__main__':raise SystemExit(main())
