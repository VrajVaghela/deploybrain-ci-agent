"""In-memory Git object graph for the scoped transport proposal."""

from dataclasses import replace
from hashlib import sha1

from deploybrain.agent.github import Blob, Change, Commit, Entry, GitHubSource, Tree
from deploybrain.agent.ports import Session

from .fakes import HEAD, PATCH, PATH, SCOPE, SOURCE, FakeGuard, scripted

ROOT, SRC, DISPATCH = ("1" * 40, "2" * 40, "3" * 40)
PARENT = "b" * 40
PARENT_ROOT, PARENT_SRC, PARENT_DISPATCH = ("4" * 40, "5" * 40, "6" * 40)
ORIGINAL = SOURCE.replace("requested < available", "requested <= available")
HUNKS = PATCH.split("\n", 2)[2].rstrip("\n")


class Objects:
    def __init__(self, content=SOURCE.encode(), parent=ORIGINAL.encode(), scope=SCOPE):
        self.scope = scope
        self.calls = []
        self.objects = {}
        self.blob_id = self.add_version(HEAD, ROOT, SRC, DISPATCH, content)
        self.parent_id = self.add_version(PARENT, PARENT_ROOT, PARENT_SRC, PARENT_DISPATCH, parent)
        self.change = Change(PATH, "modified", self.blob_id, 1, 1, HUNKS)
        self.alter(HEAD, parents=(PARENT,), changes=(self.change,))

    def add_version(self, commit, root, src, dispatch, content):
        size = len(content)
        oid = sha1(b"blob %d\0" % size + content, usedforsecurity=False).hexdigest()
        self.objects.update({
            commit: Commit(self.scope, commit, True, root, (), ()),
            root: Tree(self.scope, root, True, (Entry("src", "tree", "040000", src),)),
            src: Tree(self.scope, src, True, (Entry("dispatch", "tree", "040000", dispatch),)),
            dispatch: Tree(self.scope, dispatch, True, (
                Entry("allocation.py", "blob", "100644", oid, size),
            )),
            oid: Blob(self.scope, oid, True, size, content),
        })
        return oid

    def alter(self, oid, **changes):
        self.objects[oid] = replace(self.objects[oid], **changes)

    def get(self, kind, sha, timeout):
        self.calls.append((kind, sha, timeout))
        return self.objects[sha]


def investigation(objects, *replies, safe_to_share=lambda text: True, scope=SCOPE):
    return scripted(
        *replies, source=GitHubSource(objects, safe_to_share),
        session=Session(scope), guard=FakeGuard(scope),
    )
