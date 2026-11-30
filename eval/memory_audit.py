"""Offline loop-memory-v1 accounting. No hidden-state or semantic correctness claims."""
from __future__ import annotations

import argparse
import hashlib
from collections import Counter, defaultdict
from pathlib import Path

from eval.cli import dump, identity, number, read_jsonl, validate
from eval.accounting import call_counts, http_429_counts, unknown_call_cost


def audit(rows):
    issues = validate(rows, "trajectory")
    groups = defaultdict(list)
    for i, row in enumerate(rows, 1):
        if row.get("schema_version") != "loop-memory-v1":
            issues.append({"record": i, "error": "requires loop-memory-v1 trajectory, not summary or facts"})
            continue
        missing = [f for f in ("memory_before", "memory_after", "memory_update", "decision", "llm_calls") if f not in row]
        if missing:
            issues.append({"record": i, "error": "missing memory audit fields", "fields": missing})
            continue
        if not all(isinstance(row[f], dict) for f in ("memory_before", "memory_after", "memory_update", "decision")) or not isinstance(row["llm_calls"], list):
            issues.append({"record": i, "error": "invalid memory audit field types"})
            continue
        update = row["memory_update"]
        if type(update.get("failed")) is not bool or not isinstance(update.get("illegal_operations"), list):
            issues.append({"record": i, "error": "memory_update requires failed boolean and illegal_operations list"})
            continue
        if not all(isinstance(c, dict) for c in row["llm_calls"]):
            continue  # Base validator already reported malformed calls.
        if not isinstance(update.get("diagnostics", {}), dict):
            issues.append({"record": i, "error": "diagnostics must be an object"})
            continue
        skipped = update.get("diagnostics", {}).get("skipped") == "episode_over"
        memory_calls = [c for c in row["llm_calls"] if c.get("purpose") == "memory_update"]
        if skipped and (memory_calls or update["failed"] or update["illegal_operations"]):
            issues.append({"record": i, "error": "skipped update conflicts with calls/failure/illegal operations"})
        if skipped and row["memory_before"] != row["memory_after"]:
            issues.append({"record": i, "error": "skipped update must retain its previous memory"})
        pools = row["decision"].get("selection_rounds", [])
        if not isinstance(pools, list) or not all(isinstance(p, dict) and isinstance(p.get("scored_candidates", []), list)
                and all(isinstance(c, dict) and isinstance(c.get("penalties", []), list)
                        and all(isinstance(v, dict) for v in c.get("penalties", []))
                        for c in p.get("scored_candidates", [])) for p in pools):
            issues.append({"record": i, "error": "invalid decision selection/penalty records"})
            continue
        groups[(row.get("split"), row.get("config_id"), row.get("group"), row.get("prompt_version"),
                row.get("evaluation_role", "unspecified"))].append(row)
    results = []
    for key, batch in sorted(groups.items(), key=lambda item: repr(item[0])):
        counts, reasons, rules = Counter(), Counter(), Counter()
        actual, nominal, unknown = 0.0, 0.0, 0
        for row in batch:
            update, decision = row["memory_update"], row["decision"]
            skipped = update.get("diagnostics", {}).get("skipped") == "episode_over"
            counts["steps"] += 1
            counts["skipped_update_steps"] += skipped
            counts["updated_memory_snapshots"] += not skipped
            # Rule updates count as attempts even with zero model calls.
            counts["update_attempts"] += not skipped
            counts["update_failures"] += bool(update["failed"]) and not skipped
            counts["illegal_operations"] += len(update["illegal_operations"])
            if update["failed"]:
                reasons[str(update.get("reason") or "unspecified")] += 1
            for call in row["llm_calls"]:  # Nested decision copies are never billed again.
                counts["memory_calls"] += call.get("purpose") == "memory_update"
                if type(call.get("cached")) is not bool:
                    counts["cache_status_unknown_calls"] += 1
                if unknown_call_cost(call):
                    unknown += 1
                if number(call.get("cost_yuan")):
                    actual += call["cost_yuan"]
                if number(call.get("cost_yuan_nominal")):
                    nominal += call["cost_yuan_nominal"]
            counts["decision_covered_steps"] += bool(decision)
            for field in ("regeneration_used", "changed_from_initial_first"):
                if type(decision.get(field)) is bool:
                    counts[field + "_observed_steps"] += 1
                    counts[field + "_steps"] += decision[field]
            if "fallback_rule" in decision:
                counts["fallback_observed_steps"] += 1
                counts["fallback_steps"] += decision["fallback_rule"] is not None
            for pool in decision.get("selection_rounds", []):
                for candidate in pool.get("scored_candidates", []):
                    for penalty in candidate.get("penalties", []):
                        rules[str(penalty.get("rule", "unknown"))] += 1
        accounting = call_counts([c for row in batch for c in row["llm_calls"]])
        counts.update({k: v for k, v in accounting.items() if v is not None})
        counts["logical_calls"] = accounting["llm_calls"]
        results.append({"split": key[0], "config_id": key[1], "group": key[2], "prompt_version": key[3], "evaluation_role": key[4],
                        "counts": dict(counts), "update_failure_rate": counts["update_failures"] / counts["update_attempts"] if counts["update_attempts"] else None,
                        "update_failure_reasons": dict(reasons), "rule_penalty_events": dict(rules),
                        "unknown_cost_calls": unknown, "actual_cost_yuan": None if unknown else actual,
                        "nominal_cost_yuan": None if unknown else nominal,
                        "actual_cost_yuan_lower_bound": actual, "nominal_cost_yuan_lower_bound": nominal,
                        "request_attempts": accounting["request_attempts"],
                        **http_429_counts([c for row in batch for c in row["llm_calls"]], calls=True),
                        "memory_accuracy": None, "target_binding_accuracy": None, "false_penalty_rate": None})
    return {"groups": results, "issues": issues,
            "semantic_metrics": "not evaluated: requires C/D truth alignment, target binding/completion scoring and terminal-step policy",
            "note": "Skipped terminal M4 snapshots are excluded from post-update denominators. M5 rule updates remain eligible."}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("output already exists")
    rows, sources = [], []
    for path in args.files:
        batch, errors = read_jsonl(path)
        if errors:
            parser.error(str(errors))
        rows.extend(batch)
        sources.append({"file": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    result = audit(rows)
    result["sources"] = sources
    if result["issues"]:
        result["groups"] = []  # Do not publish partial metrics from invalid evidence.
    dump(args.out, result)
    print(f"Memory audit: {len(rows)} steps, {len(result['issues'])} issues")
    return 2 if result["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
