"""Worker integration helpers ready for Track A's ingestion/main.py."""

from hashlib import sha256
from typing import Literal

from deploybrain.agent.meter import Rates
from deploybrain.contracts import Candidate, CleanedLog, Handoff, Route, Validation

from .events import LedgerEvents
from .store import Store
from .telemetry import Publisher


def observe_ingest(
    store: Store,
    delivery_id: str,
    body: bytes,
    log: CleanedLog,
    s3_key: str | None,
    raw_log: str,
) -> tuple[str, Literal["new", "duplicate"]]:
    """Claim delivery, open incident idempotently, and record archive metadata."""
    status = store.claim_delivery(delivery_id, sha256(body).hexdigest())
    incident_id = store.open_incident(log, namespace="live")
    if status == "new":
        store.transition(incident_id, "collecting")
        if s3_key is not None:
            archive_sha = sha256(raw_log.encode("utf-8")).hexdigest()
            store.record_archive(incident_id, s3_key, archive_sha, len(raw_log), len(log.text))
    return incident_id, status


def observe_route(store: Store, route: Route) -> None:
    """Advance incident to routing and persist the B classifier Route."""
    store.transition(route.incident_id, "routing")
    store.record_route(route)


def events_for(store: Store) -> LedgerEvents:
    """Return a fail-closed LedgerEvents sink for build_ports(events=...)."""
    return LedgerEvents(store)


def observe_outcome(
    store: Store,
    incident_id: str,
    result: Candidate | Validation | Handoff,
    *,
    rates: Rates | None = None,
    publisher: Publisher | None = None,
) -> None:
    """Persist validation/handoff outcome and finalize telemetry on terminal states."""
    if isinstance(result, Candidate):
        store.transition(incident_id, "validating")
        return
    if isinstance(result, Validation):
        store.record_validation(incident_id, result)
        target = "preview_ready" if result.reason == "preview_only" else "needs_review"
        store.transition(incident_id, target, reason=result.reason)
        store.finalize_telemetry(incident_id, rates=rates, publisher=publisher)
        return
    if isinstance(result, Handoff):
        store.record_handoff(incident_id, result)
        store.finalize_telemetry(incident_id, rates=rates, publisher=publisher)
        return
    raise TypeError(f"unexpected outcome type: {type(result).__name__}")
