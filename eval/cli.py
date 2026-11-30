"""Read-only JSONL inspection and evaluation: python -m eval.cli --help."""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from eval.accounting import call_counts, cost_floor, http_429_counts, total_cost, unknown_cost


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def read_jsonl(path):
    rows, issues = [], []
    def reject_constant(value):
        raise ValueError(f"non-finite JSON value: {value}")
    with Path(path).open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line, parse_constant=reject_constant)
                if not isinstance(row, dict):
                    raise ValueError("record must be a JSON object")
                rows.append(row)
            except ValueError as exc:
                issues.append({"file": str(path), "line": line_no, "error": str(exc)})
    if not rows and not issues:
        issues.append({"file": str(path), "error": "empty JSONL file"})
    return rows, issues


def identity(row):
    # split is essential: identical task names may occur in different splits.
    values = (row.get("split", "unknown"), row.get("config_id", row.get("group", "unknown")),
              row.get("task_id", "unknown"), row.get("repeat_id", 0))
    return tuple(v if isinstance(v, (str, int, float, bool, type(None))) else repr(v) for v in values)


def flag(row, name):
    gen = row.get("generation") or {}
    if name == "format":
        for obj, key in [(row, "is_format_error"), (row, "format_error_step"), (gen, "format_error_step")]:
            if isinstance(obj, dict) and obj.get(key) is not None:
                return obj[key]
        return None
    return row.get(name, gen.get(name))


def calls_in(row):
    # A's loop-v1 stores all calls at top level. Do not count a nested copy twice.
    if isinstance(row.get("llm_calls"), list):
        return row["llm_calls"]
    result = []
    for name in ("generation", "summary"):
        obj = row.get(name)
        if isinstance(obj, dict):
            result.extend(obj.get("llm_calls") or [])
    return result


def sum_known(rows, name):
    if name in ("cost_yuan_actual", "cost_yuan_nominal"):
        return total_cost(rows, name)
    values = [r.get(name) for r in rows]
    return sum(values) if values and all(number(v) for v in values) else None


