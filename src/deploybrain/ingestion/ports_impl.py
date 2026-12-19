"""The boundaries Track C's agent calls out through.

Track C ships the Protocols and their consumers; these are the live
implementations. Every shape here is dictated by `agent/ports.py` and
`agent/github.py` — when they disagree, those files are right.

Nothing here constructs a Bedrock client. `build_ports` takes the provider
already built, so importing this module never reaches AWS.
"""

import base64
import logging
import os
import re
import threading
import time
from datetime import UTC, datetime

import httpx

from deploybrain.agent.github import (
    Blob, Change, Commit, Entry, GitHubSource, ReadTransport, Tree,
)
from deploybrain.agent.ports import Clock, Events, Ports, Provider, Scope, Session, Usage
from deploybrain.contracts import CleanedLog

from .classify_route import MODE, MODEL_VERSION, THRESHOLD

logger = logging.getLogger("deploybrain.ingestion")

API = "https://api.github.com"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
LEASE_SECONDS = 120.0


class SystemClock:
    """Wall time for deadlines, monotonic time for elapsed measurement."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return time.monotonic()


# Credentials that must never reach a model. Track C screens for these too;
# this is the configured check it additionally requires, and it only ever
# approves or refuses, never edits the text.
_CREDENTIALS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\baws_secret_access_key\b", re.I),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\b\s*[:=]\s*\S", re.I),
    re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
)


def safe_to_share(text: str) -> bool:
    """Approve text for a prompt. Returns True only on an explicit pass."""
    if not isinstance(text, str) or not text.strip():
        return False
    return not any(pattern.search(text) for pattern in _CREDENTIALS)


class LeaseGuard:
    """One worker's claim on one investigation, with a per-incident call budget.

    `reserve` hands out strictly increasing ordinals under the lease, so two
    threads can never be issued the same request number.
    """

    def __init__(self, scope: Scope, clock: Clock, *, seconds: float = LEASE_SECONDS):
        self.scope = scope
        self.clock = clock
        self.expires = clock.monotonic() + seconds
        self.charged = 0
        self._lock = threading.Lock()

    def owns(self, scope: Scope) -> bool:
        return scope == self.scope and self.clock.monotonic() < self.expires

    def release(self) -> None:
        self.expires = -1.0

    def reserve(self, scope: Scope, cap: int) -> int | None:
        with self._lock:
            if not self.owns(scope) or self.charged >= cap:
                return None
            self.charged += 1
            return self.charged


class LoggingEvents:
    """A stand-in until Track D's sink exists. Safe summaries only."""

    def emit_step(
        self, incident_id: str, session_id: str, kind: str, tool: str | None,
        summary: str, evidence_ids: tuple[str, ...], duration_ms: int | None,
        usage: Usage | None,
    ) -> None:
        logger.info(
            "step incident_id=%s session_id=%s kind=%s tool=%s evidence=%s ms=%s usage=%s | %s",
            incident_id, session_id, kind, tool, ",".join(evidence_ids),
            duration_ms, usage, summary,
        )


class TransportError(Exception):
    """The object could not be retrieved intact within its budget."""


class GitHubReadTransport:
    """One bounded read of one Git object, pinned to a single scope.

    Objects are addressed by full SHA only. A branch is never resolved here,
    so a moving ref cannot change what the agent is shown mid-investigation.
    """

    def __init__(self, scope: Scope, token: str, *, max_bytes: int = MAX_RESPONSE_BYTES):
        self.scope = scope
        self.max_bytes = max_bytes
        self._headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Authorization": f"Bearer {token}",
        }

    def _json(self, path: str, timeout: float) -> tuple[dict, bool]:
        """The decoded body, and whether the server said there is more of it."""
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            raise TransportError("no time left for the read")
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            with client.stream("GET", f"{API}{path}", headers=self._headers) as response:
                if response.status_code != 200:
                    raise TransportError(f"status {response.status_code}")
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > self.max_bytes:
                        raise TransportError("response exceeded the size limit")
                paged = 'rel="next"' in response.headers.get("link", "")
        return httpx.Response(200, content=bytes(body)).json(), paged

    def _commit(self, sha: str, timeout: float) -> Commit:
        body, paged = self._json(f"/repos/{self.scope.repo}/commits/{sha}", timeout)
        files = body.get("files") or ()
        changes = tuple(
            Change(
                path=item["filename"], status=item["status"], blob_id=item["sha"],
                additions=item["additions"], deletions=item["deletions"],
                patch=item.get("patch"),
            )
            for item in files
        )
        # A commit whose file list is paged is not the whole change.
        return Commit(
            scope=self.scope, sha=body["sha"], complete=not paged,
            tree_sha=body["commit"]["tree"]["sha"],
            parents=tuple(parent["sha"] for parent in body["parents"]),
            changes=changes,
        )

    def _tree(self, sha: str, timeout: float) -> Tree:
        body, paged = self._json(f"/repos/{self.scope.repo}/git/trees/{sha}", timeout)
        entries = tuple(
            Entry(
                name=item["path"], kind=item["type"], mode=item["mode"],
                sha=item["sha"], size=item.get("size"),
            )
            for item in body.get("tree", ())
        )
        complete = body.get("truncated") is False and not paged
        return Tree(scope=self.scope, sha=body["sha"], complete=complete, entries=entries)

    def _blob(self, sha: str, timeout: float) -> Blob:
        body, paged = self._json(f"/repos/{self.scope.repo}/git/blobs/{sha}", timeout)
        size = body.get("size")
        if body.get("encoding") != "base64":
            # Oversized blobs come back unencoded and empty.
            return Blob(self.scope, body["sha"], False, size or 0, b"")
        content = base64.b64decode(body.get("content", ""))
        complete = not paged and type(size) is int and len(content) == size
        return Blob(self.scope, body["sha"], complete, size or 0, content)

    def get(self, kind: str, sha: str, timeout: float) -> Commit | Tree | Blob:
        readers = {"commit": self._commit, "tree": self._tree, "blob": self._blob}
        if kind not in readers:
            raise TransportError(f"unsupported object kind {kind!r}")
        try:
            return readers[kind](sha, timeout)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise TransportError(f"{kind} {sha[:7]}: {type(error).__name__}") from None


def build_scope(log: CleanedLog, session_id: str, allowed_path: str) -> Scope:
    """The worker's binding, in exactly the shape `check_input` reconstructs."""
    return Scope(
        incident_id=log.incident_id, session_id=session_id, attempt=log.attempt,
        repo=log.repo, head_sha=log.head_sha, allowed_path=allowed_path,
    )


def build_ports(
    scope: Scope, provider: Provider, *, token: str | None = None,
    events: Events | None = None, clock: Clock | None = None,
    guard: LeaseGuard | None = None, transport: ReadTransport | None = None,
) -> Ports:
    """Assemble one investigation's ports. Construct a fresh set per incident.

    The three routing values come from `classify_route`, the same module that
    stamps them onto the Route, so `check_route` cannot see them disagree.
    """
    clock = clock or SystemClock()
    if transport is None:
        transport = GitHubReadTransport(scope, token or os.environ["GITHUB_TOKEN"])
    return Ports(
        session=Session(scope),
        clock=clock,
        guard=guard or LeaseGuard(scope, clock),
        source=GitHubSource(transport, safe_to_share),
        provider=provider,
        events=events or LoggingEvents(),
        mode=MODE,
        model_version=MODEL_VERSION,
        threshold=THRESHOLD,
    )
