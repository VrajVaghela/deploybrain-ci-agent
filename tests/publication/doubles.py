"""Single-repository test graph and process-local conditional intent store."""

from dataclasses import replace
from threading import Lock

from agent.fakes import HEAD, PATH, REPLACEMENT, SOURCE_ID
from agent.git_fakes import ROOT
from deploybrain.agent.authority import git_blob_id
from deploybrain.publication import simulate
from deploybrain.publication.ports import Edit, Prepared, Pull, Ref, Snapshot

from .fakes import POLICY, SCENARIO, TARGET, proposal

TREE, COMMIT = "d" * 40, "e" * 40
EFFECTS = ["blob", "tree", "commit", "ref", "draft"]


class Ledger:
    def __init__(self):
        self.lock = Lock()
        self.records = {}
        self.history = []

    def reserve(self, intent):
        key = intent.plan.target.key
        with self.lock:
            if key in self.records:
                return False
            self.records[key] = intent
            self.history.append(intent)
            return True

    def advance(self, previous, updated):
        key = previous.plan.target.key
        with self.lock:
            if self.records.get(key) != previous:
                return False
            self.records[key] = updated
            self.history.append(updated)
            return True

    def current(self, intent):
        with self.lock:
            return self.records.get(intent.plan.target.key) == intent


class Repository:
    def __init__(self, target=TARGET, ledger=None):
        self.target = target
        self.ledger = ledger or Ledger()
        self.view = Snapshot(target, True, HEAD, target.scope.attempt, True, True, True, False)
        self.factories = []
        self.effects = []
        self.reads = []
        self.after = lambda phase: None
        self.before = lambda phase: None

    def inspect(self, intent, timeout):
        self.reads.append((intent.phase, timeout))
        assert intent.plan.target == self.target and 0 < timeout <= 60
        return self.view

    def writer_for(self, target):
        self.factories.append(target)
        return FakeWriter(self, target)

    def run(self, scenario=SCENARIO, head=HEAD, **options):
        candidate, self.ports = proposal(scope=self.target.scope, **options)
        return simulate(
            candidate, self.ports, policy=POLICY, current_head_sha=head,
            scenario=scenario, store=self.ledger, reader=self, writer_for=self.writer_for,
        )


class FakeWriter:
    def __init__(self, repo, target):
        self.repo = repo
        self.target = target

    def effect(self, phase, timeout, **changes):
        repo = self.repo
        assert 0 < timeout <= 45 and repo.target == self.target
        intent = repo.ledger.records[self.target.key]
        assert intent.phase == phase and intent.plan.target == self.target
        repo.before(phase)
        repo.effects.append(phase)
        repo.view = replace(repo.view, **changes)
        repo.after(phase)

    def create_blob(self, content, timeout):
        assert content == REPLACEMENT.encode()
        self.effect("blob", timeout)
        return git_blob_id(content)

    def create_tree(self, base_tree, edit, timeout):
        assert base_tree == ROOT
        assert edit == Edit(PATH, SOURCE_ID, git_blob_id(REPLACEMENT.encode()))
        self.edit = edit
        self.effect("tree", timeout)
        return TREE

    def create_commit(self, parent, tree, timeout):
        assert parent == HEAD and tree == TREE
        prepared = Prepared(COMMIT, (parent,), ROOT, tree, (self.edit,))
        self.effect("commit", timeout, prepared=prepared)
        return COMMIT

    def create_ref(self, ref, timeout):
        assert self.repo.view.ref is None and ref == Ref(self.target.branch, COMMIT)
        assert ref.branch != self.target.base
        self.effect("ref", timeout, ref=ref)
        return ref

    def create_draft(self, branch, base, title, body, timeout):
        repo = self.repo
        repo.message = (title, body)
        assert branch == self.target.branch and base == self.target.base
        assert repo.view.ref == Ref(branch, COMMIT) and not repo.view.pulls
        digest = body.split()[-1]
        pull = Pull("17", "123", "123", repo.view.ref, Ref(base, HEAD), digest, "open", True)
        self.effect("draft", timeout, pulls=(pull,))
        return pull.number
