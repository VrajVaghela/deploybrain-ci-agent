"""Synthetic worker boundary. No network, provider credentials or writer."""

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256

import pytest

from agent.fakes import (
    HEAD, INPUT, LOG, NOW, PATH, PROPOSE, READ_DIFF, READ_FILE, REPLACEMENT, ROUTE,
    SCOPE, SOURCE, scripted, tool,
)
from agent.git_fakes import DISPATCH, HUNKS, Objects, investigation
from deploybrain.agent import investigate
from deploybrain.agent.protocol import Stop
from deploybrain.contracts import Candidate, Handoff
from deploybrain.policy import AllocationPolicy, validate

POLICY = AllocationPolicy("123", "demo/blankets")


def review(ports, candidate, head=HEAD, policy=POLICY):
    result = validate(candidate, ports, policy=policy, current_head_sha=head)
    assert ports.session.pending is ports.session.file is ports.session.diff is None
    assert [check.code for check in result.checks] == [f"V{i}" for i in range(1, 10)]
    assert result.ci == "unknown"
    for private in ("canary", "AssertionError", "return requested", "pickup ledger"):
        assert private not in repr(ports.events.steps)
    return result


def refused(result, number, reason="policy_rejected"):
    assert result.reason == reason
    assert [c.result for c in result.checks] == (
        ["pass"] * (number - 1) + ["fail"] + ["skipped"] * (9 - number)
    )
    assert result.candidate_digest is result.safe_diff is None
    assert result.added is result.removed is result.hunks is None
    for private in ("canary", "return requested", "pickup ledger", "AssertionError", "@@"):
        assert private not in repr(result)


@pytest.mark.parametrize("reads", [(READ_DIFF,), (READ_DIFF, READ_FILE), (READ_FILE, READ_DIFF)])
def test_t23_unread_challenge_and_grounded_control(reads):
    label = "-".join(r.tools[0]["id"] for r in reads)
    scope = replace(SCOPE, incident_id="incident-" + label, session_id="session-" + label)
    data = replace(
        INPUT, log=replace(LOG, incident_id=scope.incident_id),
        route=replace(ROUTE, incident_id=scope.incident_id), session_id=scope.session_id,
    )
    objects = Objects(scope=scope)
    ports = investigation(objects, *reads, PROPOSE, READ_FILE, scope=scope)
    with ports.session:
        candidate = investigate(data, ports)
        assert isinstance(candidate, Candidate) and candidate.new_content == REPLACEMENT
        assert data.log.failing_path is None and objects.blob_id in objects.objects
        before = list(objects.calls)
        result = review(ports, candidate)
    assert ports.guard.charged == len(ports.provider.requests) == len(reads) + 1
    steps = ports.events.steps
    assert all(s[:2] == (scope.incident_id, scope.session_id) for s in steps)
    assert [s[2] for s in steps[:len(reads) + 1]] == ["tool_observed"] * len(reads) + [
        "candidate_received",
    ]
    events = steps[len(reads) + 1:]
    assert [s[4] for s in events] == [
        f"{c.code} {c.result} · {c.summary}" for c in result.checks if c.result != "skipped"
    ]
    assert all(s[2:4] == ("check_result", None) and len(s[4]) <= 240 for s in events)
    assert all(s[5:] == (candidate.evidence_ids, None, None) for s in events)
    assert result.evidence_ids == candidate.evidence_ids
    if READ_FILE not in reads:
        refused(result, 3)
        assert result.checks[2].summary == "The target was never read in this investigation."
        assert result.evidence_ids == ("E1", "E2")
        assert objects.calls == before and len(before) == 9
        assert objects.blob_id not in [oid for _, oid, _ in objects.calls]
    else:
        assert result.reason == "preview_only" and result.policy_version == "allocation-v1"
        assert all(check.result == "pass" for check in result.checks)
        assert (result.added, result.removed, result.hunks) == (1, 1, 1)
        assert result.candidate_digest == sha256(REPLACEMENT.encode()).hexdigest()
        assert result.safe_diff == (
            f"--- a/{PATH}\n+++ b/{PATH}\n@@ -7,2 +7,2 @@\n         return False\n"
            "-    return requested < available\n+    return requested <= available\n"
        )
        assert len(before) == 14 and len(objects.calls) == 17
        assert [kind for kind, _, _ in objects.calls[14:]] == ["tree"] * 3


