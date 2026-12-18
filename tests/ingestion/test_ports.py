import base64
import json
from hashlib import sha1
from pathlib import Path

import httpx
import pytest

from deploybrain.agent.github import Blob, Commit, GitHubSource, Tree
from deploybrain.agent.ports import IdentityMismatch, Ports, Scope, Session
from deploybrain.ingestion import ports_impl
from deploybrain.ingestion.classify_route import MODE, MODEL_VERSION, THRESHOLD
from deploybrain.ingestion.ports_impl import (
    GitHubReadTransport, LeaseGuard, LoggingEvents, SystemClock, TransportError,
    build_ports, build_scope, safe_to_share,
)
from deploybrain.ingestion.preprocessing import build_cleaned_log

REAL = (Path(__file__).parent / "real_run_log.txt").read_text(encoding="utf-8")
HEAD = "f92557f44fe1e56122306b7d4ffb11b1b3987a41"
PARENT = "a" * 40
ROOT, SRC = "1" * 40, "2" * 40
SOURCE = b"def add(a, b):\n    return a + b\n"
BLOB_ID = sha1(b"blob %d\0" % len(SOURCE) + SOURCE, usedforsecurity=False).hexdigest()
PATH = "src/calc.py"


def scope(allowed_path=PATH):
    log = build_cleaned_log("1292251930", "50271361567", 1, "OmSikawat/deploybrain-test-app", HEAD, REAL)
    return build_scope(log, "session-1", allowed_path)


SCOPE = scope()

BODIES = {
    f"/repos/{SCOPE.repo}/commits/{HEAD}": {
        "sha": HEAD, "commit": {"tree": {"sha": ROOT}}, "parents": [{"sha": PARENT}],
        "files": [{
            "filename": PATH, "status": "modified", "sha": BLOB_ID,
            "additions": 1, "deletions": 1, "patch": "@@ -1 +1 @@\n-old\n+new",
        }],
    },
    f"/repos/{SCOPE.repo}/git/trees/{ROOT}": {
        "sha": ROOT, "truncated": False,
        "tree": [{"path": "src", "type": "tree", "mode": "040000", "sha": SRC}],
    },
    f"/repos/{SCOPE.repo}/git/trees/{SRC}": {
        "sha": SRC, "truncated": False,
        "tree": [{
            "path": "calc.py", "type": "blob", "mode": "100644",
            "sha": BLOB_ID, "size": len(SOURCE),
        }],
    },
    f"/repos/{SCOPE.repo}/git/blobs/{BLOB_ID}": {
        "sha": BLOB_ID, "size": len(SOURCE), "encoding": "base64",
        "content": base64.b64encode(SOURCE).decode(),
    },
}


@pytest.fixture
def api(monkeypatch):
    """Serve the scripted GitHub bodies and record what was asked for."""
    seen = []

    def install(bodies=BODIES, status=200, headers=None, override=None):
        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if override is not None:
                return override(request)
            body = bodies.get(request.url.path)
            if body is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(status, json=body, headers=headers or {})

        real = httpx.Client

        def client(**kwargs):
            kwargs.pop("follow_redirects", None)
            return real(transport=httpx.MockTransport(handle), **kwargs)

        monkeypatch.setattr(ports_impl.httpx, "Client", client)
        return seen

    return install


def transport():
    return GitHubReadTransport(SCOPE, "github_pat_example")


# --- clock -------------------------------------------------------------

def test_the_clock_reports_utc_and_advances():
    clock = SystemClock()
    assert clock.now().utcoffset().total_seconds() == 0
    assert clock.monotonic() <= clock.monotonic()


# --- sensitivity check -------------------------------------------------

@pytest.mark.parametrize("text", [
    "def add(a, b):\n    return a + b\n",
    "tests/test_calc.py:7: AssertionError",
])
def test_ordinary_source_is_approved(text):
    assert safe_to_share(text) is True


