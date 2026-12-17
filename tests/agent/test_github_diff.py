from dataclasses import replace

import pytest

from deploybrain.agent import investigate
from deploybrain.agent.ports import Exchange
from deploybrain.contracts import Candidate, Handoff

from .fakes import (
    HEAD, INPUT, PATCH, PATH, PROPOSE, READ_DIFF, READ_FILE, REPLACEMENT,
    SCOPE, SOURCE, scripted,
)
from .git_fakes import (
    DISPATCH, HUNKS, ORIGINAL, PARENT, PARENT_DISPATCH, PARENT_ROOT,
    PARENT_SRC, ROOT, SRC, Objects, investigation,
)


@pytest.mark.parametrize("file_first", [False, True])
def test_correlated_evidence_in_either_order(file_first):
    objects = Objects()
    reads = (READ_FILE, READ_DIFF) if file_first else (READ_DIFF, READ_FILE)
    ports = investigation(objects, *reads, PROPOSE)
    ids = ("E1", "E3", "E2") if file_first else ("E1", "E2", "E3")
    with ports.session as session:
        assert investigate(INPUT, ports) == Candidate(PATH, REPLACEMENT, SCOPE.session_id, ids)
        assert session.diff.scope == session.file.scope == SCOPE
        assert session.diff.parent_sha == PARENT
        assert session.diff.parent_text == ORIGINAL
        assert session.diff.blob_id == session.file.blob_id == objects.blob_id
        assert session.file.mode == "100644"
        assert ports.guard.charged == len(ports.provider.requests) == 3
        history = (Exchange("read_diff", "change", None, PATCH),
                   Exchange("read_file", "target", PATH, SOURCE))
        if file_first:
            history = history[::-1]
        assert [p.history for _, _, p in ports.provider.requests] == [(), history[:1], history]
        assert [step[5] for step in ports.events.steps] == [ids[:2], ids, ids]
        assert "return requested" not in repr(ports.events.steps) + repr(session.diff)
    assert session.file is session.diff is None
    assert len(objects.calls) == 14


def test_confirm_existing_receipt_rechecks_only_the_pinned_tree():
    objects = Objects()
    ports = investigation(objects, READ_FILE, PROPOSE)
    with ports.session as session:
        investigate(INPUT, ports)
        objects.calls.clear()
        assert ports.source.confirm_file(session.file, session.pending.remaining)
        assert session.file.tree_sha == ROOT
        assert [oid for _, oid, _ in objects.calls] == [ROOT, SRC, DISPATCH]
        assert session.diff is None


def test_diff_only_verifies_parent_without_fetching_head_blob_or_granting_e3():
    objects = Objects()
    ports = investigation(objects, READ_DIFF, PROPOSE)
    with ports.session as session:
        result = investigate(INPUT, ports)
        assert result == Candidate(PATH, REPLACEMENT, SCOPE.session_id, ("E1", "E2"))
        assert session.diff.text == PATCH and session.file is None
        assert [oid for _, oid, _ in objects.calls] == [
            HEAD, ROOT, SRC, DISPATCH, PARENT, PARENT_ROOT, PARENT_SRC,
            PARENT_DISPATCH, objects.parent_id,
        ]
        assert objects.blob_id not in [oid for _, oid, _ in objects.calls]


def reject(objects, reason="tool_denied", **kwargs):
    ports = investigation(objects, READ_DIFF, PROPOSE, **kwargs)
    assert investigate(INPUT, ports) == Handoff(reason, ("E1",))
    assert ports.session.diff is ports.session.file is None
    assert len(ports.provider.requests) == 1
    assert "canary" not in repr(ports.events.steps)


@pytest.mark.parametrize("parents,reason", [
    ((), "tool_denied"), ((PARENT, "c" * 40), "tool_denied"),
    ((HEAD,), "identity_mismatch"), (("main",), "identity_mismatch"),
])
def test_requires_exactly_one_distinct_pinned_parent(parents, reason):
    objects = Objects()
    objects.alter(HEAD, parents=parents)
    reject(objects, reason)
    assert objects.calls == [("commit", HEAD, 45)]


