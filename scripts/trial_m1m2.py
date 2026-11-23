"""B07：M1、M2 端到端试跑（训练集）。负责人：A＋B。

只用于里程碑 M1：确认 env.py＋prompts.py＋llm_client.py 能端到端跑通，并实测单局 token、费用和步数。
正式的单局循环是 A 的 loop.py，runner 是 A 的 runner/；本脚本不进入实验结果。

用法（在仓库根目录，已激活 .venv、已设置 ALFWORLD_DATA、.env 里有 Key）::

    python -m scripts.trial_m1m2                    # M1、M2 各 5 局
    python -m scripts.trial_m1m2 --n 1 --groups M1  # 先跑 1 局试试

选局：训练集按任务类型分组，用固定种子从前 n 个任务类型中各抽 1 局（M1、M2 用同一批局）。
日志：logs/trial_m1m2/{group}/{task_id 中 / 换成 __}_r0.jsonl，每步一行；汇总在 logs/trial_m1m2/summary.json。
注意：M1、M2 在前几步的提示词完全相同（历史不超过 3 轮时），第二组会命中缓存，实际费用为 0；
估算单局费用时看 cost_nominal（按原价计）。
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from glob import glob
from pathlib import Path

from agent.env import TASK_TYPES, AlfworldSlotEnv, parse_game_metadata
from agent.generator import Generator
from agent.llm_client import AccountError, LLMClient, LLMError, ModelMismatch, ThinkingDetected
from agent.prompts import (
    PROMPT_VERSION,
    Round,
    build_messages,
    make_plan_line,
    split_initial_observation,
)

MAX_STEPS = 50
FATAL = (AccountError, ThinkingDetected, ModelMismatch)  # 这几类要停下来查原因


def pick_games(data_dir: str, n: int, seed: int, exclude_task_ids: frozenset[str] = frozenset()) -> list[str]:
    """按任务类型轮流抽取（不放回），直到 n 局。n ≤ 6 时与旧版结果相同（B07 可复现）。"""
    games = sorted(glob(os.path.join(data_dir, "json_2.1.1", "train", "*", "*", "game.tw-pddl")))
    by_type: dict[str, list[str]] = {}
    for g in games:
        meta = parse_game_metadata(g, data_dir)
        if meta["task_id"] not in exclude_task_ids:
            by_type.setdefault(meta["task_type"], []).append(g)
    rng = random.Random(seed)
    picked: list[str] = []
    while len(picked) < n and any(by_type.values()):
        for t in TASK_TYPES:
            pool = [g for g in by_type.get(t, []) if g not in picked]
            if pool and len(picked) < n:
                picked.append(rng.choice(pool))
    return picked


def run_episode(env: AlfworldSlotEnv, llm: LLMClient, group: str, gamefile: str, data_dir: str, log_path: Path) -> dict:
    meta = parse_game_metadata(gamefile, data_dir)
    task_id, repeat_id = meta["task_id"], 0
    state = env.reset_task(gamefile)
    room, task = split_initial_observation(state["feedback"])
    plan = make_plan_line(task)
    admissible = state["admissible_commands"]

    t0 = time.time()
    gen = Generator(llm, k=1, thought=True)
    history: list[Round] = []
    totals = {"input_tokens": 0, "output_tokens": 0, "cost_yuan": 0.0, "cost_nominal": 0.0, "llm_calls": 0}
    format_errors = invalid = 0
    parse_calls = parse_ok = 0  # B09 验收：单次生成 / 修复调用的 JSON 解析成功率
    won, end_reason, steps = False, "step_limit", 0

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as f:
        for step in range(1, MAX_STEPS + 1):
            msgs = build_messages(
                group=group, k=1, task=task, room=room, plan=plan,
                rounds=history[:-1], last=history[-1] if history else None,
                admissible=admissible, step=step,
            )
            try:  # 生成＋格式修复（规则见 agent/generator.py）
                g = gen.generate(msgs, task_id=task_id, repeat_id=repeat_id, step=step)
            except FATAL:
                raise
            except LLMError as e:  # 暂时性错误重试耗尽等：记为基础设施失败
                end_reason = f"infra_failure: {type(e).__name__}"
                break

            calls = g.calls
            parse_calls += len(calls)
            parse_ok += len(calls) - len(g.errors)  # 每次解析失败在 g.errors 里记一条
            format_error_step = g.format_error
            format_errors += format_error_step
            thought = g.thought
            commands = g.commands
            admissible_before = admissible
            out = env.step(g.first_command)  # 无验证器：发送第一个候选；格式错误步为 look
            admissible = out["admissible_commands"]
            invalid += bool(out["is_invalid_action"])
            history.append(Round(step=step, command=out["command"], feedback=out["feedback"], thought=thought))

            for c in calls:
                totals["input_tokens"] += c["input_tokens"]
                totals["output_tokens"] += c["output_tokens"]
                totals["cost_yuan"] += c["cost_yuan"]
                totals["cost_nominal"] += c["cost_yuan_nominal"]
                totals["llm_calls"] += 1

            f.write(json.dumps({
                "run_key": f"trial-{group}:{task_id}:r{repeat_id}", "config_id": f"trial-{group}", "group": group,
                "split": meta["split"], "task_id": task_id, "task_type": meta["task_type"], "repeat_id": repeat_id,
                "step": step, "admissible_commands_before": admissible_before, "thought": thought,
                "candidates": commands, "format_error_step": format_error_step,
                "repaired": g.repaired, "parse_errors": g.errors,
                "raw_command": out["raw_command"], "command": out["command"], "feedback": out["feedback"],
                "is_invalid_action": out["is_invalid_action"], "won": out["won"], "done": out["done"],
                "llm_calls": calls,
            }, ensure_ascii=False) + "\n")

            steps = step
            if out["done"]:
                won = out["won"]
                end_reason = "success" if won else "done"
                break

    return {
        "group": group, "task_id": task_id, "task_type": meta["task_type"], "task": task,
        "won": won, "steps": steps, "end_reason": end_reason,
        "format_error_steps": format_errors, "invalid_actions": invalid,
        "parse_calls": parse_calls, "parse_ok": parse_ok,
        **{k: round(v, 6) if isinstance(v, float) else v for k, v in totals.items()},
        "wall_s": round(time.time() - t0, 1), "log": str(log_path),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="M1、M2 端到端试跑（训练集，真实调用 API）")
    ap.add_argument("--n", type=int, default=5, help="局数（每组）")
    ap.add_argument("--groups", nargs="+", default=["M1", "M2"], choices=["M1", "M2"])
    ap.add_argument("--seed", type=int, default=0, help="选局用的随机种子")
    ap.add_argument("--out", default="logs/trial_m1m2")
    ap.add_argument("--exclude-summary", nargs="*", default=[],
                    help="之前试跑的 summary.json，其中的局不再抽取（让评估集和发现问题的局分开）")
    args = ap.parse_args()

    data_dir = os.environ.get("ALFWORLD_DATA")
    if not data_dir or not os.path.isdir(data_dir):
        raise SystemExit("没有找到 ALFWORLD_DATA：先运行 export ALFWORLD_DATA=$HOME/alfworld_data")
    exclude = frozenset(e["task_id"] for p in args.exclude_summary
                        for e in json.loads(Path(p).read_text(encoding="utf-8"))["episodes"])
    games = pick_games(data_dir, args.n, args.seed, exclude)
    if exclude:
        print(f"排除之前试跑过的 {len(exclude)} 局")
    out_dir = Path(args.out)
    llm = LLMClient()
    print(f"模型 {llm.model}｜提示词 {PROMPT_VERSION}｜Key 别名 {llm.key_alias}｜每组 {len(games)} 局｜步数上限 {MAX_STEPS}")

    results = []
    with AlfworldSlotEnv() as env:  # 一个槽位一个环境对象，多局复用
        for group in args.groups:
            for g in games:
                tid = parse_game_metadata(g, data_dir)["task_id"]
                r = run_episode(env, llm, group, g, data_dir, out_dir / group / (tid.replace("/", "__") + "_r0.jsonl"))
                results.append(r)
                print(f"[{group}] {'成功' if r['won'] else '失败'}｜{r['task_type']:<32}｜{r['steps']:>2} 步｜"
                      f"调用 {r['llm_calls']}｜输入 {r['input_tokens']}、输出 {r['output_tokens']}｜"
                      f"原价 {r['cost_nominal']:.4f} 元｜格式错误 {r['format_error_steps']}｜无效动作 {r['invalid_actions']}",
                      flush=True)

    summary = {}
    for group in args.groups:
        rs = [r for r in results if r["group"] == group]
        n = len(rs)
        summary[group] = {
            "episodes": n,
            "success": sum(r["won"] for r in rs),
            "avg_steps": round(sum(r["steps"] for r in rs) / n, 1),
            "avg_input_tokens": round(sum(r["input_tokens"] for r in rs) / n),
            "avg_output_tokens": round(sum(r["output_tokens"] for r in rs) / n),
            "avg_input_per_call": round(sum(r["input_tokens"] for r in rs) / max(sum(r["llm_calls"] for r in rs), 1)),
            "avg_cost_nominal": round(sum(r["cost_nominal"] for r in rs) / n, 5),
            "format_error_steps": sum(r["format_error_steps"] for r in rs),
            "invalid_actions": sum(r["invalid_actions"] for r in rs),
            "parse_calls": sum(r["parse_calls"] for r in rs),
            "parse_ok": sum(r["parse_ok"] for r in rs),
        }
        summary[group]["parse_rate"] = round(summary[group]["parse_ok"] / max(summary[group]["parse_calls"], 1), 4)
        summary[group]["tasks"] = [r["task_id"] for r in rs]
    st = llm.stats()["total"]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps({"prompt_version": PROMPT_VERSION, "by_group": summary, "episodes": results, "client": llm.run_metadata(),
                                                      "actual_cost_yuan": st["cost_yuan"]}, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print("\n== 汇总 ==")
    for g, s in summary.items():
        print(f"{g}: 成功 {s['success']}/{s['episodes']}｜平均 {s['avg_steps']} 步｜平均输入 {s['avg_input_tokens']}、"
              f"输出 {s['avg_output_tokens']} token｜每次调用平均输入 {s['avg_input_per_call']}｜"
              f"单局原价 {s['avg_cost_nominal']:.4f} 元｜格式错误步 {s['format_error_steps']}｜无效动作 {s['invalid_actions']}")
        print(f"    JSON 解析成功 {s['parse_ok']}/{s['parse_calls']} 次调用 = {s['parse_rate']:.2%}"
              f"（B09 验收线 99.5%：{'通过' if s['parse_rate'] >= 0.995 else '未通过'}）")
    print(f"本次实际费用 {st['cost_yuan']:.4f} 元（缓存命中 {int(st['cache_hits'])} 次）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
