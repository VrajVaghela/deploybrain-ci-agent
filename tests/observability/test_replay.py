"""Offline replay bundle, determinism (B8/B9), tamper, and S3 reanalyze tests."""

import io
import json
import os
import socket
import time
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from deploybrain.ingestion.storage import archive_raw_log
from deploybrain.observability.projections import events_after, incident_detail
from deploybrain.observability.replay import (
    ArchiveNotFound,
    BundleDigestMismatch,
    list_bundles,
    load,
    reanalyze,
    replay,
)
from deploybrain.observability.replay.__main__ import main as replay_cli
from deploybrain.observability.store import Store


@pytest.fixture(autouse=True)
def _block_sockets(request, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("integration") is not None:
        return

    def _no_socket(*args, **kwargs):
        raise OSError("network disabled during offline replay test")

    monkeypatch.setattr(socket, "socket", _no_socket)


def test_four_pilot_bundles_outcomes_and_b8_budget(store: Store) -> None:
    assert set(list_bundles()) == {
        "low-confidence",
        "pilot-preview",
        "review-closed",
        "unread-target",
    }

    t0 = time.perf_counter()
    inc_preview = replay(load("pilot-preview"), store)
    b8_s = time.perf_counter() - t0
    print(f"\nB8 (pilot-preview offline replay): {b8_s:.3f}s (<=5.000s)")
    assert b8_s <= 5.0

    d_ok = incident_detail(store, inc_preview)
    assert d_ok is not None
    assert d_ok.namespace == "replay"
    assert d_ok.labels and d_ok.labels["scripted"] is True and d_ok.labels["simulated_clock"] is True
    assert d_ok.state == "preview_ready"
    assert d_ok.reason == "preview_only"
    assert d_ok.telemetry is not None and d_ok.telemetry.requests == 3
    assert d_ok.validation is not None and d_ok.validation.safe_diff is not None
    assert all(c.result == "pass" for c in d_ok.validation.checks)

    inc_unread = replay(load("unread-target"), store)
    d_un = incident_detail(store, inc_unread)
    assert d_un is not None
    assert d_un.state == "needs_review"
    assert d_un.reason == "policy_rejected"
    assert d_un.telemetry is not None and d_un.telemetry.requests == 2
    assert d_un.validation is not None and d_un.validation.safe_diff is None
    assert d_un.validation.checks[2].code == "V3" and d_un.validation.checks[2].result == "fail"

    inc_low = replay(load("low-confidence"), store)
    d_low = incident_detail(store, inc_low)
    assert d_low is not None
    assert d_low.state == "needs_review"
    assert d_low.reason == "low_confidence"
    assert d_low.telemetry is not None and d_low.telemetry.requests == 0

    inc_closed = replay(load("review-closed"), store)
    d_cls = incident_detail(store, inc_closed)
    assert d_cls is not None
    assert d_cls.state == "needs_review"
    assert d_cls.reason == "review_closed"
    assert d_cls.telemetry is not None and d_cls.telemetry.requests == 0


def test_tampered_bundle_rejected_with_no_incident(tmp_path: Path, store: Store) -> None:
    bundle_path = Path(
        load("pilot-preview") and
        Path(__file__).resolve().parents[2]
        / "src"
        / "deploybrain"
        / "observability"
        / "replay"
        / "bundles"
        / "pilot-preview.json"
    )
    raw = json.loads(bundle_path.read_text(encoding="utf-8"))
    raw["source"]["file_text"] = raw["source"]["file_text"] + " "
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(BundleDigestMismatch):
        load(tampered)
    assert store.engine.connect().execute(
        __import__("sqlalchemy").select(__import__("deploybrain.observability.schema", fromlist=["incidents"]).incidents)
    ).all() == []


def test_b9_replay_determinism_three_runs(store: Store) -> None:
    bundle = load("pilot-preview")
    sequences = []
    check_tuples = []
    reasons = []
    for _ in range(3):
        inc_id = replay(bundle, store)
        ev = events_after(store, inc_id, after=0)
        sequences.append([(e.kind, e.tool, e.summary, e.evidence_ids) for e in ev])
        detail = incident_detail(store, inc_id)
        assert detail is not None and detail.validation is not None
        check_tuples.append([(c.code, c.result, c.summary) for c in detail.validation.checks])
        reasons.append((detail.state, detail.reason))

    assert sequences[0] == sequences[1] == sequences[2]
    assert check_tuples[0] == check_tuples[1] == check_tuples[2]
    assert reasons[0] == reasons[1] == reasons[2] == ("preview_ready", "preview_only")


def test_s3_reanalyze_with_stubber_and_missing_key(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_BUCKET", "test-bucket")
    s3 = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    stubber = Stubber(s3)
    log_body = b"FAILED tests/test_allocation.py::test_exact - AssertionError: assert False\n"
    stubber.add_response(
        "get_object",
        {"Body": StreamingBody(io.BytesIO(log_body), len(log_body))},
        expected_params={"Bucket": "test-bucket", "Key": "logs/inc-live-99.txt"},
    )
    with stubber:
        new_id = reanalyze("inc-live-99", store, s3_client=s3)
        stubber.assert_no_pending_responses()

    detail = incident_detail(store, new_id)
    assert detail is not None
    assert detail.namespace == "replay"
    assert detail.state == "needs_review"
    assert detail.reason == "recorded_input_preview"
    assert detail.labels and detail.labels["recorded_input_preview"] is True
    assert detail.route is not None

    # Missing key -> ArchiveNotFound and no new incident created
    stubber_err = Stubber(s3)
    stubber_err.add_client_error(
        "get_object",
        service_error_code="NoSuchKey",
        service_message="The specified key does not exist.",
        http_status_code=404,
        expected_params={"Bucket": "test-bucket", "Key": "logs/missing-key.txt"},
    )
    with stubber_err, pytest.raises(ArchiveNotFound):
        reanalyze("missing-key", store, s3_client=s3)
    assert incident_detail(store, "replay-s3-missing-key-1") is None


def test_replay_cli_list_and_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    assert replay_cli(["--list"]) == 0
    out = capsys.readouterr().out
    assert "pilot-preview" in out

    db_file = tmp_path / "cli-replay.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+pysqlite:///{db_file}")
    assert replay_cli(["pilot-preview"]) == 0
    inc_id = capsys.readouterr().out.strip().splitlines()[-1]
    assert inc_id.startswith("replay-pilot-preview-")


@pytest.mark.integration
def test_s3_reanalyze_localstack(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    port = os.getenv("TEST_LOCALSTACK_PORT")
    if not port:
        pytest.skip("Set TEST_LOCALSTACK_PORT to a local S3 emulator's port")
    assert port.isascii() and port.isdecimal() and 1 <= int(port) <= 65535
    endpoint = f"http://127.0.0.1:{int(port)}"
    bucket = f"deploybrain-test-{uuid4().hex}"
    for key in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN", "CLASSIFIER_PATH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("S3_ENDPOINT_URL", endpoint)
    monkeypatch.setenv("S3_BUCKET", bucket)
    client = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1")
    raw = "tests/test_allocation.py:12: AssertionError: can_allocate(12, 12) returned False\n"
    client.create_bucket(Bucket=bucket)
    try:
        assert archive_raw_log("8001", raw) == f"s3://{bucket}/logs/8001.txt"
        replay_id = reanalyze("8001", store)
        detail = incident_detail(store, replay_id)
        assert detail is not None and detail.namespace == "replay"
        assert detail.archive_sha256 == sha256(raw.encode()).hexdigest()
        assert detail.route is not None and detail.route.category == "test_failure"
        assert (detail.state, detail.reason) == ("needs_review", "recorded_input_preview")
        with pytest.raises(ArchiveNotFound):
            reanalyze("missing", store)
    finally:
        client.delete_object(Bucket=bucket, Key="logs/8001.txt")
        client.delete_bucket(Bucket=bucket)
