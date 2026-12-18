"""Ledger Store tests (SQLite default + PostgreSQL marked variant)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select

from deploybrain.agent.ports import Usage
from deploybrain.contracts import AttemptKey, CleanedLog, Route
from deploybrain.observability.events import MemoryEvents
from deploybrain.observability.schema import incidents, routes, transitions
from deploybrain.observability.store import (
    DeliveryConflict,
    IllegalTransition,
    Store,
    UnknownIncident,
    _main,
)


def _sample_log(
    incident_id: str = "inc-1",
    run_attempt: int = 1,
    workflow_run_id: str = "200",
) -> CleanedLog:
    return CleanedLog(
        incident_id=incident_id,
        attempt=AttemptKey("100", workflow_run_id, run_attempt),
        repo="org/demo",
        head_sha="a" * 40,
        failing_path=None,
        text="tests/test_allocation.py:12: AssertionError: can_allocate(12, 12) returned False\n",
        evidence_ids=("E1",),
        cleaner_version="clean-v1",
    )


def _sample_route(incident_id: str = "inc-1") -> Route:
    return Route(
        incident_id=incident_id,
        mode="ml",
        category="test_failure",
        confidence=0.91,
        threshold=0.75,
        model_version="lgbm-tfidf-v1",
        evidence_ids=("E1",),
        eligible=True,
        reason=None,
    )


def _exercise_store(store: Store) -> None:
    assert store.claim_delivery("del-1", "sha-aaa") == "new"
    assert store.claim_delivery("del-1", "sha-aaa") == "duplicate"
    with pytest.raises(DeliveryConflict):
        store.claim_delivery("del-1", "sha-bbb")

    log1 = _sample_log("inc-1", run_attempt=1)
    first_id = store.open_incident(log1)
    assert first_id == "inc-1"
    # Idempotent per (namespace, AttemptKey)
    assert store.open_incident(_sample_log("inc-ignored", run_attempt=1)) == "inc-1"
    # Rerun creates a new incident
    rerun_id = store.open_incident(_sample_log("inc-2", run_attempt=2))
    assert rerun_id == "inc-2"
    # Replay namespace is isolated from live
    replay_id = store.open_incident(
        _sample_log("replay-inc-1", run_attempt=1),
        namespace="replay",
        labels={"scripted": True, "simulated_clock": True, "bundle_id": "pilot-preview"},
    )
    assert replay_id == "replay-inc-1"

    # Full legal path to preview_ready
    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    for step in ("collecting", "routing", "investigating", "validating"):
        store.transition(first_id, step, at=t0)
    store.record_archive(first_id, "logs/inc-1.txt", "deadbeef", 1200, 300)
    store.record_route(_sample_route(first_id))
    store.transition(first_id, "preview_ready", reason="preview_only", at=t0)

    # Full legal path to draft_opened
    for step in ("collecting", "routing", "investigating", "validating", "publishing", "draft_opened"):
        store.transition(rerun_id, step, at=t0)

    # Illegal transition raises and leaves state unchanged
    with pytest.raises(IllegalTransition):
        store.transition(first_id, "collecting")

    with store.engine.connect() as conn:
        row1 = conn.execute(select(incidents).where(incidents.c.incident_id == first_id)).one()
        assert row1.state == "preview_ready"
        assert row1.reason == "preview_only"
        assert row1.finished_at is not None
        assert "preview" in row1.next_action.lower()
        assert row1.s3_key == "logs/inc-1.txt"
        assert row1.archive_sha256 == "deadbeef"
        assert row1.raw_chars == 1200
        assert row1.clean_chars == 300

        route_row = conn.execute(select(routes).where(routes.c.incident_id == first_id)).one()
        assert route_row.category == "test_failure"
        assert route_row.confidence == pytest.approx(0.91)
        assert route_row.threshold == pytest.approx(0.75)
        assert route_row.model_version == "lgbm-tfidf-v1"
        assert route_row.eligible is True
        assert route_row.evidence_ids == ["E1"]

        trans_seqs = conn.execute(
            select(transitions.c.seq)
            .where(transitions.c.incident_id == first_id)
            .order_by(transitions.c.seq)
        ).scalars().all()
        assert trans_seqs == [1, 2, 3, 4, 5, 6]

    # needs_review path and next-action derivation
    store.transition(replay_id, "needs_review", reason="review_closed", at=t0)
    with store.engine.connect() as conn:
        r_row = conn.execute(select(incidents).where(incidents.c.incident_id == replay_id)).one()
        assert r_row.state == "needs_review"
        assert r_row.finished_at is not None
        assert "18:00" in r_row.next_action

    # Unknown incident raises
    with pytest.raises(UnknownIncident):
        store.transition("missing", "collecting")
    with pytest.raises(UnknownIncident):
        store.record_archive("missing", "logs/x.txt", "abc", 10, 5)
    with pytest.raises(UnknownIncident):
        store.record_route(_sample_route("missing"))


def test_store_lifecycle_sqlite(store: Store) -> None:
    _exercise_store(store)


def test_open_incident_from_attempt_key_and_validation(store: Store) -> None:
    key = AttemptKey("100", "300", 1)
    inc_id = store.open_incident(key, repo="org/demo", head_sha="b" * 40)
    assert inc_id == "live-100-300-1"

    with pytest.raises(ValueError):
        store.open_incident(AttemptKey("100", "301", 1))
    with pytest.raises(ValueError):
        store.open_incident(key, repo="org/demo", head_sha="b" * 40, namespace="bogus")


def test_memory_events_records_safe_fields() -> None:
    sink = MemoryEvents()
    usage = Usage(1, 120, 45)
    sink.emit_step("inc-1", "sess-1", "tool_observed", "read_diff", "Read ok.", ("E1", "E2"), 12, usage)
    assert len(sink.steps) == 1
    step = sink.steps[0]
    assert step.incident_id == "inc-1"
    assert step.tool == "read_diff"
    assert step.usage == usage
    assert step.evidence_ids == ("E1", "E2")


def test_store_cli_init(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "cli.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+pysqlite:///{db_file}")
    assert _main(["--init"]) == 0
    assert db_file.exists()


@pytest.mark.postgres
def test_store_lifecycle_postgres(pg_engine: Engine) -> None:
    _exercise_store(Store(pg_engine))
