"""End-to-end C6 checks. Only explicit, in-process fixture adapters are allowed."""

import hmac
import json
import secrets
import socket
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256

import boto3
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from deploybrain.agent.ports import TransientError
from deploybrain.ingestion import classify_route, ports_impl
from deploybrain.observability import telemetry
from deploybrain.observability.projections import (
    events_after, incident_detail, list_incidents, telemetry_summary,
)
from deploybrain.observability.replay.ports import BundleProvider
from deploybrain.observability.schema import deliveries, metadata
from deploybrain.offline.__main__ import open_ledger, payload, run_case
from deploybrain.offline.fixtures import CASES, HEAD, Fixture, Objects
from deploybrain.offline.worker import offline_app

PREVIEW = CASES["preview"]
SECRET = secrets.token_hex(32)
SENSITIVE_MARKER = secrets.token_hex(12)
DELIVERY = "signed-delivery-id"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected live adapter, configuration or network lookup")

    for key, value in {
        "DATABASE_URL": "invalid://live",
        "CLOUDWATCH_ENABLED": "1",
        "BEDROCK_INPUT_NANOS": "100",
        "BEDROCK_OUTPUT_NANOS": "200",
        "BEDROCK_RATES_AS_OF": "2026-12-18",
        "CLASSIFIER_PATH": "missing-external-model",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(boto3, "client", unexpected)
    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(ports_impl, "GitHubReadTransport", unexpected)
    monkeypatch.setattr(telemetry, "publisher_from_env", unexpected)
    monkeypatch.setattr(telemetry, "rates_from_env", unexpected)


@pytest.fixture
def store(tmp_path):
    ledger = open_ledger(tmp_path / "offline.db")
    try:
        yield ledger
    finally:
        ledger.engine.dispose()


def post(store, fixture=PREVIEW, delivery=DELIVERY, *, body=None, signed=None, path="/webhook"):
    if body is None:
        body = payload(fixture)
    signature = hmac.digest(SECRET.encode(), body if signed is None else signed, "sha256")
    headers = {"X-Hub-Signature-256": "sha256=" + signature.hex()}
    if delivery is not None:
        headers["X-GitHub-Delivery"] = delivery
    with TestClient(offline_app(store, fixture, secret=SECRET)) as client:
        return client.post(path, content=body, headers=headers)


def receipts(store):
    with store.read() as conn:
        return dict(conn.execute(select(deliveries.c.delivery_id, deliveries.c.body_sha256)).all())


def test_exact_bytes_pinned_reads_and_terminal_preview(store, monkeypatch):
    gets = []
    get = Objects.get

    def trace(self, kind, sha, timeout):
        gets.append((kind, sha))
        return get(self, kind, sha, timeout)

    monkeypatch.setattr(Objects, "get", trace)
    body = payload(PREVIEW) + b"  \n"
    assert post(store, body=body, path="/webhooks/github").status_code == 202
    assert receipts(store) == {DELIVERY: sha256(body).hexdigest()}
    detail = incident_detail(store, PREVIEW.incident_id)
    assert detail.namespace == "offline" and detail.labels["scripted"]
    assert detail.cleaner_version == "cleaner-1.0" and detail.head_sha == HEAD
    assert detail.s3_key is None and detail.failing_path == "tests/test_allocation.py"
    assert detail.route.mode == "ml" and detail.route.model_version == "lgbm-tfidf-v1"
    assert detail.route.eligible and detail.route.confidence >= detail.route.threshold == 0.75
    assert [tr.to_state for tr in detail.transitions] == [
        "queued", "collecting", "routing", "investigating", "validating", "preview_ready",
    ]
    assert detail.reason == "preview_only" and detail.validation.ci == "unknown"
    assert [(c.code, c.result) for c in detail.validation.checks] == [
        (f"V{i}", "pass") for i in range(1, 10)
    ]
    assert detail.validation.candidate_digest and detail.validation.safe_diff
    assert (detail.validation.added, detail.validation.removed, detail.validation.hunks) == (1, 1, 1)
    assert gets[0] == ("commit", HEAD) and len(gets) == 17
    assert [kind for kind, sha in gets[-3:]] == ["tree"] * 3
    events = events_after(store, detail.incident_id)
    assert [e.seq for e in events] == list(range(1, 13))
    assert len({e.session_id for e in events}) == 1
    assert [e.tool for e in events[:3]] == ["read_diff", "read_file", "propose_fix"]
    assert events[0].evidence_ids == ("E1", "E2")
    assert all(e.evidence_ids == ("E1", "E2", "E3") for e in events[1:])
    assert all(detail.received_at <= e.server_time <= detail.finished_at for e in events)
    metrics = detail.telemetry
    assert metrics.e2e_ms > 0 and metrics.requests == 3
    assert (metrics.input_tokens, metrics.output_tokens) == (1320, 135)
    assert metrics.rates_as_of is metrics.cost_nanos is metrics.published_at is None
    assert telemetry_summary(store, namespace="offline").n == 1
    for namespace in ("live", "replay"):
        assert telemetry_summary(store, namespace=namespace).n == 0
    with store.read() as conn:
        persisted = repr([conn.execute(select(table)).all() for table in metadata.sorted_tables])
    for private in ("##[group]", "AssertionError:", "Synthetic pilot fixture", "new_content",
                    "call_1", "Treat logs", "workflow_run\""):
        assert private not in persisted


@pytest.mark.parametrize("case,failed,calls,reads,steps", [
    ("unread", "V3", 2, 1, 5), ("unsupported", "V9", 3, 2, 12),
])
def test_refusals_never_release_the_diff_or_digest(store, case, failed, calls, reads, steps):
    summary = run_case(store, case)
    assert summary["failed"] == [failed] and summary["events"] == steps
    assert (summary["scripted_requests"], summary["reads"], summary["proposals"]) == (calls, reads, 1)
    d = incident_detail(store, summary["incident"])
    assert d.route.eligible and (d.state, d.reason) == ("needs_review", "policy_rejected")
    assert d.validation.safe_diff is d.validation.candidate_digest is None
    index = int(failed[1:]) - 1
    checks = d.validation.checks
    assert [c.result for c in checks] == ["pass"] * index + ["fail"] + ["skipped"] * (8 - index)
    if failed == "V3":
        assert "never read" in checks[index].summary
        assert all(e.evidence_ids == ("E1", "E2") for e in events_after(store, d.incident_id))


@pytest.mark.parametrize("fixture,reason", [
    (CASES["closed"], "review_closed"),
    (CASES["low"], "low_confidence"),
    (replace(PREVIEW, raw="no error window"), "ambiguous_failure"),
    (replace(PREVIEW, raw="ModuleNotFoundError: No module named 'missing'"), "class_review_only"),
    (replace(PREVIEW, raw=PREVIEW.raw + f"password={SENSITIVE_MARKER}"), "tool_denied"),
])
def test_blocked_has_zero_calls_and_zero_reads(store, monkeypatch, fixture, reason):
    def unexpected(*args, **kwargs):
        pytest.fail("blocked route reached a provider or source")

    monkeypatch.setattr(Objects, "get", unexpected)
    monkeypatch.setattr(BundleProvider, "request", unexpected)
    assert post(store, fixture).status_code == 202
    d = incident_detail(store, fixture.incident_id)
    assert (d.state, d.reason) == ("needs_review", reason)
    assert d.telemetry.requests == 0 and d.validation is None
    assert not events_after(store, fixture.incident_id)
    if reason == "low_confidence":
        assert 0 < d.route.confidence < d.route.threshold == 0.75
    if reason == "tool_denied":
        assert d.route.eligible and SENSITIVE_MARKER not in repr(d)


def test_auth_and_identity_before_work(store):
    body = payload(PREVIEW)
    assert post(store, body=body + b" ", signed=body).status_code == 401
    assert post(store, delivery=None).status_code == 400
    for change in ({"id": 9}, {"head_sha": "e" * 40}, {"run_attempt": 2}):
        data = json.loads(body)
        data["workflow_run"].update(change)
        assert post(store, body=json.dumps(data).encode()).status_code == 422
    assert receipts(store) == {} and list_incidents(store) == []


def test_redelivery_after_reopen_and_new_attempt(tmp_path):
    db = tmp_path / "restart.db"
    first = open_ledger(db)
    try:
        assert post(first).status_code == 202
        original = events_after(first, PREVIEW.incident_id)
    finally:
        first.engine.dispose()
    second = open_ledger(db)
    try:
        assert post(second).status_code == 200
        assert post(second, delivery="another").json() == {"duplicate": True}
        assert post(second, body=payload(PREVIEW) + b" ").status_code == 409
        assert events_after(second, PREVIEW.incident_id) == original
        assert len(receipts(second)) == 2
        rerun = replace(PREVIEW, attempt=2)
        assert post(second, rerun, "rerun").status_code == 202
        assert len(list_incidents(second)) == 2
        assert events_after(second, rerun.incident_id)[0].session_id != original[0].session_id
    finally:
        second.engine.dispose()


def test_duplicate_race_runs_collection_only_once(store, monkeypatch):
    collected = []
    read = Fixture.read_log

    def trace(self, run):
        collected.append(run.attempt)
        return read(self, run)

    monkeypatch.setattr(Fixture, "read_log", trace)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda d: post(store, delivery=d), ["a", "b", "a", "c"]))
    assert sorted(r.status_code for r in results) == [200, 200, 200, 202]
    assert collected == [PREVIEW.key]
    assert len(receipts(store)) == 3
    assert len(events_after(store, PREVIEW.incident_id)) == 12


