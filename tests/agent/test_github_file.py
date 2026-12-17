from dataclasses import replace
from hashlib import sha256

import pytest

from deploybrain.agent import investigate
from deploybrain.agent.ports import IdentityMismatch
from deploybrain.contracts import Candidate, Handoff

from .fakes import HEAD, INPUT, PATH, PROPOSE, READ_FILE, SCOPE, SOURCE, tool
from .git_fakes import DISPATCH, ROOT, SRC, Objects, investigation


def test_full_file_at_failing_commit_only():
    objects = Objects()
    ports = investigation(objects, READ_FILE, PROPOSE)
    with ports.session as session:
        result = investigate(INPUT, ports)
        assert isinstance(result, Candidate) and result.evidence_ids == ("E1", "E3")
        assert session.file.scope == SCOPE and session.file.blob_id == objects.blob_id
        assert session.file.digest == sha256(SOURCE.encode()).hexdigest()
        assert session.file.text == ports.provider.requests[1][2].history[0].result == SOURCE
        assert SOURCE not in repr(session.file) + repr(objects.objects)
    assert session.file is None
    assert objects.calls == [
        ("commit", HEAD, 45), ("tree", ROOT, 45), ("tree", SRC, 45),
        ("tree", DISPATCH, 45), ("blob", objects.blob_id, 45),
    ]


def rejected(objects, reason="tool_denied", **kwargs):
    ports = investigation(objects, READ_FILE, PROPOSE, **kwargs)
    assert investigate(INPUT, ports) == Handoff(reason, ("E1",))
    assert len(ports.provider.requests) == 1 and ports.session.file is None
    assert ports.events.steps[-1][2] == "investigation_stopped"
    assert "canary" not in repr(ports.events.steps)


@pytest.mark.parametrize("binding", [
    replace(SCOPE, session_id="old"), replace(SCOPE, incident_id="other"),
    replace(SCOPE, repo="other/repo"), replace(SCOPE, head_sha="b" * 40),
    replace(SCOPE, attempt=replace(SCOPE.attempt, run_attempt=1)),
    replace(SCOPE, attempt=replace(SCOPE.attempt, repository_id="456")),
    replace(SCOPE, attempt=replace(SCOPE.attempt, workflow_run_id="1")),
    replace(SCOPE, allowed_path="src/other.py"),
])
def test_wrong_binding_before_and_during_read(binding):
    objects = Objects()
    objects.scope = binding
    rejected(objects, "identity_mismatch")
    assert objects.calls == []
    objects.scope = SCOPE
    objects.alter(SRC, scope=binding)
    rejected(objects, "identity_mismatch")
    assert objects.calls[-1][1] == SRC


@pytest.mark.parametrize("path", [
    "../" + PATH, "/" + PATH, PATH + "\0", "src/./allocation.py", "src//allocation.py",
    "src/%2e%2e/allocation.py", r"src\dispatch\allocation.py", "C:/" + PATH,
    "src/аllocation.py", "tests/test.py", "src/other.py", ".github/workflows/run.yml",
])
def test_forbidden_paths_never_reach_transport(path):
    objects = Objects()
    ports = investigation(objects, tool("read", "read_file", path=path))
    assert investigate(INPUT, ports) == Handoff("tool_denied", ("E1",))
    if path != "src/other.py":
        with pytest.raises(ValueError):
            ports.source.read_file(replace(SCOPE, allowed_path=path), lambda: 10)
    assert not objects.calls


@pytest.mark.parametrize("which", [HEAD, ROOT, SRC, DISPATCH, "blob"])
@pytest.mark.parametrize("fault,reason", [
    ({"sha": "f" * 40}, "identity_mismatch"), ({"complete": False}, "tool_denied"),
    ({"scope": replace(SCOPE, session_id="stale")}, "identity_mismatch"),
    (None, "tool_denied"),
])
def test_each_object_must_be_present_pinned_and_complete(which, fault, reason):
    objects = Objects()
    oid = objects.blob_id if which == "blob" else which
    if fault is None:
        del objects.objects[oid]
    else:
        objects.alter(oid, **fault)
    rejected(objects, reason)
    assert objects.calls[-1][1] == oid


