"""The ingestion service. Reads never start work; only a verified delivery does."""

import logging
import os
import threading
from collections import deque

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException

from deploybrain.contracts import Handoff

from .github_logs import fetch_run_log
from .investigation import investigate_incident
from .storage import archive_raw_log
from .webhook import FailedRun, collect as collect_log, failed_run, signature_ok, webhook_router

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("deploybrain.ingestion")

app = FastAPI(title="DeployBrain ingestion")
try:
    from deploybrain.observability.api import router as observability_router
except ImportError:
    logger.info("observability extra not installed; /api/v1 not mounted")
else:
    app.include_router(observability_router)


class Deliveries:
    """Delivery IDs already accepted. GitHub retries, and a retry is not new work.

    Bounded, because a long-running service must not grow a set forever. One
    process only: the durable ledger is Track A's next milestone.
    """

    def __init__(self, capacity: int = 1024):
        self.capacity = capacity
        self._seen: dict[str, str | None] = {}
        self._order: deque[str] = deque()
        self._lock = threading.Lock()

    def claim(self, delivery_id: str | None, digest: str | None = None) -> bool:
        """True the first time a delivery is seen, False on every repeat."""
        if not delivery_id:
            return True
        with self._lock:
            if delivery_id in self._seen:
                if self._seen[delivery_id] != digest:
                    raise HTTPException(409, "conflicting delivery")
                return False
            self._seen[delivery_id] = digest
            self._order.append(delivery_id)
            if len(self._order) > self.capacity:
                self._seen.pop(self._order.popleft())
            return True


deliveries = Deliveries()


def _ledger():
    """A ledger for this incident, or None when unconfigured or unreachable."""
    if not os.environ.get("DATABASE_URL"):
        return None
    try:
        from deploybrain.observability.schema import create_schema
        from deploybrain.observability.store import Store

        store = Store.from_env()
        create_schema(store.engine)
        return store
    except Exception as error:
        logger.error("ledger unavailable: %s", type(error).__name__)
        return None


def _opened(store, run: FailedRun, log, s3_key: str | None, raw: str) -> bool:
    """Record the delivery and open the incident. False means do no further work."""
    try:
        from deploybrain.observability.wiring import observe_delivery

        _, status = observe_delivery(store, run.delivery_id, run.body_sha256, log, s3_key, raw)
        return status == "new"
    except Exception as error:
        # A ledger that cannot open the incident must not stop it being handled.
        logger.error("ledger write failed: delivery %s", type(error).__name__)
        return True


def _record(store, what: str, name: str, *args) -> None:
    """A ledger write records an incident; it never ends one."""
    if store is None:
        return
    try:
        from deploybrain.observability import wiring

        getattr(wiring, name)(store, *args)
    except Exception as error:
        logger.error("ledger write failed: %s %s", what, type(error).__name__)


def _outcome(log, route, store):
    """The incident's terminal outcome. Raises nothing."""
    events = None
    if store is not None:
        try:
            from deploybrain.observability.wiring import events_for

            events = events_for(store)
        except Exception:
            events = None

    def attempted() -> None:
        if store is not None:
            store.transition(log.incident_id, "investigating")

    try:
        return investigate_incident(log, route, events=events, on_attempt=attempted)
    except Exception as error:
        logger.error("investigation failed: incident_id=%s %s", log.incident_id, type(error).__name__)
        return Handoff("model_unavailable", log.evidence_ids)


def collect(run: FailedRun) -> None:
    """Retrieve the run's log, clean it, route it and carry it to an outcome."""
    try:
        collection = collect_log(run, lambda item: fetch_run_log(item.repo, item.workflow_run_id))
    except httpx.HTTPError as error:
        logger.error("log retrieval failed: run_id=%s %s", run.workflow_run_id, type(error).__name__)
        return
    log, raw = collection.log, collection.raw
    s3_key: str | None = None
    try:
        uri = archive_raw_log(log.incident_id, raw)
        logger.info("archived incident_id=%s %s", log.incident_id, uri)
        parts = uri.split("/", 3)
        s3_key = parts[3] if len(parts) == 4 else uri
    except Exception as error:
        # The archive serves replay, not the investigation. Losing it must not
        # stop the incident, but it must be visible.
        logger.error("archive failed: incident_id=%s %s", log.incident_id, type(error).__name__)
    logger.info(
        "cleaned incident_id=%s raw=%d text=%d reduction=%.1f%% failing_path=%s cleaner=%s",
        log.incident_id, len(raw), len(log.text),
        100 * (1 - len(log.text) / len(raw)) if raw else 0.0,
        log.failing_path, log.cleaner_version,
    )
    store = _ledger() if run.delivery_id and run.body_sha256 else None
    try:
        if store is not None and not _opened(store, run, log, s3_key, raw):
            logger.info("incident %s already recorded", log.incident_id)
            return
        # The model scores the window itself, never the worker's truncated copy.
        try:
            route = collection.route()
        except Exception as error:
            # An unreadable or missing model is a handoff, not a lost incident.
            logger.error("routing failed: incident_id=%s %s", log.incident_id, type(error).__name__)
            _record(store, "outcome", "observe_outcome", log.incident_id,
                    Handoff("model_unavailable", log.evidence_ids))
            return
        logger.info(
            "routed incident_id=%s category=%s confidence=%s eligible=%s reason=%s",
            route.incident_id, route.category, route.confidence, route.eligible, route.reason,
        )
        _record(store, "route", "observe_route", route)
        outcome = _outcome(log, route, store)
        logger.info(
            "outcome incident_id=%s %s reason=%s",
            log.incident_id, type(outcome).__name__, getattr(outcome, "reason", None),
        )
        _record(store, "outcome", "observe_outcome", log.incident_id, outcome)
    finally:
        if store is not None:
            store.engine.dispose()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def accept(run: FailedRun, tasks: BackgroundTasks) -> bool:
    if not deliveries.claim(run.delivery_id, run.body_sha256):
        return False
    tasks.add_task(collect, run)
    return True


app.include_router(webhook_router(accept))
