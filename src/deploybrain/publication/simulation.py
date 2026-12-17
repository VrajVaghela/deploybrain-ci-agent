"""Single-pass draft simulation. Only the worker maps outcomes to incident states."""

from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256

from deploybrain.agent.authority import is_sha
from deploybrain.agent.ports import Ports, Remaining
from deploybrain.agent.protocol import Stop
from deploybrain.contracts import Candidate, Validation
from deploybrain.policy import AllocationPolicy

from .gate import Scenario, Target, assess
from .ports import Intent, Reader, Ref, Snapshot, Store, Writer
from .recovery import (
    Outcome, expected_edit, freshness, inspect, observed, prepared, reconcile, valid_number, verify,
)


class _Blocked(Exception):
    def __init__(self, reason: str):
        self.reason = reason


class _Trial:
    def __init__(
        self, intent: Intent, ports: Ports, remaining: Remaining, store: Store,
        reader: Reader, writer_for: Callable[[Target], Writer],
    ):
        self.intent = intent
        self.target = intent.plan.target
        self.ports = ports
        self.remaining = remaining
        self.store = store
        self.reader = reader
        self.writer_for = writer_for
        self.reserved = False
        self.last_view: Snapshot | None = None
        self.returned_number: str | None = None

    def window(self) -> float:
        try:
            if self.ports.guard.owns(self.target.scope) is not True:
                raise _Blocked("session_lost")
            return self.remaining()
        except Stop as error:
            if str(error) in ("budget_exhausted", "review_closed"):
                raise _Blocked(str(error)) from None
            raise _Blocked("session_lost") from None

    def advance(self, phase, **ids) -> None:
        self.window()
        updated = replace(self.intent, phase=phase, **ids)
        if self.store.advance(self.intent, updated) is not True:
            raise _Blocked("session_lost")
        self.intent = updated

    def snapshot(self) -> Snapshot:
        view = inspect(self.reader, self.intent, self.window())
        self.last_view = view
        self.window()
        return view

    def preflight(self, *, opening_draft: bool = False) -> None:
        view = self.snapshot()
        reason = freshness(self.intent, view)
        if reason:
            raise _Blocked(reason)
        if view.enabled is not True or view.emergency_stop is not False:
            raise _Blocked("publication_disabled")
        if view.pulls:
            raise _Blocked("duplicate_publication")
        if opening_draft:
            if view.ref != Ref(self.target.branch, self.intent.commit):
                raise _Blocked("publication_unknown")
        elif view.ref is not None:
            raise _Blocked("duplicate_publication")
        if self.intent.phase == "ref" and not prepared(self.intent, view):
            raise _Blocked("publication_unknown")

    def check_owner(self) -> float:
        if self.store.current(self.intent) is not True:
            raise _Blocked("session_lost")
        return self.window()

    def before_write(self, *, opening_draft: bool = False) -> float:
        self.preflight(opening_draft=opening_draft)
        if self.writer.target != self.target:
            raise _Blocked("identity_mismatch")
        if opening_draft:
            # Only a confirmed new ref with no PR can enter recoverable draft dispatch.
            self.advance("draft")
        return self.check_owner()

    def run(self, content: bytes) -> Outcome:
        plan = self.intent.plan
        if self.reader.target != self.target:
            return Outcome("identity_mismatch")
        if sha256(content).hexdigest() != plan.digest:
            return Outcome("policy_rejected")
        self.window()
        reserved = self.store.reserve(self.intent)
        if reserved is False:
            return Outcome("duplicate_publication")
        if reserved is not True:
            return Outcome("publication_unknown")
        self.reserved = True
        self.preflight()
        self.check_owner()
        self.writer = self.writer_for(self.target)

        blob = self.writer.create_blob(content, self.before_write())
        if blob != plan.blob:
            raise _Blocked("publication_unknown")
        self.advance("tree")
        tree = self.writer.create_tree(plan.base_tree, expected_edit(plan), self.before_write())
        if not is_sha(tree) or tree == plan.base_tree:
            raise _Blocked("publication_unknown")
        self.advance("commit", tree=tree)
        parent = self.target.scope.head_sha
        commit = self.writer.create_commit(parent, tree, self.before_write())
        if not is_sha(commit) or commit == parent:
            raise _Blocked("publication_unknown")
        self.advance("ref", commit=commit)

        ref = Ref(self.target.branch, commit)
        if self.writer.create_ref(ref, self.before_write()) != ref:
            raise _Blocked("publication_unknown")
        title = "[Simulation] Review exact-stock blanket allocation"
        body = (
            f"Synthetic trial at {parent}. E1 exact-stock failure, E2 parent change, "
            "E3 complete target read. Allocation policy V1–V9 passed. CI unknown. "
            "Review manually and test 11/12, 12/12, 13/12 and 1/0.\n"
            f"Candidate SHA-256 {plan.digest}"
        )
        number = self.writer.create_draft(
            ref.branch, self.target.base, title, body, self.before_write(opening_draft=True),
        )
        if not valid_number(number):
            raise _Blocked("publication_unknown")
        self.returned_number = number
        self.advance("verify", number=number)
        return verify(self.intent, self.snapshot())

    def recover(self, reason: str) -> Outcome:
        if not self.reserved:
            return Outcome(reason)
        expected = self.intent
        if self.returned_number:
            # A failed checkpoint must not erase a number we already received.
            expected = replace(expected, phase="verify", number=self.returned_number)
        result = reconcile(expected, self.reader, self.ports.clock)
        # A timeout can bypass the normal post-call check. A verified effect
        # stays visible even if authority expired while the request was in flight.
        if reason == "publication_unknown":
            try:
                self.window()
            except _Blocked as stop:
                reason = stop.reason
            except Exception:
                reason = "session_lost"
        if result.reason is None:
            return replace(result, warning=reason)
        if result.reason == "publication_unknown":
            if self.last_view and not result.observed_head and not result.observed_pulls:
                return observed(self.last_view, reason, recovered=True)
            return replace(result, reason=reason)
        return result


def simulate(
    candidate: Candidate, ports: Ports, *, policy: AllocationPolicy, current_head_sha: str,
    scenario: Scenario | None, store: Store, reader: Reader, writer_for: Callable[[Target], Writer],
) -> tuple[Validation, Outcome]:
    """Run both gates in the original session. There is no write-resume API."""
    pending = ports.session.pending
    review, reason, plan = assess(candidate, ports, policy, current_head_sha, scenario)
    if plan is None:
        return review, Outcome(reason)
    trial = _Trial(Intent(plan), ports, pending.remaining, store, reader, writer_for)
    try:
        result = trial.run(candidate.new_content.encode("utf-8"))
    except _Blocked as stop:
        result = trial.recover(stop.reason)
    except Exception:
        result = trial.recover("publication_unknown")
    return review, result
