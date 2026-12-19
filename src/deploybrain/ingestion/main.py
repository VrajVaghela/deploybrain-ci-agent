"""The ingestion service. Reads never start work; only a verified delivery does."""

import hmac
import json
import logging
import os
import threading
from collections import deque
from dataclasses import dataclass
from hashlib import sha256

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response

from .classify_route import build_route
from .github_logs import fetch_run_log
from .preprocessing import build_cleaned_log, extract_error_window
from .storage import archive_raw_log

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

FAILED = ("failure", "timed_out")
SIGNATURE_HEADER = "x-hub-signature-256"
DELIVERY_HEADER = "x-github-delivery"


class Deliveries:
    """Delivery IDs already accepted. GitHub retries, and a retry is not new work.

    Bounded, because a long-running service must not grow a set forever. One
    process only: the durable ledger is Track A's next milestone.
    """

    def __init__(self, capacity: int = 1024):
        self.capacity = capacity
        self._seen: set[str] = set()
        self._order: deque[str] = deque()
        self._lock = threading.Lock()

    def claim(self, delivery_id: str | None) -> bool:
        """True the first time a delivery is seen, False on every repeat."""
        if not delivery_id:
            return True
        with self._lock:
            if delivery_id in self._seen:
                return False
            self._seen.add(delivery_id)
            self._order.append(delivery_id)
            if len(self._order) > self.capacity:
                self._seen.discard(self._order.popleft())
            return True


deliveries = Deliveries()


def signature_ok(body: bytes, header: str | None) -> bool:
    """Constant-time check of the delivery against the configured secret.

    An unconfigured secret accepts nothing: the service must never treat an
    unsigned delivery as authentic.
    """
    secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
    if not secret or not header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, sha256).hexdigest()
    return hmac.compare_digest(expected.encode("ascii"), header.encode("utf-8"))


@dataclass(frozen=True)
class FailedRun:
    """A completed workflow run that did not pass, identified for one attempt."""

    repository_id: str
    workflow_run_id: str
    run_attempt: int
    repo: str
    head_sha: str


def failed_run(payload: dict) -> FailedRun | None:
    """Identify a failed completion. Any other delivery, or a malformed one, is None."""
    run = payload.get("workflow_run")
    repository = payload.get("repository")
    if payload.get("action") != "completed" or not isinstance(run, dict):
        return None
    if not isinstance(repository, dict) or run.get("conclusion") not in FAILED:
        return None
    try:
        return FailedRun(
            repository_id=str(repository["id"]),
            workflow_run_id=str(run["id"]),
            run_attempt=int(run["run_attempt"]),
            repo=repository["full_name"],
            head_sha=run["head_sha"],
        )
    except (KeyError, TypeError, ValueError):
        return None


def collect(run: FailedRun) -> None:
    """Retrieve the run's log and clean it, after the delivery is acknowledged."""
    try:
        raw = fetch_run_log(run.repo, run.workflow_run_id)
    except httpx.HTTPError as error:
        logger.error("log retrieval failed: run_id=%s %s", run.workflow_run_id, type(error).__name__)
        return
    log = build_cleaned_log(
        run.repository_id, run.workflow_run_id, run.run_attempt, run.repo, run.head_sha, raw,
    )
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
    # The model scores the window itself, never the worker's truncated copy.
    route = build_route(log, extract_error_window(raw))
    logger.info(
        "routed incident_id=%s category=%s confidence=%s eligible=%s reason=%s",
        route.incident_id, route.category, route.confidence, route.eligible, route.reason,
    )
    if os.environ.get("DATABASE_URL"):
        try:
            from deploybrain.observability.schema import create_schema
            from deploybrain.observability.store import Store
            from deploybrain.observability.wiring import observe_ingest, observe_route

            store = Store.from_env()
            try:
                create_schema(store.engine)
                observe_ingest(store, f"run-{log.incident_id}", b"", log, s3_key, raw)
                observe_route(store, route)
            finally:
                store.engine.dispose()
        except Exception as error:
            logger.error("observability write failed incident_id=%s: %s", log.incident_id, error)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhooks/github", status_code=202)
@app.post("/webhook", status_code=202)
async def webhook(
    request: Request, response: Response, tasks: BackgroundTasks
) -> dict[str, bool]:
    # The signature covers these exact bytes and is checked before they are parsed.
    body = await request.body()
    if not signature_ok(body, request.headers.get(SIGNATURE_HEADER)):
        logger.warning("delivery rejected: signature did not verify")
        raise HTTPException(status_code=401, detail="invalid signature")
    delivery_id = request.headers.get(DELIVERY_HEADER)
    if not deliveries.claim(delivery_id):
        logger.info("delivery %s already handled", delivery_id)
        response.status_code = 200
        return {"duplicate": True}
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    run = failed_run(payload) if isinstance(payload, dict) else None
    if run is None:
        logger.info("delivery ignored: not a failed workflow run")
    else:
        logger.info(
            "failed run repository_id=%s workflow_run_id=%s run_attempt=%d repo=%s head_sha=%s",
            run.repository_id, run.workflow_run_id, run.run_attempt, run.repo, run.head_sha,
        )
        tasks.add_task(collect, run)
    return {"received": True}
