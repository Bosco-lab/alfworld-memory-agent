"""Replay A-format JSONL logs offline. No API key or model is required."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.replay import ReplaySlotEnv, load_trajectory, replay_trajectory, write_replay
from scripts.build_task_manifests import read_checksums


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", type=Path)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("ALFWORLD_DATA"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs/replay")
    parser.add_argument("--checksums", type=Path, default=ROOT / "configs/tasks/data_sha256.txt")
    args = parser.parse_args()
    if args.data_dir is None:
        parser.error("Pass --data-dir or set ALFWORLD_DATA")
    baseline = read_checksums(args.checksums)
    output = args.output_dir / datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%S_%fZ")
    output.mkdir(parents=True, exist_ok=False)
    reports = []
    with ReplaySlotEnv() as env:
        for path in args.logs:
            try:
                rows = load_trajectory(path)
                expected = baseline.get(rows[0]["gamefile"])
                if expected is None:
                    raise ValueError("Game absent from A's checksum baseline")
                records, report = replay_trajectory(path, args.data_dir, env=env, expected_game_sha256=expected)
                tag = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:8]
                destination = output / f"{path.stem}_{tag}.facts.jsonl"
                write_replay(records, destination)
                report["replay_file"] = str(destination.resolve())
                reports.append(report)
                print(f"{path.name}: {report['status']}, matched={report['matched_steps']}/{report['expected_steps']}, "
                      f"recorded_won={report['recorded_final_won']}, replayed_won={report['replayed_final_won']}")
            except Exception as exc:
                # Never report an infrastructure or input failure as an agent
                # failure/success. Reset the slot before processing another log.
                env.close()
                reports.append({"source_log": str(path), "status": "error", "replay_matched": False,
                                "error_type": type(exc).__name__, "error": str(exc)})
                print(f"{path.name}: ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
    success = all(report["replay_matched"] for report in reports)
    summary = {"schema_version": "replay-batch-v1", "all_matched": success,
               "input_logs": len(reports), "matched_logs": sum(r["replay_matched"] for r in reports),
               "checksum_baseline": str(args.checksums.resolve()), "reports": reports,
               "api_calls": 0}
    path = output / "summary.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Report: {path.resolve()}")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
