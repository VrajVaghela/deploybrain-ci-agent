"""The ingestion service. Reads never start work; only a verified delivery does."""

import json
import logging
from dataclasses import dataclass

from fastapi import FastAPI, Request

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("deploybrain.ingestion")

app = FastAPI(title="DeployBrain ingestion")

FAILED = ("failure", "timed_out")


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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhook")
async def webhook(request: Request) -> dict[str, bool]:
    # A2 verifies the signature over these exact bytes, before they are parsed.
    body = await request.body()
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
    return {"received": True}
