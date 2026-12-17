from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from agent.fakes import HEAD, SCOPE
from deploybrain.publication.ports import Ref
from deploybrain.publication.recovery import Outcome

from .doubles import COMMIT, EFFECTS, TREE, Ledger, Repository
from .fakes import SCENARIO, TARGET


def test_synthetic_sequence_and_sanitized_intent():
    repo = Repository()
    review, result = repo.run()
    assert review.reason == "preview_only" and review.ci == "unknown"
    assert result == Outcome(None, COMMIT, ("17",)) and result.mode == "synthetic"
    assert repo.effects == EFFECTS and repo.factories == [TARGET]
    assert repo.view.base_sha == HEAD
    assert repo.view.ref == Ref(TARGET.branch, COMMIT)
    assert repo.view.pulls[0].draft is True
    assert [i.phase for i in repo.ledger.history] == EFFECTS + ["verify"]
    saved = repo.ledger.records[TARGET.key]
    assert (saved.tree, saved.commit, saved.number) == (TREE, COMMIT, "17")
    assert saved.plan.digest == review.candidate_digest
    assert [phase for phase, _ in repo.reads] == ["blob", "blob", "tree", "commit", "ref", "ref", "verify"]
    for marker in ("canary", "AssertionError", "return requested", "pickup ledger", "@@"):
        assert marker not in repr((repo.message, repo.ledger.history, result, repo.ports.events.steps))
    for fact in ("E1", "E2", "E3", "V1–V9", "CI unknown", "12/12", "13/12", saved.plan.digest):
        assert fact in repo.message[1]


@pytest.mark.parametrize("options,reason", [
    ({"scenario": None}, "preview_only"), ({"ml": False}, "preview_only"),
    ({"scenario": replace(SCENARIO, profile="replay")}, "preview_only"),
    ({"scenario": replace(SCENARIO, enabled=False)}, "preview_only"),
    ({"scenario": replace(SCENARIO, profile="live")}, "preview_only"),
    ({"head": TREE}, "stale_base"), ({"unread": True}, "policy_rejected"),
])
def test_preview_or_refusal_never_constructs_writer(options, reason):
    repo = Repository()
    review, result = repo.run(**options)
    assert result.reason == reason
    assert repo.factories == repo.effects == repo.reads == repo.ledger.history == []
    if options.get("unread"):
        assert [c.result for c in review.checks] == ["pass", "pass", "fail"] + ["skipped"] * 6
        assert review.safe_diff is review.candidate_digest is None


@pytest.mark.parametrize("change,reason", [
    ({"base_sha": TREE}, "stale_base"), ({"failed": False}, "stale_attempt"),
    ({"attempt": replace(SCOPE.attempt, run_attempt=3)}, "stale_attempt"),
    ({"enabled": False}, "publication_disabled"), ({"emergency_stop": True}, "publication_disabled"),
    ({"conflict_free": False}, "duplicate_publication"),
    ({"ref": Ref(TARGET.branch, COMMIT)}, "duplicate_publication"),
    ({"complete": False}, "publication_unknown"),
    ({"target": replace(TARGET, installation_id="77")}, "publication_unknown"),
])
def test_blocked_before_factory(change, reason):
    repo = Repository()
    repo.view = replace(repo.view, **change)
    assert repo.run()[1].reason == reason
    assert repo.factories == repo.effects == []


def test_unique_intent_across_concurrent_attempts_and_redelivery():
    ledger = Ledger()
    rendezvous = Barrier(2, timeout=5)
    original = ledger.reserve

    def reserve(intent):
        rendezvous.wait()
        return original(intent)

    ledger.reserve = reserve
    rerun = replace(
        SCOPE, incident_id="second", session_id="rerun",
        attempt=replace(SCOPE.attempt, run_attempt=3, workflow_run_id="900"),
    )
    repos = [Repository(t, ledger) for t in (TARGET, replace(TARGET, scope=rerun))]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda r: r.run(replace(SCENARIO, target=r.target))[1], repos))
    assert {result.reason for result in results} == {None, "duplicate_publication"}
    assert len(ledger.records) == 1
    assert repos[0].effects + repos[1].effects == EFFECTS
    assert sum(len(r.factories) for r in repos) == 1
    ledger.reserve = original
    assert repos[0].run()[1].reason == "duplicate_publication"
    assert repos[0].effects + repos[1].effects == EFFECTS
