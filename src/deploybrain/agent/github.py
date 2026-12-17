"""Pinned Git objects. Track A supplies the scoped transport and sensitivity check."""

import re
from dataclasses import dataclass, field
from typing import Callable, Literal, Protocol

from .authority import allowed_source_path, git_blob_id, is_sha, safe_text
from .patch import apply_patch
from .ports import Diff, File, IdentityMismatch, Remaining, Scope
from .protocol import MAX_BYTES


@dataclass(frozen=True)
class GitObject:
    scope: Scope
    sha: str
    complete: bool  # All pages, untruncated and unredacted.


@dataclass(frozen=True)
class Change:
    path: str
    status: str
    blob_id: str
    additions: int
    deletions: int
    patch: str | None = field(repr=False)


@dataclass(frozen=True)
class Commit(GitObject):
    tree_sha: str
    parents: tuple[str, ...]
    changes: tuple[Change, ...] = field(repr=False)


@dataclass(frozen=True)
class Entry:
    name: str
    kind: str
    mode: str
    sha: str
    size: int | None = None


@dataclass(frozen=True)
class Tree(GitObject):
    entries: tuple[Entry, ...] = field(repr=False)


@dataclass(frozen=True)
class Blob(GitObject):
    size: int
    content: bytes = field(repr=False)


class ReadTransport(Protocol):
    """Proposed A boundary. Pin installation and repository to scope at creation.

    One bounded read by full object ID. Return normalized commit metadata,
    a nonrecursive tree or strictly decoded blob bytes. No implicit retries.
    """

    scope: Scope

    def get(
        self, kind: Literal["commit", "tree", "blob"], sha: str, timeout: float
    ) -> Commit | Tree | Blob: ...


# Reject common credential and masking markers even on synthetic input.
# A's configured check must also approve the exact text, without sanitizing it.
_SENSITIVE = re.compile(
    r"-----BEGIN .*PRIVATE KEY|github_pat_|gh[pousr]_|(?:AKIA|ASIA)[A-Z0-9]{16}"
    r"|authorization\s*:|bearer\s+|[?&](?:x-amz-|signature=|token=)"
    r"|(?:password|secret|token|api[_-]?key)[\x22']?\s*[:=]"
    r"|redacted|\*{3,}",
    re.IGNORECASE,
)


def shareable(text: str, approve: Callable[[str], bool]) -> bool:
    return safe_text(text) and not _SENSITIVE.search(text) and approve(text) is True


def verify_blob(entry: Entry, content: bytes) -> None:
    if type(content) is not bytes or len(content) != entry.size:
        raise ValueError
    if git_blob_id(content) != entry.sha:
        raise IdentityMismatch


class GitHubSource:
    def __init__(self, transport: ReadTransport, safe_to_share: Callable[[str], bool]):
        self.transport = transport
        self.safe_to_share = safe_to_share

    def _text(self, text: str) -> str:
        if not shareable(text, self.safe_to_share):
            raise ValueError
        return text

    def _get(self, scope: Scope, kind, sha: str, remaining: Remaining):
        if self.transport.scope != scope or not is_sha(sha):
            raise IdentityMismatch
        obj = self.transport.get(kind, sha, remaining())
        remaining()
        expected = {"commit": Commit, "tree": Tree, "blob": Blob}[kind]
        if not isinstance(obj, expected) or obj.scope != scope or obj.sha != sha:
            raise IdentityMismatch
        if obj.complete is not True:
            raise ValueError
        return obj

    def _head(self, scope: Scope, remaining: Remaining) -> Commit:
        if not allowed_source_path(scope.allowed_path):
            raise ValueError
        head = self._get(scope, "commit", scope.head_sha, remaining)
        parent_sha, = head.parents
        if not is_sha(parent_sha) or parent_sha == head.sha:
            raise IdentityMismatch
        return head

    def _resolve(self, scope: Scope, tree_sha: str, remaining: Remaining) -> Entry:
        components = scope.allowed_path.split("/")
        for index, name in enumerate(components):
            tree = self._get(scope, "tree", tree_sha, remaining)
            # Exact, unique component. Never dereference links or follow URLs.
            entry, = (item for item in tree.entries if item.name == name)
            if not is_sha(entry.sha):
                raise IdentityMismatch
            if index == len(components) - 1:
                if (entry.kind, entry.mode) != ("blob", "100644"):
                    raise ValueError
                if type(entry.size) is not int or not 0 < entry.size <= MAX_BYTES:
                    raise ValueError
                return entry
            if (entry.kind, entry.mode) != ("tree", "040000"):
                raise ValueError
            tree_sha = entry.sha
        raise ValueError

    def _content(self, scope: Scope, entry: Entry, remaining: Remaining) -> str:
        blob = self._get(scope, "blob", entry.sha, remaining)
        if type(blob.size) is not int or blob.size != entry.size:
            raise ValueError
        verify_blob(entry, blob.content)
        return self._text(blob.content.decode("utf-8"))

    def read_file(self, scope: Scope, remaining: Remaining) -> File:
        root = self._head(scope, remaining).tree_sha
        entry = self._resolve(scope, root, remaining)
        return File(scope, entry.sha, entry.mode, self._content(scope, entry, remaining), root)

    def confirm_file(self, receipt: File, remaining: Remaining) -> bool:
        # A commit response can include patch data. Start at the root tree
        # already pinned by E3 so the recheck never retrieves a missing diff.
        entry = self._resolve(receipt.scope, receipt.tree_sha, remaining)
        verify_blob(entry, receipt.text.encode("utf-8"))
        return (entry.sha, entry.mode) == (receipt.blob_id, receipt.mode)

    def read_diff(self, scope: Scope, remaining: Remaining) -> Diff:
        head = self._head(scope, remaining)
        change, = head.changes  # Pilot supports exactly one in-place change.
        if change.path != scope.allowed_path or change.status != "modified" or not change.patch:
            raise ValueError
        patch = self._text(change.patch)
        target = self._resolve(scope, head.tree_sha, remaining)
        if change.blob_id != target.sha:
            raise IdentityMismatch

        # Only read_file fetches the head blob and can establish E3. Prove
        # completeness independently by reconstructing its ID from the parent.
        parent = self._get(scope, "commit", head.parents[0], remaining)
        base = self._resolve(scope, parent.tree_sha, remaining)
        if base.sha == target.sha:
            raise ValueError
        original = self._content(scope, base, remaining)
        reconstructed, hunks = apply_patch(original, patch, change.additions, change.deletions)
        verify_blob(target, reconstructed.encode("utf-8"))
        self._text(reconstructed)
        path = scope.allowed_path
        text = self._text(f"--- a/{path}\n+++ b/{path}\n{hunks}")
        return Diff(scope, parent.sha, target.sha, text, original)
