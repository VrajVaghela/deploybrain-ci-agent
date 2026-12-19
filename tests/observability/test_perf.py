"""Performance budget tests B1 (emit_step) and B3 (events_after cursor)."""

import math
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine

from deploybrain.agent.ports import Usage
from deploybrain.contracts import AttemptKey
from deploybrain.observability.events import LedgerEvents
from deploybrain.observability.projections import events_after, list_incidents
from deploybrain.observability.schema import events, incidents
from deploybrain.observability.store import Store


def _nearest_rank(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(pct * len(ordered)) - 1)
    return ordered[idx]


@pytest.mark.perf
def test_b1_emit_step_sqlite_latency(file_engine: Engine) -> None:
    store = Store(file_engine)
    sink = LedgerEvents(store)
    inc_ids = [
        store.open_incident(
            AttemptKey("100", str(500 + i), 1),
            repo="org/demo",
            head_sha="a" * 40,
        )
        for i in range(5)
    ]

    samples_ms: list[float] = []
    for n in range(500):
        inc_id = inc_ids[n % 5]
        t0 = time.perf_counter()
        sink.emit_step(inc_id, "s1", "tool_observed", "read_diff", "ok", ("E1",), 1, Usage(1, 10, 5))
        samples_ms.append((time.perf_counter() - t0) * 1000.0)

    p95 = _nearest_rank(samples_ms, 0.95)
    p99 = _nearest_rank(samples_ms, 0.99)
    print(f"\nB1 (n=500, file SQLite): p95={p95:.2f}ms (<=10), p99={p99:.2f}ms (<=25)")
    assert p95 <= 10.0, f"B1 p95={p95:.2f}ms exceeded 10ms"
    assert p99 <= 25.0, f"B1 p99={p99:.2f}ms exceeded 25ms"


@pytest.mark.perf
def test_b3_events_after_cursor_latency(file_engine: Engine) -> None:
    store = Store(file_engine)
    inc_id = store.open_incident(
        AttemptKey("100", "999", 1),
        repo="org/demo",
        head_sha="a" * 40,
    )
    now = datetime.now(UTC)
    rows = [
        {
            "incident_id": inc_id,
            "seq": seq,
            "session_id": "s1",
            "kind": "tool_observed",
            "tool": "read_diff",
            "summary": "ok",
            "evidence_ids": ["E1"],
            "duration_ms": 1,
            "usage_ordinal": None,
            "input_tokens": None,
            "output_tokens": None,
            "server_time": now,
        }
        for seq in range(1, 10_001)
    ]
    with file_engine.begin() as conn:
        conn.execute(events.insert(), rows)

    samples_ms: list[float] = []
    for _ in range(25):
        t0 = time.perf_counter()
        got = events_after(store, inc_id, after=9990)
        samples_ms.append((time.perf_counter() - t0) * 1000.0)
        assert [e.seq for e in got] == list(range(9991, 10_001))

    assert events_after(store, inc_id, after=10_000) == []
    p95 = _nearest_rank(samples_ms, 0.95)
    print(f"\nB3 (10k events, cursor=9990, n=25): p95={p95:.2f}ms (<=20)")
    assert p95 <= 20.0, f"B3 p95={p95:.2f}ms exceeded 20ms"


@pytest.mark.perf
def test_b4_list_incidents_1k_rows(file_engine: Engine) -> None:
    store = Store(file_engine)
    now = datetime.now(UTC)
    rows = [
        {
            "incident_id": f"inc-{i}",
            "namespace": "replay",
            "repository_id": "100",
            "workflow_run_id": str(i),
            "run_attempt": 1,
            "repo": "org/demo",
            "head_sha": "a" * 40,
            "failing_path": None,
            "state": "preview_ready",
            "reason": "preview_only",
            "next_action": "Review preview.",
            "s3_key": None,
            "archive_sha256": None,
            "cleaner_version": None,
            "raw_chars": None,
            "clean_chars": None,
            "received_at": now,
            "updated_at": now,
            "finished_at": now,
            "labels": {"scripted": True},
        }
        for i in range(1000)
    ]
    with file_engine.begin() as conn:
        conn.execute(incidents.insert(), rows)

    t0 = time.perf_counter()
    got = list_incidents(store, limit=200)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert len(got) == 200
    print(f"\nB4 (list_incidents limit=200, 1k rows): {elapsed_ms:.2f}ms (<=100)")
    assert elapsed_ms <= 100.0, f"B4 {elapsed_ms:.2f}ms exceeded 100ms"