def validate(rows, kind):
    issues = []

    def issue(index, message):
        issues.append({"record": index + 1, "error": message})

    previous = {}
    completed = set()
    for index, row in enumerate(rows):
        for key in ("task_id", "config_id", "split"):
            if not isinstance(row.get(key), str) or not row[key]:
                issue(index, f"missing or invalid {key}")
        for key in ("won", "done", "is_invalid_action", "is_format_error", "format_error_step", "repaired", "cost_unknown", "http_429_unknown"):
            if row.get(key) is not None and not isinstance(row[key], bool):
                issue(index, f"{key} must be boolean or null")
        for key in ("step", "steps", "repeat_id", "prompt_tokens", "completion_tokens", "total_tokens",
                    "api_calls", "cache_hits", "format_error_steps", "repaired_steps", "invalid_actions",
                    "unknown_cost_calls", "failed_calls", "request_attempts", "call_records", "http_429_count", "http_429_unknown_calls"):
            if key == "request_attempts" and row.get(key) is None:
                continue
            if key in row and (not isinstance(row[key], int) or isinstance(row[key], bool) or row[key] < 0):
                issue(index, f"{key} must be a nonnegative integer")
        if number(row.get("http_429_count")) and number(row.get("request_attempts")) and row["http_429_count"] > row["request_attempts"]:
            issue(index, "http_429_count exceeds request_attempts")
        if "http_429_rate" in row and row["http_429_rate"] is not None:
            rate = row["http_429_rate"]
            expected = http_429_counts([row])["http_429_rate"]
            if not number(rate) or expected is None or not math.isclose(rate, expected, abs_tol=1e-10):
                issue(index, "http_429_rate conflicts with counters or unknown coverage")
        if row.get("http_429_unknown") is False and row.get("http_429_unknown_calls", 0):
            issue(index, "http_429_unknown=false conflicts with unknown calls")
        for key in ("cost_cny", "cost_yuan_nominal", "cost_yuan_actual", "elapsed_s"):
            if key != "elapsed_s" and row.get(key) is None and unknown_cost(row):
                continue
            if key in row and (not number(row[key]) or row[key] < 0):
                issue(index, f"{key} must be finite and nonnegative")
        if all(number(row.get(k)) for k in ("prompt_tokens", "completion_tokens", "total_tokens")):
            if row["total_tokens"] != row["prompt_tokens"] + row["completion_tokens"]:
                issue(index, "total_tokens differs from input + output")
        key = identity(row)
        if kind == "summary":
            if "llm_calls" in row and (not isinstance(row["llm_calls"], int) or isinstance(row["llm_calls"], bool) or row["llm_calls"] < 0):
                issue(index, "summary llm_calls must be a nonnegative integer")
            if row.get("status", "completed") == "completed":
                if key in completed:
                    issue(index, "duplicate completed episode; summary command keeps the latest record")
                completed.add(key)
                if not isinstance(row.get("won"), bool):
                    issue(index, "completed episode must have boolean won")
                if not isinstance(row.get("steps"), int) or isinstance(row.get("steps"), bool):
                    issue(index, "completed episode must have integer steps")
                if row.get("won") is True and row.get("end_reason") not in (None, "won"):
                    issue(index, "won conflicts with end_reason")
            if all(number(row.get(k)) for k in ("llm_calls", "api_calls", "cache_hits")):
                if row["llm_calls"] != row["api_calls"] + row["cache_hits"]:
                    issue(index, "llm_calls differs from api_calls + cache_hits")
            continue
        step = row.get("step")
        if not isinstance(step, int) or isinstance(step, bool) or step < 1:
            issue(index, "trajectory step must be a positive integer")
        prev = previous.get(key)
        expected = prev.get("step", 0) + 1 if prev and isinstance(prev.get("step"), int) else 1
        if step != expected:
            issue(index, f"non-contiguous/duplicate step; expected {expected}, got {step}")
        if prev and (prev.get("won") is True or prev.get("done") is True):
            issue(index, "record appears after terminal step")
        if prev and "observation" in row and "feedback" in prev and row["observation"] != prev["feedback"]:
            issue(index, "observation differs from previous feedback")
        previous[key] = row
        for name in ("command", "feedback"):
            if not isinstance(row.get(name), str):
                issue(index, f"trajectory needs string {name}")
        if flag(row, "format") is True and row.get("is_invalid_action") is True:
            issue(index, "format-error fallback must not also count as invalid action")
        calls = calls_in(row)
        for call in calls:
            if not isinstance(call, dict):
                issue(index, "llm_calls entries must be objects")
                continue
            for field in ("failed", "usage_unknown"):
                if field in call and type(call[field]) is not bool:
                    issue(index, f"call-level {field} must be boolean")
            for field in ("input_tokens", "output_tokens", "cost_yuan", "cost_yuan_nominal"):
                if call.get(field) is None and (call.get("usage_unknown") is True or call.get("failed") is True):
                    continue
                if field in call and (not number(call[field]) or call[field] < 0):
                    issue(index, f"invalid call-level {field}")
            if call.get("cached") is True and call.get("cost_yuan") not in (None, 0, 0.0):
                issue(index, "cached call has nonzero actual cost")
            for field in ("attempts", "http_429_count"):
                if field in call and (type(call[field]) is not int or call[field] < 0):
                    issue(index, f"invalid call-level {field}")
            if call.get("cached") is not True and all(type(call.get(k)) is int for k in ("http_429_count", "attempts")) and call["http_429_count"] > call["attempts"]:
                issue(index, "call-level http_429_count exceeds attempts")
        if calls and all(isinstance(c, dict) for c in calls):
            counts = call_counts(calls)
            transport = http_429_counts(calls, calls=True)
            for field in ("http_429_count", "http_429_unknown", "http_429_unknown_calls"):
                if field in row and row[field] != transport[field]:
                    issue(index, f"{field} differs from llm_calls")
            for field in ("unknown_cost_calls", "failed_calls", "request_attempts"):
                if field in row and counts[field] is not None and row[field] != counts[field]:
                    issue(index, f"{field} differs from llm_calls")
            if row.get("cost_unknown") is False and counts["unknown_cost_calls"]:
                issue(index, "cost_unknown=false conflicts with unknown call costs")
            for target, source in (("cost_yuan_actual", "cost_yuan"), ("cost_yuan_nominal", "cost_yuan_nominal")):
                minimum = sum(c[source] for c in calls if number(c.get(source)))
                floor = row.get(target + "_lower_bound", row.get(target))
                if number(floor) and floor + 1e-8 < minimum:
                    issue(index, f"{target} lower bound loses known call costs")
            for target, source in [("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens"),
                                   ("cost_yuan_actual", "cost_yuan"), ("cost_yuan_nominal", "cost_yuan_nominal")]:
                total = sum_known(calls, source)
                if total is not None and number(row.get(target)) and not math.isclose(row[target], total, abs_tol=1e-8):
                    issue(index, f"{target} differs from sum of llm_calls.{source}")
    return issues


