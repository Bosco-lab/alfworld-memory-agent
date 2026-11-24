"""Auditable D counters. No success inference or automatic false-penalty labels."""
from collections import Counter, defaultdict


def summarize_decisions(rows):
    seen = set()
    grouped = defaultdict(list)
    for row in rows:
        if row.get("schema_version") != "loop-memory-v1":
            raise ValueError("Expected loop-memory-v1 step logs, not summary/replay logs")
        key = (row["run_key"], row["step"])
        if key in seen:
            raise ValueError(f"Duplicate episode step: {key}")
        seen.add(key)
        grouped[row["config_id"]].append(row)
    report = {}
    for group, data in grouped.items():
        counts = Counter(steps=len(data))
        rules, visibility = Counter(), Counter()
        for row in data:
            decision = row["decision"]
            calls = row["llm_calls"]  # Do not count nested audit copies.
            counts["logical_calls"] += len(calls)
            counts["uncached_logical_calls"] += sum(not c.get("cached", False) for c in calls)
            counts["cache_hits"] += sum(bool(c.get("cached")) for c in calls)
            counts["actual_cost_yuan"] += sum(c.get("cost_yuan") or 0 for c in calls)
            counts["nominal_cost_yuan"] += sum(c.get("cost_yuan_nominal") or 0 for c in calls)
            counts["usage_unknown_calls"] += sum(bool(c.get("usage_unknown")) for c in calls)
            counts["format_error_steps"] += row["is_format_error"]
            counts["invalid_actions"] += row["is_invalid_action"]
            counts["regeneration_steps"] += decision["regeneration_used"]
            counts["fallback_steps"] += decision["fallback_rule"] is not None
            counts["repair_blocked_regeneration_steps"] += decision["regeneration_blocked"] is not None
            counts["memory_update_failures"] += row["memory_update"]["failed"]
            counts["illegal_memory_operations"] += len(row["memory_update"]["illegal_operations"])
            sc = decision.get("sc")
            if sc:
                counts["sc_steps"] += 1
                counts["sc_majority_steps"] += sc["majority"]
                counts["sc_unanimous_steps"] += sc["unanimous"]
                counts["sc_failed_samples"] += len(sc["failed_sample_indices"])
            selections = decision["selection_rounds"]
            if selections:
                first = selections[0]
                flag = first.get("first_candidate_admissible")
                if flag is not None:
                    counts["initial_first_candidate_steps"] += 1
                    counts["initial_first_candidate_inadmissible_steps"] += not flag
                # Initial pool, distinct commands. Regenerated pool logged separately.
                counts["initial_distinct_candidates"] += sum(first.get("counts", {}).get(k, 0)
                                                               for k in ("kept", "not_admissible"))
                counts["initial_filtered_distinct_candidates"] += first.get("counts", {}).get("not_admissible", 0)
            for selection in selections:
                for candidate in selection.get("scored_candidates", []):
                    for penalty in candidate["penalties"]:
                        rules[penalty["rule"]] += 1
                        visibility[str(penalty["in_view"]).lower()] += 1
            if decision.get("changed_from_initial_first") is not None:
                counts["initial_first_comparable_steps"] += 1
                counts["changed_from_initial_first_steps"] += decision["changed_from_initial_first"]
        denominator = counts["initial_first_candidate_steps"]
        report[group] = {**dict(counts),
                         "initial_first_inadmissible_rate":
                             counts["initial_first_candidate_inadmissible_steps"] / denominator if denominator else None,
                         "penalties_by_rule_all_scored_pools": dict(rules),
                         "penalty_visibility": dict(visibility),
                         "false_penalty_rate": None,
                         "false_penalty_note": "Requires offline truth and a defined action-necessity label; not inferred from penalties."}
    roles = sorted({r.get("evaluation_role", "unspecified") for data in grouped.values() for r in data})
    return {"schema_version": "d-decision-metrics-v1", "evaluation_roles": roles,
            "contains_scripted_fixtures": "scripted_interface_test_only" in roles, "groups": report}
