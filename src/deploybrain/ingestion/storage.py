"""Raw log archival.

The archive is what makes replay possible: a past failure can be re-run
through the pipeline without waiting for a new build. LocalStack serves the
same boto3 interface in development; production is the identical code with
S3_ENDPOINT_URL unset.
"""

import logging
import os

import boto3

logger = logging.getLogger("deploybrain.ingestion")

PREFIX = "logs"


def _client():
    endpoint = os.environ.get("S3_ENDPOINT_URL")
    return boto3.client(
        "s3",
        region_name=os.environ.get("AWS_REGION", "us-east-1"),
        **({"endpoint_url": endpoint} if endpoint else {}),
    )


def archive_raw_log(incident_id: str, raw_log: str) -> str:
    """Store one attempt's untouched log and return its S3 URI."""
    bucket = os.environ["S3_BUCKET"]
    key = f"{PREFIX}/{incident_id}.txt"
    _client().put_object(
        Bucket=bucket, Key=key,
        Body=raw_log.encode("utf-8"),
        ContentType="text/plain; charset=utf-8",
        # The bucket's own default would cover this, but a raw attempt log is
        # exactly what must never land unencrypted because a bucket was
        # replaced. Ask for it per object as well.
        ServerSideEncryption="AES256",
    )
    return f"s3://{bucket}/{key}"