@pytest.mark.parametrize("text", [
    "-----BEGIN RSA PRIVATE KEY-----\nMIIE",
    "token = ghp_abcdefghijklmnopqrstuvwxyz0123",
    "github_pat_11ABCDEFG0abcdefghijklmnop",
    "AWS_KEY=AKIAIOSFODNN7EXAMPLE",
    "aws_secret_access_key = wJalrXUt",
    "slack = xoxb-123456789012-abcdefghij",
    "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27u",
    "password: hunter2",
    "api_key=abc123",
    "https://user:s3cret@internal.example/repo.git",
])
def test_credentials_are_refused(text):
    assert safe_to_share(text) is False


@pytest.mark.parametrize("text", ["", "   ", None, b"bytes"])
def test_nothing_unusable_is_approved(text):
    assert safe_to_share(text) is False


# --- lease and budget --------------------------------------------------

def test_the_guard_owns_only_its_own_scope():
    guard = LeaseGuard(SCOPE, SystemClock())
    assert guard.owns(SCOPE) is True
    assert guard.owns(scope("src/other.py")) is False


def test_reservations_are_strictly_increasing_up_to_the_cap():
    guard = LeaseGuard(SCOPE, SystemClock())
    assert [guard.reserve(SCOPE, 6) for _ in range(6)] == [1, 2, 3, 4, 5, 6]
    assert guard.reserve(SCOPE, 6) is None


def test_an_expired_lease_grants_nothing():
    guard = LeaseGuard(SCOPE, SystemClock(), seconds=0)
    assert guard.owns(SCOPE) is False
    assert guard.reserve(SCOPE, 6) is None


def test_a_released_lease_grants_nothing():
    guard = LeaseGuard(SCOPE, SystemClock())
    guard.release()
    assert guard.owns(SCOPE) is False and guard.reserve(SCOPE, 6) is None