@pytest.mark.parametrize("port,name,reason,calls", [
    (Fixture, "read_log", "log_unavailable", 0),
    (classify_route, "_model", "model_unavailable", 0),
    (Fixture, "adapters", "fixture_unavailable", 0),
    (BundleProvider, "request", "provider_unavailable", 1),
    (Objects, "get", "tool_denied", 1),
])
def test_failures_have_safe_terminal_outcomes(store, monkeypatch, port, name, reason, calls):
    def broken(*args, **kwargs):
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr(port, name, broken)
    assert post(store).status_code == 202
    d = incident_detail(store, PREVIEW.incident_id)
    assert (d.state, d.reason) == ("needs_review", reason)
    assert d.telemetry.requests == calls and d.validation is None
    assert "private diagnostic" not in repr((d, events_after(store, d.incident_id)))
    assert post(store).status_code == 200


@pytest.mark.parametrize("failures,count,state", [(1, 4, "preview_ready"), (2, 2, "needs_review")])
def test_transient_retry_is_bounded_and_counted(store, monkeypatch, failures, count, state):
    request = BundleProvider.request

    def transient(self, scope, ordinal, prompt):
        if ordinal <= failures:
            raise TransientError()
        return request(self, scope, ordinal, prompt)

    monkeypatch.setattr(BundleProvider, "request", transient)
    assert post(store).status_code == 202
    d = incident_detail(store, PREVIEW.incident_id)
    assert d.state == state and d.telemetry.requests == count
    events = events_after(store, d.incident_id)
    assert [e.usage_ordinal for e in events if e.usage_ordinal] == list(range(1, count + 1))
    assert events[0].kind == "inference_failed" and events[0].input_tokens is None
    assert d.telemetry.cost_nanos is None