@pytest.mark.parametrize("fault", [
    {"path": "../" + PATH}, {"path": "src/other.py"}, {"status": "renamed"},
    {"status": "removed"}, {"status": "added"}, {"patch": None}, {"patch": ""},
    {"patch": HUNKS + "\n+secret=canary"}, {"patch": HUNKS.replace("@@", "\x00")},
    {"patch": "Binary files differ"}, {"patch": HUNKS[:-1]},
    {"patch": HUNKS.replace("<= available", "<= canary")},
    {"patch": HUNKS.replace("-8", "-7")}, {"patch": HUNKS.replace("+8", "+7")},
    {"patch": HUNKS.replace("-8", "-8,2")}, {"patch": HUNKS.replace("+8", "+8,2")},
    {"patch": HUNKS + "\n" + HUNKS}, {"patch": HUNKS + "\n--- a/canary"},
    {"patch": HUNKS + "\n\\ No newline at end of file"},
    {"additions": 0}, {"deletions": 2}, {"additions": True},
])
def test_reject_missing_unsafe_or_inconsistent_patch(fault):
    objects = Objects()
    objects.alter(HEAD, changes=(replace(objects.change, **fault),))
    reject(objects)


@pytest.mark.parametrize("amount", [0, 2])
def test_missing_or_ambiguous_change(amount):
    objects = Objects()
    objects.alter(HEAD, changes=(objects.change,) * amount)
    reject(objects)
    assert len(objects.calls) == 1


@pytest.mark.parametrize("which", [PARENT, PARENT_ROOT, PARENT_DISPATCH, "parent_blob"])
def test_parent_chain_is_scoped_and_complete(which):
    objects = Objects()
    oid = objects.parent_id if which == "parent_blob" else which
    objects.alter(oid, sha="f" * 40)
    reject(objects, "identity_mismatch")
    objects.alter(oid, sha=oid, complete=False)
    reject(objects)


def test_changed_file_sha_must_match_tree():
    objects = Objects()
    objects.alter(HEAD, changes=(replace(objects.change, blob_id="f" * 40),))
    reject(objects, "identity_mismatch")
    assert objects.calls[-1][1] == DISPATCH


def test_matching_stats_and_valid_hunk_cannot_hide_an_omitted_change():
    objects = Objects(SOURCE.replace("stock", "items").encode())
    reject(objects, "identity_mismatch")


def test_check_parent_and_reconstructed_head_even_outside_hunks():
    for content in (ORIGINAL, SOURCE):
        reject(Objects(), safe_to_share=lambda text: text != content)


def test_check_complete_diff_size_including_server_owned_path_headers():
    objects = Objects(b"x\n" * 1355 + b"a\n", b"y\n" * 1350 + b"a\n")
    # A syntactically valid change just below 8 KiB without path headers.
    patch = "@@ -1,1350 +1,1355 @@\n" + "-y\n" * 1350 + "+x\n" * 1355
    assert len(patch) < 8192 < len(f"--- a/{PATH}\n+++ b/{PATH}\n{patch}")
    change = replace(objects.change, patch=patch, additions=1355, deletions=1350)
    objects.alter(HEAD, changes=(change,))
    reject(objects)
    assert objects.calls[-1][1] == objects.parent_id


def test_multiple_hunks_context_and_zero_length_ranges():
    objects = Objects(b"first\none\ntwo\nthree\n", b"one\ntwo\nold\nthree\n")
    hunks = "@@ -0,0 +1 @@\n+first\n@@ -2,2 +3 @@\n two\n-old"
    raw = hunks.replace("+1 @@", "+1 @@ unverified title")
    objects.alter(HEAD, changes=(replace(objects.change, patch=raw),))
    ports = investigation(objects, READ_DIFF, PROPOSE)
    with ports.session as session:
        assert isinstance(investigate(INPUT, ports), Candidate)
        assert session.diff.text == f"--- a/{PATH}\n+++ b/{PATH}\n{hunks}\n"


@pytest.mark.parametrize("file_first", [False, True])
def test_conflicting_receipts_never_reach_next_prompt(file_first):
    reads = (READ_FILE, READ_DIFF) if file_first else (READ_DIFF, READ_FILE)
    ports = scripted(*reads, PROPOSE)
    ports.source.diff = replace(ports.source.diff, blob_id="d" * 40)
    ids = ("E1", "E3" if file_first else "E2")
    assert investigate(INPUT, ports) == Handoff("identity_mismatch", ids)
    assert len(ports.provider.requests) == 2
    assert ports.session.file is ports.session.diff is None
