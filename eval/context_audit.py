"""Offline context/summary audit for B05 and loop f7881d4; never calls an LLM."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
from collections import defaultdict
from pathlib import Path

from eval.cli import calls_in, identity, read_jsonl

BASE_FIELDS = ("context_kind", "budget_tokens", "part3_tokens", "context_truncated",
               "prompt_tokens_est", "prompt_version")


def uint(value):
    return type(value) is int and value >= 0


def audit(rows, *, counter=None):
    """Missing legacy fields reduce coverage; malformed/inconsistent data are errors.

    `counter` is injectable for tests. CLI recount uses only B's pinned tokenizer.
    Summary contents are retained in the separate local view, not report.json.
    """
    issues, missing, summaries = [], [], []
    buckets, episodes = defaultdict(list), defaultdict(list)

    def error(i, message):
        issues.append({"record": i + 1, "error": message})

    for i, row in enumerate(rows):
        for name in ("split", "config_id", "task_id", "group"):
            if not isinstance(row.get(name), str) or not row[name]:
                error(i, f"missing or invalid {name}")
        if not uint(row.get("step")) or row["step"] < 1:
            error(i, "step must be a positive integer")
        if not uint(row.get("repeat_id", 0)):
            error(i, "repeat_id must be a nonnegative integer")
        absent = [name for name in BASE_FIELDS if name not in row]
        if absent:
            missing.append({"record": i + 1, "fields": absent})
        budget = row.get("budget_tokens")
        if budget is not None and (not uint(budget) or budget < 1):
            error(i, "budget_tokens must be a positive integer or null")
        for name in ("part3_tokens", "prompt_tokens_est", "summary_tokens_raw"):
            if name in row and not uint(row[name]):
                error(i, f"{name} must be a nonnegative integer")
        if "context_truncated" in row and type(row["context_truncated"]) is not bool:
            error(i, "context_truncated must be boolean")
        group = row.get("group") if isinstance(row.get("group"), str) else "unknown"
        if "context_kind" in row and row["context_kind"] not in ("recent", "history", "summary", "memory", "memory_nl"):
            error(i, "invalid context_kind")
        if "prompt_version" in row and (not isinstance(row["prompt_version"], str) or not row["prompt_version"]):
            error(i, "invalid prompt_version")
        expected = {"M1": "recent", "M2": "history", "M3": "summary"}.get(group)
        if expected and "context_kind" in row and row["context_kind"] != expected:
            error(i, "context_kind disagrees with group")
        if group in ("M4", "M5") and row.get("context_kind") not in (None, "memory"):
            error(i, "M4/M5 requires JSON memory context")
        n, truncated = row.get("part3_tokens"), row.get("context_truncated")
        if uint(n) and uint(budget) and n > budget:
            error(i, "part3_tokens exceeds budget_tokens")
        if row.get("context_kind") in ("recent", "history"):
            names = ("history_rounds_total", "history_rounds_in_prompt", "history_rounds_omitted")
            if not all(uint(row.get(name)) for name in names):
                missing.append({"record": i + 1, "fields": list(names)})
            else:
                total, kept, omitted = (row[name] for name in names)
                if kept + omitted != total or kept > total:
                    error(i, "history rounds do not balance")
                if uint(row.get("step")) and total != max(0, row["step"] - 2):
                    error(i, "history must exclude the separately rendered last step")
                limit = min(3, total) if group == "M1" else total
                if kept > limit or type(truncated) is bool and truncated != (kept < limit):
                    error(i, "history truncation flag/window disagrees with retained rounds")
        if row.get("context_kind") == "summary" or group == "M3":
            names = ("summary_in_prompt", "summary_text", "summary_tokens_raw", "summary_failed")
            absent_summary = [name for name in names if name not in row]
            if absent_summary:
                missing.append({"record": i + 1, "fields": absent_summary})
            for name in ("summary_in_prompt", "summary_text"):
                if name in row and not isinstance(row[name], str):
                    error(i, f"{name} must be a string")
            if "summary_failed" in row and type(row["summary_failed"]) is not bool:
                error(i, "summary_failed must be boolean")
            raw = row.get("summary_tokens_raw")
            if uint(raw) and uint(n):
                if raw < n or type(truncated) is bool and truncated != (uint(budget) and raw > budget):
                    error(i, "summary raw length/truncation flag is inconsistent")
            if counter and isinstance(row.get("summary_in_prompt"), str) and uint(n):
                if counter(row["summary_in_prompt"]) != n:
                    error(i, "summary_in_prompt token count differs from part3_tokens")
            summaries.append({k: row.get(k) for k in (
                "split", "config_id", "task_id", "repeat_id", "step", "budget_tokens",
                "part3_tokens", "context_truncated", "summary_tokens_raw", "summary_in_prompt",
                "summary_text", "summary_failed", "summary_fail_reason")})
        # Compare only the first GENERATE call, not summary/repair/regenerate or their sum.
        calls = [c for c in calls_in(row) if isinstance(c, dict) and c.get("purpose") == "generate"]
        delta = None
        if calls and uint(calls[0].get("input_tokens")) and uint(row.get("prompt_tokens_est")):
            delta = calls[0]["input_tokens"] - row["prompt_tokens_est"]
        key = (str(row.get("split")), str(row.get("config_id")), str(group),
               json.dumps(budget, sort_keys=True), str(row.get("prompt_version")))
        buckets[key].append((row, delta))
        episodes[identity(row)].append((i, row))

    for batch in episodes.values():
        first = batch[0][1]
        previous = None
        for i, row in batch:
            if any(row.get(k) != first.get(k) for k in ("group", "budget_tokens", "prompt_version")):
                error(i, "configuration changes within an episode")
            expected_step = previous.get("step", 0) + 1 if previous and uint(previous.get("step")) else 1
            if row.get("step") != expected_step:
                error(i, f"non-contiguous/duplicate trajectory; expected step {expected_step}")
            if previous and (previous.get("done") is True or previous.get("won") is True):
                error(i, "row follows a terminal step")
            if row.get("group") == "M3":
                prior = previous.get("summary_text") if previous else ""
                if isinstance(prior, str):
                    raw = prior.strip() or "(none)"  # B05 EMPTY_PART3 at f7881d4
                    if counter and uint(row.get("summary_tokens_raw")) and counter(raw) != row["summary_tokens_raw"]:
                        error(i, "summary_tokens_raw differs from previous summary_text")
                    if row.get("context_truncated") is False and isinstance(row.get("summary_in_prompt"), str):
                        if row["summary_in_prompt"] != raw:
                            error(i, "untruncated summary_in_prompt differs from previous summary_text")
                    if row.get("summary_failed") is True and isinstance(row.get("summary_text"), str):
                        if row["summary_text"] != prior:
                            error(i, "failed summary update did not preserve previous summary")
            previous = row

    groups = []
    for key, batch in sorted(buckets.items()):
        split, config, group, budget, version = key
        known = [r["context_truncated"] for r, _ in batch if type(r.get("context_truncated")) is bool]
        tokens = [r["part3_tokens"] for r, _ in batch if uint(r.get("part3_tokens"))]
        deltas = [d for _, d in batch if d is not None]
        failed = [r["summary_failed"] for r, _ in batch if type(r.get("summary_failed")) is bool]
        # A's loop skips the unused update at the terminal/max-steps step.
        attempts = [r for r, _ in batch if r.get("summary_failed") is True or
                    any(isinstance(c, dict) and c.get("purpose") == "summary" for c in calls_in(r))]
        failed_attempts = sum(r.get("summary_failed") is True for r in attempts)
        groups.append(dict(split=split, config_id=config, group=group, budget_tokens=json.loads(budget),
            prompt_version=version, steps=len(batch), episodes=len({identity(r) for r, _ in batch}),
            truncation_observed_steps=len(known), truncated_steps=sum(known),
            truncation_rate=sum(known) / len(known) if known else None,
            truncation_coverage=len(known) / len(batch), part3_observed_steps=len(tokens),
            part3_tokens_median=statistics.median(tokens) if tokens else None,
            part3_tokens_max=max(tokens) if tokens else None,
            prompt_comparison_steps=len(deltas), prompt_exact_match_steps=sum(d == 0 for d in deltas),
            prompt_max_absolute_delta=max(map(abs, deltas)) if deltas else None,
            summary_observed_steps=len(failed), summary_failed_steps=sum(failed),
            summary_update_attempted_steps=len(attempts),
            summary_failure_rate=failed_attempts / len(attempts) if attempts else None))
    return {"records": len(rows), "issues": issues, "missing_fields": missing,
            "context_complete": bool(rows) and not issues and not missing,
            "token_recount": counter is not None, "groups": groups}, summaries


def budget_tiers(m2, m5, *, max_steps=None, expected_tasks=None):
    """Use B's single authoritative formula, after validating paired wide/train logs."""
    task_sets = []
    for rows, group in ((m2, "M2"), (m5, "M5")):
        report, _ = audit(rows)
        if not report["context_complete"]:
            raise ValueError(f"{group}: incomplete or inconsistent context logs")
        if any(r.get("group") != group or r.get("budget_tokens") is not None or r.get("split") != "train" for r in rows):
            raise ValueError(f"{group}: requires unmodified wide-budget train group")
        configs = {r["config_id"] for r in rows}
        repeats = {r.get("repeat_id", 0) for r in rows}
        if len(configs) != 1 or len(repeats) != 1:
            raise ValueError(f"{group}: select one config and repeat")
        per_task = defaultdict(list)
        for row in rows:
            per_task[(row["task_id"], row.get("repeat_id", 0))].append(row)
        for batch in per_task.values():
            last = batch[-1]
            if not (last.get("done") is True or last.get("won") is True or
                    uint(max_steps) and max_steps > 0 and last["step"] == max_steps):
                raise ValueError(f"{group}: incomplete episode; provide actual --max-steps for step-limit logs")
        task_sets.append(set(per_task))
    if task_sets[0] != task_sets[1]:
        raise ValueError("M2/M5 must contain the same tasks and repeat_id")
    if expected_tasks is not None and {t for t, _ in task_sets[0]} != set(expected_tasks):
        raise ValueError("logs disagree with the supplied task list")
    if len({r["prompt_version"] for r in m2 + m5}) != 1:
        raise ValueError("M2/M5 prompt versions differ")
    from agent.context import compute_budget_tiers
    result = compute_budget_tiers([r["part3_tokens"] for r in m2],
        [r["part3_tokens"] for r in m5 if r["step"] >= 10],
        m2_episodes=len(task_sets[0]), m5_episodes=len(task_sets[1]))
    result.update(status="candidate_pending_team_freeze", task_list_checked=expected_tasks is not None,
                  repeat_id=next(iter(task_sets[0]))[1], task_ids=sorted(t for t, _ in task_sets[0]))
    return result


