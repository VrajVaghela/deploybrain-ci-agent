"""Process one signed fixture atomically, through Gate A only."""

import re
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from sqlalchemy.exc import SQLAlchemyError

from deploybrain.agent.github import shareable
from deploybrain.agent.loop import investigate
from deploybrain.contracts import Candidate, Handoff, InvestigationInput, Limits
from deploybrain.ingestion.classify_route import PILOT_MODEL
from deploybrain.ingestion.ports_impl import build_ports, build_scope, safe_to_share
from deploybrain.ingestion.webhook import FailedRun, collect, webhook_router
from deploybrain.observability.projections import incident_detail
from deploybrain.observability.store import DeliveryConflict, Store
from deploybrain.observability.wiring import events_for, observe_outcome, observe_route
from deploybrain.policy.validation import validate

from .fixtures import CLOSE, HEAD, POLICY, Clock, Fixture

APPLICATION_ID = 0x44424336  # DBC6


def _process(store: Store, run: FailedRun, fixture: Fixture, clock: Clock) -> None:
    inc_id = fixture.incident_id
    labels = {"scripted": True, "simulated_clock": True, "source": "fixture"}
    received = clock.now()
    try:
        collected = collect(run, fixture.read_log, prefix="offline-")
    except Exception:
        store.open_incident(
            run.attempt, incident_id=inc_id, repo=POLICY.repo, head_sha=HEAD,
            namespace="offline", labels=labels, received_at=received,
        )
        store.transition(inc_id, "collecting")
        observe_outcome(store, inc_id, Handoff("log_unavailable", ()))
        return

    log = collected.log
    if (
        log.incident_id != inc_id or log.attempt != fixture.key
        or log.head_sha != HEAD or log.repo != POLICY.repo
    ):
        raise DeliveryConflict("collected identity mismatch")
    # The log may mention arbitrary paths. Persist only the known pilot hint.
    if log.failing_path != "tests/test_allocation.py":
        log = replace(log, failing_path=None)
    store.open_incident(log, namespace="offline", labels=labels, received_at=received)
    store.transition(inc_id, "collecting")
    try:
        route = collected.route(model_path=PILOT_MODEL)
    except Exception:
        store.transition(inc_id, "routing")
        observe_outcome(store, inc_id, Handoff("model_unavailable", log.evidence_ids))
        return
    observe_route(store, route)
    if not route.eligible:
        observe_outcome(store, inc_id, Handoff(route.reason or "class_review_only", log.evidence_ids))
        return
    if not shareable(log.text, safe_to_share):
        observe_outcome(store, inc_id, Handoff("tool_denied", log.evidence_ids))
        return

    scope = build_scope(log, uuid4().hex, POLICY.path)
    data = InvestigationInput(
        log, route, scope.session_id, scope.allowed_path,
        CLOSE, received + timedelta(seconds=60), Limits(),
    )
    store.transition(inc_id, "investigating")
    try:
        transport, provider = fixture.adapters(scope)
        if transport is None or provider is None:
            raise ValueError("missing offline adapter")
    except Exception:
        observe_outcome(store, inc_id, Handoff("fixture_unavailable", log.evidence_ids))
        return
    ports = build_ports(
        scope, provider, transport=transport, clock=clock, events=events_for(store),
    )
    with ports.session:
        result = investigate(data, ports)
        if isinstance(result, Candidate):
            observe_outcome(store, inc_id, result)
            result = validate(result, ports, policy=POLICY, current_head_sha=HEAD)
        observe_outcome(store, inc_id, result)


def offline_app(store: Store, fixture: Fixture, *, secret: str) -> FastAPI:
    """Bind the shared webhook to a single server-selected, exact-attempt fixture."""
    if not secret:
        raise ValueError("a test secret is required")
    app = FastAPI()

    def accept(run: FailedRun, tasks: BackgroundTasks) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", run.delivery_id or "") or not run.body_sha256:
            raise HTTPException(400, "missing or invalid delivery identity")
        clock = Clock(fixture.start)
        try:
            with store.offline_attempt(clock.now) as ledger:
                with ledger.read() as conn:
                    if conn.exec_driver_sql("PRAGMA application_id").scalar_one() != APPLICATION_ID:
                        raise HTTPException(503, "a dedicated offline ledger is required")
                ledger.claim_delivery(run.delivery_id, run.body_sha256)
                if not fixture.matches(run):
                    raise HTTPException(422, "no matching pilot attempt")
                if incident_detail(ledger, fixture.incident_id) is not None:
                    return False
                _process(ledger, run, fixture, clock)
        except DeliveryConflict:
            raise HTTPException(409, "conflicting delivery") from None
        except SQLAlchemyError:
            raise HTTPException(503, "ledger unavailable") from None
        return True

    app.include_router(webhook_router(accept, secret=secret))
    return app
