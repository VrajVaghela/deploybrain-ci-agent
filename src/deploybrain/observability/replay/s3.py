"""S3 recorded-input preview re-analysis (routing only, never calls Bedrock)."""

import hashlib
import os
from datetime import UTC, datetime, timedelta

import boto3
from botocore.exceptions import ClientError

from deploybrain.ingestion.classify_route import build_route
from deploybrain.ingestion.preprocessing import build_cleaned_log, extract_error_window
from deploybrain.observability.store import Store

PREFIX = "logs"


class ArchiveNotFound(Exception):
    """Raised when the archived S3 log key does not exist."""


def _default_s3_client():
    endpoint = os.environ.get("S3_ENDPOINT_URL")
    return boto3.client(
        "s3",
        region_name=os.environ.get("AWS_REGION", "us-east-1"),
        **({"endpoint_url": endpoint} if endpoint else {}),
    )


def reanalyze(
    incident_id: str,
    store: Store,
    *,
    s3_client=None,
    repository_id: str = "0",
    workflow_run_id: str | None = None,
    repo: str = "unknown/repo",
    head_sha: str = "0" * 40,
) -> str:
    """Fetch archived log from S3 and re-run A's cleaner + B's router into replay."""
    bucket = os.environ.get("S3_BUCKET", "deploybrain-logs")
    key = f"{PREFIX}/{incident_id}.txt"
    client = s3_client if s3_client is not None else _default_s3_client()

    try:
        resp = client.get_object(Bucket=bucket, Key=key)
        raw_bytes = resp["Body"].read()
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("NoSuchKey", "404", "NotFound"):
            raise ArchiveNotFound(f"s3://{bucket}/{key} not found") from None
        raise

    raw_text = raw_bytes.decode("utf-8", errors="replace")
    digest = hashlib.sha256(raw_bytes).hexdigest()

    from .runner import _next_replay_suffix

    prefix = f"replay-s3-{incident_id}"
    n = _next_replay_suffix(store, prefix)
    new_id = f"{prefix}-{n}"

    run_id = workflow_run_id or incident_id
    cleaned = build_cleaned_log(
        repository_id,
        run_id,
        n,
        repo,
        head_sha,
        raw_text,
    )
    window = extract_error_window(raw_text)
    route = build_route(cleaned, window)

    # Override incident_id on Route so it binds to the replay incident record.
    from dataclasses import replace

    replay_route = replace(route, incident_id=new_id)
    now = datetime.now(UTC)

    store.open_incident(
        cleaned.attempt,
        incident_id=new_id,
        repo=repo,
        head_sha=head_sha,
        failing_path=cleaned.failing_path,
        cleaner_version=cleaned.cleaner_version,
        namespace="replay",
        labels={"recorded_input_preview": True, "source_incident_id": incident_id},
        received_at=now,
    )
    store.transition(new_id, "collecting", at=now + timedelta(milliseconds=10))
    store.record_archive(new_id, key, digest, len(raw_text), len(cleaned.text))
    store.transition(new_id, "routing", at=now + timedelta(milliseconds=20))
    store.record_route(replay_route)
    store.transition(
        new_id,
        "needs_review",
        reason="recorded_input_preview",
        next_action="Recorded-input preview (routing only); inspect route and archive.",
        at=now + timedelta(milliseconds=30),
    )
    store.finalize_telemetry(new_id)
    return new_id
