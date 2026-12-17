"""Verify observations without a writer, candidate, investigation or write lease."""

import math
import re
from dataclasses import dataclass
from typing import Literal

from deploybrain.agent.authority import is_sha
from deploybrain.agent.ports import Clock

from .ports import Edit, Intent, Plan, Prepared, Pull, Reader, Ref, Snapshot


@dataclass(frozen=True)
class Outcome:
    reason: str | None
    observed_head: str | None = None
    observed_pulls: tuple[str, ...] = ()
    reconciled: bool = False
    warning: str | None = None
    mode: Literal["synthetic"] = "synthetic"
    ci: Literal["unknown"] = "unknown"


def valid_number(value: str) -> bool:
    return type(value) is str and bool(re.fullmatch(r"[1-9][0-9]{0,19}", value))


def expected_edit(plan: Plan) -> Edit:
    return Edit(plan.target.scope.allowed_path, plan.original_blob, plan.blob)


def prepared(intent: Intent, view: Snapshot) -> bool:
    plan = intent.plan
    head = plan.target.scope.head_sha
    return (
        is_sha(intent.commit) and intent.commit != head
        and is_sha(intent.tree) and intent.tree != plan.base_tree
        and view.prepared == Prepared(
            intent.commit, (head,), plan.base_tree, intent.tree, (expected_edit(plan),),
        )
    )


def inspect(reader: Reader, intent: Intent, timeout: float) -> Snapshot:
    target = intent.plan.target
    if reader.target != target:
        raise ValueError
    view = reader.inspect(intent, timeout)
    if (
        type(view) is not Snapshot or view.target != target or view.complete is not True
        or not is_sha(view.base_sha) or type(view.pulls) is not tuple
        or any(type(p) is not Pull or not valid_number(p.number) for p in view.pulls)
        or (view.ref is not None and (
            type(view.ref) is not Ref or view.ref.branch != target.branch or not is_sha(view.ref.sha)
        ))
    ):
        raise ValueError
    return view


def freshness(intent: Intent, view: Snapshot) -> str | None:
    scope = intent.plan.target.scope
    if view.base_sha != scope.head_sha:
        return "stale_base"
    if (
        view.attempt != scope.attempt or type(view.attempt.run_attempt) is not int
        or view.failed is not True
    ):
        return "stale_attempt"
    if view.conflict_free is not True:
        return "duplicate_publication"
    return None


def observed(view: Snapshot, reason: str | None, recovered: bool = False) -> Outcome:
    return Outcome(
        reason, view.ref.sha if view.ref else None, tuple(p.number for p in view.pulls), recovered,
    )


def verify(intent: Intent, view: Snapshot, *, recovered: bool = False) -> Outcome:
    target = intent.plan.target
    repo_id, base, sha = target.key
    reason = freshness(intent, view)
    if reason is None:
        # A crash before draft dispatch may leave an orphan. Never adopt an earlier PR.
        reason = "publication_unknown"
        if (
            (intent.phase == "draft" and intent.number is None
             or intent.phase == "verify" and valid_number(intent.number))
            and prepared(intent, view) and view.ref == Ref(target.branch, intent.commit)
            and len(view.pulls) == 1
        ):
            pull = view.pulls[0]
            number = intent.number or pull.number
            if pull.draft is True and pull == Pull(
                number, repo_id, repo_id, view.ref, Ref(base, sha), intent.plan.digest, "open", True,
            ):
                reason = None
    return observed(view, reason, recovered)


def reconcile(intent: Intent, reader: Reader, clock: Clock) -> Outcome:
    """One independent read within 60 seconds. A timeout never authorizes a retry write."""
    try:
        start = clock.monotonic()
        if not math.isfinite(start):
            raise ValueError
        view = inspect(reader, intent, 60.0)
        if 0 <= clock.monotonic() - start < 60:
            return verify(intent, view, recovered=True)
    except Exception:
        pass
    return Outcome("publication_unknown", reconciled=True)
