"""D-owned offline pilot fixtures and test doubles (never imports tests/agent)."""

from datetime import UTC, datetime, timedelta
from difflib import unified_diff

from deploybrain.agent.authority import git_blob_id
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

# 17:30 IST = 12:00 UTC; review closes 17:45 IST = 12:15 UTC.
START_UTC = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
CUTOFF_UTC = datetime(2026, 12, 18, 12, 15, 0, tzinfo=UTC)
LOG_TEXT = "tests/test_allocation.py:12: AssertionError: can_allocate(12, 12) returned False\n"


class FixedClock:
    """Deterministic clock advancing by a fixed step per monotonic tick."""

    def __init__(self, start: datetime = START_UTC, step_seconds: float = 0.05) -> None:
        self._now = start
        self._mono = 100.0
        self._step = step_seconds

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        value = self._mono
        self._mono += self._step
        return value


class CountingGuard:
    """Lease guard enforcing single-worker ownership and call cap."""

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


class InMemorySource:
    """Pinned in-memory source serving the pilot diff and file."""

    def __init__(self, scope: Scope) -> None:
        self.scope = scope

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


class ScriptedProvider:
    """Returns queued Reply objects with zero network access."""

    def __init__(self, replies: list[Reply]) -> None:
        self._replies = list(replies)
        self.calls = 0

    def request(self, scope: Scope, ordinal: int, prompt: Prompt) -> Response:
        self.calls += 1
        reply = self._replies.pop(0)
        return Response(scope=scope, ordinal=ordinal, reply=reply)


def pilot_replies(*, read_target: bool = True) -> list[Reply]:
    replies = [
        Reply(
            stop="tool_use",
            tools=({"id": "call_1", "name": "read_diff", "input": {}},),
            input_tokens=300,
            output_tokens=20,
        ),
    ]
    if read_target:
        replies.append(
            Reply(
                stop="tool_use",
                tools=({"id": "call_2", "name": "read_file", "input": {"path": ALLOWED_PATH}},),
                input_tokens=420,
                output_tokens=25,
            )
        )
    replies.append(
        Reply(
            stop="tool_use",
            tools=(
                {
                    "id": "call_3",
                    "name": "propose_fix",
                    "input": {"path": ALLOWED_PATH, "new_content": PARENT_SOURCE},
                },
            ),
            input_tokens=600,
            output_tokens=90,
        )
    )
    return replies


def build_pilot(
    incident_id: str,
    events: Events,
    *,
    session_id: str = "sess-pilot-1",
    run_attempt: int = 1,
    read_target: bool = True,
    now: datetime = START_UTC,
    cutoff: datetime = CUTOFF_UTC,
    route_reason: str | None = None,
    eligible: bool = True,
    mode: str = "rule_preview",
    confidence: float | None = None,
    threshold: float | None = None,
    model_version: str | None = None,
) -> tuple[InvestigationInput, Ports, AllocationPolicy]:
    attempt = AttemptKey(REPO_ID, "5001", run_attempt)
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
    data = InvestigationInput(
        log=log,
        route=route,
        session_id=session_id,
        allowed_path=ALLOWED_PATH,
        review_closes_at=cutoff,
        job_deadline=now + timedelta(seconds=60),
        limits=Limits(),
    )
    scope = Scope(
        incident_id=incident_id,
        session_id=session_id,
        attempt=attempt,
        repo=REPO,
        head_sha=HEAD_SHA,
        allowed_path=ALLOWED_PATH,
    )
    ports = Ports(
        session=Session(scope),
        clock=FixedClock(start=now),
        guard=CountingGuard(scope),
        source=InMemorySource(scope),
        provider=ScriptedProvider(pilot_replies(read_target=read_target)),
        events=events,
        mode=mode,
        model_version=model_version,
        threshold=threshold,
    )
    policy = AllocationPolicy(REPO_ID, REPO)
    return data, ports, policy
