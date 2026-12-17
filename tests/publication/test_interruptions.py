"""Faults at the simulated transport and worker boundaries. Never retry writes."""

from dataclasses import replace

import pytest

from agent.fakes import HEAD, FakeClock
from deploybrain.publication import reconcile
from deploybrain.publication.ports import Pull, Ref
from deploybrain.publication.recovery import Outcome

from .doubles import COMMIT, EFFECTS, TREE, FakeWriter, Repository
from .fakes import TARGET


def fail(*args):
    raise TimeoutError("canary")


@pytest.mark.parametrize("phase", EFFECTS)
@pytest.mark.parametrize("when", ["before", "after"])
def test_failure_or_lost_response_freezes_intent(phase, when):
    repo = Repository()

    def interrupt(step):
        if step == phase:
            fail()

    setattr(repo, when, interrupt)
    _, result = repo.run()
    assert result.reconciled and result.ci == "unknown"
    assert repo.reads[-1] == (phase, 60)
    assert repo.effects == EFFECTS[:EFFECTS.index(phase) + (when == "after")]
    assert repo.ledger.records[TARGET.key].phase == phase
    assert "canary" not in repr((result, repo.ledger.history, repo.ports.events.steps))
    if "draft" in repo.effects:
        assert result == Outcome(None, COMMIT, ("17",), True, "publication_unknown")
    else:
        assert result.reason == "publication_unknown" and not result.observed_pulls
        assert result.observed_head == (COMMIT if "ref" in repo.effects else None)
    previous = repo.effects.copy()
    assert repo.run()[1].reason == "duplicate_publication"
    assert repo.effects == previous and len(repo.factories) == 1


class Crash(BaseException):
    """Bypass in-process handling to exercise standalone read-only recovery."""


@pytest.mark.parametrize("phase", ["intent", *EFFECTS])
def test_worker_crash_retains_only_intent_and_graph(phase):
    repo = Repository()

    def crash(step):
        if step == phase:
            raise Crash

    repo.after = crash
    repo.writer_for = lambda target: crash("intent") or FakeWriter(repo, target)
    with pytest.raises(Crash):
        repo.run()
    previous = repo.effects.copy()
    saved = repo.ledger.records[TARGET.key]
    repo.ports = None
    clock = FakeClock()
    clock.elapsed = 86400
    result = reconcile(saved, repo, clock)
    assert result.reconciled
    assert result.reason == (None if phase == "draft" else "publication_unknown")
    assert result.observed_head == (COMMIT if phase in ("ref", "draft") else None)
    assert repo.effects == previous and repo.reads[-1][1] == 60


def revoke(repo, cause):
    if cause == "review_closed":
        repo.ports.clock.elapsed = 900
    elif cause == "budget_exhausted":
        repo.ports.clock.elapsed = 45
    elif cause == "session_lost":
        repo.ports.guard.active = False
    elif cause == "stale_base":
        repo.view = replace(repo.view, base_sha=TREE)
    elif cause == "stale_attempt":
        repo.view = replace(repo.view, failed=False)
    elif cause == "publication_disabled":
        repo.view = replace(repo.view, emergency_stop=True)
    else:
        raise AssertionError


@pytest.mark.parametrize("phase", EFFECTS[:-1])
@pytest.mark.parametrize("cause", [
    "review_closed", "session_lost", "stale_base", "stale_attempt",
    "publication_disabled", "budget_exhausted",
])
def test_recheck_between_effects(phase, cause):
    repo = Repository()
    repo.after = lambda step: revoke(repo, cause) if step == phase else None
    result = repo.run()[1]
    assert result.reason == cause and result.reconciled
    assert repo.effects == EFFECTS[:EFFECTS.index(phase) + 1]
    assert result.observed_head == (COMMIT if phase == "ref" else None)
    assert not result.observed_pulls
    if cause in ("session_lost", "review_closed", "budget_exhausted"):
        assert repo.ledger.history[-1].phase == phase


@pytest.mark.parametrize("cause", ["review_closed", "session_lost", "budget_exhausted"])
@pytest.mark.parametrize("lost", [False, True])
def test_in_flight_draft_is_visible_with_warning(cause, lost):
    repo = Repository()

    def race(step):
        if step == "draft":
            revoke(repo, cause)
            if lost:
                fail()

    repo.after = race
    result = repo.run()[1]
    assert result == Outcome(None, COMMIT, ("17",), True, cause)
    assert repo.ledger.history[-1].phase == "draft" and repo.effects == EFFECTS


