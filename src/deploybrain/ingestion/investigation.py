"""Track A. Carries an eligible route to a terminal outcome.

Every check that costs nothing runs before the one that costs money. The policy
decides whether the pilot supports an incident at all, and it decides that from
the cleaned log alone, so an unsupported failure is handed off without a single
Bedrock call. Nothing here is enabled by default: with no pilot repository and
no model configured, this module reports a handoff and spends nothing.
"""

import json
import logging
import os
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from deploybrain.agent.bedrock import BedrockProvider
from deploybrain.agent.github import shareable
from deploybrain.agent.loop import investigate
from deploybrain.agent.meter import Meter, Rates
from deploybrain.agent.ports import Clock, Events
from deploybrain.contracts import (
    Candidate, CleanedLog, Handoff, InvestigationInput, Limits, Route, Validation,
)
from deploybrain.policy.allocation import AllocationPolicy
from deploybrain.policy.validation import validate

from .ports_impl import LeaseGuard, SystemClock, build_ports, build_scope, safe_to_share

logger = logging.getLogger("deploybrain.ingestion")

# A model reply is bounded by the Meter, but the request has to be bounded
# before it is sent. Three characters per token is conservative for log text
# and source; the Meter refuses anything above its own ceiling regardless.
CHARS_PER_TOKEN = 3
BOUND_MARGIN = 512

# How long the pilot review stays open once an incident arrives, when no
# explicit cutoff is configured.
REVIEW_WINDOW = timedelta(minutes=15)


def pilot_policy() -> AllocationPolicy | None:
    """The one repository the pilot may attempt, or None when unconfigured."""
    repository_id = os.environ.get("PILOT_REPOSITORY_ID", "").strip()
    repo = os.environ.get("PILOT_REPO", "").strip()
    if not repository_id.isdigit() or "/" not in repo:
        return None
    return AllocationPolicy(repository_id, repo)


def _rates() -> Rates | None:
    """Prices come from configuration. Never invent a rate."""
    raw = (
        os.environ.get("BEDROCK_INPUT_NANOS", "").strip(),
        os.environ.get("BEDROCK_OUTPUT_NANOS", "").strip(),
        os.environ.get("BEDROCK_RATES_AS_OF", "").strip(),
    )
    if not all(raw):
        return None
    try:
        return Rates(date.fromisoformat(raw[2]), int(raw[0]), int(raw[1]))
    except ValueError:
        return None


def input_bound(body: dict) -> int:
    """An upper bound on the request's input tokens, from the bytes themselves."""
    text = json.dumps(body, ensure_ascii=False, allow_nan=False)
    return len(text) // CHARS_PER_TOKEN + BOUND_MARGIN


def _client_for(region: str):
    """A client factory bound to one region, with the SDK's own retries off.

    `_check_client` re-reads every one of these settings before a call, and
    refuses the client when the two timeouts cannot fit the remaining window.
    """
    import boto3
    from botocore.config import Config

    def client_for(seconds_left: float):
        budget = max(2.0, float(seconds_left) - 2.0)
        connect = min(3.0, budget * 0.2)
        return boto3.client(
            "bedrock-runtime",
            region_name=region,
            config=Config(
                region_name=region,
                retries={"total_max_attempts": 1},
                connect_timeout=connect,
                read_timeout=budget - connect,
            ),
        )

    return client_for


def build_provider(scope, clock: Clock, guard) -> BedrockProvider | None:
    """A live provider, or None when the model, region or prices are unconfigured."""
    model_id = os.environ.get("BEDROCK_MODEL_ID", "").strip()
    region = os.environ.get("AWS_REGION", "").strip()
    rates = _rates()
    if not model_id or not region or rates is None:
        return None
    try:
        allowance = int(os.environ.get("BEDROCK_MAX_NANOS", "").strip())
    except ValueError:
        return None
    if allowance <= 0:
        return None
    return BedrockProvider(
        scope=scope, model_id=model_id, region=region, clock=clock, guard=guard,
        meter=Meter(rates, allowance), client_for=_client_for(region),
        input_bound=input_bound, safe_to_share=safe_to_share,
    )


def _closes_at(received: datetime) -> datetime:
    configured = os.environ.get("PILOT_REVIEW_CLOSES_AT", "").strip()
    if configured:
        try:
            parsed = datetime.fromisoformat(configured)
        except ValueError:
            return received + REVIEW_WINDOW
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return received + REVIEW_WINDOW


def investigate_incident(
    log: CleanedLog, route: Route, *, events: Events | None = None,
    clock: Clock | None = None, received: datetime | None = None,
    on_attempt: Callable[[], None] | None = None,
) -> Candidate | Validation | Handoff:
    """One incident's terminal outcome.

    `on_attempt` runs once, immediately before the first model call and after
    every free check has passed, so a caller can record the state change only
    when an attempt is really made.
    """
    if not route.eligible:
        return Handoff(route.reason or "class_review_only", log.evidence_ids)

    policy = pilot_policy()
    if policy is None:
        return Handoff("policy_rejected", log.evidence_ids)

    clock = clock or SystemClock()
    received = received or clock.now()
    scope = build_scope(log, uuid4().hex, policy.path)
    if not policy.applies_to(scope):
        return Handoff("policy_rejected", log.evidence_ids)

    data = InvestigationInput(
        log, route, scope.session_id, scope.allowed_path,
        _closes_at(received), received + timedelta(seconds=60), Limits(),
    )
    # The pilot's only approved edit family. Decided from the cleaned log, so an
    # unsupported failure never reaches the model and never costs anything.
    if not policy.supports(data):
        return Handoff("policy_rejected", log.evidence_ids)
    if not shareable(log.text, safe_to_share):
        return Handoff("tool_denied", log.evidence_ids)
    if not os.environ.get("GITHUB_TOKEN", "").strip():
        return Handoff("tool_denied", log.evidence_ids)

    # One guard for both: the provider rechecks the same lease the ports hold,
    # so a lease lost mid-preparation stops a request already in flight.
    guard = LeaseGuard(scope, clock)
    provider = build_provider(scope, clock, guard)
    if provider is None:
        return Handoff("model_unavailable", log.evidence_ids)

    ports = build_ports(scope, provider, events=events, clock=clock, guard=guard)
    if on_attempt is not None:
        on_attempt()
    with ports.session:
        result = investigate(data, ports)
        if not isinstance(result, Candidate):
            return result
        return validate(result, ports, policy=policy, current_head_sha=log.head_sha)
