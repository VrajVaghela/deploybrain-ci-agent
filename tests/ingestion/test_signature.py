import json

import pytest
from fastapi.testclient import TestClient

from deploybrain.ingestion import main, webhook
from deploybrain.ingestion.main import app

from .conftest import SAMPLE, SECRET, signed

client = TestClient(app)
BODY = json.dumps(SAMPLE).encode()


def test_a_correct_signature_is_accepted():
    response = client.post("/webhook", content=BODY, headers=signed(BODY))
    assert response.status_code == 202 and response.json() == {"received": True}


def test_a_tampered_body_is_rejected():
    headers = signed(BODY)
    response = client.post("/webhook", content=BODY + b" ", headers=headers)
    assert response.status_code == 401


def test_a_signature_from_another_secret_is_rejected():
    response = client.post("/webhook", content=BODY, headers=signed(BODY, "not-the-secret"))
    assert response.status_code == 401


DIGEST = signed(BODY)["X-Hub-Signature-256"].removeprefix("sha256=")


@pytest.mark.parametrize("header", [
    None, "", "sha256=", "sha256=deadbeef", DIGEST, "sha1=" + DIGEST,
])
def test_a_malformed_signature_is_rejected(header):
    headers = {} if header is None else {"X-Hub-Signature-256": header}
    assert client.post("/webhook", content=BODY, headers=headers).status_code == 401


def test_a_non_ascii_signature_is_refused_rather_than_raising():
    # Starlette decodes header bytes as latin-1, so the value can hold characters
    # that an ascii comparison would choke on.
    assert main.signature_ok(BODY, "sha256=café") is False


def test_an_unconfigured_secret_accepts_nothing(monkeypatch):
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
    assert client.post("/webhook", content=BODY, headers=signed(BODY)).status_code == 401
    assert client.post("/webhook", content=BODY, headers=signed(BODY, "")).status_code == 401


def test_the_body_is_never_parsed_before_the_signature_verifies(monkeypatch):
    def refuse(payload):
        raise AssertionError("the payload was parsed before the signature verified")

    monkeypatch.setattr(webhook, "failed_run", refuse)
    assert client.post("/webhook", content=BODY).status_code == 401


def test_the_signature_covers_the_exact_bytes_not_the_parsed_value():
    reordered = json.dumps(SAMPLE, sort_keys=True).encode()
    assert reordered != BODY
    assert client.post("/webhook", content=reordered, headers=signed(BODY)).status_code == 401
    assert client.post("/webhook", content=reordered, headers=signed(reordered)).status_code == 202