@pytest.mark.parametrize("cause", ["stale_base", "stale_attempt"])
def test_stale_after_draft_is_never_success(cause):
    repo = Repository()
    repo.after = lambda step: revoke(repo, cause) if step == "draft" else None
    result = repo.run()[1]
    assert result == Outcome(cause, COMMIT, ("17",))
    assert repo.effects == EFFECTS


@pytest.mark.parametrize("phase", EFFECTS)
def test_fence_failure_blocks_next_dispatch(phase):
    repo = Repository()
    repo.ledger.current = lambda intent: intent.phase != phase
    assert repo.run()[1].reason == "session_lost"
    assert repo.effects == EFFECTS[:EFFECTS.index(phase)]


@pytest.mark.parametrize("phase", EFFECTS)
def test_store_failure_after_each_effect(phase):
    repo = Repository()
    original = repo.ledger.advance
    repo.ledger.advance = lambda old, new: fail() if old.phase == phase else original(old, new)
    result = repo.run()[1]
    assert result.reconciled and result.reason == (None if phase == "draft" else "publication_unknown")
    assert repo.ledger.history[-1].phase == phase
    assert repo.effects == EFFECTS[:EFFECTS.index(phase) + 1]


@pytest.mark.parametrize("method", ["reserve", "writer_for", "inspect"])
def test_initial_failure_never_dispatches(method):
    repo = Repository()
    setattr(repo.ledger if method == "reserve" else repo, method, fail)
    result = repo.run()[1]
    assert result.reason == "publication_unknown" and "canary" not in repr(result)
    assert repo.factories == repo.effects == []


@pytest.mark.parametrize("read", range(1, 8))
def test_each_read_can_fail_without_repeating_effects(read):
    repo = Repository()
    original = repo.inspect

    def faulty(intent, timeout):
        view = original(intent, timeout)
        if len(repo.reads) == read:
            fail()
        return view

    repo.inspect = faulty
    result = repo.run()[1]
    assert result.reason == (None if read == 7 else "publication_unknown")
    assert result.reconciled and len(repo.reads) == read + 1
    assert repo.effects == EFFECTS[:max(0, read - 2)]


def test_unavailable_recovery_preserves_previous_ref_observation():
    repo = Repository()

    def offline(step):
        if step == "draft":
            repo.inspect = fail
            fail()

    repo.after = offline
    assert repo.run()[1] == Outcome("publication_unknown", COMMIT, (), True)
    assert repo.effects == EFFECTS


@pytest.mark.parametrize("phase", ["commit", "ref"])
def test_corrupt_prepared_commit_blocks_next_call(phase):
    repo = Repository()

    def corrupt(step):
        if step == phase:
            repo.view = replace(repo.view, prepared=replace(repo.view.prepared, parents=(TREE,)))

    repo.after = corrupt
    assert repo.run()[1].reason == "publication_unknown"
    assert repo.effects == EFFECTS[:EFFECTS.index(phase) + 1]


@pytest.mark.parametrize("state", ["open", "closed"])
def test_matching_pr_before_dispatch_is_never_adopted(state):
    repo = Repository()

    def conflict(step):
        if step == "ref":
            plan = repo.ledger.history[-1].plan
            pull = Pull("17", "123", "123", repo.view.ref, Ref("main", HEAD), plan.digest, state, True)
            repo.view = replace(repo.view, pulls=(pull,))

    repo.after = conflict
    assert repo.run()[1] == Outcome("duplicate_publication", COMMIT, ("17",), True)
    assert repo.effects == EFFECTS[:-1]


def test_wrong_writer_binding():
    repo = Repository()
    repo.writer_for = lambda target: FakeWriter(repo, replace(target, base="other"))
    assert repo.run()[1].reason == "identity_mismatch" and not repo.effects


def test_lease_lost_during_final_read_before_ref():
    repo = Repository()
    original = repo.inspect

    def expire(intent, timeout):
        if intent.phase == "ref":
            repo.ports.guard.active = False
        return original(intent, timeout)

    repo.inspect = expire
    assert repo.run()[1].reason == "session_lost" and repo.effects == EFFECTS[:3]
