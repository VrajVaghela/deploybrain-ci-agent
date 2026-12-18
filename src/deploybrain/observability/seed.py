"""Seed demo incidents in namespace 'replay' using C's real investigate/validate."""

import time
from datetime import UTC, datetime, timedelta
from difflib import unified_diff

from deploybrain.agent.authority import git_blob_id
from deploybrain.agent.loop import investigate
from deploybrain.agent.ports import (
    Diff,
    File,
    Ports,
    Prompt,
    Remaining,
    Response,
    Scope,
    Session,
)
from deploybrain.agent.protocol import Reply
from deploybrain.contracts import AttemptKey, Candidate, CleanedLog, Handoff, InvestigationInput, Limits, Route
from deploybrain.policy.allocation import AllocationPolicy
from deploybrain.policy.validation import validate

from .events import LedgerEvents
from .store import Store

REPO_ID = "1001"
REPO = "org/blanket-drive"
HEAD_SHA = "1" * 40
PARENT_SHA = "2" * 40
TREE_SHA = "3" * 40
ALLOWED_PATH = AllocationPolicy.path

PARENT_SOURCE = (
    '"""Blanket drive allocation helper.\n'
    "\n"
    "Synthetic pilot fixture for DeployBrain review demos.\n"
    '"""\n'
    "\n"
    "\n"
    "def can_allocate(requested, available):\n"
    '    """Return True when requested blankets fit within remaining stock."""\n'
    "    return requested <= available\n"
)

HEAD_SOURCE = PARENT_SOURCE.replace("requested <= available", "requested < available", 1)

DIFF_TEXT = "".join(
    unified_diff(
        PARENT_SOURCE.splitlines(keepends=True),
        HEAD_SOURCE.splitlines(keepends=True),
        f"a/{ALLOWED_PATH}",
        f"b/{ALLOWED_PATH}",
        n=1,
    )
)

BLOB_ID = git_blob_id(HEAD_SOURCE.encode("utf-8"))

# 17:30 IST = 12:00 UTC; review cutoff 17:45 IST = 12:15 UTC.
START_UTC = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
CUTOFF_UTC = datetime(2026, 12, 18, 12, 15, 0, tzinfo=UTC)
LOG_TEXT = "tests/test_allocation.py:12: AssertionError: can_allocate(12, 12) returned False\n"


class _SeedClock:
    def __init__(self, start: datetime, step: float = 0.05) -> None:
        self._now = start
        self._mono = 100.0
        self._step = step

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        val = self._mono
        self._mono += self._step
        return val


class _SeedGuard:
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


class _SeedSource:
    def read_diff(self, scope: Scope, remaining: Remaining) -> Diff:
        remaining()
        return Diff(
            scope=scope,
            parent_sha=PARENT_SHA,
            blob_id=BLOB_ID,
            text=DIFF_TEXT,
            parent_text=PARENT_SOURCE,
        )

    def read_file(self, scope: Scope, remaining: Remaining) -> File:
        remaining()
        return File(
            scope=scope,
            blob_id=BLOB_ID,
            mode="100644",
            text=HEAD_SOURCE,
            tree_sha=TREE_SHA,
        )

    def confirm_file(self, receipt: File, remaining: Remaining) -> bool:
        remaining()
        return receipt.blob_id == BLOB_ID and receipt.tree_sha == TREE_SHA

    def safe_to_share(self, text: str) -> bool:
        return bool(text)


class _SeedProvider:
    def __init__(self, replies: list[Reply]) -> None:
        self._replies = list(replies)

    def request(self, scope: Scope, ordinal: int, prompt: Prompt) -> Response:
        return Response(scope=scope, ordinal=ordinal, reply=self._replies.pop(0))


def _replies(read_target: bool) -> list[Reply]:
    items = [
        Reply("tool_use", ({"id": "call_1", "name": "read_diff", "input": {}},), 300, 20),
    ]
    if read_target:
        items.append(
            Reply("tool_use", ({"id": "call_2", "name": "read_file", "input": {"path": ALLOWED_PATH}},), 420, 25)
        )
    items.append(
        Reply(
            "tool_use",
            ({"id": "call_3", "name": "propose_fix", "input": {"path": ALLOWED_PATH, "new_content": PARENT_SOURCE}},),
            600,
            90,
        )
    )
    return items


