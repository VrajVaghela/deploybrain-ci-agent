"""Shared verified intake and collection. The application supplies all I/O."""

import hmac
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from deploybrain.agent.authority import is_sha
from deploybrain.contracts import AttemptKey, CleanedLog, Route

from .classify_route import build_route
from .preprocessing import build_cleaned_log, extract_error_window

SIGNATURE_HEADER = "x-hub-signature-256"
DELIVERY_HEADER = "x-github-delivery"


@dataclass(frozen=True)
class FailedRun:
    repository_id: str
    workflow_run_id: str
    run_attempt: int
    repo: str
    head_sha: str
    delivery_id: str | None = None
    body_sha256: str | None = None

    @property
    def attempt(self) -> AttemptKey:
        return AttemptKey(self.repository_id, self.workflow_run_id, self.run_attempt)


def signature_ok(body: bytes, header: str | None, *, secret: str | None = None) -> bool:
    if secret is None:
        secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
    if not secret or not header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, sha256).hexdigest()
    return hmac.compare_digest(expected.encode("ascii"), header.encode("utf-8"))


def failed_run(payload: dict) -> FailedRun | None:
    """A failed completion with one unambiguous attempt and commit."""
    run = payload.get("workflow_run")
    repository = payload.get("repository")
    if payload.get("action") != "completed" or not isinstance(run, dict):
        return None
    if not isinstance(repository, dict) or run.get("conclusion") not in ("failure", "timed_out"):
        return None
    ids = (repository.get("id"), run.get("id"), run.get("run_attempt"))
    if any(type(n) is not int or n <= 0 for n in ids):
        return None
    repo = repository.get("full_name")
    if not isinstance(repo, str) or not repo or not is_sha(run.get("head_sha")):
        return None
    return FailedRun(str(ids[0]), str(ids[1]), ids[2], repo, run["head_sha"])


def webhook_router(
    accept: Callable[[FailedRun, BackgroundTasks], bool], *, secret: str | None = None,
) -> APIRouter:
    """Check the original bytes before parsing or claiming the delivery."""
    router = APIRouter()

    @router.post("/webhooks/github", status_code=202)
    @router.post("/webhook", status_code=202)
    async def webhook(
        request: Request, response: Response, tasks: BackgroundTasks
    ) -> dict[str, bool]:
        body = await request.body()
        if not signature_ok(body, request.headers.get(SIGNATURE_HEADER), secret=secret):
            raise HTTPException(status_code=401, detail="invalid signature")
        try:
            payload = json.loads(body)
        except ValueError:
            payload = None
        run = failed_run(payload) if isinstance(payload, dict) else None
        if run is not None:
            verified = replace(
                run, delivery_id=request.headers.get(DELIVERY_HEADER),
                body_sha256=sha256(body).hexdigest(),
            )
            if not await run_in_threadpool(accept, verified, tasks):
                response.status_code = 200
                return {"duplicate": True}
        return {"received": True}

    return router


@dataclass(frozen=True)
class Collection:
    log: CleanedLog
    raw: str = field(repr=False)

    def route(self, *, model_path: Path | None = None) -> Route:
        # Only the worker copy is truncated. Score the original error window.
        return build_route(self.log, extract_error_window(self.raw), model_path=model_path)


def collect(run: FailedRun, read_log: Callable[[FailedRun], str], *, prefix: str = "") -> Collection:
    raw = read_log(run)
    log = build_cleaned_log(
        run.repository_id, run.workflow_run_id, run.run_attempt, run.repo, run.head_sha, raw,
    )
    return Collection(replace(log, incident_id=prefix + log.incident_id), raw)
