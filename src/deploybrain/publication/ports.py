"""Proposed A/D boundaries. Only test doubles implement these ports."""

from dataclasses import dataclass
from typing import Literal, Protocol

from deploybrain.contracts import AttemptKey

from .gate import Plan, Target


@dataclass(frozen=True)
class Intent:
    """Next possible effect and confirmed identifiers. Never store source."""

    plan: Plan
    phase: Literal["blob", "tree", "commit", "ref", "draft", "verify"] = "blob"
    tree: str | None = None
    commit: str | None = None
    number: str | None = None


class Store(Protocol):
    """Conditional operations under the current worker lease. Raise on outage."""

    def reserve(self, intent: Intent) -> bool:
        """Insert once by target.key. False only on duplicate."""
        ...

    def advance(self, previous: Intent, updated: Intent) -> bool: ...
    def current(self, intent: Intent) -> bool: ...


@dataclass(frozen=True)
class Edit:
    path: str
    before: str
    after: str
    mode: str = "100644"


@dataclass(frozen=True)
class Prepared:
    commit: str
    parents: tuple[str, ...]
    base_tree: str
    tree: str
    changes: tuple[Edit, ...]


@dataclass(frozen=True)
class Ref:
    branch: str
    sha: str


@dataclass(frozen=True)
class Pull:
    number: str
    repository_id: str
    head_repository_id: str
    head: Ref
    base: Ref
    digest: str
    state: str
    draft: bool


@dataclass(frozen=True)
class Snapshot:
    """Complete scoped read including exact ref, commit comparison and PRs in all states."""

    target: Target
    complete: bool
    base_sha: str
    attempt: AttemptKey
    failed: bool
    conflict_free: bool
    enabled: bool
    emergency_stop: bool
    ref: Ref | None = None
    pulls: tuple[Pull, ...] = ()
    prepared: Prepared | None = None


class Reader(Protocol):
    target: Target

    def inspect(self, intent: Intent, timeout: float) -> Snapshot: ...


class Writer(Protocol):
    """One simulated attempt per call. No update, overwrite or deletion operations."""

    target: Target

    def create_blob(self, content: bytes, timeout: float) -> str: ...
    def create_tree(self, base_tree: str, edit: Edit, timeout: float) -> str: ...
    def create_commit(self, parent: str, tree: str, timeout: float) -> str: ...
    def create_ref(self, ref: Ref, timeout: float) -> Ref: ...
    def create_draft(
        self, branch: str, base: str, title: str, body: str, timeout: float,
    ) -> str: ...
