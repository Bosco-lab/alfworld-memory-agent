"""Unified formal experiment entrypoint for A/B/C/D (M1-M5, M4-V, M5-V, M4-SC, ablations)."""
import argparse
from dataclasses import asdict
import json
import hashlib
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.context import get_counter
from agent.decision import GROUP_K
from agent.experiment import make_episode_runner
from agent.llm_client import LLMClient
from agent.memory import MEMORY_PROMPT_VERSIONS, MEMORY_RENDERER_VERSIONS
from agent.prompts import PROMPT_VERSION
from agent.verifier import RULES, VERIFIER_VERSIONS
from agent.verifier_profile import load_verifier_profile
from agent.verifier_settings import VERIFIER_GROUPS, normalize_enabled_rules
from runner.run import load_runner_config, run_experiment


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', required=True)
    p.add_argument('--data-dir', default=os.environ.get('ALFWORLD_DATA'))
    p.add_argument('--output-dir', type=Path, default=None,
                   help='Override base output_dir from YAML before applying variant suffix')
    p.add_argument('--workers', type=int, default=None,
                   help='Override worker slot count from YAML config')
    p.add_argument('--batch-size', type=int, default=None,
                   help='Override batch_size from YAML config')
    p.add_argument('--no-retry-infra', action='store_true',
                   help='Skip retrying previous infra_failure records on resume')
    p.add_argument('--check', action='store_true')
    rule_options = p.add_mutually_exclusive_group()
    rule_options.add_argument('--filter-only', action='store_true')
    rule_options.add_argument('--enabled-rules', nargs='*', choices=RULES, default=None,
                              help='Override all V-job rule lists; empty means no soft rules. Otherwise use jobs[].enabled_rules.')
    p.add_argument('--verifier-version', choices=VERIFIER_VERSIONS, default=None,
                   help='Explicitly choose final verifier-v3; v1 remains available for historical reproduction')
    p.add_argument('--verifier-profile', type=Path, default=None,
                   help='Load and verify a frozen final verifier configuration before any API request')
    p.add_argument('--omit-memory', nargs='*', choices=['searched', 'failures'], default=[])
    p.add_argument('--memory-prompt-version', choices=MEMORY_PROMPT_VERSIONS, default='memory-p3')
    p.add_argument('--memory-renderer-version', choices=MEMORY_RENDERER_VERSIONS, default='memory-render-v1')
    args = p.parse_args()
    cfg = load_runner_config(args.config)
    profile_sha = None
    profile = None
    if args.verifier_profile:
        try:
            profile, profile_sha = load_verifier_profile(args.verifier_profile, Path(__file__).resolve().parents[1])
        except (ValueError, OSError) as exc:
            p.error(str(exc))
        if args.verifier_version not in (None, profile['verifier_version']):
            p.error('--verifier-version conflicts with the frozen profile')
        args.verifier_version = profile['verifier_version']
        if args.filter_only or args.omit_memory:
            p.error('Final main-matrix profile requires all five rules and full configured memory fields; use explicit version for separate ablations')
        if any(job.max_steps != profile['max_steps'] for job in cfg.jobs):
            p.error('Final profile requires max_steps=100 in every job')
        for key, actual in [('prompt_version', PROMPT_VERSION), ('memory_prompt_version', args.memory_prompt_version),
                            ('memory_renderer_version', args.memory_renderer_version)]:
            if profile.get(key) != actual:
                p.error(f'{key} conflicts with the frozen verifier profile')
    args.verifier_version = args.verifier_version or 'verifier-v1'
    try:
        cli_rules = (() if args.filter_only else normalize_enabled_rules(args.enabled_rules))
        for job in cfg.jobs:
            if job.group not in VERIFIER_GROUPS:
                continue
            specified = cli_rules if cli_rules is not None else job.enabled_rules
            if profile:
                if job.group not in profile['enabled_rules_by_group']:
                    p.error(f'Profile has no rule list for {job.group}')
                frozen = normalize_enabled_rules(profile['enabled_rules_by_group'][job.group])
                if specified is not None and specified != frozen:
                    p.error(f'enabled_rules for {job.group} conflicts with the frozen profile')
                job.enabled_rules = frozen
            else:
                job.enabled_rules = specified if specified is not None else tuple(RULES)
    except ValueError as exc:
        p.error(str(exc))
    rule_map = {j.config_id: list(j.enabled_rules) for j in cfg.jobs if j.group in VERIFIER_GROUPS}
    unique_rules = {tuple(rules) for rules in rule_map.values()}
    common_rules = list(next(iter(unique_rules))) if len(unique_rules) == 1 else None
    if cfg.notify_webhook:
        p.error('This local entry point disables outbound notifications.')
    if args.output_dir is not None:
        cfg.output_dir = args.output_dir
    if args.workers is not None:
        if args.workers < 1:
            p.error('--workers must be >= 1')
        cfg.workers = args.workers
    if args.batch_size is not None:
        if args.batch_size < 1:
            p.error('--batch-size must be >= 1')
        cfg.batch_size = args.batch_size
    if args.no_retry_infra:
        cfg.retry_infra = False
    # 版本和消融条件隔离输出，防止断点续跑混用旧实验。
    variant = f'{PROMPT_VERSION}-{args.memory_prompt_version}-{args.memory_renderer_version}'
    if args.verifier_version != 'verifier-v1':
        variant += '-' + args.verifier_version
    if profile and profile.get('release_id') == 'v3-r2':
        variant += '-freeze-r2'
    if args.filter_only:
        variant += '-filteronly'
    elif any(rules != list(RULES) for rules in rule_map.values()):
        rules_sha = hashlib.sha256(json.dumps(rule_map, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:12]
        variant += '-rules-' + rules_sha
    if args.omit_memory:
        variant += '-omit-' + '-'.join(sorted(set(args.omit_memory)))
    cfg.output_dir = cfg.output_dir.with_name(cfg.output_dir.name + '-' + variant)
    group_memory_versions = {}
    group_verifier_versions = {}
    for job in cfg.jobs:
        if job.group not in GROUP_K or job.k != GROUP_K[job.group]:
            p.error(f'Invalid group/K: {job.group}/{job.k}')
        suffix = f'-b{job.budget_tokens}' if job.budget_tokens is not None else '-wide'
        job.config_id += suffix + '-' + variant
        if job.group.startswith('M4'):
            mem_prompt_ver = args.memory_prompt_version
            mem_render_ver = args.memory_renderer_version
        elif job.group.startswith('M5'):
            mem_prompt_ver = None
            mem_render_ver = args.memory_renderer_version
        else:
            mem_prompt_ver = None
            mem_render_ver = None
        group_memory_versions[job.config_id] = {
            'group': job.group,
            'memory_prompt_version': mem_prompt_ver,
            'memory_render_version': mem_render_ver,
        }
        if job.group.endswith('-V') or job.group == 'M4-SC+V':
            group_verifier_versions[job.config_id] = {
                'group': job.group, 'verifier_version': args.verifier_version,
                'enabled_rules': list(job.enabled_rules),
            }
    counter = get_counter()
    if args.check:
        print(json.dumps({
            'status': 'ready',
            'entrypoint': 'scripts/run_cd_experiment.py',
            'groups': [j.group for j in cfg.jobs],
            'tokenizer': counter.info(),
            'api_requests': 0,
            'verifier_version': args.verifier_version,
            'enabled_rules': common_rules,
            'group_verifier_versions': group_verifier_versions,
            'verifier_release': profile.get('release_id') if profile else None,
            'verifier_profile_sha256': profile_sha,
            'max_steps': sorted({j.max_steps for j in cfg.jobs}),
            'prompt_version': PROMPT_VERSION,
            'memory_prompt_version': args.memory_prompt_version,
            'memory_renderer_version': args.memory_renderer_version,
            'workers': cfg.workers,
            'batch_size': cfg.batch_size,
            'retry_infra': cfg.retry_infra,
            'output_dir': str(cfg.output_dir),
            'config_ids': [j.config_id for j in cfg.jobs],
        }, ensure_ascii=False, indent=2))
        return 0
    if not args.data_dir:
        p.error('Set ALFWORLD_DATA or --data-dir')
    extra_metadata = {
        'entrypoint': 'scripts/run_cd_experiment.py',
        'prompt_version': PROMPT_VERSION,
        'variant': variant,
        'cli_options': {
            'config': str(args.config),
            'output_dir_override': str(args.output_dir) if args.output_dir is not None else None,
            'workers': cfg.workers,
            'batch_size': cfg.batch_size,
            'retry_infra': cfg.retry_infra,
            'filter_only': bool(args.filter_only),
            'verifier_version': args.verifier_version,
            'enabled_rules': common_rules,
            'omit_memory': sorted(set(args.omit_memory)),
            'memory_prompt_version': args.memory_prompt_version,
            'memory_render_version': args.memory_renderer_version,
        },
        'group_memory_versions': group_memory_versions,
        'group_verifier_versions': group_verifier_versions,
        'verifier_profile_sha256': profile_sha,
        'verifier_release': profile.get('release_id') if profile else None,
    }
    hook = make_episode_runner(
        counter=counter,
        guardrails=cfg.guardrails,
        enabled_rules=() if args.filter_only else RULES,
        omit=args.omit_memory,
        memory_prompt_version=args.memory_prompt_version,
        memory_renderer_version=args.memory_renderer_version,
        verifier_version=args.verifier_version,
    )
    result = run_experiment(
        cfg,
        LLMClient(token_counter=counter.count_messages),
        data_dir=args.data_dir,
        token_counter=counter,
        episode_runner=hook,
        install_signal_handlers=True,
        extra_metadata=extra_metadata,
    )
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    return int(bool(result.global_pause_reason or result.paused_configs or result.paused_phases or result.infra_failures))


if __name__ == '__main__':
    raise SystemExit(main())
