"""Offline deterministic Ports implementations backed by a verified Bundle."""

from datetime import datetime
from typing import Any

from deploybrain.agent.ports import (
    Diff,
    Events,
    File,
    Ports,
    Prompt,
    Remaining,
    Response,
    Scope,
    Session,
)
from deploybrain.agent.protocol import Reply
from deploybrain.contracts import AttemptKey, CleanedLog, InvestigationInput, Limits, Route
from deploybrain.policy.allocation import AllocationPolicy

from .bundle import Bundle


class BundleClock:
    """Deterministic clock advancing by a fixed step per monotonic call."""

    def __init__(self, start: datetime, step_seconds: float = 0.05) -> None:
        self._now = start
        self._mono = 100.0
        self._step = step_seconds

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        value = self._mono
        self._mono += self._step
        return value


class BundleGuard:
    """Counting lease guard with no external lock."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope
        self.charged = 0

    def owns(self, scope: Scope) -> bool:
        return scope == self.scope

    def reserve(self, scope: Scope, cap: int) -> int | None:
        if not self.owns(scope) or self.charged >= cap:
            return None
        self.charged += 1
        return self.charged


class BundleSource:
    """In-memory pinned Source built from verified bundle data."""

    def __init__(self, scope: Scope, source_cfg: dict[str, Any]) -> None:
        self.scope = scope
        self._cfg = source_cfg

    def read_diff(self, scope: Scope, remaining: Remaining) -> Diff:
        remaining()
        return Diff(
            scope=scope,
            parent_sha=self._cfg["parent_sha"],
            blob_id=self._cfg["blob_id"],
            text=self._cfg["diff_text"],
            parent_text=self._cfg["parent_text"],
        )

    def read_file(self, scope: Scope, remaining: Remaining) -> File:
        remaining()
        return File(
            scope=scope,
            blob_id=self._cfg["blob_id"],
            mode=self._cfg["mode"],
            text=self._cfg["file_text"],
            tree_sha=self._cfg["tree_sha"],
        )

    def confirm_file(self, receipt: File, remaining: Remaining) -> bool:
        remaining()
        return (
            receipt.blob_id == self._cfg["blob_id"]
            and receipt.tree_sha == self._cfg["tree_sha"]
        )

    def safe_to_share(self, text: str) -> bool:
        return bool(text)


class BundleProvider:
    """Scripted Converse-shaped Provider returning queued Reply objects offline."""

    def __init__(self, replies: tuple[dict[str, Any], ...] | list[dict[str, Any]]) -> None:
        self._replies = [
            Reply(
                stop=item["stop"],
                tools=tuple(item.get("tools") or ()),
                input_tokens=item.get("input_tokens"),
                output_tokens=item.get("output_tokens"),
            )
            for item in replies
        ]
        self.calls = 0

    def request(self, scope: Scope, ordinal: int, prompt: Prompt) -> Response:
        if not self._replies:
            raise RuntimeError("bundle scripted replies exhausted")
        self.calls += 1
        return Response(scope=scope, ordinal=ordinal, reply=self._replies.pop(0))


def build_bundle_ports(
    bundle: Bundle,
    events: Events,
    *,
    incident_id: str | None = None,
    run_attempt: int | None = None,
) -> tuple[InvestigationInput, Ports, AllocationPolicy]:
    """Construct InvestigationInput, Ports, and AllocationPolicy from a verified Bundle."""
    inc_id = incident_id or bundle.scope["incident_id"]
    attempt_num = run_attempt if run_attempt is not None else int(bundle.scope["run_attempt"])
    attempt = AttemptKey(
        repository_id=str(bundle.scope["repository_id"]),
        workflow_run_id=str(bundle.scope["workflow_run_id"]),
        run_attempt=attempt_num,
    )
    log = CleanedLog(
        incident_id=inc_id,
        attempt=attempt,
        repo=str(bundle.log["repo"]),
        head_sha=str(bundle.log["head_sha"]),
        failing_path=bundle.log.get("failing_path"),
        text=str(bundle.log["text"]),
        evidence_ids=tuple(bundle.log["evidence_ids"]),
        cleaner_version=str(bundle.log["cleaner_version"]),
    )
    route = Route(
        incident_id=inc_id,
        mode=str(bundle.route["mode"]),
        category=str(bundle.route["category"]),
        confidence=bundle.route.get("confidence"),
        threshold=bundle.route.get("threshold"),
        model_version=bundle.route.get("model_version"),
        evidence_ids=tuple(bundle.route["evidence_ids"]),
        eligible=bool(bundle.route["eligible"]),
        reason=bundle.route.get("reason"),
    )
    limits = Limits(
        max_requests=int(bundle.limits.get("max_requests", 6)),
        max_seconds=int(bundle.limits.get("max_seconds", 45)),
    )
    data = InvestigationInput(
        log=log,
        route=route,
        session_id=str(bundle.scope["session_id"]),
        allowed_path=str(bundle.scope["allowed_path"]),
        review_closes_at=datetime.fromisoformat(bundle.review_closes_at),
        job_deadline=datetime.fromisoformat(bundle.job_deadline),
        limits=limits,
    )
    scope = Scope(
        incident_id=inc_id,
        session_id=str(bundle.scope["session_id"]),
        attempt=attempt,
        repo=str(bundle.scope["repo"]),
        head_sha=str(bundle.scope["head_sha"]),
        allowed_path=str(bundle.scope["allowed_path"]),
    )
    clock = BundleClock(
        start=datetime.fromisoformat(bundle.clock["start"]),
        step_seconds=float(bundle.clock.get("step_seconds", 0.05)),
    )
    ports = Ports(
        session=Session(scope),
        clock=clock,
        guard=BundleGuard(scope),
        source=BundleSource(scope, bundle.source),
        provider=BundleProvider(bundle.replies),
        events=events,
        mode=route.mode,
        model_version=route.model_version,
        threshold=route.threshold,
    )
    policy = AllocationPolicy(
        repository_id=str(bundle.policy["repository_id"]),
        repo=str(bundle.policy["repo"]),
    )
    return data, ports, policy