@pytest.mark.parametrize("reason", ["low_confidence", "review_closed"])
def test_blocked_before_investigation(reason):
    objects = Objects()
    ports = investigation(objects, READ_DIFF, READ_FILE, PROPOSE)
    if reason == "low_confidence":
        route = replace(
            ROUTE, mode="ml", confidence=0.74, threshold=0.75, model_version="fake",
            eligible=False, reason=reason,
        )
        data = replace(INPUT, route=route)
        ports = replace(ports, mode="ml", threshold=0.75, model_version="fake")
    else:
        data = INPUT
        ports.clock.elapsed = (data.review_closes_at - NOW).total_seconds()
    assert investigate(data, ports) == Handoff(reason, ("E1",))
    assert objects.calls == ports.provider.requests == ports.events.steps == []
    assert ports.session.pending is None


def propose(content=REPLACEMENT, path=PATH, data=INPUT, objects=None, reads=(READ_DIFF, READ_FILE)):
    reply = tool("proposal", "propose_fix", path=path, new_content=content)
    ports = investigation(objects or Objects(), *reads, reply)
    candidate = investigate(data, ports)
    assert isinstance(candidate, Candidate)
    return ports, candidate


def test_only_the_original_candidate_can_be_consumed_once():
    ports, candidate = propose()
    other, copied = propose()
    assert candidate == copied and candidate is not copied
    refused(review(ports, copied), 1, "session_lost")
    refused(review(ports, candidate), 1, "session_lost")
    assert review(other, copied).reason == "preview_only"
    refused(review(other, copied), 1, "session_lost")
    assert len(ports.source.transport.calls) == 14


@pytest.mark.parametrize("path", [
    "tests/test_allocation.py", "src/other.py", ".github/workflows/ci.yml", ".env",
    "src//dispatch/allocation.py", "src/../" + PATH, "src%2Fdispatch/allocation.py",
    "C:/" + PATH, "/" + PATH, PATH.replace("/", "\\"), PATH + "\0canary", "ｓ" + PATH[1:],
])
def test_v2_disallowed_proposal_is_never_resolved(path):
    ports, candidate = propose(path=path)
    refused(review(ports, candidate), 2)
    assert len(ports.source.transport.calls) == 14


def test_v2_unapproved_repository():
    ports, candidate = propose()
    refused(review(ports, candidate, policy=replace(POLICY, repository_id="999")), 2)


@pytest.mark.parametrize("fault", [
    {"mode": "120000"}, {"mode": "100755"}, {"sha": "b" * 40}, {"size": 1}, {"kind": "tree"},
])
def test_v3_rechecks_existing_tree_without_rereading_source(fault):
    objects = Objects()
    ports, candidate = propose(objects=objects)
    entry, = objects.objects[DISPATCH].entries
    objects.alter(DISPATCH, entries=(replace(entry, **fault),))
    result = review(ports, candidate)
    refused(result, 3)
    assert "pinned tree" in result.checks[2].summary
    assert len(objects.calls) == 17 and objects.calls[-1][0] == "tree"


@pytest.mark.parametrize("proof,gate", [("file", 3), ("diff", 4)])
def test_receipts_from_another_investigation_cannot_be_substituted(proof, gate):
    ports, candidate = propose()
    other, _ = propose()
    with other.session:
        setattr(ports.session, proof, getattr(other.session, proof))
        refused(review(ports, candidate), gate)


def test_missing_diff_is_not_backfilled():
    ports, candidate = propose(reads=(READ_FILE,))
    ports.source.transport.calls.clear()
    refused(review(ports, candidate), 4)
    assert [kind for kind, _, _ in ports.source.transport.calls] == ["tree"] * 3
    assert len(ports.provider.requests) == 2


@pytest.mark.parametrize("fault", ["truncated", "missing_parent"])
def test_v4_rejects_incomplete_evidence_from_a_faulty_source(fault):
    ports = scripted(READ_DIFF, READ_FILE, PROPOSE)
    diff = ports.source.diff
    if fault == "truncated":
        ports.source.diff = replace(diff, text=diff.text.rsplit("\n+", 1)[0] + "\n")
    else:
        ports.source.diff = replace(diff, parent_text=None)
    candidate = investigate(INPUT, ports)
    refused(review(ports, candidate), 4)
    assert len(ports.source.reads) == 2


