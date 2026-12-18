"""Event sink implementations matching deploybrain.agent.ports.Events."""

from dataclasses import dataclass

from deploybrain.agent.ports import Usage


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
