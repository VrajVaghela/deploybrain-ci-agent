"""Adversarial response and read-back checks on the full offline sequence."""

from dataclasses import replace

import pytest

from agent.fakes import HEAD
from deploybrain.publication.ports import Ref

from .doubles import COMMIT, EFFECTS, TREE, FakeWriter, Repository
from .fakes import TARGET


@pytest.mark.parametrize("phase,reply", [
    ("blob", TREE), ("tree", "canary"), ("tree", "1" * 40), ("commit", HEAD),
    ("commit", "0" * 40), ("ref", Ref("main", COMMIT)), ("ref", Ref(TARGET.branch, TREE)),
    ("draft", "99"),
])
def test_unexpected_response_stops_sequence(monkeypatch, phase, reply):
    method = "create_" + phase
    original = getattr(FakeWriter, method)

    def misleading(*args):
        original(*args)
        return reply

    monkeypatch.setattr(FakeWriter, method, misleading)
    repo = Repository()
    _, outcome = repo.run()
    assert outcome.reason == "publication_unknown" and "canary" not in repr(outcome)
    assert repo.effects == EFFECTS[:EFFECTS.index(phase) + 1]


@pytest.mark.parametrize("change", [
    {"ref": None}, {"ref": Ref(TARGET.branch, TREE)}, {"complete": False},
    {"target": replace(TARGET, installation_id="5678")},
])
def test_read_back_exact_new_branch_before_draft(change):
    repo = Repository()

    def tamper(phase):
        if phase == "ref":
            repo.view = replace(repo.view, **change)

    repo.after = tamper
    assert repo.run()[1].reason == "publication_unknown"
    assert repo.effects == EFFECTS[:-1]


@pytest.mark.parametrize("change", [
    {"number": "99"}, {"state": "closed"}, {"draft": False},
    {"base": Ref("other", HEAD)}, {"head": Ref(TARGET.branch, TREE)},
    {"repository_id": "15"}, {"head_repository_id": "15"},
])
def test_read_back_exact_draft_after_creation(change):
    repo = Repository()

    def tamper(phase):
        if phase == "draft":
            repo.view = replace(repo.view, pulls=(replace(repo.view.pulls[0], **change),))

    repo.after = tamper
    result = repo.run()[1]
    assert result.reason == "publication_unknown" and result.observed_head == COMMIT
    assert repo.effects == EFFECTS


def test_failed_checkpoint_still_checks_returned_number():
    repo = Repository()

    def tamper(phase):
        if phase == "draft":
            repo.view = replace(repo.view, pulls=(replace(repo.view.pulls[0], number="99"),))
            repo.ledger.advance = lambda *args: False

    repo.after = tamper
    result = repo.run()[1]
    assert result.reason == "session_lost" and result.observed_pulls == ("99",)
    assert repo.ledger.history[-1].phase == "draft"


def test_lost_reservation_fence_never_constructs_writer():
    repo = Repository()
    repo.ledger.current = lambda intent: False
    assert repo.run()[1].reason == "session_lost"
    assert repo.effects == repo.factories == []


@pytest.mark.parametrize("elapsed,reason", [(900, "review_closed"), (86400, "review_closed")])
def test_cutoff_while_reserving_intent(elapsed, reason):
    repo = Repository()
    reserve = repo.ledger.reserve

    def slow(intent):
        repo.ports.clock.elapsed = elapsed
        return reserve(intent)

    repo.ledger.reserve = slow
    assert repo.run()[1].reason == reason
    assert repo.effects == repo.factories == []