def _run_case(
    store: Store,
    *,
    incident_id: str,
    bundle_id: str,
    run_attempt: int,
    received_at: datetime,
    mode: str = "rule_preview",
    confidence: float | None = None,
    threshold: float | None = None,
    model_version: str | None = None,
    eligible: bool = True,
    route_reason: str | None = None,
    read_target: bool = True,
    replies: list[Reply] | None = None,
) -> str:
    labels = {"scripted": True, "simulated_clock": True, "bundle_id": bundle_id}
    attempt = AttemptKey(REPO_ID, "7001", run_attempt)
    log = CleanedLog(
        incident_id=incident_id,
        attempt=attempt,
        repo=REPO,
        head_sha=HEAD_SHA,
        failing_path=None,
        text=LOG_TEXT,
        evidence_ids=("E1",),
        cleaner_version="clean-v1",
    )
    route = Route(
        incident_id=incident_id,
        mode=mode,
        category="test_failure",
        confidence=confidence,
        threshold=threshold,
        model_version=model_version,
        evidence_ids=("E1",),
        eligible=eligible,
        reason=route_reason,
    )
    inc_id = store.open_incident(
        log,
        namespace="replay",
        labels=labels,
        received_at=received_at,
    )
    # Skip re-running if already finalized (idempotent seeding).
    with store.engine.connect() as conn:
        from sqlalchemy import select
        from .schema import incidents

        state = conn.execute(
            select(incidents.c.state).where(incidents.c.incident_id == inc_id)
        ).scalar_one()
        if state != "queued":
            return inc_id

    store.transition(inc_id, "collecting", at=received_at + timedelta(seconds=1))
    store.transition(inc_id, "routing", at=received_at + timedelta(seconds=2))
    store.record_route(route)
    store.transition(inc_id, "investigating", at=received_at + timedelta(seconds=3))

    session_id = f"sess-{bundle_id}"
    scope = Scope(inc_id, session_id, attempt, REPO, HEAD_SHA, ALLOWED_PATH)
    data = InvestigationInput(
        log=log,
        route=route,
        session_id=session_id,
        allowed_path=ALLOWED_PATH,
        review_closes_at=CUTOFF_UTC,
        job_deadline=received_at + timedelta(seconds=60),
        limits=Limits(),
    )
    ports = Ports(
        session=Session(scope),
        clock=_SeedClock(received_at),
        guard=_SeedGuard(scope),
        source=_SeedSource(),
        provider=_SeedProvider(replies if replies is not None else _replies(read_target)),
        events=LedgerEvents(store),
        mode=mode,
        model_version=model_version,
        threshold=threshold,
    )
    policy = AllocationPolicy(REPO_ID, REPO)

    with ports.session:
        result = investigate(data, ports)
        if isinstance(result, Candidate):
            store.transition(inc_id, "validating", at=received_at + timedelta(seconds=5))
            val = validate(result, ports, policy=policy, current_head_sha=HEAD_SHA)
            store.record_validation(inc_id, val)
            if val.reason == "preview_only":
                store.transition(
                    inc_id,
                    "preview_ready",
                    reason=val.reason,
                    at=received_at + timedelta(seconds=6),
                )
            else:
                store.transition(
                    inc_id,
                    "needs_review",
                    reason=val.reason,
                    at=received_at + timedelta(seconds=6),
                )
        elif isinstance(result, Handoff):
            store.record_handoff(inc_id, result, at=received_at + timedelta(seconds=4))
    store.finalize_telemetry(inc_id)
    return inc_id


def seed_demo(store: Store) -> list[str]:
    """Create the 4 scripted pilot outcomes in namespace 'replay'."""
    return [
        _run_case(
            store,
            incident_id="replay-pilot-preview",
            bundle_id="pilot-preview",
            run_attempt=1,
            received_at=START_UTC,
            read_target=True,
        ),
        _run_case(
            store,
            incident_id="replay-unread-target",
            bundle_id="unread-target",
            run_attempt=2,
            received_at=START_UTC + timedelta(minutes=1),
            read_target=False,
        ),
        _run_case(
            store,
            incident_id="replay-low-confidence",
            bundle_id="low-confidence",
            run_attempt=3,
            received_at=START_UTC + timedelta(minutes=2),
            mode="ml",
            confidence=0.74,
            threshold=0.75,
            model_version="lgbm-tfidf-v1",
            eligible=False,
            route_reason="low_confidence",
            replies=[],
        ),
        _run_case(
            store,
            incident_id="replay-review-closed",
            bundle_id="review-closed",
            run_attempt=4,
            received_at=CUTOFF_UTC,
            replies=[],
        ),
    ]


def demo_emit(store: Store, incident_id: str, *, count: int = 10, interval_s: float = 1.0) -> None:
    """Emit synthetic safe trace steps to exercise the dashboard live trace."""
    sink = LedgerEvents(store)
    for idx in range(1, count + 1):
        sink.emit_step(
            incident_id,
            "sess-demo-emit",
            "tool_observed",
            "read_diff" if idx % 2 else "read_file",
            f"Demo heartbeat event {idx}/{count}",
            ("E1",),
            int(interval_s * 1000),
            None,
        )
        if idx < count and interval_s > 0:
            time.sleep(interval_s)
