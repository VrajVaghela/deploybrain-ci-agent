import json
import logging

import pytest
from fastapi.testclient import TestClient

from deploybrain.ingestion import main, storage
from deploybrain.ingestion.main import Deliveries, app
from deploybrain.ingestion.storage import archive_raw_log

from .conftest import SAMPLE, signed

client = TestClient(app)
BODY = json.dumps(SAMPLE).encode()


class FakeS3:
    def __init__(self, fail=False):
        self.puts = []
        self.fail = fail

    def put_object(self, **call):
        if self.fail:
            raise RuntimeError("bucket unreachable")
        self.puts.append(call)


@pytest.fixture
def s3(monkeypatch):
    def install(fail=False):
        client = FakeS3(fail)
        monkeypatch.setattr(storage, "_client", lambda: client)
        monkeypatch.setenv("S3_BUCKET", "deploybrain-logs")
        return client

    return install


# --- archive -----------------------------------------------------------

def test_the_raw_log_is_stored_under_its_incident(s3):
    fake = s3()
    uri = archive_raw_log("123:456:1", "the whole log")
    assert uri == "s3://deploybrain-logs/logs/123:456:1.txt"
    put, = fake.puts
    assert put["Bucket"] == "deploybrain-logs"
    assert put["Key"] == "logs/123:456:1.txt"


def test_the_untouched_log_is_what_is_archived(s3):
    # Replay depends on the raw bytes, not the cleaned window.
    fake = s3()
    archive_raw_log("123:456:1", "noise\n##[error]boom\nmore noise")
    assert fake.puts[0]["Body"] == b"noise\n##[error]boom\nmore noise"


def test_the_archive_declares_its_encoding(s3):
    fake = s3()
    archive_raw_log("123:456:1", "héllo")
    assert fake.puts[0]["ContentType"] == "text/plain; charset=utf-8"
    assert fake.puts[0]["Body"] == "héllo".encode("utf-8")


def test_every_archived_log_asks_for_encryption(s3):
    # A raw attempt log must not land unencrypted because a bucket default changed.
    fake = s3()
    archive_raw_log("123:456:1", "boom")
    assert fake.puts[0]["ServerSideEncryption"] == "AES256"


def test_localstack_is_used_only_when_configured(monkeypatch):
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://localhost:4566")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    assert storage._client().meta.endpoint_url == "http://localhost:4566"
    monkeypatch.delenv("S3_ENDPOINT_URL")
    assert "amazonaws.com" in storage._client().meta.endpoint_url


def test_a_failed_archive_does_not_stop_the_incident(s3, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="deploybrain.ingestion")
    s3(fail=True)
    monkeypatch.setattr(main, "fetch_run_log", lambda repo, run_id: "##[error]boom")
    main.collect(main.FailedRun("1", "2", 1, "o/r", "a" * 40))
    assert "archive failed" in caplog.text
    assert "routed" in caplog.text


# --- idempotency -------------------------------------------------------

def test_a_delivery_is_claimed_once():
    seen = Deliveries()
    assert seen.claim("delivery-1") is True
    assert seen.claim("delivery-1") is False
    assert seen.claim("delivery-2") is True


def test_a_delivery_without_an_id_is_always_handled():
    seen = Deliveries()
    assert seen.claim(None) is True and seen.claim(None) is True


def test_the_record_of_deliveries_stays_bounded():
    seen = Deliveries(capacity=3)
    for n in range(5):
        seen.claim(f"d{n}")
    assert len(seen._seen) == 3
    assert seen.claim("d0") is True       # evicted, so seen as new again
    assert seen.claim("d4") is False      # still remembered


def test_concurrent_retries_of_one_delivery_claim_it_once():
    import threading
    seen = Deliveries()
    results = []
    lock = threading.Lock()

    def claim():
        got = seen.claim("same-delivery")
        with lock:
            results.append(got)

    threads = [threading.Thread(target=claim) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 1


def test_a_retried_delivery_is_skipped_by_the_endpoint(monkeypatch):
    monkeypatch.setattr(main, "deliveries", Deliveries())
    monkeypatch.setattr(main, "collect", lambda run: None)
    headers = signed(BODY) | {"X-GitHub-Delivery": "abc-123"}
    first = client.post("/webhook", content=BODY, headers=headers)
    second = client.post("/webhook", content=BODY, headers=headers)
    assert first.json() == {"received": True}
    assert second.status_code == 200 and second.json() == {"duplicate": True}


def test_a_rerun_is_its_own_incident(monkeypatch):
    monkeypatch.setattr(main, "deliveries", Deliveries())
    monkeypatch.setattr(main, "collect", lambda run: None)
    for delivery in ("first-delivery", "second-delivery"):
        headers = signed(BODY) | {"X-GitHub-Delivery": delivery}
        assert client.post("/webhook", content=BODY, headers=headers).json() == {"received": True}


def test_an_unsigned_retry_is_rejected_before_it_is_claimed(monkeypatch):
    seen = Deliveries()
    monkeypatch.setattr(main, "deliveries", seen)
    assert client.post("/webhook", content=BODY, headers={"X-GitHub-Delivery": "x"}).status_code == 401
    assert seen.claim("x") is True
