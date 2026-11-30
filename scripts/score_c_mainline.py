"""逐局精确回放后计算C主线独立评分；不请求模型、不改旧评分。"""
import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import sys

# 本命令是离线工具，即使调用者未设置环境也不加载项目密钥。
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.replay import replay_trajectory
from analysis.memory_mainline_metrics import VERSION, evaluate_episode, summarize_episodes


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError(f"JSON重复键：{key}")
        result[key] = value
    return result


def _constant(value):
    raise ValueError(f"非JSON常量：{value}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="+")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    paths = [p.expanduser().resolve() for p in args.logs]
    output = args.output.expanduser().resolve()
    if len(set(paths)) != len(paths):
        raise ValueError("输入日志重复，不能重复计分")
    if output.exists() or output in paths:
        raise FileExistsError("输出必须是新的报告路径，不能覆盖源日志或既有报告")
    data_dir = args.data_dir.expanduser().resolve()
    episodes, replay_reports, run_keys = [], [], set()
    for path in paths:
        source_hash = _sha(path)
        rows = [json.loads(s, object_pairs_hook=_strict_object, parse_constant=_constant)
                for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]
        if not rows or any(row.get("schema_version") != "loop-memory-v1" for row in rows):
            raise ValueError("仅接收loop-memory-v1；旧validation格式不可猜测更新分母")
        records, report = replay_trajectory(path, data_dir)
        if report.get("status") != "matched":
            raise ValueError(f"回放不一致：{path}")
        if report.get("source_log_sha256") != source_hash or _sha(path) != source_hash:
            raise ValueError("评分时源日志发生变化")
        scored = evaluate_episode(rows, records, report)
        if scored["run_key"] in run_keys:
            raise ValueError("重复run_key；请明确区分实验版本，不能重复计分")
        run_keys.add(scored["run_key"])
        scored["source_log"] = str(path)
        scored["memory_versions"] = {
            field: sorted({str(row["memory_update"]["diagnostics"].get(field))
                           for row in rows if "skipped" not in row["memory_update"]["diagnostics"]})
            for field in ("prompt_version", "renderer_version")}
        episodes.append(scored)
        replay_reports.append(report)
    groups = defaultdict(list)
    for episode in episodes:
        groups[episode["config_id"]].append(episode)
    dependencies = ["analysis/memory_mainline_metrics.py", "analysis/memory_accuracy.py",
        "scripts/score_c_mainline.py", "agent/memory_contract.py", "agent/memory_rules.py",
        "agent/memory_diagnostics.py", "agent/verifier.py", "agent/replay.py", "agent/env.py"]
    result = dict(
        schema_version=VERSION, api_requests=0, evaluation_scope="离线诊断，不自动认证正式实验",
        source_hashes={name: _sha(ROOT / name) for name in dependencies},
        summary=summarize_episodes(episodes),
        per_configuration={key: summarize_episodes(value) for key, value in sorted(groups.items())},
        episodes=episodes, replay_reports=replay_reports)
    serialized = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    # 独占创建：即使检查后出现同名文件也不覆盖。
    with output.open("x", encoding="utf-8") as stream:
        stream.write(serialized)
    print(f"已评分{len(episodes)}局；模型请求0次；报告：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
