"""Durable incident ledger backed by SQLAlchemy Core (SQLite and PostgreSQL)."""

import argparse
import logging
import os
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import Connection, Engine, create_engine, event, func, select
from sqlalchemy.exc import IntegrityError

from deploybrain.contracts import AttemptKey, CleanedLog, Handoff, Route, Validation

from .schema import checks, create_schema, deliveries, incidents, routes, telemetry, transitions, validations
from .states import TERMINAL, IllegalTransition, check_transition
from .states import next_action as derive_next_action

logger = logging.getLogger("deploybrain.observability")

DEFAULT_DATABASE_URL = "sqlite:///./deploybrain.db"
VALID_NAMESPACES = frozenset({"live", "replay", "offline"})


class DeliveryConflict(Exception):
    """Raised when a delivery ID is reused with a different raw body digest."""


class UnknownIncident(Exception):
    """Raised when an operation references an incident ID not in the ledger."""


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _now() -> datetime:
    return datetime.now(UTC)


def _make_engine(url: str) -> Engine:
    eng = create_engine(url, future=True)
    if url.startswith("sqlite"):
        is_memory = ":memory:" in url

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _connection_record) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()
    return eng


class Store:
    """Short-transaction ledger wrapper. Network calls never occur inside Store."""

    def __init__(self, engine: Engine, *, now: Callable[[], datetime] = _now) -> None:
        self.engine = engine
        self.now = now
        self._connection: Connection | None = None
        self._write_error: Exception | None = None

    def read(self):
        return nullcontext(self._connection) if self._connection is not None else self.engine.connect()

    @contextmanager
    def write(self):
        if self._connection is None:
            with self.engine.begin() as conn:
                yield conn
            return
        try:
            yield self._connection
        except Exception as exc:
            # investigate/validate deliberately convert sink errors to a stop.
            # A partially recorded offline attempt must still roll back.
            self._write_error = exc
            raise

    @contextmanager
    def offline_attempt(self, now: Callable[[], datetime]):
        """Serialize local fixtures and commit receipt, work and telemetry together.

        Only for in-process scripted I/O. Live calls must never hold a DB lock.
        """
        if self.engine.dialect.name != "sqlite" or self._connection is not None:
            raise ValueError("offline attempts require a standalone SQLite store")
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            attempt = Store(self.engine, now=now)
            attempt._connection = conn
            yield attempt
            if attempt._write_error is not None:
                raise attempt._write_error

    @classmethod
    def from_env(cls, url: str | None = None) -> "Store":
        database_url = url or os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL
        return cls(_make_engine(database_url))

    def claim_delivery(
        self,
        delivery_id: str,
        body_sha256: str,
        *,
        received_at: datetime | None = None,
    ) -> Literal["new", "duplicate"]:
        """Record a webhook delivery digest once; raise on conflicting reuse."""
        if not delivery_id or not body_sha256:
            raise ValueError("delivery_id and body_sha256 are required")
        ts = _utc(received_at) or self.now()
        try:
            with self.write() as conn:
                existing = conn.execute(
                    select(deliveries.c.body_sha256).where(
                        deliveries.c.delivery_id == delivery_id
                    )
                ).first()
                if existing is not None:
                    if existing.body_sha256 != body_sha256:
                        raise DeliveryConflict(f"conflicting digest for delivery_id={delivery_id}")
                    return "duplicate"
                conn.execute(
                    deliveries.insert().values(
                        delivery_id=delivery_id,
                        body_sha256=body_sha256,
                        received_at=ts,
                    )
                )
                return "new"
        except IntegrityError:
            with self.write() as conn:
                existing = conn.execute(
                    select(deliveries.c.body_sha256).where(
                        deliveries.c.delivery_id == delivery_id
                    )
                ).first()
                if existing is None:
                    raise
                if existing.body_sha256 == body_sha256:
                    return "duplicate"
                raise DeliveryConflict(f"conflicting digest for delivery_id={delivery_id}") from None

    def open_incident(
        self,
        source: CleanedLog | AttemptKey,
        *,
        incident_id: str | None = None,
        repo: str | None = None,
        head_sha: str | None = None,
        failing_path: str | None = None,
        cleaner_version: str | None = None,
        namespace: str = "live",
        labels: dict | None = None,
        received_at: datetime | None = None,
    ) -> str:
        """Open an incident idempotently per (namespace, AttemptKey) in state 'queued'."""
        if namespace not in VALID_NAMESPACES:
            raise ValueError(f"invalid namespace: {namespace!r}")

        if isinstance(source, CleanedLog):
            attempt = source.attempt
            inc_id = incident_id or source.incident_id
            inc_repo = repo or source.repo
            inc_sha = head_sha or source.head_sha
            inc_path = failing_path if failing_path is not None else source.failing_path
            inc_cleaner = cleaner_version if cleaner_version is not None else source.cleaner_version
        elif isinstance(source, AttemptKey):
            attempt = source
            if not repo or not head_sha:
                raise ValueError("repo and head_sha are required when opening from AttemptKey")
            inc_id = incident_id or (
                f"{namespace}-{attempt.repository_id}-{attempt.workflow_run_id}-{attempt.run_attempt}"
            )
            inc_repo = repo
            inc_sha = head_sha
            inc_path = failing_path
            inc_cleaner = cleaner_version
        else:
            raise TypeError(f"expected CleanedLog or AttemptKey, got {type(source).__name__}")

        ts = _utc(received_at) or self.now()
        try:
            with self.write() as conn:
                existing = conn.execute(
                    select(incidents.c.incident_id).where(
                        incidents.c.namespace == namespace,
                        incidents.c.repository_id == attempt.repository_id,
                        incidents.c.workflow_run_id == attempt.workflow_run_id,
                        incidents.c.run_attempt == attempt.run_attempt,
                    )
                ).first()
                if existing is not None:
                    return str(existing.incident_id)
                conn.execute(
                    incidents.insert().values(
                        incident_id=inc_id,
                        namespace=namespace,
                        repository_id=attempt.repository_id,
                        workflow_run_id=attempt.workflow_run_id,
                        run_attempt=attempt.run_attempt,
                        repo=inc_repo,
                        head_sha=inc_sha,
                        failing_path=inc_path,
                        state="queued",
                        reason=None,
                        next_action=None,
                        s3_key=None,
                        archive_sha256=None,
                        cleaner_version=inc_cleaner,
                        raw_chars=None,
                        clean_chars=None,
                        received_at=ts,
                        updated_at=ts,
                        finished_at=None,
                        labels=labels,
                    )
                )
                conn.execute(
                    transitions.insert().values(
                        incident_id=inc_id,
                        seq=1,
                        from_state=None,
                        to_state="queued",
                        reason=None,
                        at=ts,
                    )
                )
                logger.info("incident opened incident_id=%s namespace=%s", inc_id, namespace)
                return inc_id
        except IntegrityError:
            with self.write() as conn:
                existing = conn.execute(
                    select(incidents.c.incident_id).where(
                        incidents.c.namespace == namespace,
                        incidents.c.repository_id == attempt.repository_id,
                        incidents.c.workflow_run_id == attempt.workflow_run_id,
                        incidents.c.run_attempt == attempt.run_attempt,
                    )
                ).first()
                if existing is not None:
                    return str(existing.incident_id)
                raise

    def transition(
        self,
        incident_id: str,
        to_state: str,
        *,
        reason: str | None = None,
        next_action: str | None = None,
        at: datetime | None = None,
    ) -> None:
        """Advance an incident along an allowed lifecycle edge, recording history."""
        ts = _utc(at) or self.now()
        with self.write() as conn:
            stmt = select(
                incidents.c.state,
                incidents.c.reason,
                incidents.c.next_action,
                incidents.c.finished_at,
            ).where(incidents.c.incident_id == incident_id)
            if self.engine.dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            row = conn.execute(stmt).first()
            if row is None:
                raise UnknownIncident(f"unknown incident_id={incident_id}")

            check_transition(row.state, to_state)

            is_terminal = to_state in TERMINAL
            final_reason = reason if reason is not None else row.reason
            if next_action is not None:
                final_action = next_action
            elif is_terminal:
                final_action = derive_next_action(final_reason)
            else:
                final_action = row.next_action

            last_seq = conn.execute(
                select(func.max(transitions.c.seq)).where(
                    transitions.c.incident_id == incident_id
                )
            ).scalar_one()
            next_seq = (last_seq or 0) + 1

            conn.execute(
                incidents.update()
                .where(incidents.c.incident_id == incident_id)
                .values(
                    state=to_state,
                    reason=final_reason,
                    next_action=final_action,
                    updated_at=ts,
                    finished_at=ts if is_terminal else row.finished_at,
                )
            )
            conn.execute(
                transitions.insert().values(
                    incident_id=incident_id,
                    seq=next_seq,
                    from_state=row.state,
                    to_state=to_state,
                    reason=reason,
                    at=ts,
                )
            )
            logger.info(
                "incident transition incident_id=%s %s->%s seq=%d",
                incident_id, row.state, to_state, next_seq,
            )

    def record_archive(
        self,
        incident_id: str,
        s3_key: str,
        archive_sha256: str,
        raw_chars: int,
        clean_chars: int,
    ) -> None:
        """Persist safe archive metadata (never the raw log body)."""
        with self.write() as conn:
            result = conn.execute(
                incidents.update()
                .where(incidents.c.incident_id == incident_id)
                .values(
                    s3_key=s3_key,
                    archive_sha256=archive_sha256,
                    raw_chars=raw_chars,
                    clean_chars=clean_chars,
                    updated_at=self.now(),
                )
            )
            if result.rowcount == 0:
                raise UnknownIncident(f"unknown incident_id={incident_id}")

    def record_route(self, route: Route) -> None:
        """Persist the classifier/routing decision for an incident."""
        values = {
            "mode": route.mode,
            "category": route.category,
            "confidence": route.confidence,
            "threshold": route.threshold,
            "model_version": route.model_version,
            "eligible": route.eligible,
            "reason": route.reason,
            "evidence_ids": list(route.evidence_ids),
        }
        with self.write() as conn:
            inc = conn.execute(
                select(incidents.c.incident_id).where(
                    incidents.c.incident_id == route.incident_id
                )
            ).first()
            if inc is None:
                raise UnknownIncident(f"unknown incident_id={route.incident_id}")
            existing = conn.execute(
                select(routes.c.incident_id).where(routes.c.incident_id == route.incident_id)
            ).first()
            if existing is None:
                conn.execute(routes.insert().values(incident_id=route.incident_id, **values))
            else:
                conn.execute(
                    routes.update()
                    .where(routes.c.incident_id == route.incident_id)
                    .values(**values)
                )

    def record_validation(self, incident_id: str, validation: Validation) -> None:
        """Persist validation summary and ordered checks; suppress diff unless preview_only."""
        safe_diff = validation.safe_diff if validation.reason == "preview_only" else None
        val_values = {
            "reason": validation.reason,
            "policy_version": validation.policy_version,
            "candidate_digest": validation.candidate_digest if safe_diff else None,
            "safe_diff": safe_diff,
            "added": validation.added,
            "removed": validation.removed,
            "hunks": validation.hunks,
            "ci": validation.ci,
        }
        with self.write() as conn:
            inc = conn.execute(
                select(incidents.c.incident_id).where(incidents.c.incident_id == incident_id)
            ).first()
            if inc is None:
                raise UnknownIncident(f"unknown incident_id={incident_id}")

            existing = conn.execute(
                select(validations.c.incident_id).where(validations.c.incident_id == incident_id)
            ).first()
            if existing is None:
                conn.execute(validations.insert().values(incident_id=incident_id, **val_values))
            else:
                conn.execute(
                    validations.update()
                    .where(validations.c.incident_id == incident_id)
                    .values(**val_values)
                )

            conn.execute(checks.delete().where(checks.c.incident_id == incident_id))
            if validation.checks:
                conn.execute(
                    checks.insert(),
                    [
                        {
                            "incident_id": incident_id,
                            "ordinal": idx,
                            "code": chk.code,
                            "result": chk.result,
                            "summary": chk.summary[:500],
                        }
                        for idx, chk in enumerate(validation.checks, start=1)
                    ],
                )

    def record_handoff(
        self,
        incident_id: str,
        handoff: Handoff,
        *,
        at: datetime | None = None,
    ) -> None:
        """Transition an incident to needs_review with the handoff reason."""
        self.transition(incident_id, "needs_review", reason=handoff.reason, at=at)

    def finalize_telemetry(
        self,
        incident_id: str,
        rates=None,
        *,
        publisher=None,
    ):
        """Compute, persist, and best-effort publish incident telemetry off the hot path."""
        from .projections import events_after, incident_detail
        from .telemetry import incident_metrics, publisher_from_env, rates_from_env

        detail = incident_detail(self, incident_id)
        if detail is None:
            raise UnknownIncident(f"unknown incident_id={incident_id}")
        ev_rows = events_after(self, incident_id, after=0, limit=500)
        if detail.namespace == "offline":
            # Synthetic usage must never inherit a price or a publisher.
            resolved_rates = None
        else:
            resolved_rates = rates if rates is not None else rates_from_env()
        row = incident_metrics(detail, ev_rows, resolved_rates)

        values = {
            "e2e_ms": row.e2e_ms,
            "stage_ms": dict(row.stage_ms),
            "requests": row.requests,
            "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens,
            "cost_nanos": row.cost_nanos,
            "rates_as_of": row.rates_as_of,
            "published_at": None,
        }
        with self.write() as conn:
            existing = conn.execute(
                select(telemetry.c.incident_id).where(telemetry.c.incident_id == incident_id)
            ).first()
            if existing is None:
                conn.execute(telemetry.insert().values(incident_id=incident_id, **values))
            else:
                conn.execute(
                    telemetry.update()
                    .where(telemetry.c.incident_id == incident_id)
                    .values(**values)
                )

        if detail.namespace == "offline":
            return row

        pub = publisher if publisher is not None else publisher_from_env()
        if pub.publish(detail, row):
            pub_time = _now()
            with self.write() as conn:
                conn.execute(
                    telemetry.update()
                    .where(telemetry.c.incident_id == incident_id)
                    .values(published_at=pub_time)
                )
            from dataclasses import replace

            row = replace(row, published_at=pub_time)
        return row


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DeployBrain observability ledger CLI")
    parser.add_argument("--init", action="store_true", help="Create ledger schema idempotently")
    parser.add_argument("--seed-demo", action="store_true", help="Seed 4 scripted replay incidents")
    parser.add_argument("--demo-emit", metavar="INCIDENT_ID", help="Emit 10 live demo events (1/s)")
    args = parser.parse_args(argv)
    if args.init or args.seed_demo or args.demo_emit:
        store = Store.from_env()
        try:
            create_schema(store.engine)
            if args.seed_demo:
                from .seed import seed_demo

                ids = seed_demo(store)
                print("Seeded:", ", ".join(ids))
            if args.demo_emit:
                from .seed import demo_emit

                demo_emit(store, args.demo_emit)
            return 0
        finally:
            store.engine.dispose()
    parser.print_help()
    return 1


__all__ = [
    "DEFAULT_DATABASE_URL",
    "DeliveryConflict",
    "IllegalTransition",
    "Store",
    "UnknownIncident",
]


if __name__ == "__main__":
    raise SystemExit(_main())
