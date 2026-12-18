"""Unit tests for incident lifecycle states and next-action mapping."""

import pytest

from deploybrain.observability.states import (
    ALL_STATES,
    TERMINAL,
    IllegalTransition,
    can_transition,
    check_transition,
    next_action,
)


def test_legal_paths_to_terminals() -> None:
    preview = ("queued", "collecting", "routing", "investigating", "validating", "preview_ready")
    for a, b in zip(preview, preview[1:]):
        assert can_transition(a, b)
        check_transition(a, b)

    publish = (
        "queued",
        "collecting",
        "routing",
        "investigating",
        "validating",
        "publishing",
        "draft_opened",
    )
    for a, b in zip(publish, publish[1:]):
        check_transition(a, b)

    reconcile_ok = ("publishing", "reconciling", "draft_opened")
    for a, b in zip(reconcile_ok, reconcile_ok[1:]):
        check_transition(a, b)

    check_transition("reconciling", "needs_review")


def test_every_non_terminal_can_transition_to_needs_review() -> None:
    for state in ALL_STATES - TERMINAL:
        assert can_transition(state, "needs_review")


def test_illegal_transitions_raise() -> None:
    illegal_pairs = [
        ("queued", "investigating"),
        ("queued", "preview_ready"),
        ("collecting", "validating"),
        ("preview_ready", "needs_review"),
        ("draft_opened", "queued"),
        ("needs_review", "routing"),
        ("unknown_state", "collecting"),
    ]
    for src, dst in illegal_pairs:
        assert not can_transition(src, dst)
        with pytest.raises(IllegalTransition):
            check_transition(src, dst)


def test_next_action_table() -> None:
    assert "preview" in next_action("preview_only").lower()
    assert "first failed check" in next_action("policy_rejected").lower()
    assert "below threshold" in next_action("low_confidence").lower()
    assert "18:00" in next_action("review_closed")
    assert "matching PRs" in next_action("publication_unknown")
    assert next_action("some_unknown_reason") == "Human triage."
    assert next_action(None) == "Human triage."
