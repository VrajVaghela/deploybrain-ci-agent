"""Pure read-model projections over the Track D ledger."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from .schema import checks, events, incidents, routes, telemetry, transitions, validations
from .store import Store


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _iso(dt: datetime | None) -> str | None:
    norm = _utc(dt)
    return norm.isoformat() if norm is not None else None


@dataclass(frozen=True)
class IncidentRow:
    incident_id: str
    namespace: str
    repo: str
    run_attempt: int
    state: str
    reason: str | None
    category: str | None
    confidence: float | None
    e2e_ms: int | None
    cost_nanos: int | None
    received_at: datetime
    updated_at: datetime
    labels: dict[str, Any] | None


@dataclass(frozen=True)
class TransitionRow:
    seq: int
    from_state: str | None
    to_state: str
    reason: str | None
    at: datetime


@dataclass(frozen=True)
class RouteRow:
    mode: str
    category: str
    confidence: float | None
    threshold: float | None
    model_version: str | None
    eligible: bool
    reason: str | None
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class EventRow:
    seq: int
    session_id: str
    kind: str
    tool: str | None
    summary: str
    evidence_ids: tuple[str, ...]
    duration_ms: int | None
    usage_ordinal: int | None
    input_tokens: int | None
    output_tokens: int | None
    server_time: datetime


@dataclass(frozen=True)
class CheckRow:
    ordinal: int
    code: str
    result: str
    summary: str


@dataclass(frozen=True)
class ValidationRow:
    reason: str
    policy_version: str
    candidate_digest: str | None
    safe_diff: str | None
    added: int | None
    removed: int | None
    hunks: int | None
    ci: str
    checks: tuple[CheckRow, ...]


@dataclass(frozen=True)
class TelemetryRow:
    e2e_ms: int | None
    stage_ms: dict[str, int]
    requests: int
    input_tokens: int | None
    output_tokens: int | None
    cost_nanos: int | None
    rates_as_of: str | None
    published_at: datetime | None


@dataclass(frozen=True)
class IncidentDetail:
    incident_id: str
    namespace: str
    repository_id: str
    workflow_run_id: str
    run_attempt: int
    repo: str
    head_sha: str
    head_sha_short: str
    failing_path: str | None
    state: str
    reason: str | None
    next_action: str | None
    s3_key: str | None
    archive_sha256: str | None
    cleaner_version: str | None
    raw_chars: int | None
    clean_chars: int | None
    received_at: datetime
    updated_at: datetime
    finished_at: datetime | None
    labels: dict[str, Any] | None
    route: RouteRow | None
    transitions: tuple[TransitionRow, ...]
    validation: ValidationRow | None
    telemetry: TelemetryRow | None


@dataclass(frozen=True)
class TriageItem:
    incident_id: str
    namespace: str
    repo: str
    run_attempt: int
    reason: str | None
    first_failed_check: str | None
    evidence_ids: tuple[str, ...]
    next_action: str | None
    updated_at: datetime
    labels: dict[str, Any] | None


@dataclass(frozen=True)
class TelemetrySummary:
    namespace: str
    n: int
    n_cost_known: int
    e2e_p50_ms: float | str
    e2e_p95_ms: float | str
    stage_p50_ms: dict[str, float | str]
    stage_p95_ms: dict[str, float | str]
    mean_input_tokens: float | str
    mean_output_tokens: float | str
    mean_cost_nanos: float | None
    total_cost_nanos: int | None
    unknown_cost_count: int
    last_published_at: datetime | None


def to_json_dict(obj: Any) -> Any:
    """Convert projection dataclasses into JSON-safe dicts with UTC ISO timestamps."""
    if hasattr(obj, "__dataclass_fields__"):
        return {k: to_json_dict(v) for k, v in asdict(obj).items()}
    if isinstance(obj, datetime):
        return _iso(obj)
    if isinstance(obj, (list, tuple)):
        return [to_json_dict(item) for item in obj]
    if isinstance(obj, dict):
        return {k: to_json_dict(v) for k, v in obj.items()}
    return obj


def list_incidents(
    store: Store,
    *,
    namespace: str | None = None,
    state: str | None = None,
    limit: int = 200,
) -> list[IncidentRow]:
    """List incidents newest first with routing and telemetry summary columns only."""
    bounded = max(1, min(limit, 1000))
    stmt = (
        select(
            incidents.c.incident_id,
            incidents.c.namespace,
            incidents.c.repo,
            incidents.c.run_attempt,
            incidents.c.state,
            incidents.c.reason,
            routes.c.category,
            routes.c.confidence,
            telemetry.c.e2e_ms,
            telemetry.c.cost_nanos,
            incidents.c.received_at,
            incidents.c.updated_at,
            incidents.c.labels,
        )
        .select_from(
            incidents
            .outerjoin(routes, incidents.c.incident_id == routes.c.incident_id)
            .outerjoin(telemetry, incidents.c.incident_id == telemetry.c.incident_id)
        )
        .order_by(incidents.c.received_at.desc(), incidents.c.incident_id.desc())
        .limit(bounded)
    )
    if namespace is not None:
        stmt = stmt.where(incidents.c.namespace == namespace)
    if state is not None:
        stmt = stmt.where(incidents.c.state == state)

    with store.engine.connect() as conn:
        rows = conn.execute(stmt).all()
    return [
        IncidentRow(
            incident_id=row.incident_id,
            namespace=row.namespace,
            repo=row.repo,
            run_attempt=row.run_attempt,
            state=row.state,
            reason=row.reason,
            category=row.category,
            confidence=row.confidence,
            e2e_ms=row.e2e_ms,
            cost_nanos=row.cost_nanos,
            received_at=_utc(row.received_at),
            updated_at=_utc(row.updated_at),
            labels=row.labels,
        )
        for row in rows
    ]


def incident_detail(store: Store, incident_id: str) -> IncidentDetail | None:
    """Return full safe detail for one incident, or None if not found."""
    with store.engine.connect() as conn:
        inc = conn.execute(
            select(incidents).where(incidents.c.incident_id == incident_id)
        ).first()
        if inc is None:
            return None

        r = conn.execute(
            select(routes).where(routes.c.incident_id == incident_id)
        ).first()
        trans_rows = conn.execute(
            select(
                transitions.c.seq,
                transitions.c.from_state,
                transitions.c.to_state,
                transitions.c.reason,
                transitions.c.at,
            )
            .where(transitions.c.incident_id == incident_id)
            .order_by(transitions.c.seq.asc())
        ).all()
        val = conn.execute(
            select(validations).where(validations.c.incident_id == incident_id)
        ).first()
        chk_rows = conn.execute(
            select(
                checks.c.ordinal,
                checks.c.code,
                checks.c.result,
                checks.c.summary,
            )
            .where(checks.c.incident_id == incident_id)
            .order_by(checks.c.ordinal.asc())
        ).all()
        tel = conn.execute(
            select(telemetry).where(telemetry.c.incident_id == incident_id)
        ).first()

    route_obj = (
        RouteRow(
            mode=r.mode,
            category=r.category,
            confidence=r.confidence,
            threshold=r.threshold,
            model_version=r.model_version,
            eligible=bool(r.eligible),
            reason=r.reason,
            evidence_ids=tuple(r.evidence_ids or ()),
        )
        if r is not None
        else None
    )
    check_objs = tuple(
        CheckRow(ordinal=c.ordinal, code=c.code, result=c.result, summary=c.summary)
        for c in chk_rows
    )
    val_obj = (
        ValidationRow(
            reason=val.reason,
            policy_version=val.policy_version,
            candidate_digest=val.candidate_digest,
            safe_diff=val.safe_diff if val.reason == "preview_only" else None,
            added=val.added,
            removed=val.removed,
            hunks=val.hunks,
            ci=val.ci,
            checks=check_objs,
        )
        if val is not None
        else None
    )
    tel_obj = (
        TelemetryRow(
            e2e_ms=tel.e2e_ms,
            stage_ms=dict(tel.stage_ms or {}),
            requests=tel.requests,
            input_tokens=tel.input_tokens,
            output_tokens=tel.output_tokens,
            cost_nanos=tel.cost_nanos,
            rates_as_of=tel.rates_as_of,
            published_at=_utc(tel.published_at),
        )
        if tel is not None
        else None
    )
    return IncidentDetail(
        incident_id=inc.incident_id,
        namespace=inc.namespace,
        repository_id=inc.repository_id,
        workflow_run_id=inc.workflow_run_id,
        run_attempt=inc.run_attempt,
        repo=inc.repo,
        head_sha=inc.head_sha,
        head_sha_short=inc.head_sha[:12],
        failing_path=inc.failing_path,
        state=inc.state,
        reason=inc.reason,
        next_action=inc.next_action,
        s3_key=inc.s3_key,
        archive_sha256=inc.archive_sha256,
        cleaner_version=inc.cleaner_version,
        raw_chars=inc.raw_chars,
        clean_chars=inc.clean_chars,
        received_at=_utc(inc.received_at),
        updated_at=_utc(inc.updated_at),
        finished_at=_utc(inc.finished_at),
        labels=inc.labels,
        route=route_obj,
        transitions=tuple(
            TransitionRow(
                seq=t.seq,
                from_state=t.from_state,
                to_state=t.to_state,
                reason=t.reason,
                at=_utc(t.at),
            )
            for t in trans_rows
        ),
        validation=val_obj,
        telemetry=tel_obj,
    )


def events_after(
    store: Store,
    incident_id: str,
    after: int = 0,
    limit: int = 500,
) -> list[EventRow]:
    """Return ordered events strictly after sequence cursor ``after`` (exclusive)."""
    bounded = max(1, min(limit, 500))
    stmt = (
        select(
            events.c.seq,
            events.c.session_id,
            events.c.kind,
            events.c.tool,
            events.c.summary,
            events.c.evidence_ids,
            events.c.duration_ms,
            events.c.usage_ordinal,
            events.c.input_tokens,
            events.c.output_tokens,
            events.c.server_time,
        )
        .where(events.c.incident_id == incident_id, events.c.seq > after)
        .order_by(events.c.seq.asc())
        .limit(bounded)
    )
    with store.engine.connect() as conn:
        rows = conn.execute(stmt).all()
    return [
        EventRow(
            seq=row.seq,
            session_id=row.session_id,
            kind=row.kind,
            tool=row.tool,
            summary=row.summary,
            evidence_ids=tuple(row.evidence_ids or ()),
            duration_ms=row.duration_ms,
            usage_ordinal=row.usage_ordinal,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            server_time=_utc(row.server_time),
        )
        for row in rows
    ]


def triage_queue(store: Store, *, limit: int = 200) -> list[TriageItem]:
    """List incidents awaiting human review, newest first, with first failed check."""
    bounded = max(1, min(limit, 1000))
    with store.engine.connect() as conn:
        inc_rows = conn.execute(
            select(
                incidents.c.incident_id,
                incidents.c.namespace,
                incidents.c.repo,
                incidents.c.run_attempt,
                incidents.c.reason,
                incidents.c.next_action,
                incidents.c.updated_at,
                incidents.c.labels,
                routes.c.evidence_ids,
            )
            .select_from(
                incidents.outerjoin(routes, incidents.c.incident_id == routes.c.incident_id)
            )
            .where(incidents.c.state == "needs_review")
            .order_by(incidents.c.updated_at.desc(), incidents.c.incident_id.desc())
            .limit(bounded)
        ).all()

        if not inc_rows:
            return []

        ids = [row.incident_id for row in inc_rows]
        failed_checks = conn.execute(
            select(
                checks.c.incident_id,
                checks.c.ordinal,
                checks.c.code,
                checks.c.summary,
            )
            .where(checks.c.incident_id.in_(ids), checks.c.result == "fail")
            .order_by(checks.c.incident_id, checks.c.ordinal.asc())
        ).all()

    first_fail: dict[str, str] = {}
    for chk in failed_checks:
        first_fail.setdefault(chk.incident_id, f"{chk.code} fail · {chk.summary}")

    return [
        TriageItem(
            incident_id=row.incident_id,
            namespace=row.namespace,
            repo=row.repo,
            run_attempt=row.run_attempt,
            reason=row.reason,
            first_failed_check=first_fail.get(row.incident_id),
            evidence_ids=tuple(row.evidence_ids or ()),
            next_action=row.next_action,
            updated_at=_utc(row.updated_at),
            labels=row.labels,
        )
        for row in inc_rows
    ]


def telemetry_summary(store: Store, *, namespace: str = "live") -> TelemetrySummary:
    """Aggregate latency percentiles, tokens, and known/unknown costs per namespace."""
    from .telemetry import percentile

    with store.engine.connect() as conn:
        rows = conn.execute(
            select(
                telemetry.c.e2e_ms,
                telemetry.c.stage_ms,
                telemetry.c.input_tokens,
                telemetry.c.output_tokens,
                telemetry.c.cost_nanos,
                telemetry.c.published_at,
            )
            .select_from(
                incidents.join(telemetry, incidents.c.incident_id == telemetry.c.incident_id)
            )
            .where(incidents.c.namespace == namespace)
        ).all()

    n = len(rows)
    if n == 0:
        return TelemetrySummary(
            namespace=namespace,
            n=0,
            n_cost_known=0,
            e2e_p50_ms="N/A",
            e2e_p95_ms="N/A",
            stage_p50_ms={},
            stage_p95_ms={},
            mean_input_tokens="N/A",
            mean_output_tokens="N/A",
            mean_cost_nanos=None,
            total_cost_nanos=None,
            unknown_cost_count=0,
            last_published_at=None,
        )

    e2e_vals = [r.e2e_ms for r in rows if r.e2e_ms is not None]
    e2e_p50 = percentile(e2e_vals, 0.50)
    e2e_p95 = percentile(e2e_vals, 0.95)

    stage_buckets: dict[str, list[int]] = {}
    for r in rows:
        for stage, ms in (r.stage_ms or {}).items():
            stage_buckets.setdefault(stage, []).append(int(ms))
    stage_p50 = {s: percentile(vals, 0.50) or "N/A" for s, vals in stage_buckets.items()}
    stage_p95 = {s: percentile(vals, 0.95) or "N/A" for s, vals in stage_buckets.items()}

    in_vals = [r.input_tokens for r in rows if r.input_tokens is not None]
    out_vals = [r.output_tokens for r in rows if r.output_tokens is not None]
    costs = [r.cost_nanos for r in rows if r.cost_nanos is not None]
    pub_times = [_utc(r.published_at) for r in rows if r.published_at is not None]

    return TelemetrySummary(
        namespace=namespace,
        n=n,
        n_cost_known=len(costs),
        e2e_p50_ms=e2e_p50 if e2e_p50 is not None else "N/A",
        e2e_p95_ms=e2e_p95 if e2e_p95 is not None else "N/A",
        stage_p50_ms=stage_p50,
        stage_p95_ms=stage_p95,
        mean_input_tokens=round(sum(in_vals) / len(in_vals), 1) if in_vals else "N/A",
        mean_output_tokens=round(sum(out_vals) / len(out_vals), 1) if out_vals else "N/A",
        mean_cost_nanos=(sum(costs) / len(costs)) if costs else None,
        total_cost_nanos=sum(costs) if costs else None,
        unknown_cost_count=n - len(costs),
        last_published_at=max(pub_times) if pub_times else None,
    )