def aggregate(rows):
    """Deduplicate episode outcomes; exclude infra/filter failures from success rate."""
    selected = {}
    for row in rows:
        key = identity(row)
        old = selected.get(key)
        # Preserve a completed outcome if a later failed attempt appears.
        if old is None or row.get("status", "completed") == "completed" or old.get("status", "completed") != "completed":
            selected[key] = row
    buckets = defaultdict(list)
    for row in selected.values():
        buckets[(row.get("split", "unknown"), row.get("config_id", row.get("group", "unknown")),
                 row.get("group", "unknown"))].append(row)
    output = []
    for (split, config_id, group), batch in sorted(buckets.items()):
        complete = [r for r in batch if r.get("status", "completed") == "completed"
                    and isinstance(r.get("won"), bool) and number(r.get("steps"))]
        n = len(complete)
        won = sum(r["won"] for r in complete)
        out = {"split": split, "config_id": config_id, "group": group, "episodes": n, "won": won,
               "success_rate": won / n if n else None,
               "excluded_episodes": len(batch) - n,
               "status_counts": dict(Counter(r.get("status", "completed") for r in batch)),
               "avg_steps": sum(r["steps"] for r in complete) / n if n else None}
        attempts = [r for r in rows if (r.get("split", "unknown"),
                    r.get("config_id", r.get("group", "unknown")), r.get("group", "unknown")) == (split, config_id, group)]
        out["recorded_attempt_cost_yuan_actual"] = sum_known(attempts, "cost_yuan_actual")
        out["recorded_attempt_cost_yuan_actual_lower_bound"] = cost_floor(attempts, "cost_yuan_actual")
        out["cost_unknown"] = any(unknown_cost(r) for r in attempts)
        for name in ("failed_calls", "unknown_cost_calls", "request_attempts"):
            out[f"recorded_attempt_{name}"] = sum_known(attempts, name)
        out.update({"recorded_attempt_" + k: v for k, v in http_429_counts(attempts).items()})
        parse_calls = sum_known(complete, "generation_parse_calls")
        parse_errors = sum_known(complete, "generation_parse_errors")
        out["generation_parse_success_rate"] = (1 - parse_errors / parse_calls
            if parse_calls and parse_errors is not None and parse_errors <= parse_calls else None)
        for name in ("total_tokens", "cost_yuan_nominal", "cost_yuan_actual", "invalid_actions",
                     "format_error_steps", "repaired_steps", "api_calls", "cache_hits"):
            total = sum_known(complete, name)
            out[f"total_{name}"] = total
            out[f"avg_{name}"] = total / n if total is not None and n else None
        for name in ("cost_yuan_actual", "cost_yuan_nominal"):
            out[f"total_{name}_lower_bound"] = cost_floor(complete, name)
        out["total_total_tokens_lower_bound"] = out["total_total_tokens"]
        if any(unknown_cost(r) for r in complete):
            out["total_total_tokens"] = out["avg_total_tokens"] = None
        steps = sum(r["steps"] for r in complete)
        for metric, source in [("format_error_rate", "total_format_error_steps"), ("invalid_action_rate", "total_invalid_actions")]:
            out[metric] = out[source] / steps if steps and out[source] is not None else None
        output.append(out)
    return output


