"""Author and seal the 4 deterministic pilot replay bundles."""

import json
from pathlib import Path
from typing import Any

from deploybrain.agent.authority import git_blob_id
from deploybrain.observability.seed import (
    ALLOWED_PATH,
    CUTOFF_UTC,
    DIFF_TEXT,
    HEAD_SHA,
    HEAD_SOURCE,
    LOG_TEXT,
    PARENT_SHA,
    PARENT_SOURCE,
    REPO,
    REPO_ID,
    START_UTC,
    TREE_SHA,
)

from .bundle import BUNDLES_DIR, seal

BLOB_ID = git_blob_id(HEAD_SOURCE.encode("utf-8"))


def _make_bundle(
    *,
    bundle_id: str,
    workflow_run_id: str,
    start_iso: str,
    mode: str = "rule_preview",
    confidence: float | None = None,
    threshold: float | None = None,
    model_version: str | None = None,
    eligible: bool = True,
    route_reason: str | None = None,
    read_target: bool = True,
    replies: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if replies is None:
        replies = [
            {
                "stop": "tool_use",
                "tools": [{"id": "call_1", "name": "read_diff", "input": {}}],
                "input_tokens": 300,
                "output_tokens": 20,
            },
        ]
        if read_target:
            replies.append(
                {
                    "stop": "tool_use",
                    "tools": [{"id": "call_2", "name": "read_file", "input": {"path": ALLOWED_PATH}}],
                    "input_tokens": 420,
                    "output_tokens": 25,
                }
            )
        replies.append(
            {
                "stop": "tool_use",
                "tools": [
                    {
                        "id": "call_3",
                        "name": "propose_fix",
                        "input": {"path": ALLOWED_PATH, "new_content": PARENT_SOURCE},
                    }
                ],
                "input_tokens": 600,
                "output_tokens": 90,
            }
        )

    raw = {
        "bundle_version": 1,
        "bundle_id": bundle_id,
        "labels": {"scripted": True, "simulated_clock": True, "bundle_id": bundle_id},
        "clock": {"start": start_iso, "step_seconds": 0.05},
        "scope": {
            "incident_id": f"replay-{bundle_id}-1",
            "session_id": f"sess-{bundle_id}",
            "repository_id": REPO_ID,
            "workflow_run_id": workflow_run_id,
            "run_attempt": 1,
            "repo": REPO,
            "head_sha": HEAD_SHA,
            "allowed_path": ALLOWED_PATH,
        },
        "log": {
            "repo": REPO,
            "head_sha": HEAD_SHA,
            "failing_path": None,
            "text": LOG_TEXT,
            "evidence_ids": ["E1"],
            "cleaner_version": "clean-v1",
        },
        "route": {
            "mode": mode,
            "category": "test_failure",
            "confidence": confidence,
            "threshold": threshold,
            "model_version": model_version,
            "evidence_ids": ["E1"],
            "eligible": eligible,
            "reason": route_reason,
        },
        "limits": {"max_requests": 6, "max_seconds": 45},
        "review_closes_at": CUTOFF_UTC.isoformat(),
        "job_deadline": "2026-12-18T12:16:00+00:00",
        "source": {
            "parent_sha": PARENT_SHA,
            "blob_id": BLOB_ID,
            "tree_sha": TREE_SHA,
            "mode": "100644",
            "diff_text": DIFF_TEXT,
            "file_text": HEAD_SOURCE,
            "parent_text": PARENT_SOURCE,
        },
        "replies": replies,
        "policy": {"repository_id": REPO_ID, "repo": REPO},
        "current_head_sha": HEAD_SHA,
    }
    return seal(raw)


def write_all_bundles(out_dir: Path = BUNDLES_DIR) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        _make_bundle(
            bundle_id="pilot-preview",
            workflow_run_id="8001",
            start_iso=START_UTC.isoformat(),
            read_target=True,
        ),
        _make_bundle(
            bundle_id="unread-target",
            workflow_run_id="8002",
            start_iso=START_UTC.isoformat(),
            read_target=False,
        ),
        _make_bundle(
            bundle_id="low-confidence",
            workflow_run_id="8003",
            start_iso=START_UTC.isoformat(),
            mode="ml",
            confidence=0.74,
            threshold=0.75,
            model_version="lgbm-tfidf-v1",
            eligible=False,
            route_reason="low_confidence",
            replies=[],
        ),
        _make_bundle(
            bundle_id="review-closed",
            workflow_run_id="8004",
            start_iso=CUTOFF_UTC.isoformat(),
            replies=[],
        ),
    ]
    written: list[Path] = []
    for data in specs:
        target = out_dir / f"{data['bundle_id']}.json"
        target.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written.append(target)
    return written


if __name__ == "__main__":
    for path in write_all_bundles():
        print(f"Wrote {path.name}")
