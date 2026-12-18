"""SQLAlchemy Core schema for Track D (SQLite and PostgreSQL compatible)."""

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Engine,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    select,
)

SCHEMA_VERSION = 1

metadata = MetaData()

schema_meta = Table(
    "schema_meta",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("applied_at", DateTime(timezone=True), nullable=False),
)

deliveries = Table(
    "deliveries",
    metadata,
    Column("delivery_id", String(128), primary_key=True),
    Column("body_sha256", String(64), nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False),
)

incidents = Table(
    "incidents",
    metadata,
    Column("incident_id", String(128), primary_key=True),
    Column("namespace", String(16), nullable=False),
    Column("repository_id", String(64), nullable=False),
    Column("workflow_run_id", String(64), nullable=False),
    Column("run_attempt", Integer, nullable=False),
    Column("repo", String(256), nullable=False),
    Column("head_sha", String(64), nullable=False),
    Column("failing_path", String(512), nullable=True),
    Column("state", String(32), nullable=False),
    Column("reason", String(128), nullable=True),
    Column("next_action", String(512), nullable=True),
    Column("s3_key", String(512), nullable=True),
    Column("archive_sha256", String(64), nullable=True),
    Column("cleaner_version", String(64), nullable=True),
    Column("raw_chars", Integer, nullable=True),
    Column("clean_chars", Integer, nullable=True),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    Column("labels", JSON, nullable=True),
    UniqueConstraint(
        "namespace",
        "repository_id",
        "workflow_run_id",
        "run_attempt",
        name="uq_incidents_attempt",
    ),
)

transitions = Table(
    "transitions",
    metadata,
    Column("incident_id", String(128), ForeignKey("incidents.incident_id"), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("from_state", String(32), nullable=True),
    Column("to_state", String(32), nullable=False),
    Column("reason", String(128), nullable=True),
    Column("at", DateTime(timezone=True), nullable=False),
)

routes = Table(
    "routes",
    metadata,
    Column("incident_id", String(128), ForeignKey("incidents.incident_id"), primary_key=True),
    Column("mode", String(32), nullable=False),
    Column("category", String(64), nullable=False),
    Column("confidence", Float, nullable=True),
    Column("threshold", Float, nullable=True),
    Column("model_version", String(64), nullable=True),
    Column("eligible", Boolean, nullable=False),
    Column("reason", String(128), nullable=True),
    Column("evidence_ids", JSON, nullable=False),
)

events = Table(
    "events",
    metadata,
    Column("incident_id", String(128), ForeignKey("incidents.incident_id"), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("session_id", String(128), nullable=False),
    Column("kind", String(64), nullable=False),
    Column("tool", String(64), nullable=True),
    Column("summary", String(500), nullable=False),
    Column("evidence_ids", JSON, nullable=False),
    Column("duration_ms", Integer, nullable=True),
    Column("usage_ordinal", Integer, nullable=True),
    Column("input_tokens", Integer, nullable=True),
    Column("output_tokens", Integer, nullable=True),
    Column("server_time", DateTime(timezone=True), nullable=False),
)

validations = Table(
    "validations",
    metadata,
    Column("incident_id", String(128), ForeignKey("incidents.incident_id"), primary_key=True),
    Column("reason", String(128), nullable=False),
    Column("policy_version", String(64), nullable=False),
    Column("candidate_digest", String(64), nullable=True),
    Column("safe_diff", Text, nullable=True),
    Column("added", Integer, nullable=True),
    Column("removed", Integer, nullable=True),
    Column("hunks", Integer, nullable=True),
    Column("ci", String(32), nullable=False, server_default="unknown"),
)

checks = Table(
    "checks",
    metadata,
    Column("incident_id", String(128), ForeignKey("incidents.incident_id"), primary_key=True),
    Column("ordinal", Integer, primary_key=True),
    Column("code", String(16), nullable=False),
    Column("result", String(16), nullable=False),
    Column("summary", String(500), nullable=False),
)

telemetry = Table(
    "telemetry",
    metadata,
    Column("incident_id", String(128), ForeignKey("incidents.incident_id"), primary_key=True),
    Column("e2e_ms", Integer, nullable=True),
    Column("stage_ms", JSON, nullable=False),
    Column("requests", Integer, nullable=False),
    Column("input_tokens", Integer, nullable=True),
    Column("output_tokens", Integer, nullable=True),
    Column("cost_nanos", BigInteger, nullable=True),
    Column("rates_as_of", String(32), nullable=True),
    Column("published_at", DateTime(timezone=True), nullable=True),
)

Index("ix_events_incident_seq", events.c.incident_id, events.c.seq)
Index("ix_incidents_state_updated", incidents.c.state, incidents.c.updated_at)
Index("ix_incidents_namespace_received", incidents.c.namespace, incidents.c.received_at)


def create_schema(engine: Engine) -> None:
    """Create all Track D tables and indexes idempotently and record SCHEMA_VERSION."""
    metadata.create_all(engine)
    with engine.begin() as conn:
        exists = conn.execute(
            select(schema_meta.c.version).where(schema_meta.c.version == SCHEMA_VERSION)
        ).first()
        if exists is None:
            conn.execute(
                schema_meta.insert().values(
                    version=SCHEMA_VERSION,
                    applied_at=datetime.now(UTC),
                )
            )