def trajectory_summary(rows, max_steps=None):
    buckets = defaultdict(list)
    for row in rows:
        buckets[identity(row)].append(row)
    output = []
    for batch in buckets.values():
        last = batch[-1]
        won = last.get("won") is True
        terminal = won or last.get("done") is True
        at_limit = max_steps is not None and last.get("step") == max_steps
        complete = terminal or at_limit
        item = {k: batch[0][k] for k in ("split", "config_id", "task_id", "repeat_id", "group") if k in batch[0]}
        item.update(status="completed" if complete else "incomplete", won=won, steps=len(batch),
                    end_reason="won" if won else "done" if terminal else "step_limit" if at_limit else "unknown")
        for name in ("prompt_tokens", "completion_tokens", "cost_yuan_actual", "cost_yuan_nominal"):
            item[name] = sum_known(batch, name)
        for name in ("cost_yuan_actual", "cost_yuan_nominal"):
            item[name + "_lower_bound"] = cost_floor(batch, name)
        item["total_tokens"] = (item["prompt_tokens"] + item["completion_tokens"]
                                if item["prompt_tokens"] is not None and item["completion_tokens"] is not None else None)
        invalid = [r.get("is_invalid_action") for r in batch]
        item["invalid_actions"] = sum(invalid) if all(isinstance(v, bool) for v in invalid) else None
        formats = [flag(r, "format") for r in batch]
        item["format_error_steps"] = sum(formats) if all(isinstance(v, bool) for v in formats) else None
        repaired = [flag(r, "repaired") for r in batch]
        item["repaired_steps"] = sum(repaired) if all(isinstance(v, bool) for v in repaired) else None
        calls = [c for r in batch for c in calls_in(r) if isinstance(c, dict)]
        has_calls = bool(calls) or all(isinstance(r.get("llm_calls"), list) for r in batch)
        item.update(call_counts(calls) if has_calls else dict(llm_calls=None, api_calls=None, cache_hits=None))
        if has_calls:
            item.update(http_429_counts(calls, calls=True))
        item["cost_unknown"] = any(unknown_cost(r) for r in batch)
        eligible = [c for c in calls if c.get("purpose") in ("generate", "repair", "regenerate") and not c.get("failed") and not c.get("error_category")]
        errors = []
        for row in batch:
            gen = row.get("generation")
            errors.extend((gen.get("parse_errors") or []) if isinstance(gen, dict) else (row.get("parse_errors") or []))
        # Errors can also mean missing candidate fields, not solely invalid JSON.
        error_coverage = all(isinstance((r.get("generation") or {}).get("parse_errors")
                             if isinstance(r.get("generation"), dict) else r.get("parse_errors"), list) for r in batch)
        item["generation_parse_errors"] = len(errors) if error_coverage else None
        item["generation_parse_calls"] = len(eligible) if has_calls else None
        item["generation_parse_success_rate"] = (1 - len(errors) / len(eligible)
                                                  if error_coverage and eligible and len(errors) <= len(eligible) else None)
        item["summary_failure_reasons"] = dict(Counter(
            r["summary"].get("summary_fail_reason", "unknown") for r in batch
            if isinstance(r.get("summary"), dict) and r["summary"].get("summary_failed") is True))
        output.append(item)
    return output


def dump(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "summarize", "view"):
        sub = subs.add_parser(name)
        sub.add_argument("files", type=Path, nargs="+" if name != "view" else 1)
        if name != "view":
            sub.add_argument("--kind", choices=("summary", "trajectory"), required=True)
            sub.add_argument("--out", type=Path, help="New report directory; input logs are never written")
            sub.add_argument("--max-steps", type=int, help="Explicit budget; otherwise unfinished trajectories remain incomplete")
    args = parser.parse_args(argv)
    rows, issues = [], []
    for path in args.files:
        try:
            loaded, errors = read_jsonl(path)
        except OSError as exc:
            loaded, errors = [], [{"file": str(path), "error": str(exc)}]
        rows.extend(loaded)
        issues.extend(errors)
    if args.command == "view":
        for row in rows:
            print(f"[{row.get('step', '?')}] {row.get('command', '')}\n{row.get('feedback', '')}\n")
        if issues:
            print(json.dumps(issues, ensure_ascii=False, indent=2))
        return 2 if issues else 0
    issues.extend(validate(rows, args.kind))
    report = {"files": [str(p) for p in args.files], "records": len(rows), "issues": issues}
    if args.command == "summarize":
        if issues:
            report["error"] = "Validation failed; metrics were not generated. Resolve issues or select non-overlapping inputs."
        else:
            episodes = rows if args.kind == "summary" else trajectory_summary(rows, args.max_steps)
            report["groups"] = aggregate(episodes)
            report["episodes"] = episodes
    if args.out:
        sources = {p.resolve() for p in args.files}
        destinations = {args.out.resolve() / name for name in ("report.json", "groups.csv")}
        if sources & destinations:
            parser.error("output would overwrite an input file")
        if any(p.exists() for p in destinations):
            parser.error("report files already exist; choose a new --out directory to preserve prior reports")
        dump(args.out / "report.json", report)
        if report.get("groups"):
            groups = report["groups"]
            fields = [k for k, v in groups[0].items() if not isinstance(v, dict)]
            with (args.out / "groups.csv").open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(groups)
    print(json.dumps(report if issues or args.command == "check" else report.get("groups", []),
                     ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
