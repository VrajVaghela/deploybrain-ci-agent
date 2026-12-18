"""Incident lifecycle states, allowed transitions, and next-action mapping."""

from typing import Literal

State = Literal[
    "queued",
    "collecting",
    "routing",
    "investigating",
    "validating",
    "preview_ready",
    "publishing",
    "draft_opened",
    "reconciling",
    "needs_review",
]

ALL_STATES: frozenset[str] = frozenset({
    "queued",
    "collecting",
    "routing",
    "investigating",
    "validating",
    "preview_ready",
    "publishing",
    "draft_opened",
    "reconciling",
    "needs_review",
})

TERMINAL: frozenset[str] = frozenset({
    "preview_ready",
    "draft_opened",
    "needs_review",
})

ALLOWED: dict[str, frozenset[str]] = {
    "queued": frozenset({"collecting", "needs_review"}),
    "collecting": frozenset({"routing", "needs_review"}),
    "routing": frozenset({"investigating", "needs_review"}),
    "investigating": frozenset({"validating", "needs_review"}),
    "validating": frozenset({"preview_ready", "publishing", "needs_review"}),
    "publishing": frozenset({"draft_opened", "reconciling", "needs_review"}),
    "reconciling": frozenset({"draft_opened", "needs_review"}),
    "preview_ready": frozenset(),
    "draft_opened": frozenset(),
    "needs_review": frozenset(),
}

_NEXT_ACTIONS: dict[str, str] = {
    "preview_only": "Maintainer reviews the preview; run unchanged checks on the candidate.",
    "policy_rejected": "Show first failed check; maintainer investigates manually.",
    "low_confidence": "Human triage: classifier below threshold.",
    "review_closed": "Coordinator fallback for the 18:00 pickup.",
    "publication_unknown": "Inspect the exact ref and all matching PRs manually.",
}


class IllegalTransition(Exception):
    """Raised when an incident attempts a lifecycle change not in ALLOWED."""


def can_transition(from_state: str, to_state: str) -> bool:
    return to_state in ALLOWED.get(from_state, frozenset())


def check_transition(from_state: str, to_state: str) -> None:
    if not can_transition(from_state, to_state):
        raise IllegalTransition(f"cannot transition from {from_state!r} to {to_state!r}")


def next_action(reason: str | None) -> str:
    """Derive the operator-facing next action when the worker supplies none."""
    if reason is None:
        return "Human triage."
    return _NEXT_ACTIONS.get(reason, "Human triage.")
