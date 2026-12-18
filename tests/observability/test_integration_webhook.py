"""G6 end-to-end integration test through FastAPI TestClient."""

import hmac
import json
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from deploybrain.ingestion import main as ingestion_main
from deploybrain.observability.projections import incident_detail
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
    assert resp.status_code == 200
    assert resp.json() == {"received": True}

    store = Store.from_env(db_url)
    try:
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
        assert [t.to_state for t in detail.transitions] == ["queued", "collecting", "routing"]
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
