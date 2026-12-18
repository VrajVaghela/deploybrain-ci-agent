"""Read-only API tests using a Track-D-local FastAPI app and TestClient."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deploybrain.agent.ports import Usage
from deploybrain.contracts import Check, Handoff, Validation
from deploybrain.observability.api import TOKEN_ENV, get_store, router
from deploybrain.observability.events import LedgerEvents
from deploybrain.observability.store import Store

from scripted import build_pilot


@pytest.fixture
def client(store: Store, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv(TOKEN_ENV, "test-secret-token")
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_store] = lambda: store
    return TestClient(app)


def _seed(store: Store) -> None:
    sink = LedgerEvents(store)
    p1, _, _ = build_pilot("inc-ok", sink, run_attempt=1)
    store.open_incident(p1.log)
    store.record_route(p1.route)
    for st in ("collecting", "routing", "investigating", "validating"):
        store.transition("inc-ok", st)
    sink.emit_step("inc-ok", "s1", "tool_observed", "read_diff", "step 1", ("E1", "E2"), 10, Usage(1, 100, 10))
    sink.emit_step("inc-ok", "s1", "tool_observed", "read_file", "step 2", ("E1", "E2", "E3"), 15, Usage(2, 120, 12))
    sink.emit_step("inc-ok", "s1", "candidate_received", "propose_fix", "step 3", ("E1", "E2", "E3"), 20, Usage(3, 140, 25))
    store.transition("inc-ok", "preview_ready", reason="preview_only")

    p2, _, _ = build_pilot("inc-triage", sink, run_attempt=2)
    store.open_incident(p2.log)
    store.record_route(p2.route)
    store.transition("inc-triage", "collecting")
    store.transition("inc-triage", "routing")
    store.transition("inc-triage", "investigating")
    store.transition("inc-triage", "validating")
    store.record_validation(
        "inc-triage",
        Validation(
            checks=(
                Check("V1", "pass", "ok"),
                Check("V2", "pass", "ok"),
                Check("V3", "fail", "Unread target."),
            ),
            candidate_digest=None,
            safe_diff=None,
            evidence_ids=("E1", "E2"),
            reason="policy_rejected",
            policy_version="allocation-v1",
        ),
    )
    store.record_handoff("inc-triage", Handoff("policy_rejected", ("E1", "E2")))
    store.finalize_telemetry("inc-ok")
    store.finalize_telemetry("inc-triage")


def _auth(token: str = "test-secret-token") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_api_endpoints_and_exclusive_cursor(store: Store, client: TestClient) -> None:
    _seed(store)

    r_list = client.get("/api/v1/incidents", headers=_auth())
    assert r_list.status_code == 200
    assert {row["incident_id"] for row in r_list.json()} == {"inc-ok", "inc-triage"}

    r_detail = client.get("/api/v1/incidents/inc-ok", headers=_auth())
    assert r_detail.status_code == 200
    assert r_detail.json()["state"] == "preview_ready"
    assert len(r_detail.json()["head_sha_short"]) == 12

    r_events = client.get("/api/v1/incidents/inc-ok/events?after=1", headers=_auth())
    assert r_events.status_code == 200
    assert [e["seq"] for e in r_events.json()] == [2, 3]

    r_triage = client.get("/api/v1/triage", headers=_auth())
    assert r_triage.status_code == 200
    items = r_triage.json()
    assert [item["incident_id"] for item in items] == ["inc-triage"]
    assert items[0]["first_failed_check"].startswith("V3 fail")

    r_tel = client.get("/api/v1/telemetry?namespace=live", headers=_auth())
    assert r_tel.status_code == 200
    assert r_tel.json()["n"] == 2
    assert isinstance(r_tel.json()["e2e_p50_ms"], (int, float))


def test_api_auth_401_503_and_404(store: Store, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get("/api/v1/incidents").status_code == 401
    assert client.get("/api/v1/incidents", headers=_auth("wrong")).status_code == 401
    assert client.get("/api/v1/incidents/missing", headers=_auth()).status_code == 404
    assert client.get("/api/v1/incidents/missing/events", headers=_auth()).status_code == 404

    monkeypatch.delenv(TOKEN_ENV, raising=False)
    assert client.get("/api/v1/incidents", headers=_auth()).status_code == 503


def test_api_is_get_only(client: TestClient) -> None:
    for method in ("post", "put", "delete"):
        resp = getattr(client, method)("/api/v1/incidents", headers=_auth())
        assert resp.status_code == 405