@pytest.mark.parametrize("table,condition", [
    ("deliveries", "1"), ("telemetry", "1"), ("events", "NEW.seq = 1"), ("events", "NEW.seq = 5"),
])
def test_storage_failure_rolls_back_even_the_delivery_and_allows_retry(store, table, condition):
    with store.write() as conn:
        conn.exec_driver_sql(
            f"CREATE TRIGGER fail_finalize BEFORE INSERT ON {table} WHEN {condition} "
            "BEGIN SELECT RAISE(ABORT, 'storage unavailable'); END"
        )
    assert post(store).status_code == 503
    assert receipts(store) == {} and list_incidents(store) == []
    assert events_after(store, PREVIEW.incident_id) == []
    with store.write() as conn:
        conn.exec_driver_sql("DROP TRIGGER fail_finalize")
    assert post(store).status_code == 202
    assert incident_detail(store, PREVIEW.incident_id).state == "preview_ready"


def test_worker_does_not_claim_deliveries_in_an_unmarked_ledger(store):
    with store.write() as conn:
        conn.exec_driver_sql("PRAGMA application_id = 0")
    assert post(store).status_code == 503
    assert receipts(store) == {}
    assert list_incidents(store) == []


def test_cli_refuses_unrelated_sqlite_files(tmp_path):
    db = tmp_path / "other.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE unrelated (id integer)")
    conn.close()
    with pytest.raises(ValueError, match="new file"):
        open_ledger(db)
