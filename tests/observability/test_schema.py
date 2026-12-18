"""Schema idempotency, version tracking, index checks, and R3 safety scans."""

from sqlalchemy import Engine, inspect, select

from deploybrain.observability.schema import SCHEMA_VERSION, create_schema, metadata, schema_meta

FORBIDDEN_COLUMNS = frozenset({
    "prompt",
    "thought",
    "content",
    "new_content",
    "tool_input",
    "tool_output",
    "observation",
    "file_content",
})


def test_create_schema_is_idempotent_and_records_version(engine: Engine) -> None:
    create_schema(engine)
    create_schema(engine)

    with engine.connect() as conn:
        rows = conn.execute(select(schema_meta.c.version)).scalars().all()
    assert rows == [SCHEMA_VERSION]

    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    assert {
        "schema_meta",
        "deliveries",
        "incidents",
        "transitions",
        "routes",
        "events",
        "validations",
        "checks",
        "telemetry",
    }.issubset(table_names)


def test_no_forbidden_columns_in_schema(engine: Engine) -> None:
    inspector = inspect(engine)
    for table_name, table in metadata.tables.items():
        cols = {col.name.lower() for col in table.columns}
        leaked = cols & FORBIDDEN_COLUMNS
        assert not leaked, f"forbidden column(s) {leaked} found in {table_name}"
        db_cols = {col["name"].lower() for col in inspector.get_columns(table_name)}
        assert not (db_cols & FORBIDDEN_COLUMNS), f"forbidden db col in {table_name}"


def test_required_indexes_exist(engine: Engine) -> None:
    inspector = inspect(engine)
    event_indexes = {idx["name"] for idx in inspector.get_indexes("events")}
    inc_indexes = {idx["name"] for idx in inspector.get_indexes("incidents")}
    assert "ix_events_incident_seq" in event_indexes
    assert "ix_incidents_state_updated" in inc_indexes
    assert "ix_incidents_namespace_received" in inc_indexes
