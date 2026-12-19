"""Telemetry, cost calculation, and CloudWatch Stubber tests (including B7)."""

import time
from datetime import UTC, date, datetime, timedelta

import boto3
import pytest
from botocore.stub import ANY, Stubber

from deploybrain.agent.meter import Rates
from deploybrain.agent.ports import Usage
from deploybrain.contracts import AttemptKey
from deploybrain.observability.events import LedgerEvents
from deploybrain.observability.projections import incident_detail, telemetry_summary
from deploybrain.observability.store import Store
from deploybrain.observability.telemetry import (
    CloudWatchPublisher,
    NullPublisher,
    incident_metrics,
    percentile,
    rates_from_env,
)


def test_percentile_nearest_rank_and_empty() -> None:
    assert percentile([], 0.5) is None
    assert percentile([42], 0.95) == 42.0
    assert percentile([10, 20, 30, 40, 50], 0.50) == 30.0
    assert percentile(list(range(1, 101)), 0.95) == 95.0


def test_rates_from_env_never_invents_prices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BEDROCK_INPUT_NANOS", raising=False)
    monkeypatch.delenv("BEDROCK_OUTPUT_NANOS", raising=False)
    monkeypatch.delenv("BEDROCK_RATES_AS_OF", raising=False)
    assert rates_from_env() is None

    monkeypatch.setenv("BEDROCK_INPUT_NANOS", "3000")
    monkeypatch.setenv("BEDROCK_OUTPUT_NANOS", "15000")
    monkeypatch.setenv("BEDROCK_RATES_AS_OF", "2026-12-18")
    rates = rates_from_env()
    assert rates == Rates(as_of=date(2026, 12, 18), input_nanos=3000, output_nanos=15000)


def test_incident_metrics_stage_ms_and_unknown_cost(store: Store) -> None:
    t0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
    inc_id = store.open_incident(
        AttemptKey("1", "10", 1),
        incident_id="inc-tel-1",
        repo="org/demo",
        head_sha="a" * 40,
        received_at=t0,
    )
    store.transition(inc_id, "collecting", at=t0 + timedelta(milliseconds=100))
    store.transition(inc_id, "routing", at=t0 + timedelta(milliseconds=350))
    store.transition(inc_id, "investigating", at=t0 + timedelta(milliseconds=500))
    sink = LedgerEvents(store)
    sink.emit_step(inc_id, "s1", "tool_observed", "read_diff", "ok", ("E1",), 50, Usage(1, 100, 20))
    sink.emit_step(inc_id, "s1", "tool_observed", "read_file", "ok", ("E1", "E2"), 60, Usage(2, 200, 30))
    store.transition(inc_id, "validating", at=t0 + timedelta(milliseconds=800))
    store.transition(inc_id, "preview_ready", reason="preview_only", at=t0 + timedelta(milliseconds=1000))

    rates = Rates(date(2026, 12, 18), 3000, 15000)
    row = store.finalize_telemetry(inc_id, rates=rates, publisher=NullPublisher())
    assert row.e2e_ms == 1000
    assert row.stage_ms == {
        "queued": 100,
        "collecting": 250,
        "routing": 150,
        "investigating": 300,
        "validating": 200,
    }
    assert row.requests == 2
    assert row.input_tokens == 300
    assert row.output_tokens == 50
    assert row.cost_nanos == 300 * 3000 + 50 * 15000
    assert row.published_at is None

    # Missing rates -> cost_nanos is None (unknown)
    row_no_rates = store.finalize_telemetry(inc_id, rates=None, publisher=NullPublisher())
    assert row_no_rates.cost_nanos is None

    # Any request lacking tokens -> cost_nanos is None even when rates are set
    sink.emit_step(inc_id, "s1", "inference_failed", None, "timeout", ("E1",), 3000, Usage(3, None, None))
    row_missing_tok = store.finalize_telemetry(inc_id, rates=rates, publisher=NullPublisher())
    assert row_missing_tok.requests == 3
    assert row_missing_tok.cost_nanos is None

    summary = telemetry_summary(store, namespace="live")
    assert summary.n == 1
    assert summary.unknown_cost_count == 1
    assert summary.e2e_p50_ms == 1000.0


