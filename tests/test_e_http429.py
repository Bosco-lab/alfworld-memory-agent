"""Transport coverage and rerun accounting; these tests send no API requests."""
from copy import deepcopy

import pytest

from eval.accounting import http_429_counts
from eval.cli import aggregate, trajectory_summary, validate
from eval.memory_audit import audit
from tests.test_eval import episode, trace
from tests.test_e_handoff_audit import memory_row


def test_success_failure_and_cache_use_transport_denominator():
    result = http_429_counts([
        dict(cached=False, attempts=3, http_429_count=2),
        dict(cached=False, failed=True, attempts=5, http_429_count=4),
        dict(cached=True, attempts=99, http_429_count=99),
    ], calls=True)
    assert result == dict(http_429_count=6, http_429_unknown=False,
        http_429_unknown_calls=0, http_429_rate=6 / 8,
        http_429_request_attempts=8, http_429_request_attempts_lower_bound=8)


@pytest.mark.parametrize("row", [dict(attempts=1), dict(http_429_count=0),
    dict(attempts=True, http_429_count=0), dict(attempts=1, http_429_count=-1),
    dict(attempts=1, http_429_count=2), dict(attempts=1, http_429_count=False)])
def test_missing_or_invalid_history_does_not_become_zero_rate(row):
    result = http_429_counts([dict(cached=False, **row)], calls=True)
    assert result["http_429_unknown"]
    assert result["http_429_rate"] is None


def test_zero_attempts_and_old_cache_metadata_are_not_network_exposure():
    for calls in ([], [dict(cached=True)], [dict(cached=False, attempts=0, http_429_count=0)]):
        result = http_429_counts(calls, calls=True)
        assert not result["http_429_unknown"]
        assert result["http_429_rate"] is None
        assert result["http_429_count"] == 0


def test_failed_attempt_retained_after_success_and_rate_is_not_mean():
    first = episode(status="infra_failure", request_attempts=9, http_429_count=3,
                    http_429_unknown=False, http_429_unknown_calls=0)
    last = episode(request_attempts=1, http_429_count=0,
                   http_429_unknown=False, http_429_unknown_calls=0)
    group = aggregate([first, last])[0]
    assert group["episodes"] == 1
    assert group["recorded_attempt_http_429_count"] == 3
    assert group["recorded_attempt_http_429_rate"] == .3
    assert group["recorded_attempt_http_429_request_attempts"] == 10
    old = episode(status="infra_failure", request_attempts=5)
    group = aggregate([old, last])[0]
    assert group["recorded_attempt_http_429_unknown"]
    assert group["recorded_attempt_http_429_rate"] is None


def test_summary_unknown_flags_and_missing_attempts_propagate():
    row = dict(request_attempts=4, http_429_count=1, http_429_unknown=True,
               http_429_unknown_calls=2)
    result = http_429_counts([row])
    assert result["http_429_count"] == 1  # known floor, not a complete count
    assert result["http_429_unknown_calls"] == 2
    assert result["http_429_rate"] is None
    row.pop("request_attempts")
    result = http_429_counts([row])
    assert result["http_429_request_attempts"] is None
    assert result["http_429_request_attempts_lower_bound"] == 0


def test_top_level_calls_are_authoritative_and_nested_copies_not_doubled():
    rows = trace()
    for row in rows:
        row["repaired"] = False
        row["llm_calls"] = deepcopy(row["generation"]["llm_calls"])
        for call in row["llm_calls"]:
            call.update(attempts=2, http_429_count=1)
    result = trajectory_summary(rows, max_steps=len(rows))[0]
    actual_calls = [c for r in rows for c in r["llm_calls"] if not c["cached"]]
    assert result["http_429_count"] == len(actual_calls)
    assert result["http_429_request_attempts"] == len(actual_calls) * 2
    assert result["http_429_rate"] == .5
    assert not validate([result], "summary")


@pytest.mark.parametrize("changes", [dict(http_429_count=-1), dict(http_429_count=True),
    dict(http_429_count=3, request_attempts=2),
    dict(http_429_count=1, request_attempts=2, http_429_rate=.1),
    dict(http_429_count=1, request_attempts=2, http_429_unknown=True, http_429_rate=.5),
    dict(http_429_unknown=False, http_429_unknown_calls=1)])
def test_inconsistent_summary_counters_are_rejected(changes):
    assert validate([episode(**changes)], "summary")


def test_memory_audit_exposes_old_unknown_and_new_cache_only_zero():
    row = memory_row()
    row["llm_calls"][0].update(cached=False, attempts=1)
    result = audit([row])["groups"][0]
    assert result["http_429_unknown"]
    assert result["http_429_rate"] is None
    row["llm_calls"][0]["cached"] = True
    result = audit([row])["groups"][0]
    assert not result["http_429_unknown"]
    assert result["http_429_request_attempts"] == 0
    assert result["http_429_rate"] is None
