from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from deploybrain.agent.authority import check_input, check_route
from deploybrain.agent.ports import Ports, Scope
from deploybrain.agent.protocol import Stop
from deploybrain.contracts import InvestigationInput, Limits, Route
from deploybrain.ingestion import classify_route
from deploybrain.ingestion.classify_route import (
    MODE, MODEL_VERSION, THRESHOLD, build_route,
)
from deploybrain.ingestion.preprocessing import build_cleaned_log, extract_error_window

REAL = (Path(__file__).parent / "real_run_log.txt").read_text(encoding="utf-8")
HEAD = "f92557f44fe1e56122306b7d4ffb11b1b3987a41"
ALLOWED = "src/dispatch/allocation.py"


def cleaned(raw=REAL):
    return build_cleaned_log(
        "1292251930", "50271361567", 1, "OmSikawat/deploybrain-test-app", HEAD, raw,
    )


def routed(raw=REAL):
    log = cleaned(raw)
    return log, build_route(log, extract_error_window(raw))


def worker_input(log, route, allowed_path=ALLOWED):
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    return InvestigationInput(
        log, route, "session-1", allowed_path,
        now.replace(hour=12, minute=15), now.replace(hour=12, minute=2), Limits(),
    )


def worker_ports():
    """Only the three routing fields are read by check_route."""
    return Ports(
        session=None, clock=None, guard=None, source=None, provider=None, events=None,
        mode=MODE, model_version=MODEL_VERSION, threshold=THRESHOLD,
    )


def test_a_confident_test_failure_is_eligible():
    _, route = routed()
    assert route.eligible is True
    assert route.category == "test_failure"
    assert route.reason is None
    assert route.confidence >= THRESHOLD


def test_the_route_carries_the_incident_and_its_evidence():
    log, route = routed()
    assert route.incident_id == log.incident_id
    assert route.evidence_ids == log.evidence_ids == ("E1",)


def test_the_route_declares_the_model_that_decided_it():
    _, route = routed()
    assert (route.mode, route.model_version, route.threshold) == (MODE, MODEL_VERSION, THRESHOLD)


def test_the_worker_accepts_our_contracts():
    """The decisive check: Track C's own validators pass on Track A's output."""
    log, route = routed()
    scope = Scope(log.incident_id, "session-1", log.attempt, log.repo, log.head_sha, ALLOWED)
    data = worker_input(log, route)
    check_input(data, scope)
    check_route(data, worker_ports())


def test_a_window_with_no_marker_hands_off_as_ambiguous():
    log, route = routed("just setup\nComplete job\n")
    assert (route.eligible, route.reason, route.category) == (False, "ambiguous_failure", "other")
    with pytest.raises(Stop, match="ambiguous_failure"):
        check_route(worker_input(log, route), worker_ports())


def test_a_category_outside_the_two_goes_to_review(monkeypatch):
    monkeypatch.setattr(classify_route, "classify", lambda w: ("dependency_conflict", 0.99))
    log = cleaned()
    route = build_route(log, "ModuleNotFoundError: No module named 'nope'")
    assert (route.eligible, route.reason) == (False, None)
    with pytest.raises(Stop, match="class_review_only"):
        check_route(worker_input(log, route), worker_ports())


def test_a_score_below_the_threshold_stops_as_low_confidence(monkeypatch):
    monkeypatch.setattr(classify_route, "classify", lambda w: ("test_failure", 0.74))
    log = cleaned()
    route = build_route(log, "AssertionError: boom")
    assert (route.eligible, route.reason, route.confidence) == (False, "low_confidence", 0.74)
    with pytest.raises(Stop, match="low_confidence"):
        check_route(worker_input(log, route), worker_ports())


def test_a_score_exactly_at_the_threshold_is_eligible(monkeypatch):
    monkeypatch.setattr(classify_route, "classify", lambda w: ("test_failure", THRESHOLD))
    route = build_route(cleaned(), "AssertionError: boom")
    assert route.eligible is True


@pytest.mark.parametrize("drift", [
    {"mode": "rule_preview"}, {"model_version": "other-model"}, {"threshold": 0.74},
])
def test_a_route_that_drifts_from_the_worker_is_refused(drift):
    """Guards the three values build_ports must share with this module."""
    log, route = routed()
    with pytest.raises(Stop):
        check_route(worker_input(log, replace(route, **drift)), worker_ports())


def test_the_model_scores_the_window_not_the_truncated_text():
    log, route = routed()
    window = extract_error_window(REAL)
    assert len(window) > len(log.text)
    assert route.confidence == classify_route.classify(window)[1]


def test_the_route_is_the_shared_contract_type():
    assert isinstance(routed()[1], Route)
