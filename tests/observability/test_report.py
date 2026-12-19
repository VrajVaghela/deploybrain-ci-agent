"""Deterministic Markdown report generator tests."""

from deploybrain.observability.report import generate_report
from deploybrain.observability.seed import seed_demo
from deploybrain.observability.store import Store


def test_report_deterministic_and_honest_on_empty_and_seeded(store: Store) -> None:
    empty_md = generate_report(store, sha="abc1234")
    assert "Commit SHA: `abc1234`" in empty_md
    assert "| replay | 0 | N/A | N/A |" in empty_md

    seed_demo(store)
    first = generate_report(store, sha="abc1234")
    second = generate_report(store, sha="abc1234")
    assert first == second
    assert "| replay | 4 |" in first
    assert "preview_only" in first
    assert "policy_rejected" in first
    assert "low_confidence" in first
    assert "review_closed" in first
    assert "unknown" in first
