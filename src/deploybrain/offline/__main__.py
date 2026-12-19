"""Run signed pilot fixtures against a dedicated local SQLite file."""

import argparse
import asyncio
import hmac
import json
import secrets
import sqlite3
from pathlib import Path

import httpx

from deploybrain.observability.projections import events_after, incident_detail
from deploybrain.observability.schema import create_schema
from deploybrain.observability.store import Store

from .fixtures import CASES, HEAD, POLICY, Fixture
from .worker import APPLICATION_ID, offline_app


def open_ledger(path: Path) -> Store:
    # Keep delivery IDs as supplied. Refuse to reuse a live or replay database.
    if path.drive.startswith("\\\\") or "?" in str(path):
        raise ValueError("choose a local SQLite file")
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            marker = db.execute("PRAGMA application_id").fetchone()[0]
            if marker == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
                db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            elif marker != APPLICATION_ID:
                raise ValueError("choose a new file or an existing C6 ledger")
    finally:
        db.close()
    store = Store.from_env(f"sqlite:///{path.absolute().as_posix()}")
    create_schema(store.engine)
    return store


def payload(fixture: Fixture) -> bytes:
    return json.dumps({
        "action": "completed",
        "repository": {"id": int(POLICY.repository_id), "full_name": POLICY.repo},
        "workflow_run": {
            "conclusion": "failure", "id": int(fixture.run_id),
            "run_attempt": fixture.attempt, "head_sha": HEAD,
        },
    }).encode()


async def _deliver(store: Store, case: str) -> httpx.Response:
    fixture = CASES[case]
    secret = secrets.token_hex()
    body = payload(fixture)
    headers = {
        "X-Hub-Signature-256": "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex(),
        "X-GitHub-Delivery": f"offline-{case}",
    }
    transport = httpx.ASGITransport(app=offline_app(store, fixture, secret=secret))
    async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
        return await client.post("http://offline/webhooks/github", content=body, headers=headers)


def run_case(store: Store, case: str) -> dict:
    fixture = CASES[case]
    response = asyncio.run(_deliver(store, case))
    response.raise_for_status()
    detail = incident_detail(store, fixture.incident_id)
    events = events_after(store, fixture.incident_id)
    checks = detail.validation.checks if detail.validation else ()
    return {
        "case": case, "namespace": detail.namespace, "incident": detail.incident_id,
        "duplicate": response.status_code == 200, "state": detail.state, "reason": detail.reason,
        "evidence": list(events[-1].evidence_ids) if events else (
            list(detail.route.evidence_ids) if detail.route else []
        ),
        "confidence": detail.route.confidence if detail.route else None,
        "scripted_requests": detail.telemetry.requests, "events": len(events),
        "reads": sum(e.kind == "tool_observed" for e in events),
        "proposals": sum(e.kind == "candidate_received" for e in events),
        "passed": sum(c.result == "pass" for c in checks),
        "failed": [c.code for c in checks if c.result == "fail"],
        "skipped": sum(c.result == "skipped" for c in checks),
        "ci": detail.validation.ci if detail.validation else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("c6-offline.db"))
    parser.add_argument("--case", choices=["all", *CASES], default="all")
    args = parser.parse_args()
    try:
        store = open_ledger(args.database)
    except (ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    try:
        for case in CASES if args.case == "all" else [args.case]:
            print(json.dumps(run_case(store, case)))
    finally:
        store.engine.dispose()


if __name__ == "__main__":
    main()
