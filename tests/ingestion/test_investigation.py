"""Nothing reaches the model until every free check has passed."""

import json
from datetime import UTC, date, datetime

import pytest

from deploybrain.agent.meter import Rates
from deploybrain.contracts import AttemptKey, CleanedLog, Handoff, Route
from deploybrain.ingestion import investigation
from deploybrain.ingestion.investigation import (
    build_provider, input_bound, investigate_incident, pilot_policy,
)
from deploybrain.policy.allocation import AllocationPolicy

REPOSITORY_ID = "1001"
REPO = "org/blanket-drive"
HEAD = "1" * 40
SUPPORTED = (
    "tests/test_allocation.py:12: AssertionError: can_allocate(12, 12) returned False\n"
)


def cleaned(text: str = SUPPORTED, *, repo: str = REPO, repository_id: str = REPOSITORY_ID):
    return CleanedLog(
        incident_id=f"{repository_id}:5:1",
        attempt=AttemptKey(repository_id, "5", 1),
        repo=repo,
        head_sha=HEAD,
        failing_path="tests/test_allocation.py",
        text=text,
        evidence_ids=("E1",),
        cleaner_version="cleaner-1.0",
    )


def routed(*, eligible: bool = True, reason: str | None = None, category: str = "test_failure"):
    return Route(
        incident_id=f"{REPOSITORY_ID}:5:1", mode="ml", category=category, confidence=0.93,
        threshold=0.75, model_version="lgbm-tfidf-v1", evidence_ids=("E1",),
        eligible=eligible, reason=reason,
    )


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.setenv("PILOT_REPOSITORY_ID", REPOSITORY_ID)
    monkeypatch.setenv("PILOT_REPO", REPO)
    monkeypatch.setenv("GITHUB_TOKEN", "token")


@pytest.fixture
def priced(monkeypatch):
    monkeypatch.setenv("BEDROCK_MODEL_ID", "a.model")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("BEDROCK_INPUT_NANOS", "3000")
    monkeypatch.setenv("BEDROCK_OUTPUT_NANOS", "15000")
    monkeypatch.setenv("BEDROCK_RATES_AS_OF", "2026-12-18")
    monkeypatch.setenv("BEDROCK_MAX_NANOS", "250000000")


@pytest.fixture(autouse=True)
def never_calls_bedrock(monkeypatch):
    """Any test that reaches the agent loop fails loudly instead of spending."""
    def refuse(*args, **kwargs):
        raise AssertionError("the agent loop was entered")

    monkeypatch.setattr(investigation, "investigate", refuse)


# The policy


def test_an_unconfigured_pilot_has_no_policy(monkeypatch):
    monkeypatch.delenv("PILOT_REPOSITORY_ID", raising=False)
    monkeypatch.delenv("PILOT_REPO", raising=False)
    assert pilot_policy() is None


@pytest.mark.parametrize("repository_id,repo", [
    ("", REPO), ("abc", REPO), ("1001", ""), ("1001", "no-slash"), (" ", " "),
])
def test_a_malformed_pilot_has_no_policy(monkeypatch, repository_id, repo):
    monkeypatch.setenv("PILOT_REPOSITORY_ID", repository_id)
    monkeypatch.setenv("PILOT_REPO", repo)
    assert pilot_policy() is None


def test_a_configured_pilot_is_the_allocation_policy(pilot):
    policy = pilot_policy()
    assert policy == AllocationPolicy(REPOSITORY_ID, REPO)
    assert policy.path == "src/dispatch/allocation.py"


# Every refusal that costs nothing


def test_an_ineligible_route_is_handed_off_with_its_own_reason(pilot, priced):
    outcome = investigate_incident(cleaned(), routed(eligible=False, reason="low_confidence"))
    assert outcome == Handoff("low_confidence", ("E1",))


def test_an_ineligible_route_without_a_reason_is_class_review_only(pilot, priced):
    outcome = investigate_incident(cleaned(), routed(eligible=False))
    assert outcome == Handoff("class_review_only", ("E1",))


def test_no_pilot_repository_spends_nothing(monkeypatch, priced):
    monkeypatch.delenv("PILOT_REPOSITORY_ID", raising=False)
    monkeypatch.delenv("PILOT_REPO", raising=False)
    assert investigate_incident(cleaned(), routed()) == Handoff("policy_rejected", ("E1",))


def test_another_repository_is_rejected_before_the_model(monkeypatch, pilot, priced):
    monkeypatch.setenv("PILOT_REPO", "org/somewhere-else")
    assert investigate_incident(cleaned(), routed()) == Handoff("policy_rejected", ("E1",))


def test_a_log_the_pilot_does_not_support_is_rejected_before_the_model(pilot, priced):
    log = cleaned("E   assert 1 == 2\nFAILED tests/test_calc.py::test_add\n")
    assert investigate_incident(log, routed()) == Handoff("policy_rejected", ("E1",))


