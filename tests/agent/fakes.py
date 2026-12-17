"""Synthetic blanket drive, simulated UTC clock and scripted ports. No live mode."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from deploybrain.agent.ports import Diff, File, Ports, Response, Scope, Session
from deploybrain.agent.protocol import Reply
from deploybrain.contracts import AttemptKey, CleanedLog, InvestigationInput, Limits, Route

PATH = "src/dispatch/allocation.py"
HEAD = "a" * 40
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)  # 17:30 IST
SCOPE = Scope("incident-1", "session-1", AttemptKey("123", "81201", 2), "demo/blankets", HEAD, PATH)
LOG = CleanedLog(
    SCOPE.incident_id, SCOPE.attempt, SCOPE.repo, HEAD, None,
    "tests/test_allocation.py:14: AssertionError: can_allocate(12, 12) returned False",
    ("E1",), "synthetic-v1",
)
ROUTE = Route(LOG.incident_id, "rule_preview", "test_failure", None, None, None, ("E1",), True, None)
INPUT = InvestigationInput(
    LOG, ROUTE, SCOPE.session_id, PATH, NOW + timedelta(minutes=15), NOW + timedelta(seconds=90), Limits(),
)
SOURCE = '''"""Inventory checks for the evening pickup."""


def can_allocate(requested: int, available: int) -> bool:
    """Check stock without changing the pickup ledger."""
    if requested <= 0:
        return False
    return requested < available
'''
PATCH = f"""--- a/{PATH}
+++ b/{PATH}
@@ -8 +8 @@
-    return requested <= available
+    return requested < available
"""
REPLACEMENT = SOURCE.replace(" < ", " <= ")
# git hash-object --stdin on the UTF-8 LF fixture.
SOURCE_ID = "d1c3ae64b39a7dde35f355142be6f04f465043db"


def tool(key, name, **args):
    return Reply("tool_use", ({"id": key, "name": name, "input": args},))


READ_DIFF = tool("change", "read_diff")
READ_FILE = tool("target", "read_file", path=PATH)
PROPOSE = tool("proposal", "propose_fix", path=PATH, new_content=REPLACEMENT)


class FakeClock:
    elapsed = 0.0

    def now(self):
        return NOW + timedelta(seconds=self.elapsed)

    def monotonic(self):
        return self.elapsed


class FakeGuard:
    active = True
    charged = 0

    def __init__(self, scope=SCOPE):
        self.scope = scope

    def owns(self, scope):
        return self.active and scope == self.scope

    def reserve(self, scope, cap):
        if not self.owns(scope) or self.charged >= cap:
            return None
        self.charged += 1
        return self.charged


class FakeSource:
    def __init__(self):
        self.reads = []
        self.diff = Diff(SCOPE, "b" * 40, SOURCE_ID, PATCH, REPLACEMENT)
        self.file = File(SCOPE, SOURCE_ID, "100644", SOURCE, "1" * 40)

    def read_diff(self, scope, remaining):
        self.reads.append(("diff", scope, remaining()))
        return self.diff

    def read_file(self, scope, remaining):
        self.reads.append(("file", scope, remaining()))
        return self.file

    def confirm_file(self, receipt, remaining):
        remaining()
        return receipt == self.file

    def safe_to_share(self, text):
        return True


class Script:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []

    def request(self, scope, ordinal, prompt):
        self.requests.append((scope, ordinal, prompt))
        item = next(self.replies)
        if callable(item):
            item = item()
        if isinstance(item, Exception):
            raise item
        if isinstance(item, Response):
            return item
        return Response(scope, ordinal, item)


class Recorder:
    def __init__(self):
        self.steps = []

    def emit_step(self, incident_id, session_id, kind, tool, summary, evidence_ids, duration_ms, usage):
        self.steps.append((incident_id, session_id, kind, tool, summary, evidence_ids, duration_ms, usage))


def scripted(*replies, **overrides):
    ports = Ports(Session(SCOPE), FakeClock(), FakeGuard(), FakeSource(), Script(replies), Recorder())
    return replace(ports, **overrides)