def test_cloudwatch_stubber_single_call_and_unknown_cost_omitted(store: Store) -> None:
    t0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
    inc_id = store.open_incident(
        AttemptKey("1", "11", 1),
        incident_id="inc-cw-1",
        repo="org/demo",
        head_sha="a" * 40,
        namespace="replay",
        received_at=t0,
    )
    store.transition(inc_id, "collecting", at=t0 + timedelta(milliseconds=50))
    store.transition(inc_id, "needs_review", reason="low_confidence", at=t0 + timedelta(milliseconds=250))

    cw = boto3.client("cloudwatch", region_name="us-east-1")
    stubber = Stubber(cw)
    expected_names = [
        "EndToEndLatency",
        "StageLatency",
        "StageLatency",
        "InputTokens",
        "OutputTokens",
        "IncidentOutcome",
    ]

    def _check_metrics(namespace, metric_data):
        assert namespace == "DeployBrain"
        assert [m["MetricName"] for m in metric_data] == expected_names
        assert all(m["Unit"] in ("Milliseconds", "Count") for m in metric_data)
        assert all({"Name": "Namespace", "Value": "replay"} in m["Dimensions"] for m in metric_data)
        return True

    stubber.add_response(
        "put_metric_data",
        {},
        expected_params={"Namespace": "DeployBrain", "MetricData": ANY},
    )
    with stubber:
        pub = CloudWatchPublisher(client=cw, namespace="DeployBrain")
        detail = incident_detail(store, inc_id)
        assert detail is not None
        row = incident_metrics(detail, [], rates=None)
        assert pub.publish(detail, row) is True
        stubber.assert_no_pending_responses()

    # Verify EstimatedCostUSD is omitted when cost_nanos is None, and included when known
    names_unknown = [m["MetricName"] for m in CloudWatchPublisher(client=cw).build_metric_data(detail, row)]
    assert "EstimatedCostUSD" not in names_unknown

    rates = Rates(date(2026, 12, 18), 3000, 15000)
    row_known = incident_metrics(detail, [], rates=rates)
    names_known = [m["MetricName"] for m in CloudWatchPublisher(client=cw).build_metric_data(detail, row_known)]
    assert "EstimatedCostUSD" in names_known


def test_cloudwatch_publisher_exceptions_fail_soft(store: Store) -> None:
    class BrokenCW:
        def put_metric_data(self, **kwargs):
            raise TimeoutError("cloudwatch timed out")

    t0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
    inc_id = store.open_incident(AttemptKey("1", "12", 1), repo="org/demo", head_sha="a" * 40, received_at=t0)
    store.transition(inc_id, "needs_review", reason="review_closed", at=t0 + timedelta(seconds=1))
    row = store.finalize_telemetry(inc_id, publisher=CloudWatchPublisher(client=BrokenCW()))
    assert row.published_at is None


@pytest.mark.perf
def test_b7_zero_aws_calls_inside_emit_step(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def slow_publish(*args, **kwargs):
        nonlocal calls
        calls += 1
        time.sleep(0.5)
        return True

    monkeypatch.setattr(CloudWatchPublisher, "publish", slow_publish)
    monkeypatch.setenv("CLOUDWATCH_ENABLED", "1")

    inc_id = store.open_incident(AttemptKey("1", "13", 1), repo="org/demo", head_sha="a" * 40)
    sink = LedgerEvents(store)
    t0 = time.perf_counter()
    sink.emit_step(inc_id, "s1", "tool_observed", "read_diff", "ok", ("E1",), 5, Usage(1, 10, 5))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert calls == 0
    assert elapsed_ms < 100.0
