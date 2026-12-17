"""Proposed shared worker contracts used by Track C. Payloads stay in memory."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal


@dataclass(frozen=True)
class AttemptKey:
    repository_id: str
    workflow_run_id: str
    run_attempt: int


@dataclass(frozen=True)
class CleanedLog:
    incident_id: str
    attempt: AttemptKey
    repo: str
    head_sha: str
    failing_path: str | None
    text: str = field(repr=False)
    evidence_ids: tuple[str, ...]
    cleaner_version: str


@dataclass(frozen=True)
class Route:
    incident_id: str
    mode: str
    category: str
    confidence: float | None
    threshold: float | None
    model_version: str | None
    evidence_ids: tuple[str, ...]
    eligible: bool
    reason: str | None


@dataclass(frozen=True)
class Limits:
    max_requests: int = 6
    max_seconds: int = 45


@dataclass(frozen=True)
class InvestigationInput:
    log: CleanedLog
    route: Route
    session_id: str
    allowed_path: str
    review_closes_at: datetime
    job_deadline: datetime
    limits: Limits


@dataclass(frozen=True)
class Candidate:
    """Unvalidated full replacement. Never serialize into an incident or event."""

    path: str = field(repr=False)
    new_content: str = field(repr=False)
    session_id: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Handoff:
    reason: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Check:
    code: str
    result: Literal["pass", "fail", "skipped"]
    summary: str


@dataclass(frozen=True)
class Validation:
    """Review projection only. A worker owns state transitions."""

    checks: tuple[Check, ...]
    candidate_digest: str | None
    safe_diff: str | None
    evidence_ids: tuple[str, ...]
    reason: str
    added: int | None = None
    removed: int | None = None
    hunks: int | None = None
    ci: Literal["unknown"] = "unknown"
    policy_version: str = "allocation-v1"
