from dataclasses import replace

import pytest

from agent.fakes import HEAD, REPLACEMENT, SCOPE, SOURCE_ID
from agent.git_fakes import ROOT
from deploybrain.agent.authority import git_blob_id
from deploybrain.policy import validate
from deploybrain.publication import gate

from .fakes import POLICY, SCENARIO, TARGET, proposal


def test_gate_b_requires_fresh_gate_a_and_bound_content():
    candidate, ports = proposal()
    review, reason, plan = gate.assess(candidate, ports, POLICY, HEAD, SCENARIO)
    assert reason is None and review.reason == "preview_only"
    assert plan == gate.Plan(
        TARGET, ROOT, SOURCE_ID, git_blob_id(REPLACEMENT.encode()), review.candidate_digest,
    )
    assert TARGET.key == ("123", "main", HEAD)
    assert TARGET.branch == "deploybrain/81201-2-aaaaaaaaaaaa"
    assert ports.session.pending is ports.session.file is ports.session.diff is None
    assert gate.assess(candidate, ports, POLICY, HEAD, SCENARIO)[1:] == ("session_lost", None)


@pytest.mark.parametrize("field", [
    "signed_attempt", "archive_verified", "qualified_ml", "bedrock_verified",
    "dedicated_installation", "restricted_grants", "isolated_demo", "secret_free",
    "triggers_reviewed", "draft_supported", "fenced_store", "enabled",
])
def test_each_required_attestation_must_be_explicit(field):
    for flag in (False, 1, None):
        scenario = replace(SCENARIO, **{field: flag})
        assert gate.assess(*proposal(), POLICY, HEAD, scenario)[1:] == ("preview_only", None)


@pytest.mark.parametrize("change", [
    {"profile": "preview"}, {"profile": "live"}, {"profile": "replay"},
    {"model": "other"}, {"region": "other"}, {"classifier": "other"}, {"threshold": 0.74},
])
def test_no_live_selection_or_mismatched_provider(change):
    result = gate.assess(*proposal(), POLICY, HEAD, replace(SCENARIO, **change))
    assert result[1:] == ("preview_only", None)


@pytest.mark.parametrize("target", [
    replace(TARGET, installation_id=""), replace(TARGET, base="refs/heads/main"),
    replace(TARGET, scope=replace(SCOPE, session_id="another")),
])
def test_bad_target(target):
    assert gate.assess(*proposal(), POLICY, HEAD, replace(SCENARIO, target=target))[2] is None


def test_cannot_promote_a_previous_preview():
    candidate, ports = proposal()
    assert validate(candidate, ports, policy=POLICY, current_head_sha=HEAD).safe_diff
    assert gate.assess(candidate, ports, POLICY, HEAD, SCENARIO)[1:] == ("session_lost", None)


@pytest.mark.parametrize("field", ["checks", "candidate_digest", "evidence_ids", "safe_diff"])
def test_incomplete_review_never_crosses_gate(monkeypatch, field):
    def incomplete(*args, **kwargs):
        return replace(validate(*args, **kwargs), **{field: ()})
    monkeypatch.setattr(gate, "validate", incomplete)
    assert gate.assess(*proposal(), POLICY, HEAD, SCENARIO)[1:] == ("policy_rejected", None)
