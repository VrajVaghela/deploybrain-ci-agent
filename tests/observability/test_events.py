"""LedgerEvents and real-flow investigation/validation persistence tests."""

from datetime import UTC

import pytest

from deploybrain.agent.loop import investigate
from deploybrain.agent.ports import Usage
from deploybrain.contracts import Candidate, Check, Handoff, Validation
from deploybrain.observability.events import MAX_SUMMARY_CHARS, LedgerEvents
from deploybrain.observability.projections import events_after, incident_detail
from deploybrain.observability.store import Store, UnknownIncident
from deploybrain.policy.validation import validate

from scripted import HEAD_SHA, build_pilot


def test_ledger_events_seq_utc_and_truncation(store: Store) -> None:
    data_a, _, _ = build_pilot("inc-a", LedgerEvents(store), run_attempt=1)
    data_b, _, _ = build_pilot("inc-b", LedgerEvents(store), run_attempt=2)
    store.open_incident(data_a.log)
    store.open_incident(data_b.log)

    sink = LedgerEvents(store)
    long_msg = "x" * (MAX_SUMMARY_CHARS + 120)
    sink.emit_step("inc-a", "s1", "tool_observed", "read_diff", long_msg, ("E1",), 10, Usage(1, 10, 5))
    sink.emit_step("inc-b", "s2", "tool_observed", "read_diff", "b1", ("E1",), 12, Usage(1, 11, 6))
    sink.emit_step("inc-a", "s1", "tool_observed", "read_file", "a2", ("E1", "E2"), 20, Usage(2, 20, 7))

    ev_a = events_after(store, "inc-a", after=0)
    ev_b = events_after(store, "inc-b", after=0)
    assert [e.seq for e in ev_a] == [1, 2]
    assert [e.seq for e in ev_b] == [1]
    assert len(ev_a[0].summary) == MAX_SUMMARY_CHARS
    assert ev_a[0].server_time.tzinfo == UTC
    assert ev_a[0].usage_ordinal == 1
    assert ev_a[0].input_tokens == 10
    assert ev_a[0].output_tokens == 5


def test_ledger_events_unknown_and_db_failure_raise(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    sink = LedgerEvents(store)
    with pytest.raises(UnknownIncident):
        sink.emit_step("missing", "s1", "tool_observed", "read_diff", "ok", ("E1",), 1, None)

    data, _, _ = build_pilot("inc-fail", sink)
    store.open_incident(data.log)

    def _boom():
        raise RuntimeError("db offline")

    monkeypatch.setattr(store.engine, "begin", _boom)
    with pytest.raises(RuntimeError, match="db offline"):
        sink.emit_step("inc-fail", "s1", "tool_observed", "read_diff", "ok", ("E1",), 1, None)


def test_real_flow_grounded_preview(store: Store) -> None:
    sink = LedgerEvents(store)
    data, ports, policy = build_pilot("inc-preview", sink, read_target=True)
    store.open_incident(data.log)
    store.record_route(data.route)
    for st in ("collecting", "routing", "investigating"):
        store.transition(data.log.incident_id, st)

    with ports.session:
        result = investigate(data, ports)
        assert isinstance(result, Candidate)
        store.transition(data.log.incident_id, "validating")
        val = validate(result, ports, policy=policy, current_head_sha=HEAD_SHA)

    assert val.reason == "preview_only"
    assert val.safe_diff is not None
    store.record_validation(data.log.incident_id, val)
    store.transition(data.log.incident_id, "preview_ready", reason=val.reason)

    ev = events_after(store, "inc-preview", after=0)
    assert [(e.kind, e.tool) for e in ev[:3]] == [
        ("tool_observed", "read_diff"),
        ("tool_observed", "read_file"),
        ("candidate_received", "propose_fix"),
    ]
    check_events = ev[3:]
    assert len(check_events) == 9
    assert all(e.kind == "check_result" for e in check_events)
    for idx, e in enumerate(check_events, start=1):
        assert e.summary.startswith(f"V{idx} pass")

    detail = incident_detail(store, "inc-preview")
    assert detail is not None
    assert detail.state == "preview_ready"
    assert detail.validation is not None
    assert detail.validation.safe_diff is not None
    assert detail.validation.ci == "unknown"
    assert [c.code for c in detail.validation.checks] == [f"V{i}" for i in range(1, 10)]


def test_real_flow_unread_target_hides_diff(store: Store) -> None:
    sink = LedgerEvents(store)
    data, ports, policy = build_pilot("inc-unread", sink, read_target=False)
    store.open_incident(data.log)
    store.record_route(data.route)
    for st in ("collecting", "routing", "investigating"):
        store.transition(data.log.incident_id, st)

    with ports.session:
        result = investigate(data, ports)
        assert isinstance(result, Candidate)
        store.transition(data.log.incident_id, "validating")
        val = validate(result, ports, policy=policy, current_head_sha=HEAD_SHA)

    assert val.reason == "policy_rejected"
    assert [(c.code, c.result) for c in val.checks] == [
        ("V1", "pass"),
        ("V2", "pass"),
        ("V3", "fail"),
        ("V4", "skipped"),
        ("V5", "skipped"),
        ("V6", "skipped"),
        ("V7", "skipped"),
        ("V8", "skipped"),
        ("V9", "skipped"),
    ]

    store.record_validation(data.log.incident_id, val)
    store.transition(data.log.incident_id, "needs_review", reason=val.reason)

    detail = incident_detail(store, "inc-unread")
    assert detail is not None
    assert detail.state == "needs_review"
    assert detail.validation is not None
    assert detail.validation.safe_diff is None

    # Even if a caller passes a non-null safe_diff with a refusal reason, Store strips it.
    sneaky = Validation(
        checks=(Check("V3", "fail", "Unread target."),),
        candidate_digest="abc",
        safe_diff="--- a/secret\n+++ b/secret\n",
        evidence_ids=("E1",),
        reason="policy_rejected",
        policy_version="allocation-v1",
    )
    store.record_validation(data.log.incident_id, sneaky)
    detail_after = incident_detail(store, "inc-unread")
    assert detail_after is not None and detail_after.validation is not None
    assert detail_after.validation.safe_diff is None


def test_fail_closed_sink_raises_yields_session_lost(store: Store) -> None:
    class ExplodingSink:
        def emit_step(self, incident_id, session_id, kind, tool, summary, evidence_ids, duration_ms, usage) -> None:
            raise RuntimeError("disk full")

    data, ports, _ = build_pilot("inc-boom", ExplodingSink())
    store.open_incident(data.log)
    store.transition("inc-boom", "collecting")
    store.transition("inc-boom", "routing")
    store.transition("inc-boom", "investigating")

    with ports.session:
        result = investigate(data, ports)

    assert isinstance(result, Handoff)
    assert result.reason == "session_lost"
    store.record_handoff("inc-boom", result)
    detail = incident_detail(store, "inc-boom")
    assert detail is not None
    assert detail.state == "needs_review"
    assert detail.reason == "session_lost"
    assert detail.next_action == "Human triage."