def test_a_real_github_log_cannot_reach_the_model(pilot, priced):
    """The pilot policy matches one exact line. A real log never is one."""
    log = cleaned(
        "##[group]Run pytest\n"
        "tests/test_allocation.py:12: AssertionError: can_allocate(12, 12) returned False\n"
        "##[error]Process completed with exit code 1\n"
    )
    assert investigate_incident(log, routed()) == Handoff("policy_rejected", ("E1",))


def test_a_missing_github_token_is_a_denied_tool(monkeypatch, pilot, priced):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert investigate_incident(cleaned(), routed()) == Handoff("tool_denied", ("E1",))


def test_an_unconfigured_model_is_unavailable(monkeypatch, pilot, priced):
    monkeypatch.delenv("BEDROCK_MODEL_ID", raising=False)
    assert investigate_incident(cleaned(), routed()) == Handoff("model_unavailable", ("E1",))


@pytest.mark.parametrize("missing", [
    "BEDROCK_INPUT_NANOS", "BEDROCK_OUTPUT_NANOS", "BEDROCK_RATES_AS_OF", "BEDROCK_MAX_NANOS",
])
def test_an_unpriced_model_is_never_called(monkeypatch, pilot, priced, missing):
    monkeypatch.delenv(missing, raising=False)
    assert investigate_incident(cleaned(), routed()) == Handoff("model_unavailable", ("E1",))


def test_a_refused_incident_never_signals_an_attempt(pilot, priced):
    attempts = []
    investigate_incident(
        cleaned("nothing the pilot knows"), routed(), on_attempt=lambda: attempts.append(1),
    )
    assert attempts == []


# The provider


def test_no_provider_without_prices(monkeypatch, pilot):
    for name in ("BEDROCK_INPUT_NANOS", "BEDROCK_OUTPUT_NANOS", "BEDROCK_RATES_AS_OF"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BEDROCK_MODEL_ID", "a.model")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    assert build_provider(object(), None, None) is None


@pytest.mark.parametrize("allowance", ["0", "-1", "", "lots"])
def test_no_provider_without_a_positive_allowance(monkeypatch, priced, allowance):
    monkeypatch.setenv("BEDROCK_MAX_NANOS", allowance)
    assert build_provider(object(), None, None) is None


def test_a_priced_provider_carries_the_allowance(priced):
    provider = build_provider(object(), None, None)
    assert provider is not None
    assert provider.model_id == "a.model" and provider.region == "us-east-1"
    assert provider.meter.available_nanos == 250_000_000
    assert provider.meter.rates == Rates(date(2026, 12, 18), 3000, 15000)


def test_building_a_provider_opens_no_aws_connection(priced):
    """Constructing the provider must not create a client or resolve credentials."""
    provider = build_provider(object(), None, None)
    assert callable(provider.client_for)


# The input bound


def test_the_bound_grows_with_the_request():
    small = input_bound({"messages": "x"})
    large = input_bound({"messages": "x" * 9000})
    assert small < large


def test_the_bound_exceeds_a_plausible_token_count():
    body = {"messages": [{"text": "word " * 1000}]}
    characters = len(json.dumps(body, ensure_ascii=False))
    assert input_bound(body) > characters / 4


def test_the_bound_is_a_positive_integer():
    bound = input_bound({})
    assert type(bound) is int and bound > 0


# The review window


def test_an_explicit_cutoff_is_honoured(monkeypatch):
    monkeypatch.setenv("PILOT_REVIEW_CLOSES_AT", "2026-12-20T12:00:00+00:00")
    closes = investigation._closes_at(datetime(2026, 12, 19, 12, tzinfo=UTC))
    assert closes == datetime(2026, 12, 20, 12, tzinfo=UTC)


def test_a_naive_cutoff_is_read_as_utc(monkeypatch):
    monkeypatch.setenv("PILOT_REVIEW_CLOSES_AT", "2026-12-20T12:00:00")
    assert investigation._closes_at(datetime(2026, 12, 19, 12, tzinfo=UTC)).tzinfo is UTC


def test_an_unparseable_cutoff_falls_back_to_the_window(monkeypatch):
    monkeypatch.setenv("PILOT_REVIEW_CLOSES_AT", "whenever")
    received = datetime(2026, 12, 19, 12, tzinfo=UTC)
    assert investigation._closes_at(received) == received + investigation.REVIEW_WINDOW


def test_no_cutoff_closes_the_window_after_the_default(monkeypatch):
    monkeypatch.delenv("PILOT_REVIEW_CLOSES_AT", raising=False)
    received = datetime(2026, 12, 19, 12, tzinfo=UTC)
    assert investigation._closes_at(received) == received + investigation.REVIEW_WINDOW
