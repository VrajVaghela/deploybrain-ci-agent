from dataclasses import replace

import pytest

from agent.fakes import HEAD, PATH, SCOPE, SOURCE_ID, FakeClock
from agent.git_fakes import ROOT
from deploybrain.publication.gate import Plan
from deploybrain.publication.ports import Edit, Intent, Prepared, Pull, Ref, Snapshot
from deploybrain.publication.recovery import Outcome, reconcile

from .fakes import TARGET

BLOB, TREE, COMMIT = "c" * 40, "d" * 40, "e" * 40
PLAN = Plan(TARGET, ROOT, SOURCE_ID, BLOB, "f" * 64)
INTENT = Intent(PLAN, "draft", TREE, COMMIT)
REF = Ref(TARGET.branch, COMMIT)
PULL = Pull("17", "123", "123", REF, Ref("main", HEAD), PLAN.digest, "open", True)
EDIT = Edit(PATH, SOURCE_ID, BLOB)
PREPARED = Prepared(COMMIT, (HEAD,), ROOT, TREE, (EDIT,))
VIEW = Snapshot(TARGET, True, HEAD, SCOPE.attempt, True, True, True, False, REF, (PULL,), PREPARED)


class ReadOnly:
    target = TARGET

    def __init__(self, view):
        self.view = view

    def inspect(self, intent, timeout):
        assert timeout == 60
        return self.view


def test_recover_only_exact_draft_after_lost_response_even_when_writes_disabled():
    view = replace(VIEW, enabled=False, emergency_stop=True)
    assert reconcile(INTENT, ReadOnly(view), FakeClock()) == Outcome(None, COMMIT, ("17",), True)


@pytest.mark.parametrize("change", [
    {"branch": "unrelated"}, {"sha": "9" * 40},
])
def test_wrong_branch_or_head(change):
    view = replace(VIEW, ref=replace(REF, **change))
    assert reconcile(INTENT, ReadOnly(view), FakeClock()).reason == "publication_unknown"


@pytest.mark.parametrize("change", [
    {"commit": HEAD}, {"parents": ()}, {"parents": (HEAD, BLOB)}, {"parents": (TREE,)},
    {"tree": ROOT}, {"base_tree": TREE}, {"changes": ()}, {"changes": (EDIT, EDIT)},
    {"changes": (replace(EDIT, mode="100755"),)}, {"changes": (replace(EDIT, path="test.py"),)},
    {"changes": (replace(EDIT, before=BLOB),)}, {"changes": (replace(EDIT, after=SOURCE_ID),)},
])
def test_prepared_commit_requires_exact_one_file_comparison(change):
    view = replace(VIEW, prepared=replace(PREPARED, **change))
    assert reconcile(INTENT, ReadOnly(view), FakeClock()).reason == "publication_unknown"


@pytest.mark.parametrize("change", [
    {"repository_id": "456"}, {"head_repository_id": "456"}, {"state": "closed"},
    {"draft": False}, {"draft": 1}, {"head": Ref("other", COMMIT)},
    {"head": Ref(TARGET.branch, HEAD)}, {"base": Ref("other", HEAD)},
    {"base": Ref("main", TREE)}, {"digest": "b" * 64},
])
def test_changed_or_closed_draft_requires_manual_review(change):
    view = replace(VIEW, pulls=(replace(PULL, **change),))
    assert reconcile(INTENT, ReadOnly(view), FakeClock()) == Outcome(
        "publication_unknown", COMMIT, ("17",), True,
    )


@pytest.mark.parametrize("change", [
    {"complete": 1}, {"target": replace(TARGET, installation_id="1")},
    {"pulls": (PULL, PULL)}, {"pulls": ()}, {"ref": None}, {"prepared": None},
    {"pulls": (replace(PULL, number="canary"),)},
])
def test_partial_conflicting_or_unscoped_observations(change):
    result = reconcile(INTENT, ReadOnly(replace(VIEW, **change)), FakeClock())
    assert result.reason == "publication_unknown" and "canary" not in repr(result)


@pytest.mark.parametrize("intent", [
    replace(INTENT, phase="ref"), replace(INTENT, phase="verify", number="2"),
    replace(INTENT, phase="verify"), replace(INTENT, commit=None), replace(INTENT, tree=None),
])
def test_do_not_adopt_an_unexpected_draft(intent):
    assert reconcile(intent, ReadOnly(VIEW), FakeClock()).reason == "publication_unknown"


@pytest.mark.parametrize("elapsed", [-1, float("nan"), 60, 61])
def test_independent_read_budget(elapsed):
    clock = FakeClock()
    class Delayed(ReadOnly):
        def inspect(self, intent, timeout):
            clock.elapsed = elapsed
            return super().inspect(intent, timeout)
    assert reconcile(INTENT, Delayed(VIEW), clock) == Outcome("publication_unknown", reconciled=True)
