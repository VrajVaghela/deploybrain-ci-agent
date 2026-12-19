"""Shared fixtures and custom markers for Track D observability tests."""

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.pool import StaticPool

from deploybrain.observability.schema import create_schema
from deploybrain.observability.store import Store


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "postgres: requires TEST_POSTGRES_URL")
    config.addinivalue_line("markers", "integration: requires LocalStack or external service")
    config.addinivalue_line("markers", "perf: performance budget checks")


def _enable_sqlite_fks(engine: Engine, *, wal: bool = False) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _connection_record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        if wal:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    _enable_sqlite_fks(eng)
    create_schema(eng)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture
def file_engine(tmp_path) -> Iterator[Engine]:
    db_path = tmp_path / "ledger.db"
    eng = create_engine(f"sqlite+pysqlite:///{db_path}", future=True)
    _enable_sqlite_fks(eng, wal=True)
    create_schema(eng)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture
def pg_engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not set")
    eng = create_engine(url, future=True)
    create_schema(eng)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture
def store(engine: Engine) -> Store:
    return Store(engine)
