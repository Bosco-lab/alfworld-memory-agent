"""零API能力检查与M4输入准备；本入口没有模型请求执行模式。"""
import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import sys

os.environ["PYTHON_DOTENV_DISABLED"] = "1"
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from analysis.memory_capabilities import load_cases, evaluate_case, summarize
from agent.memory import RuleMemory, build_memory_messages, MEMORY_PROMPT_VERSIONS
from agent.memory_ports import checked_update
from agent.plan import build_plan


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("validate", "m5", "prepare-m4"))
    parser.add_argument("--cases", nargs="+", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--prompt-version", choices=MEMORY_PROMPT_VERSIONS, default="memory-p3")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)
    try:
        if args.repeats < 1:
            raise ValueError("repeats必须为正整数")
        paths = args.cases or sorted((ROOT / "examples/memory_capabilities").glob("*.json"))
        cases = load_cases(paths)
        output = args.output_dir
        if output.exists() and (not output.is_dir() or any(output.iterdir())):
            raise ValueError("输出目录非空，拒绝覆盖既有结果")
        output.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema_version": "memory-capability-run-v1", "mode": args.mode,
            "api_requests": 0, "model_execution_status": "not_run", "case_count": len(cases),
            "sources": [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths],
            "source_code": {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in (
                "analysis/memory_capabilities.py", "scripts/check_memory_capabilities.py",
                "agent/memory.py", "agent/memory_rules.py", "agent/memory_contract.py",
                "agent/memory_ports.py", "agent/memory_patch.py", "agent/plan.py",
                "agent/memory_prompt_p5.py", "agent/memory_input.py")},
        }
        if args.mode == "m5":
            results = []
            for case in cases:
                try:
                    update = checked_update(RuleMemory(), case["memory_before"], task=case["task"],
                        plan=build_plan(case["task"]), step=case["step"], command=case["command"],
                        feedback=case["feedback"], task_id=case["id"], repeat_id=0)
                    evaluation = evaluate_case(case, update.memory, failed=update.failed,
                                               illegal_operations=update.illegal_operations)
                    results.append({"case_id": case["id"], "update": asdict(update), "evaluation": evaluation})
                except Exception as exc:
                    # 单例执行异常也进入分母，不隐藏后续用例。
                    evaluation = evaluate_case(case, case["memory_before"], failed=True)
                    results.append({"case_id": case["id"], "execution_error": f"{type(exc).__name__}: {exc}",
                                    "evaluation": evaluation})
            summary = summarize([r["evaluation"] for r in results])
            _write(output / "results.json", dict(api_requests=0, results=results, summary=summary))
            manifest["summary"] = summary
        elif args.mode == "prepare-m4":
            rows = []
            for case in cases:
                plan = build_plan(case["task"])
                public = {k: case[k] for k in ("task", "step", "command", "feedback")}
                public.update(plan=plan.plan_line, memory=case["memory_before"])
                messages = build_memory_messages(case["task"], plan, case["memory_before"],
                    case["step"], case["command"], case["feedback"], prompt_version=args.prompt_version)
                for repeat in range(args.repeats):
                    rows.append({"case_id": case["id"], "repeat_id": repeat, "prompt_version": args.prompt_version,
                                 "model_input": public, "messages": messages})
            (output / "requests.jsonl").write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
            manifest.update(prompt_version=args.prompt_version, repeats=args.repeats, prepared_count=len(rows),
                requests_sha256=hashlib.sha256((output/"requests.jsonl").read_bytes()).hexdigest())
        _write(output / "manifest.json", manifest)
        print(json.dumps({k:v for k,v in manifest.items() if k not in {"sources", "source_code"}}, ensure_ascii=False))
        return 1 if args.mode == "m5" and manifest["summary"]["failed"] else 0
    except (ValueError, OSError, TypeError) as exc:
        print(f"离线检查配置错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
