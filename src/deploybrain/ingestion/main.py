"""The ingestion service. Reads never start work; only a verified delivery does."""

import hmac
import json
import logging
import os
from dataclasses import dataclass
from hashlib import sha256

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

from .classify_route import build_route
from .github_logs import fetch_run_log
from .preprocessing import build_cleaned_log, extract_error_window

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("deploybrain.ingestion")

app = FastAPI(title="DeployBrain ingestion")

FAILED = ("failure", "timed_out")
SIGNATURE_HEADER = "x-hub-signature-256"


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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhook")
async def webhook(request: Request, tasks: BackgroundTasks) -> dict[str, bool]:
    # The signature covers these exact bytes and is checked before they are parsed.
    body = await request.body()
    if not signature_ok(body, request.headers.get(SIGNATURE_HEADER)):
        logger.warning("delivery rejected: signature did not verify")
        raise HTTPException(status_code=401, detail="invalid signature")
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