def test_concurrent_workers_never_share_an_ordinal():
    import threading
    guard = LeaseGuard(SCOPE, SystemClock())
    issued = []
    lock = threading.Lock()

    def claim():
        got = guard.reserve(SCOPE, 6)
        with lock:
            issued.append(got)

    threads = [threading.Thread(target=claim) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    granted = sorted(n for n in issued if n is not None)
    assert granted == [1, 2, 3, 4, 5, 6]


# --- transport ---------------------------------------------------------

def test_a_commit_carries_its_tree_parent_and_single_change(api):
    api()
    commit = transport().get("commit", HEAD, 5.0)
    assert isinstance(commit, Commit) and commit.complete is True
    assert commit.tree_sha == ROOT and commit.parents == (PARENT,)
    change, = commit.changes
    assert (change.path, change.status, change.blob_id) == (PATH, "modified", BLOB_ID)


def test_a_tree_is_read_without_recursion(api):
    seen = api()
    tree = transport().get("tree", ROOT, 5.0)
    assert isinstance(tree, Tree) and tree.complete is True
    assert "recursive" not in str(seen[-1].url)


def test_a_blob_is_decoded_and_its_length_checked(api):
    api()
    blob = transport().get("blob", BLOB_ID, 5.0)
    assert isinstance(blob, Blob) and blob.complete is True
    assert blob.content == SOURCE and blob.size == len(SOURCE)


def test_the_request_is_authenticated(api):
    seen = api()
    transport().get("commit", HEAD, 5.0)
    assert seen[-1].headers["authorization"] == "Bearer github_pat_example"


def test_a_paged_commit_is_not_complete(api):
    api(headers={"link": '<https://api.github.com/x?page=2>; rel="next"'})
    assert transport().get("commit", HEAD, 5.0).complete is False


def test_a_truncated_tree_is_not_complete(api):
    body = dict(BODIES)
    body[f"/repos/{SCOPE.repo}/git/trees/{ROOT}"] = {
        "sha": ROOT, "truncated": True, "tree": [],
    }
    api(bodies=body)
    assert transport().get("tree", ROOT, 5.0).complete is False


def test_an_oversized_blob_is_not_complete(api):
    body = dict(BODIES)
    body[f"/repos/{SCOPE.repo}/git/blobs/{BLOB_ID}"] = {
        "sha": BLOB_ID, "size": 2_000_000, "encoding": "none", "content": "",
    }
    api(bodies=body)
    assert transport().get("blob", BLOB_ID, 5.0).complete is False


def test_a_blob_whose_length_disagrees_is_not_complete(api):
    body = dict(BODIES)
    body[f"/repos/{SCOPE.repo}/git/blobs/{BLOB_ID}"] = {
        "sha": BLOB_ID, "size": 999, "encoding": "base64",
        "content": base64.b64encode(SOURCE).decode(),
    }
    api(bodies=body)
    assert transport().get("blob", BLOB_ID, 5.0).complete is False


def test_an_unavailable_object_is_refused(api):
    api()
    with pytest.raises(TransportError):
        transport().get("commit", "0" * 39 + "1", 5.0)


def test_a_response_over_the_size_limit_is_refused(api):
    api(override=lambda request: httpx.Response(200, content=b"x" * 5000))
    reader = GitHubReadTransport(SCOPE, "t", max_bytes=1000)
    with pytest.raises(TransportError):
        reader.get("commit", HEAD, 5.0)


@pytest.mark.parametrize("timeout", [0, -1, None])
def test_a_read_with_no_time_left_is_refused(api, timeout):
    api()
    with pytest.raises(TransportError):
        transport().get("commit", HEAD, timeout)


def test_an_unknown_object_kind_is_refused(api):
    api()
    with pytest.raises(TransportError):
        transport().get("branch", HEAD, 5.0)


def test_the_transport_refuses_a_scope_it_is_not_pinned_to(api):
    api()
    source = GitHubSource(transport(), safe_to_share)
    with pytest.raises(IdentityMismatch):
        source.read_file(scope("src/other.py"), lambda: 5.0)


def test_the_source_reads_the_pinned_file_through_the_transport(api):
    api()
    file = GitHubSource(transport(), safe_to_share).read_file(SCOPE, lambda: 5.0)
    assert file.text == SOURCE.decode() and file.mode == "100644"
    assert file.blob_id == BLOB_ID and file.tree_sha == ROOT


# --- assembly ----------------------------------------------------------

def test_the_scope_matches_what_the_worker_reconstructs():
    log = build_cleaned_log("1292251930", "50271361567", 1, SCOPE.repo, HEAD, REAL)
    assert build_scope(log, "session-1", PATH) == Scope(
        log.incident_id, "session-1", log.attempt, log.repo, log.head_sha, PATH,
    )


def test_the_ports_carry_the_routing_values_the_route_declares():
    ports = build_ports(SCOPE, provider=object(), token="t")
    assert (ports.mode, ports.model_version, ports.threshold) == (MODE, MODEL_VERSION, THRESHOLD)


def test_the_ports_are_assembled_from_live_parts():
    ports = build_ports(SCOPE, provider=object(), token="t")
    assert isinstance(ports, Ports)
    assert isinstance(ports.session, Session) and ports.session.scope == SCOPE
    assert isinstance(ports.source, GitHubSource)
    assert isinstance(ports.clock, SystemClock)
    assert isinstance(ports.guard, LeaseGuard) and ports.guard.owns(SCOPE)
    assert isinstance(ports.events, LoggingEvents)


def test_each_incident_gets_a_fresh_session_and_lease():
    first = build_ports(SCOPE, provider=object(), token="t")
    second = build_ports(SCOPE, provider=object(), token="t")
    assert first.session is not second.session
    assert first.guard is not second.guard
    assert first.session.started is False


def test_building_ports_never_reaches_aws_or_github(api):
    seen = api()
    build_ports(SCOPE, provider=object(), token="t")
    assert seen == []
