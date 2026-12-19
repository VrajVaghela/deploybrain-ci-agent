"""One local operator, one ledger. Commit the entire hold before any AWS client exists."""

import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .nova import HOLDS, INPUT, MODEL, OUTPUT, REGION, VERSION


class Blocked(Exception):
    """Only constant reason codes may be sent to the CLI."""


def limit(key: str) -> int:
    raw = os.environ.get(f"DEPLOYBRAIN_BEDROCK_{key}_NANOS", "")
    if not re.fullmatch("[1-9][0-9]{0,17}", raw):
        raise Blocked("invalid_budget")
    return int(raw)


def ledger_path() -> Path:
    return Path.home() / ".deploybrain" / "c7-bedrock.sqlite3"


def _binding() -> str:
    # Detect profile selection changes without storing a name or resolving credentials.
    fields = (MODEL, REGION, VERSION, os.getenv("AWS_PROFILE"), os.getenv("AWS_DEFAULT_PROFILE"))
    return sha256(json.dumps(fields).encode()).hexdigest()


def reserve(path: Path, action: str, now: datetime) -> str:
    hold = HOLDS[action]
    run_limit, day_limit = limit("RUN"), limit("DAY")
    if hold > min(run_limit, day_limit):
        raise Blocked("budget_exhausted")
    if (now + timedelta(seconds=60)).date() != now.date():
        raise Blocked("utc_day_closing")

    day = now.date().isoformat()
    key = uuid4().hex
    binding = _binding()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        marker = db.execute("PRAGMA application_id").fetchone()[0]
        if marker == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
            db.execute("PRAGMA application_id = 0x44424337")
            db.execute("""CREATE TABLE runs(
                id TEXT PRIMARY KEY, day TEXT NOT NULL, started TEXT NOT NULL,
                action TEXT NOT NULL, binding TEXT NOT NULL, state TEXT NOT NULL,
                debit INTEGER NOT NULL CHECK(debit >= 0), report TEXT
            )""")
        elif marker != 0x44424337:
            raise Blocked("wrong_ledger")

        if db.execute("SELECT 1 FROM runs WHERE day=? AND state IN ('pending','overrun')",
                      (day,)).fetchone():
            raise Blocked("day_locked")
        if action == "investigate":
            last = db.execute(
                "SELECT state FROM runs WHERE day=? AND binding=? AND action='qualify' "
                "ORDER BY rowid DESC LIMIT 1", (day, binding),
            ).fetchone()
            if last != ("qualified",):
                raise Blocked("qualification_required")
        total = db.execute("SELECT COALESCE(SUM(debit),0) FROM runs WHERE day=?", (day,)).fetchone()[0]
        if total + hold > day_limit:
            raise Blocked("budget_exhausted")
        db.execute(
            "INSERT INTO runs VALUES(?,?,?,?,?,'pending',?,NULL)",
            (key, day, now.isoformat(), action, binding, hold),
        )
    return key


def settle(path: Path, key: str, action: str, report: dict) -> dict:
    cost = report["estimated_nanos"]
    debit = HOLDS[action] if cost is None else cost
    if any(
        (m["usage"]["input_tokens"] or 0) > INPUT
        or (m["usage"]["output_tokens"] or 0) > OUTPUT[action]
        for m in report.get("measurements", ())
    ):
        report.update(state="overrun", reason="token_bound_exceeded")
        debit = max(debit, HOLDS[action])
    report.update(mode="bedrock_synthetic", action=action, run_id=key, debit_nanos=debit)
    with closing(sqlite3.connect(path)) as db, db:
        row = db.execute(
            "UPDATE runs SET state=?, debit=?, report=? WHERE id=? AND action=? AND state='pending'",
            (report["state"], debit, json.dumps(report, allow_nan=False), key, action),
        )
        if row.rowcount != 1:
            raise Blocked("ledger_unavailable")
    return report
