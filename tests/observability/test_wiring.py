"""Worker wiring and B10 overhead tests."""

import time

import pytest

from deploybrain.agent.loop import investigate
from deploybrain.contracts import AttemptKey, Candidate, CleanedLog, Route
from deploybrain.observability.events import MemoryEvents
from deploybrain.observability.projections import events_after, incident_detail
from deploybrain.observability.replay.bundle import load
from deploybrain.observability.replay.ports import build_bundle_ports
from deploybrain.observability.store import DeliveryConflict, Store
from deploybrain.observability.wiring import (
    events_for,
    observe_ingest,
    observe_outcome,
    observe_route,
)
from deploybrain.policy.validation import validate


def test_wiring_end_to_end_and_duplicate_conflict(store: Store) -> None:
    log = CleanedLog(
        incident_id="live-wire-1",
        attempt=AttemptKey("1001", "9001", 1),
        repo="org/blanket-drive",
        head_sha="1" * 40,
        failing_path=None,
        text="tests/test_allocation.py:12: AssertionError: can_allocate(12, 12) returned False\n",
        evidence_ids=("E1",),
        cleaner_version="clean-v1",
    )
    body = b'{"action":"completed"}'
    inc_id, status = observe_ingest(store, "del-wire-1", body, log, "logs/live-wire-1.txt", "raw")
    assert inc_id == "live-wire-1"
    assert status == "new"

    # Duplicate delivery is idempotent; conflicting body raises DeliveryConflict
    inc_dup, dup_status = observe_ingest(store, "del-wire-1", body, log, "logs/live-wire-1.txt", "raw")
    assert inc_dup == inc_id
    assert dup_status == "duplicate"
    with pytest.raises(DeliveryConflict):
        observe_ingest(store, "del-wire-1", b'{"tampered":true}', log, "logs/live-wire-1.txt", "raw")

    route = Route(inc_id, "rule_preview", "test_failure", None, None, None, ("E1",), True, None)
    observe_route(store, route)

    bundle = load("pilot-preview")
    data, ports, policy = build_bundle_ports(bundle, events_for(store), incident_id=inc_id, run_attempt=1)
    store.transition(inc_id, "investigating")
    with ports.session:
        res = investigate(data, ports)
        assert isinstance(res, Candidate)
        observe_outcome(store, inc_id, res)
        val = validate(res, ports, policy=policy, current_head_sha=bundle.current_head_sha)
        observe_outcome(store, inc_id, val)

    detail = incident_detail(store, inc_id)
    assert detail is not None
    assert detail.state == "preview_ready"
    assert [t.to_state for t in detail.transitions] == [
        "queued",
        "collecting",
        "routing",
        "investigating",
        "validating",
        "preview_ready",
    ]
    assert len(events_after(store, inc_id, after=0)) == 12


@pytest.mark.perf
def test_b10_ledger_events_overhead_against_memory_events(file_engine) -> None:
    store = Store(file_engine)
    bundle = load("pilot-preview")

    t0 = time.perf_counter()
    for i in range(5):
        data, ports, policy = build_bundle_ports(
            bundle, MemoryEvents(), incident_id=f"mem-{i}", run_attempt=i + 1
        )
        with ports.session:
            cand = investigate(data, ports)
            assert isinstance(cand, Candidate)
            validate(cand, ports, policy=policy, current_head_sha=bundle.current_head_sha)
    mem_ms = (time.perf_counter() - t0) * 1000.0 / 5

    t1 = time.perf_counter()
    for i in range(5):
        inc_id = store.open_incident(
            AttemptKey("1001", "9100", i + 1),
            incident_id=f"led-{i}",
            repo="org/blanket-drive",
            head_sha="1" * 40,
        )
        data, ports, policy = build_bundle_ports(
            bundle, events_for(store), incident_id=inc_id, run_attempt=i + 1
        )
        with ports.session:
            cand = investigate(data, ports)
            assert isinstance(cand, Candidate)
            validate(cand, ports, policy=policy, current_head_sha=bundle.current_head_sha)
    led_ms = (time.perf_counter() - t1) * 1000.0 / 5

    overhead_ms = max(0.0, led_ms - mem_ms)
    pct_of_60s = (overhead_ms / 60_000.0) * 100.0
    print(f"\nB10 (per-incident mean): Memory={mem_ms:.2f}ms, Ledger={led_ms:.2f}ms, overhead={overhead_ms:.2f}ms ({pct_of_60s:.3f}% of 60s)")
    assert pct_of_60s <= 2.0
