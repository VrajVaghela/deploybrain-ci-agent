"""Versioned offline replay bundle loading and SHA-256 digest verification."""

import hashlib
import hmac
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BUNDLES_DIR = Path(__file__).resolve().parent / "bundles"
DIGEST_SECTIONS = ("clock", "scope", "log", "route", "limits", "source", "replies", "policy")


class BundleDigestMismatch(Exception):
    """Raised when a bundle section fails SHA-256 integrity verification."""


@dataclass(frozen=True)
class Bundle:
    bundle_version: int
    bundle_id: str
    labels: dict[str, Any]
    clock: dict[str, Any]
    scope: dict[str, Any]
    log: dict[str, Any]
    route: dict[str, Any]
    limits: dict[str, Any]
    review_closes_at: str
    job_deadline: str
    source: dict[str, Any]
    replies: tuple[dict[str, Any], ...]
    policy: dict[str, Any]
    current_head_sha: str
    digests: dict[str, str]


def _canonical_digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def seal(raw: dict[str, Any]) -> dict[str, Any]:
    """Compute canonical SHA-256 digests for all protected sections of a bundle dict."""
    sealed = dict(raw)
    sealed["digests"] = {section: _canonical_digest(raw[section]) for section in DIGEST_SECTIONS}
    return sealed


def list_bundles() -> list[str]:
    if not BUNDLES_DIR.exists():
        return []
    return sorted(p.stem for p in BUNDLES_DIR.glob("*.json"))


def resolve_bundle_path(name_or_path: str | Path) -> Path:
    candidate = Path(name_or_path)
    if candidate.exists():
        return candidate
    stem = str(name_or_path).removesuffix(".json")
    return BUNDLES_DIR / f"{stem}.json"


def load(name_or_path: str | Path) -> Bundle:
    """Load and verify a version-1 replay bundle before any DB write occurs."""
    path = resolve_bundle_path(name_or_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("bundle_version") != 1:
        raise BundleDigestMismatch(f"unsupported bundle_version={raw.get('bundle_version')!r}")

    digests = raw.get("digests")
    if not isinstance(digests, dict):
        raise BundleDigestMismatch("missing digests section")

    for section in DIGEST_SECTIONS:
        expected = digests.get(section)
        if not isinstance(expected, str):
            raise BundleDigestMismatch(f"missing digest for section={section!r}")
        actual = _canonical_digest(raw.get(section))
        if not hmac.compare_digest(actual, expected):
            raise BundleDigestMismatch(f"digest mismatch for section={section!r}")

    return Bundle(
        bundle_version=1,
        bundle_id=str(raw["bundle_id"]),
        labels=dict(raw.get("labels") or {}),
        clock=dict(raw["clock"]),
        scope=dict(raw["scope"]),
        log=dict(raw["log"]),
        route=dict(raw["route"]),
        limits=dict(raw["limits"]),
        review_closes_at=str(raw["review_closes_at"]),
        job_deadline=str(raw["job_deadline"]),
        source=dict(raw["source"]),
        replies=tuple(raw["replies"]),
        policy=dict(raw["policy"]),
        current_head_sha=str(raw["current_head_sha"]),
        digests=dict(digests),
    )
