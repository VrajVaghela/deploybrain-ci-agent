"""Per-incident telemetry aggregation and best-effort CloudWatch publishing."""

import logging
import math
import os
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Protocol
from urllib.parse import quote

import boto3
from botocore.config import Config

from deploybrain.agent.meter import Rates

from .projections import EventRow, IncidentDetail, TelemetryRow

logger = logging.getLogger("deploybrain.observability")


class Publisher(Protocol):
    def publish(self, detail: IncidentDetail, row: TelemetryRow) -> bool: ...


def percentile(values: Sequence[int | float], pct: float) -> float | None:
    """Nearest-rank percentile over a sequence; None when empty."""
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, math.ceil(pct * len(ordered)) - 1)
    return float(ordered[idx])


def rates_from_env() -> Rates | None:
    """Read BEDROCK_* pricing env vars into Rates; never invent prices."""
    raw_in = os.environ.get("BEDROCK_INPUT_NANOS", "").strip()
    raw_out = os.environ.get("BEDROCK_OUTPUT_NANOS", "").strip()
    raw_as_of = os.environ.get("BEDROCK_RATES_AS_OF", "").strip()
    if not raw_in or not raw_out or not raw_as_of:
        return None
    try:
        return Rates(
            as_of=date.fromisoformat(raw_as_of),
            input_nanos=int(raw_in),
            output_nanos=int(raw_out),
        )
    except ValueError:
        return None


def incident_metrics(
    detail: IncidentDetail,
    events: Sequence[EventRow],
    rates: Rates | None,
) -> TelemetryRow:
    """Compute e2e latency, per-stage durations, token totals, and exact nanos cost."""
    e2e_ms: int | None = None
    if detail.finished_at is not None:
        e2e_ms = max(0, int((detail.finished_at - detail.received_at).total_seconds() * 1000))

    stage_ms: dict[str, int] = {}
    for prev, curr in zip(detail.transitions, detail.transitions[1:]):
        delta = max(0, int((curr.at - prev.at).total_seconds() * 1000))
        stage_ms[prev.to_state] = stage_ms.get(prev.to_state, 0) + delta

    by_ordinal: dict[int, tuple[int | None, int | None]] = {}
    for ev in events:
        if ev.usage_ordinal is not None:
            by_ordinal[ev.usage_ordinal] = (ev.input_tokens, ev.output_tokens)

    requests = len(by_ordinal)
    if requests == 0:
        input_tokens: int | None = 0
        output_tokens: int | None = 0
        cost_nanos: int | None = 0 if rates is not None else None
    else:
        all_known = all(in_t is not None and out_t is not None for in_t, out_t in by_ordinal.values())
        known_in = [in_t for in_t, _ in by_ordinal.values() if in_t is not None]
        known_out = [out_t for _, out_t in by_ordinal.values() if out_t is not None]
        input_tokens = sum(known_in) if known_in else None
        output_tokens = sum(known_out) if known_out else None
        if all_known and rates is not None and input_tokens is not None and output_tokens is not None:
            cost_nanos = rates.cost(input_tokens, output_tokens)
        else:
            cost_nanos = None

    return TelemetryRow(
        e2e_ms=e2e_ms,
        stage_ms=stage_ms,
        requests=requests,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_nanos=cost_nanos,
        rates_as_of=rates.as_of.isoformat() if rates is not None else None,
        published_at=None,
    )


class NullPublisher:
    """Local default publisher that performs no AWS calls."""

    def publish(self, detail: IncidentDetail, row: TelemetryRow) -> bool:
        return False


class CloudWatchPublisher:
    """Best-effort single-call CloudWatch metric publisher off the hot path."""

    def __init__(
        self,
        client=None,
        *,
        namespace: str = "DeployBrain",
        region: str | None = None,
    ) -> None:
        self.namespace = namespace
        self.region = region or os.environ.get("AWS_REGION", "us-east-1")
        self._client = client

    def _get_client(self):
        if self._client is None:
            self._client = boto3.client(
                "cloudwatch",
                region_name=self.region,
                config=Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 1}),
            )
        return self._client

    def build_metric_data(self, detail: IncidentDetail, row: TelemetryRow) -> list[dict]:
        ns_dim = {"Name": "Namespace", "Value": detail.namespace}
        metrics: list[dict] = []
        if row.e2e_ms is not None:
            metrics.append({
                "MetricName": "EndToEndLatency",
                "Dimensions": [ns_dim],
                "Value": float(row.e2e_ms),
                "Unit": "Milliseconds",
            })
        for stage, ms in row.stage_ms.items():
            metrics.append({
                "MetricName": "StageLatency",
                "Dimensions": [ns_dim, {"Name": "Stage", "Value": stage}],
                "Value": float(ms),
                "Unit": "Milliseconds",
            })
        if row.input_tokens is not None:
            metrics.append({
                "MetricName": "InputTokens",
                "Dimensions": [ns_dim],
                "Value": float(row.input_tokens),
                "Unit": "Count",
            })
        if row.output_tokens is not None:
            metrics.append({
                "MetricName": "OutputTokens",
                "Dimensions": [ns_dim],
                "Value": float(row.output_tokens),
                "Unit": "Count",
            })
        if row.cost_nanos is not None:
            metrics.append({
                "MetricName": "EstimatedCostUSD",
                "Dimensions": [ns_dim],
                "Value": row.cost_nanos / 1_000_000_000,
                "Unit": "None",
            })
        outcome = detail.reason or detail.state
        metrics.append({
            "MetricName": "IncidentOutcome",
            "Dimensions": [ns_dim, {"Name": "Outcome", "Value": outcome}],
            "Value": 1.0,
            "Unit": "Count",
        })
        if detail.validation is not None:
            for chk in detail.validation.checks:
                if chk.result == "fail":
                    metrics.append({
                        "MetricName": "CheckFailed",
                        "Dimensions": [ns_dim, {"Name": "Check", "Value": chk.code}],
                        "Value": 1.0,
                        "Unit": "Count",
                    })
        return metrics

    def publish(self, detail: IncidentDetail, row: TelemetryRow) -> bool:
        try:
            data = self.build_metric_data(detail, row)
            if not data:
                return False
            self._get_client().put_metric_data(Namespace=self.namespace, MetricData=data)
            logger.info(
                "cloudwatch published incident_id=%s metrics=%d",
                detail.incident_id,
                len(data),
            )
            return True
        except Exception as exc:
            logger.warning(
                "cloudwatch publish failed incident_id=%s error=%s",
                detail.incident_id,
                type(exc).__name__,
            )
            return False


def publisher_from_env() -> Publisher:
    if os.environ.get("CLOUDWATCH_ENABLED") == "1":
        return CloudWatchPublisher(region=os.environ.get("AWS_REGION", "us-east-1"))
    return NullPublisher()


def cloudwatch_console_url(region: str | None = None, namespace: str = "DeployBrain") -> str:
    reg = region or os.environ.get("AWS_REGION", "us-east-1")
    return f"https://{reg}.console.aws.amazon.com/cloudwatch/home?region={reg}#metricsV2:graph=~();namespace={quote(namespace)}"


__all__ = [
    "CloudWatchPublisher",
    "NullPublisher",
    "Publisher",
    "cloudwatch_console_url",
    "incident_metrics",
    "percentile",
    "publisher_from_env",
    "rates_from_env",
]
