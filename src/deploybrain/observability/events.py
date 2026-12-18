"""Event sink implementations matching deploybrain.agent.ports.Events."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select

from deploybrain.agent.ports import Usage

from .schema import events, incidents
from .store import Store, UnknownIncident

MAX_SUMMARY_CHARS = 500


@dataclass(frozen=True)
class RecordedStep:
    """One safe observation emitted by the agent or validator."""

    incident_id: str
    session_id: str
    kind: str
    tool: str | None
    summary: str
    evidence_ids: tuple[str, ...]
    duration_ms: int | None
    usage: Usage | None


class MemoryEvents:
    """In-memory Events recorder for unit and cross-track integration tests.

    Track A and C can pass ``events=MemoryEvents()`` to ``build_ports(...)``
    and inspect ``events.steps`` without configuring a database. Only the
    eight safe protocol arguments are stored; no prompts or source payloads.
    """

    def __init__(self) -> None:
        self.steps: list[RecordedStep] = []

    def emit_step(
        self,
        incident_id: str,
        session_id: str,
        kind: str,
        tool: str | None,
        summary: str,
        evidence_ids: tuple[str, ...],
        duration_ms: int | None,
        usage: Usage | None,
    ) -> None:
        self.steps.append(
            RecordedStep(
                incident_id=incident_id,
                session_id=session_id,
                kind=kind,
                tool=tool,
                summary=summary,
                evidence_ids=tuple(evidence_ids),
                duration_ms=duration_ms,
                usage=usage,
            )
        )


class LedgerEvents:
    """Persistent fail-closed Events sink writing one row per short transaction."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def emit_step(
        self,
        incident_id: str,
        session_id: str,
        kind: str,
        tool: str | None,
        summary: str,
        evidence_ids: tuple[str, ...],
        duration_ms: int | None,
        usage: Usage | None,
    ) -> None:
        truncated = summary[:MAX_SUMMARY_CHARS]
        now = datetime.now(UTC)
        usage_ordinal = usage.ordinal if usage is not None else None
        input_tokens = usage.input_tokens if usage is not None else None
        output_tokens = usage.output_tokens if usage is not None else None

        with self._store.engine.begin() as conn:
            stmt = select(incidents.c.incident_id).where(
                incidents.c.incident_id == incident_id
            )
            if self._store.engine.dialect.name == "postgresql":
                stmt = stmt.with_for_update()
            if conn.execute(stmt).first() is None:
                raise UnknownIncident(f"unknown incident_id={incident_id}")

            last_seq = conn.execute(
                select(func.max(events.c.seq)).where(events.c.incident_id == incident_id)
            ).scalar_one()
            next_seq = (last_seq or 0) + 1

            conn.execute(
                events.insert().values(
                    incident_id=incident_id,
                    seq=next_seq,
                    session_id=session_id,
                    kind=kind,
                    tool=tool,
                    summary=truncated,
                    evidence_ids=list(evidence_ids),
                    duration_ms=duration_ms,
                    usage_ordinal=usage_ordinal,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    server_time=now,
                )
            )