def load_files(paths):
    rows, provenance = [], []
    seen = set()
    for value in paths:
        path = Path(value).resolve()
        if path in seen:
            raise ValueError(f"input supplied twice: {path}")
        seen.add(path)
        loaded, errors = read_jsonl(path)
        if errors:
            raise ValueError(f"invalid JSONL: {errors}")
        rows.extend(loaded)
        provenance.append({"file": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "records": len(loaded)})
    return rows, provenance


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("audit")
    check.add_argument("files", nargs="+", type=Path)
    check.add_argument("--require-context", action="store_true")
    check.add_argument("--recount", action="store_true", help="use B's pinned tokenizer, cached/offline only")
    check.add_argument("--out", required=True, type=Path)
    tiers = sub.add_parser("budgets")
    tiers.add_argument("--m2", nargs="+", required=True, type=Path)
    tiers.add_argument("--m5", nargs="+", required=True, type=Path)
    tiers.add_argument("--max-steps", type=int)
    tiers.add_argument("--tasks", type=Path)
    tiers.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("output directory already exists; choose a new path")
    try:
        views = []
        if args.command == "audit":
            rows, provenance = load_files(args.files)
            counter, info = None, None
            if args.recount:
                import os
                os.environ["HF_HUB_OFFLINE"] = "1"
                from agent.context import get_counter
                counter = get_counter()
                info = counter.info()
            result, views = audit(rows, counter=counter)
            result["tokenizer"] = info
            bad = bool(result["issues"]) or args.require_context and not result["context_complete"]
        else:
            m2, source2 = load_files(args.m2)
            m5, source5 = load_files(args.m5)
            tasks = None
            if args.tasks:
                tasks = [line.strip() for line in args.tasks.read_text(encoding="utf-8").splitlines()
                         if line.strip() and not line.lstrip().startswith("#")]
                if not tasks or len(tasks) != len(set(tasks)):
                    raise ValueError("task list is empty or contains duplicate IDs")
            result = budget_tiers(m2, m5, max_steps=args.max_steps, expected_tasks=tasks)
            provenance = source2 + source5
            if args.tasks:
                result["task_list_sha256"] = hashlib.sha256(args.tasks.read_bytes()).hexdigest()
            bad = False
        result["sources"] = provenance
        args.out.mkdir(parents=True)
        (args.out / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        groups = result.get("groups", [])
        if groups:
            with (args.out / "context.csv").open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(groups[0]))
                writer.writeheader()
                writer.writerows(groups)
        if views:
            (args.out / "summary_view.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in views), encoding="utf-8")
        print(json.dumps({k: v for k, v in result.items() if k != "sources"}, ensure_ascii=False, indent=2))
        return 2 if bad else 0
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