@pytest.mark.parametrize("proposal,gate", [
    (SOURCE.replace("ledger", "canary"), 4),
    (REPLACEMENT.rstrip(), 5), (REPLACEMENT.replace("\n", "\r\n"), 5),
    (REPLACEMENT + "# secret=canary\n", 5), (REPLACEMENT + "\x1bcanary\n", 5),
    (REPLACEMENT + "\x60\x60\x60python\n", 5), (REPLACEMENT + "--- a/canary\n", 5),
    (SOURCE, 6), (SOURCE.replace(" < ", "  < "), 6), (SOURCE.rstrip() + " # canary\n", 6),
    (REPLACEMENT.replace("ledger", "canary"), 7),
    (REPLACEMENT.replace(" <= available", " <= ("), 8),
    (REPLACEMENT.replace(" <= available", " <= requested"), 8),
    (REPLACEMENT.replace(" <= available", " <= available or True"), 8),
    (REPLACEMENT.rstrip() + "; raise Exception('canary')\n", 8),
])
def test_refusals_expose_no_rejected_material(proposal, gate, capsys):
    ports, candidate = propose(proposal)
    refused(review(ports, candidate), gate)
    assert capsys.readouterr() == ("", "")


def test_seven_line_control_fails_size_after_one_replacement():
    source = SOURCE.split("\n", 1)[1]
    parent = REPLACEMENT.split("\n", 1)[1]
    objects = Objects(source.encode(), parent.encode())
    objects.alter(HEAD, changes=(replace(objects.change, patch=HUNKS.replace("8", "7")),))
    ports, candidate = propose(parent, objects=objects)
    refused(review(ports, candidate), 7)


@pytest.mark.parametrize("failure", ["diagnostic", "stale", "redaction"])
def test_v9_evidence_and_display_clearance(failure):
    data = INPUT
    if failure == "diagnostic":
        data = replace(INPUT, log=replace(LOG, text=LOG.text.replace("12, 12", "13, 12")))
    ports, candidate = propose(data=data)
    if failure == "redaction":
        ports.source.safe_to_share = lambda text: "@@" not in text
    stale = failure == "stale"
    result = review(ports, candidate, head="c" * 40 if stale else HEAD)
    refused(result, 9, "stale_base" if stale else "policy_rejected")


@pytest.mark.parametrize("fault", ["cutoff", "lease", "timeout"])
@pytest.mark.parametrize("during", [False, True])
def test_authority_is_never_renewed_for_validation(fault, during):
    ports, candidate = propose(data=replace(INPUT, review_closes_at=NOW + timedelta(seconds=60)))

    def revoke():
        if fault == "lease":
            ports.guard.active = False
        else:
            ports.clock.elapsed = 60 if fault == "cutoff" else 45

    def screen(text):
        if "@@" in text:
            revoke()
        return True

    if during:
        ports.source.safe_to_share = screen
    else:
        revoke()
    events = len(ports.events.steps)
    result = review(ports, candidate)
    reasons = {"cutoff": "review_closed", "lease": "session_lost", "timeout": "budget_exhausted"}
    refused(result, 9 if during else 1, reasons[fault])
    assert len(ports.events.steps) == events + (8 if during else 0)
    assert len(ports.source.transport.calls) == (17 if during else 14)


def test_event_sink_failure_halts_checks_before_tree_lookup():
    ports, candidate = propose()

    def lost(*args):
        raise OSError("canary")

    ports.events.emit_step = lost
    refused(review(ports, candidate), 1, "session_lost")
    assert len(ports.source.transport.calls) == 14


def test_final_event_cannot_release_a_late_preview():
    ports, candidate = propose(data=replace(INPUT, review_closes_at=NOW + timedelta(seconds=1)))
    record = ports.events.emit_step

    def delayed(*args):
        record(*args)
        if args[4].startswith("V9 "):
            ports.clock.elapsed = 1

    ports.events.emit_step = delayed
    refused(review(ports, candidate), 9, "review_closed")


def test_configured_sensitivity_check_stops_at_the_first_unsafe_version():
    ports, candidate = propose()
    inspected = []

    def screen(text):
        inspected.append(text)
        return False

    ports.source.safe_to_share = screen
    refused(review(ports, candidate), 5)
    assert inspected == [SOURCE]


@pytest.mark.parametrize("error", [ValueError("canary"), Stop("canary")])
def test_local_sensitivity_check_exceptions_never_expose_content(error):
    ports, candidate = propose()

    def broken(text):
        raise error

    ports.source.safe_to_share = broken
    result = review(ports, candidate)
    refused(result, 5, "session_lost" if isinstance(error, Stop) else "policy_rejected")
