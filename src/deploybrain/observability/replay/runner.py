"""Deterministic offline bundle replay runner (namespace='replay')."""

from datetime import timedelta

from sqlalchemy import select

from deploybrain.agent.loop import investigate
from deploybrain.agent.meter import Rates
from deploybrain.contracts import Candidate, Handoff
from deploybrain.observability.events import LedgerEvents
from deploybrain.observability.schema import incidents
from deploybrain.observability.store import Store
from deploybrain.observability.telemetry import Publisher
from deploybrain.policy.validation import validate

from .bundle import Bundle
from .ports import build_bundle_ports


def _next_replay_suffix(store: Store, prefix: str) -> int:
    with store.engine.connect() as conn:
        existing = conn.execute(
            select(incidents.c.incident_id).where(incidents.c.incident_id.like(f"{prefix}-%"))
        ).scalars().all()
    max_n = 0
    for inc_id in existing:
        tail = str(inc_id).removeprefix(f"{prefix}-")
        if tail.isdigit():
            max_n = max(max_n, int(tail))
    return max_n + 1


def replay(
    bundle: Bundle,
    store: Store,
    *,
    publisher: Publisher | None = None,
    rates: Rates | None = None,
) -> str:
    """Run a verified offline bundle through C's real investigate/validate loop."""
    prefix = f"replay-{bundle.bundle_id}"
    n = _next_replay_suffix(store, prefix)
    incident_id = f"{prefix}-{n}"

    data, ports, policy = build_bundle_ports(
        bundle,
        LedgerEvents(store),
        incident_id=incident_id,
        run_attempt=n,
    )
    t0 = ports.clock.now()
    labels = dict(bundle.labels)
    labels.setdefault("bundle_id", bundle.bundle_id)

    store.open_incident(
        data.log,
        incident_id=incident_id,
        namespace="replay",
        labels=labels,
        received_at=t0,
    )
    store.transition(incident_id, "collecting", at=t0 + timedelta(milliseconds=50))
    store.transition(incident_id, "routing", at=t0 + timedelta(milliseconds=100))
    store.record_route(data.route)
    store.transition(incident_id, "investigating", at=t0 + timedelta(milliseconds=150))

    with ports.session:
        result = investigate(data, ports)
        if isinstance(result, Candidate):
            store.transition(incident_id, "validating", at=t0 + timedelta(milliseconds=300))
            val = validate(result, ports, policy=policy, current_head_sha=bundle.current_head_sha)
            store.record_validation(incident_id, val)
            if val.reason == "preview_only":
                store.transition(
                    incident_id,
                    "preview_ready",
                    reason=val.reason,
                    at=t0 + timedelta(milliseconds=400),
                )
            else:
                store.transition(
                    incident_id,
                    "needs_review",
                    reason=val.reason,
                    at=t0 + timedelta(milliseconds=400),
                )
        elif isinstance(result, Handoff):
            store.record_handoff(incident_id, result, at=t0 + timedelta(milliseconds=250))

    store.finalize_telemetry(incident_id, rates=rates, publisher=publisher)
    return incident_id
