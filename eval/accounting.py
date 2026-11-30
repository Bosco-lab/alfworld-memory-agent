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


def http_429_counts(records, *, calls=False):
    """Sum transport attempts, never average rates or deduplicate reruns.

    With unknown coverage, numeric counts are known lower bounds only. Cached
    calls contribute zero even if an old cache stored the original metadata.
    Summary records require explicit counters; missing history is not zero.
    """
    count = attempts = unknown = 0
    attempts_unknown = False
    for row in records:
        if calls and row.get("cached") is True:
            continue
        n, a = row.get("http_429_count"), row.get("attempts" if calls else "request_attempts")
        valid_n = type(n) is int and n >= 0
        valid_a = type(a) is int and a >= 0
        if valid_n:
            count += n
        if valid_a:
            attempts += a
        else:
            attempts_unknown = True
        u = row.get("http_429_unknown_calls")
        missing = (not valid_n or not valid_a or (valid_n and valid_a and n > a)
                   or row.get("http_429_unknown") is True
                   or (type(u) is int and u > 0)
                   or ("http_429_unknown" in row and type(row["http_429_unknown"]) is not bool)
                   or ("http_429_unknown_calls" in row and (type(u) is not int or u < 0)))
        if missing:
            unknown += u if type(u) is int and u > 0 else 1
    return {
        "http_429_count": count,
        "http_429_unknown": unknown > 0,
        "http_429_unknown_calls": unknown,
        "http_429_rate": count / attempts if attempts > 0 and not unknown else None,
        "http_429_request_attempts": None if attempts_unknown else attempts,
        "http_429_request_attempts_lower_bound": attempts,
    }
