"""Validate the routed incident and bound every operation by time and ownership."""

import math
import re
from datetime import datetime, timedelta
from hashlib import sha1

from deploybrain.contracts import InvestigationInput

from .ports import Ports, Scope
from .protocol import Stop, bounded_text


def is_sha(value: str) -> bool:
    return isinstance(value, str) and value != "0" * 40 and bool(re.fullmatch("[0-9a-f]{40}", value))


def git_blob_id(content: bytes) -> str:
    """Git object identity for SHA-1 repositories, separate from the receipt's SHA-256."""
    header = f"blob {len(content)}\0".encode("ascii")
    return sha1(header + content, usedforsecurity=False).hexdigest()


def allowed_source_path(path: str) -> bool:
    return isinstance(path, str) and len(path) <= 255 and bool(
        re.fullmatch(r"src/(?:[A-Za-z0-9_-]+/){0,6}[A-Za-z0-9_-]+\.py", path)
    )


def safe_text(text: str) -> bool:
    return bounded_text(text) and bool(text.strip()) and all(
        c.isprintable() or c in "\n\t" for c in text
    )


def check_input(data: InvestigationInput, scope: Scope) -> None:
    log, attempt = data.log, data.log.attempt
    expected = Scope(
        log.incident_id, data.session_id, attempt, log.repo, log.head_sha, data.allowed_path
    )
    ids = (attempt.repository_id, attempt.workflow_run_id)
    if (
        scope != expected
        or data.route.incident_id != log.incident_id
        or not all((log.incident_id, log.repo, data.session_id, log.cleaner_version))
        or not all(isinstance(n, str) and re.fullmatch("[0-9]+", n) for n in ids)
        or type(attempt.run_attempt) is not int
        or attempt.run_attempt < 1
        or not is_sha(log.head_sha)
        or log.evidence_ids != ("E1",)
        or data.route.evidence_ids != log.evidence_ids
        or not safe_text(log.text)
    ):
        raise Stop("identity_mismatch")
    if not allowed_source_path(data.allowed_path):
        raise Stop("tool_denied")


def check_route(data: InvestigationInput, ports: Ports) -> None:
    route = data.route
    if route.eligible is not True:
        if route.reason in ("low_confidence", "model_unavailable", "ambiguous_failure"):
            raise Stop(route.reason)
        raise Stop("class_review_only")
    if route.category not in ("test_failure", "compilation_error") or route.reason:
        raise Stop("class_review_only")
    if route.mode != ports.mode:
        raise Stop("model_unavailable")
    if route.mode == "rule_preview":
        if route.confidence is not None or route.threshold is not None:
            raise Stop("model_unavailable")
    elif route.mode == "ml" and route.model_version and route.model_version == ports.model_version:
        if (
            type(route.threshold) not in (int, float) or route.threshold != ports.threshold
            or type(route.confidence) not in (int, float)
            or not 0 <= route.threshold <= route.confidence <= 1
        ):
            raise Stop("low_confidence")
    else:
        raise Stop("model_unavailable")


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise Stop("review_closed")
    return value


class Authority:
    def __init__(self, data: InvestigationInput, ports: Ports):
        self.ports = ports
        self.close = _utc(data.review_closes_at)
        self.deadline = _utc(data.job_deadline)
        limits = data.limits
        if any(type(n) is not int or n <= 0 for n in (limits.max_requests, limits.max_seconds)):
            raise Stop("budget_exhausted")
        self.cap = min(6, limits.max_requests)
        self.last_tick = -math.inf
        self.end = self.tick() + min(45, limits.max_seconds)

    def tick(self) -> float:
        value = self.ports.clock.monotonic()
        if not math.isfinite(value) or value < self.last_tick:
            raise Stop("budget_exhausted")
        self.last_tick = value
        return value

    def remaining(self) -> float:
        if not self.ports.guard.owns(self.ports.session.scope):
            raise Stop("session_lost")
        now = _utc(self.ports.clock.now())
        if now >= self.close:
            raise Stop("review_closed")
        tick = self.tick()
        left = min(self.end - tick, (min(self.close, self.deadline) - now).total_seconds())
        if left <= 0:
            raise Stop("budget_exhausted")
        return left
