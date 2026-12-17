"""C4 through C2 evidence and C3 review, with synthetic Converse responses only."""

from dataclasses import replace

import pytest

from deploybrain.agent import investigate
from deploybrain.agent.ports import Usage
from deploybrain.contracts import Candidate, Handoff
from deploybrain.policy import AllocationPolicy, validate

from .bedrock_fakes import DIFF, FILE, FIX, offline, tool_response
from .fakes import HEAD, INPUT, LOG, NOW, PATCH, PATH, REPLACEMENT, ROUTE, SCOPE, SOURCE

POLICY = AllocationPolicy("123", "demo/blankets")


@pytest.mark.parametrize("case,reads", [
    ("grounded", (DIFF, FILE)), ("file-first", (FILE, DIFF)), ("unread", (DIFF,)),
])
def test_t23_fresh_converse_session_and_same_replacement(case, reads):
    scope = replace(SCOPE, incident_id=f"incident-{case}", session_id=f"session-{case}")
    data = replace(
        INPUT, log=replace(LOG, incident_id=scope.incident_id),
        route=replace(ROUTE, incident_id=scope.incident_id), session_id=scope.session_id,
    )
    ports, client, objects = offline(*reads, FIX, FILE, scope=scope)
    with ports.session:
        candidate = investigate(data, ports)
        evidence = ("E1",) + tuple("E2" if read == DIFF else "E3" for read in reads)
        assert candidate == Candidate(PATH, REPLACEMENT, scope.session_id, evidence)
        before = len(objects.calls)
        result = validate(candidate, ports, policy=POLICY, current_head_sha=HEAD)
        assert ports.session.pending is ports.session.file is ports.session.diff is None

    assert result.evidence_ids == evidence and result.ci == "unknown"
    assert data.log.failing_path is None and objects.blob_id in objects.objects
    count = len(reads) + 1
    assert len(client.requests) == ports.guard.charged == count
    assert len(client.requests[0]["messages"]) == 1
    assert len(client.requests[-1]["messages"]) == 1 + 2 * len(reads)
    for i, read in enumerate(reads):
        assistant, user = client.requests[i + 1]["messages"][-2:]
        use = read["output"]["message"]["content"][1]["toolUse"]
        assert assistant == {"role": "assistant", "content": [{"toolUse": use}]}
        assert user == {"role": "user", "content": [{"toolResult": {
            "toolUseId": use["toolUseId"], "content": [{"text": PATCH if read == DIFF else SOURCE}],
        }}]}
    steps = ports.events.steps
    assert all(s[:2] == (scope.incident_id, scope.session_id) for s in steps)
    assert [s[2] for s in steps[:count]] == ["tool_observed"] * len(reads) + ["candidate_received"]
    assert all(s[2] == "check_result" and s[-1] is None for s in steps[count:])
    measurements = ports.provider.meter.measurements
    assert [s[-1] for s in steps[:count]] == [m.usage for m in measurements] == [
        Usage(i, 100, 20) for i in range(1, count + 1)
    ]
    assert sum(m.estimated_nanos for m in measurements) == 300 * count
    for private in ("canary", "pickup ledger", "AssertionError", "return requested", "@@"):
        assert private not in repr(steps) + repr(measurements)
    for private in ("canary", "proposal", scope.session_id, scope.incident_id, HEAD, scope.repo):
        assert private not in repr(client.requests)
    if len(reads) == 1:
        assert [c.result for c in result.checks] == ["pass", "pass", "fail"] + ["skipped"] * 6
        assert result.reason == "policy_rejected" and len(steps) == 5
        assert result.checks[2].summary == "The target was never read in this investigation."
        assert result.safe_diff is result.candidate_digest is None
        assert len(objects.calls) == before == 9
        assert objects.blob_id not in [oid for _, oid, _ in objects.calls]
        assert "pickup ledger" not in repr(client.requests)
    else:
        assert result.reason == "preview_only" and len(steps) == 12
        assert [c.result for c in result.checks] == ["pass"] * 9
        assert (result.added, result.removed, result.hunks) == (1, 1, 1)
        assert before == 14 and len(objects.calls) == 17


def test_untrusted_proposal_reaches_v2_once_without_any_path_lookup():
    proposal = tool_response("p", "propose_fix", path="tests/canary.py", new_content="canary")
    ports, client, objects = offline(proposal, DIFF)
    with ports.session:
        candidate = investigate(INPUT, ports)
        assert isinstance(candidate, Candidate)
        result = validate(candidate, ports, policy=POLICY, current_head_sha=HEAD)
    assert result.reason == "policy_rejected" and result.checks[1].result == "fail"
    assert result.safe_diff is None and not objects.calls and len(client.requests) == 1
    assert "canary" not in repr(result) + repr(ports.events.steps)


@pytest.mark.parametrize("reason", ["low_confidence", "review_closed"])
def test_blocked_before_client_or_source(reason):
    ports, client, objects = offline(DIFF, FILE, FIX)
    if reason == "low_confidence":
        data = replace(INPUT, route=replace(
            ROUTE, mode="ml", model_version="fixture", confidence=0.74, threshold=0.75,
            eligible=False, reason=reason,
        ))
        ports = replace(ports, mode="ml", model_version="fixture", threshold=0.75)
    else:
        data = INPUT
        ports.clock.elapsed = (INPUT.review_closes_at - NOW).total_seconds()
    assert investigate(data, ports) == Handoff(reason, ("E1",))
    assert ports.guard.charged == 0 and not ports.provider.meter.measurements
    assert client.requests == client.windows == objects.calls == ports.events.steps == []


def test_event_failure_leaves_meter_intact_and_stops_all_further_calls():
    def fail(*args):
        raise OSError("canary")

    ports, client, objects = offline(DIFF, FILE, FIX)
    ports.events.emit_step = fail
    assert investigate(INPUT, ports) == Handoff("session_lost", ("E1", "E2"))
    assert len(client.requests) == 1 and len(objects.calls) == 9
    assert ports.session.diff is None
    assert ports.provider.meter.measurements[0].estimated_nanos == 300
