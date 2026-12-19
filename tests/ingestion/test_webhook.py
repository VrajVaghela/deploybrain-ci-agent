import json

import pytest
from fastapi.testclient import TestClient

from deploybrain.ingestion.main import FailedRun, app, failed_run

from .conftest import SAMPLE, signed

client = TestClient(app)


def payload(**changes):
    body = json.loads(json.dumps(SAMPLE))
    body["workflow_run"].update(changes)
    return body


def test_failed_delivery_yields_every_identifier():
    assert failed_run(SAMPLE) == FailedRun(
        repository_id="1102347891",
        workflow_run_id="12481639502",
        run_attempt=1,
        repo="OmSikawat/deploybrain-test-app",
        head_sha="4f2a9c1d7e3b85604a1cf0d29e7b6381aa52c9d4",
    )


def test_numeric_identifiers_become_decimal_strings():
    run = failed_run(SAMPLE)
    assert run.repository_id.isdigit() and run.workflow_run_id.isdigit()
    assert type(run.run_attempt) is int


def test_timed_out_counts_as_failed():
    assert failed_run(payload(conclusion="timed_out")) is not None


@pytest.mark.parametrize("conclusion", ["success", "cancelled", "skipped", "neutral", None])
def test_other_conclusions_are_ignored(conclusion):
    assert failed_run(payload(conclusion=conclusion)) is None


@pytest.mark.parametrize("action", ["requested", "in_progress"])
def test_incomplete_actions_are_ignored(action):
    assert failed_run(dict(SAMPLE, action=action)) is None


@pytest.mark.parametrize("missing", ["workflow_run", "repository"])
def test_missing_section_is_ignored(missing):
    assert failed_run({k: v for k, v in SAMPLE.items() if k != missing}) is None


def test_missing_field_is_ignored():
    body = json.loads(json.dumps(SAMPLE))
    del body["workflow_run"]["run_attempt"]
    assert failed_run(body) is None


def test_endpoint_accepts_a_failed_delivery():
    body = json.dumps(SAMPLE).encode()
    response = client.post("/webhook", content=body, headers=signed(body))
    assert response.status_code == 202 and response.json() == {"received": True}


def test_endpoint_accepts_an_unparseable_body():
    body = b"not json"
    response = client.post("/webhook", content=body, headers=signed(body))
    assert response.status_code == 202 and response.json() == {"received": True}
