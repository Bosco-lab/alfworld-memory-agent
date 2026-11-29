"""Read-only accounting for completed calls, failed calls and known cost floors."""
from __future__ import annotations

import math


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def failed(call):
    return bool(call.get("failed") or call.get("error_category")) or type(call.get("cached")) is not bool


def unknown_call_cost(call):
    return bool(call.get("usage_unknown")) or not all(
        numeric(call.get(f)) for f in ("cost_yuan", "cost_yuan_nominal"))


def unknown_cost(row):
    calls = row.get("llm_calls")
    return bool(row.get("cost_unknown") or row.get("unknown_cost_calls", 0)) or (
        isinstance(calls, list) and any(unknown_call_cost(c) for c in calls if isinstance(c, dict)))


def total_cost(rows, field):
    """A numeric runner cost with cost_unknown=true is a floor, not a total."""
    values = [row.get(field) for row in rows]
    if not values or any(unknown_cost(row) for row in rows) or not all(numeric(v) for v in values):
        return None
    return sum(values)


def cost_floor(rows, field):
    # Missing historical costs do not imply a recorded zero lower bound.
    values = [row.get(field + "_lower_bound", row.get(field)) for row in rows]
    return sum(values) if values and all(numeric(v) for v in values) else None


def call_counts(calls):
    """llm_calls excludes failures; call_records includes them. Retries are separate."""
    complete = [c for c in calls if not failed(c)]
    attempts = [0 if c.get("cached") is True else c.get("attempts") for c in calls]
    return {
        "call_records": len(calls),
        "llm_calls": len(complete),
        "api_calls": sum(c.get("cached") is False for c in complete),
        "cache_hits": sum(c.get("cached") is True for c in complete),
        "failed_calls": len(calls) - len(complete),
        "request_attempts": sum(attempts) if all(type(n) is int and n >= 0 for n in attempts) else None,
        "unknown_cost_calls": sum(unknown_call_cost(c) for c in calls),
    }
