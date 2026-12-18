"""Live AWS readiness check: python -m deploybrain.observability.preflight."""

import os
from dataclasses import dataclass

import boto3
from botocore.config import Config


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def _mask_account(account_id: str) -> str:
    if len(account_id) <= 4:
        return "****"
    return "*" * (len(account_id) - 4) + account_id[-4:]


def run_preflight(
    *,
    sts_client=None,
    s3_client=None,
    cw_client=None,
) -> list[CheckResult]:
    """Verify environment and AWS connectivity point to real AWS, not LocalStack."""
    results: list[CheckResult] = []
    region = os.environ.get("AWS_REGION", "").strip()
    endpoint = os.environ.get("S3_ENDPOINT_URL", "").strip()
    db_url = os.environ.get("DATABASE_URL", "").strip()
    cw_enabled = os.environ.get("CLOUDWATCH_ENABLED", "").strip()
    bucket = os.environ.get("S3_BUCKET", "").strip()

    results.append(
        CheckResult(
            "S3_ENDPOINT_URL",
            endpoint == "",
            "unset (real AWS)" if endpoint == "" else f"set ({endpoint})",
        )
    )
    results.append(
        CheckResult(
            "DATABASE_URL",
            db_url.startswith("postgresql"),
            "PostgreSQL configured" if db_url.startswith("postgresql") else "not PostgreSQL",
        )
    )
    results.append(
        CheckResult(
            "CLOUDWATCH_ENABLED",
            cw_enabled == "1",
            "enabled (1)" if cw_enabled == "1" else f"disabled ({cw_enabled or 'unset'})",
        )
    )
    results.append(
        CheckResult(
            "AWS_REGION",
            bool(region),
            region if region else "unset",
        )
    )

    cfg = Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 1})
    effective_region = region or "us-east-1"

    try:
        sts = sts_client or boto3.client("sts", region_name=effective_region, config=cfg)
        ident = sts.get_caller_identity()
        masked = _mask_account(str(ident.get("Account", "")))
        results.append(CheckResult("STS", True, f"account={masked}"))
    except Exception as exc:
        results.append(CheckResult("STS", False, type(exc).__name__))

    if not bucket:
        results.append(CheckResult("S3_BUCKET", False, "S3_BUCKET unset"))
    else:
        try:
            s3 = s3_client or boto3.client("s3", region_name=effective_region, config=cfg)
            s3.head_bucket(Bucket=bucket)
            results.append(CheckResult("S3_BUCKET", True, f"bucket={bucket} reachable"))
        except Exception as exc:
            results.append(CheckResult("S3_BUCKET", False, type(exc).__name__))

    try:
        cw = cw_client or boto3.client("cloudwatch", region_name=effective_region, config=cfg)
        cw.list_metrics(Namespace="DeployBrain")
        results.append(CheckResult("CloudWatch", True, "DeployBrain namespace reachable"))
    except Exception as exc:
        results.append(CheckResult("CloudWatch", False, type(exc).__name__))

    return results


def main(argv: list[str] | None = None) -> int:
    _ = argv
    results = run_preflight()
    for item in results:
        status = "PASS" if item.ok else "FAIL"
        print(f"{status}  {item.name}: {item.detail}")
    return 0 if all(item.ok for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
