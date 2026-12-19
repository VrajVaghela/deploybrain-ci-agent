"""G6 end-to-end integration test through FastAPI TestClient."""

import hmac
import json
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from deploybrain.ingestion import main as ingestion_main
from deploybrain.observability.projections import incident_detail
from deploybrain.observability.schema import deliveries
from deploybrain.observability.store import Store


def test_g6_signed_webhook_persists_incident_and_serves_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "g6.db"
    db_url = f"sqlite+pysqlite:///{db_path}"
    secret = "whsec_test_secret"
    api_token = "dash_test_token"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("DASHBOARD_API_TOKEN", api_token)

    sample_log = (
        "2026-12-18T12:00:00Z ##[section]Run pytest\n"
        "FAILED tests/test_allocation.py::test_exact - AssertionError: can_allocate(12, 12) returned False\n"
    )
    monkeypatch.setattr(ingestion_main, "fetch_run_log", lambda repo, run_id: sample_log)
    monkeypatch.setattr(
        ingestion_main,
        "archive_raw_log",
        lambda inc_id, raw: f"s3://test-bucket/logs/{inc_id}.txt",
    )

    payload = {
        "action": "completed",
        "repository": {"id": 1001, "full_name": "org/blanket-drive"},
        "workflow_run": {
            "id": 424242,
            "run_attempt": 1,
            "conclusion": "failure",
            "head_sha": "a" * 40,
        },
    }
    body = json.dumps(payload).encode("utf-8")
    sig = "sha256=" + hmac.new(secret.encode(), body, sha256).hexdigest()

    client = TestClient(ingestion_main.app)
    resp = client.post(
        "/webhook",
        content=body,
        headers={
            "x-hub-signature-256": sig,
            "x-github-delivery": "del-g6-1",
            "content-type": "application/json",
        },
    )
    assert resp.status_code == 202
    assert resp.json() == {"received": True}

    store = Store.from_env(db_url)
    try:
        with store.read() as conn:
            receipt = conn.execute(select(deliveries)).one()
            assert receipt.delivery_id == "del-g6-1"
            assert receipt.body_sha256 == sha256(body).hexdigest()
        api_list = client.get(
            "/api/v1/incidents",
            headers={"Authorization": f"Bearer {api_token}"},
        )
        assert api_list.status_code == 200
        rows = api_list.json()
        assert len(rows) == 1
        inc_id = rows[0]["incident_id"]

        detail = incident_detail(store, inc_id)
        assert detail is not None
        # No pilot repository is configured here, so the incident reaches a
        # terminal handoff without the agent loop or any Bedrock call.
        assert [t.to_state for t in detail.transitions] == [
            "queued", "collecting", "routing", "needs_review",
        ]
        assert detail.s3_key == f"logs/{inc_id}.txt"
        assert detail.route is not None

        api_detail = client.get(
            f"/api/v1/incidents/{inc_id}",
            headers={"Authorization": f"Bearer {api_token}"},
        )
        assert api_detail.status_code == 200
        assert api_detail.json()["s3_key"] == f"logs/{inc_id}.txt"
    finally:
        store.engine.dispose()


def test_collect_survives_unreachable_database(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/missing-directory/test.db")
    sample_log = (
        "2026-12-18T12:00:00Z ##[section]Run pytest\n"
        "FAILED tests/test_allocation.py::test_exact - AssertionError: can_allocate(12, 12) returned False\n"
    )
    monkeypatch.setattr(ingestion_main, "fetch_run_log", lambda repo, run_id: sample_log)
    monkeypatch.setattr(
        ingestion_main,
        "archive_raw_log",
        lambda inc_id, raw: f"s3://test-bucket/logs/{inc_id}.txt",
    )
    run = ingestion_main.FailedRun(
        "1001", "555", 1, "org/blanket-drive", "b" * 40, "del-unreachable", sha256(b"test").hexdigest(),
    )
    ingestion_main.collect(run)


@pytest.mark.parametrize("path", ["/webhooks/github", "/webhook"])
def test_both_webhook_paths_return_202_then_200_on_retry(
    path: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "whsec_retry_secret"
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(ingestion_main, "deliveries", ingestion_main.Deliveries())
    monkeypatch.setattr(ingestion_main, "collect", lambda run: None)

    body = json.dumps({
        "action": "completed",
        "repository": {"id": 1001, "full_name": "org/blanket-drive"},
        "workflow_run": {"id": 777, "run_attempt": 1, "conclusion": "failure", "head_sha": "c" * 40},
    }).encode("utf-8")
    sig = "sha256=" + hmac.new(secret.encode(), body, sha256).hexdigest()
    headers = {
        "x-hub-signature-256": sig,
        "x-github-delivery": f"del-retry-{path}",
        "content-type": "application/json",
    }

    client = TestClient(ingestion_main.app)
    first = client.post(path, content=body, headers=headers)
    assert first.status_code == 202 and first.json() == {"received": True}

    second = client.post(path, content=body, headers=headers)
    assert second.status_code == 200 and second.json() == {"duplicate": True}
