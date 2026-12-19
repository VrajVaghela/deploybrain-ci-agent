"""Preflight checks for real AWS vs LocalStack."""

import boto3
import pytest
from botocore.stub import Stubber

from deploybrain.observability.preflight import main as preflight_main
from deploybrain.observability.preflight import run_preflight


def test_preflight_all_pass_masks_account_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("S3_ENDPOINT_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    monkeypatch.setenv("CLOUDWATCH_ENABLED", "1")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("S3_BUCKET", "prod-bucket")

    sts = boto3.client("sts", region_name="us-east-1", aws_access_key_id="t", aws_secret_access_key="t")
    s3 = boto3.client("s3", region_name="us-east-1", aws_access_key_id="t", aws_secret_access_key="t")
    cw = boto3.client("cloudwatch", region_name="us-east-1", aws_access_key_id="t", aws_secret_access_key="t")

    st_sts = Stubber(sts)
    st_s3 = Stubber(s3)
    st_cw = Stubber(cw)
    st_sts.add_response("get_caller_identity", {"Account": "123456789012", "UserId": "u", "Arn": "arn:aws:iam::123456789012:user/x"})
    st_s3.add_response("head_bucket", {}, expected_params={"Bucket": "prod-bucket"})
    st_cw.add_response("list_metrics", {"Metrics": []}, expected_params={"Namespace": "DeployBrain"})

    with st_sts, st_s3, st_cw:
        results = run_preflight(sts_client=sts, s3_client=s3, cw_client=cw)

    assert all(r.ok for r in results)
    sts_res = next(r for r in results if r.name == "STS")
    assert "123456789012" not in sts_res.detail
    assert sts_res.detail == "account=********9012"


def test_preflight_fails_when_localstack_or_sqlite(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    def unavailable(*args, **kwargs):
        raise ConnectionError("offline")

    monkeypatch.setattr(boto3, "client", unavailable)
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://localhost:4566")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./deploybrain.db")
    monkeypatch.setenv("CLOUDWATCH_ENABLED", "0")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.delenv("S3_BUCKET", raising=False)

    rc = preflight_main([])
    out = capsys.readouterr().out
    assert rc == 1
    assert "FAIL  S3_ENDPOINT_URL" in out
    assert "FAIL  DATABASE_URL" in out