@pytest.mark.parametrize("tree,changes", [
    (ROOT, {"mode": "120000", "kind": "blob"}), (SRC, {"mode": "160000", "kind": "commit"}),
    (SRC, {"mode": "100644"}), (ROOT, {"kind": "blob"}),
    (DISPATCH, {"mode": "100755"}), (DISPATCH, {"mode": "120000"}),
    (DISPATCH, {"kind": "tree"}), (DISPATCH, {"name": "Allocation.py"}),
    (DISPATCH, {"size": None}), (DISPATCH, {"size": True}), (DISPATCH, {"size": 8193}),
    (DISPATCH, {"size": 0}), (DISPATCH, {"size": -1}), (DISPATCH, None),
])
def test_regular_unique_components_only(tree, changes):
    objects = Objects()
    entries = objects.objects[tree].entries
    objects.alter(tree, entries=entries * 2 if changes is None else (replace(entries[0], **changes),))
    rejected(objects)
    assert objects.calls[-1][1] == tree


@pytest.mark.parametrize("oid", ["main", "a" * 7, "0" * 40, "z" * 40, None])
def test_no_symbolic_or_invalid_object_identifiers(oid):
    objects = Objects()
    objects.alter(HEAD, tree_sha=oid)
    rejected(objects, "identity_mismatch")
    assert objects.calls == [("commit", HEAD, 45)]
    with pytest.raises(IdentityMismatch):
        objects.scope = replace(SCOPE, head_sha=oid)
        investigation(objects).source.read_file(objects.scope, lambda: 10)
    assert len(objects.calls) == 1


@pytest.mark.parametrize("changes,reason", [
    ({"size": 1}, "tool_denied"),
    ({"content": SOURCE.encode()[:-1]}, "tool_denied"),
    ({"content": SOURCE.replace("stock", "stuck").encode()}, "identity_mismatch"),
])
def test_verify_actual_bytes_against_size_and_git_object_id(changes, reason):
    objects = Objects()
    objects.alter(objects.blob_id, **changes)
    rejected(objects, reason)


@pytest.mark.parametrize("content", [
    b"\xff", b"\x00", b"\x1b[31m", b"\r\n", b"\xef\xbb\xbf", "\u202e".encode(),
    b"secret = 'canary'", b"ghp_canary", b"-----BEGIN PRIVATE KEY-----",
    b"https://example.invalid/?X-Amz-Signature=canary", b"[REDACTED]", b"***",
    pytest.param("é".encode() * 4097, id="oversized-utf8"),
])
def test_unsafe_content_never_enters_history(content):
    rejected(Objects(b"# canary " + content))


def test_configured_sensitive_data_check_and_exact_byte_boundary():
    objects = Objects("é".encode() * 4096)
    rejected(objects, safe_to_share=lambda text: False)
    rejected(objects, safe_to_share=lambda text: "masked")
    ports = investigation(objects, READ_FILE, PROPOSE)
    with ports.session:
        assert isinstance(investigate(INPUT, ports), Candidate)
        assert ports.session.file.text == "é" * 4096


@pytest.mark.parametrize("failure", ["session_lost", "budget_exhausted", "review_closed"])
def test_authority_between_object_reads(failure):
    objects = Objects()
    ports = investigation(objects, READ_FILE, PROPOSE)
    get = objects.get

    def delayed(*args):
        if len(objects.calls) == 1:
            if failure == "session_lost":
                ports.guard.active = False
            else:
                ports.clock.elapsed = 45 if failure == "budget_exhausted" else 900
        else:
            ports.clock.elapsed += 2
        return get(*args)

    objects.get = delayed
    assert investigate(INPUT, ports) == Handoff(failure, ("E1",))
    assert objects.calls == [("commit", HEAD, 45), ("tree", ROOT, 43)]
    assert not ports.events.steps and ports.session.file is None
