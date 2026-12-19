"""No live SDK or AWS credentials. Exercise ledger interlocks across connections."""

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from deploybrain.bedrock import budget, runner
from deploybrain.bedrock.__main__ import main
from deploybrain.bedrock.nova import HOLDS
from deploybrain.ingestion.ports_impl import SystemClock
from deploybrain.offline.fixtures import Clock

NOW = datetime(2026, 12, 19, 9, tzinfo=UTC)
RUN = "DEPLOYBRAIN_BEDROCK_RUN_NANOS"
DAY = "DEPLOYBRAIN_BEDROCK_DAY_NANOS"


@pytest.fixture
def ledger(monkeypatch, tmp_path):
    path = tmp_path / "test.db"
    monkeypatch.setenv(RUN, "3000000")
    monkeypatch.setenv(DAY, "5000000")
    monkeypatch.setenv("AWS_PROFILE", "test")
    monkeypatch.setattr(runner, "ledger_path", lambda: path)
    monkeypatch.setattr(runner, "SystemClock", lambda: Clock(NOW))
    monkeypatch.setattr(runner, "bounded", lambda *args: pytest.fail("unauthorized worker"))
    return path


@pytest.mark.parametrize("action", ["qualify", "investigate"])
def test_explicit_authorization_required(ledger, action, capsys):
    assert main([action]) == 1
    assert "authorization_required" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main([action, "--authorize"])
    assert not ledger.exists()


@pytest.mark.parametrize("name", [RUN, DAY])
@pytest.mark.parametrize("value", [None, "", "0", "-1", "1e9", " 3000000", "1501439", "9" * 19])
def test_invalid_or_insufficient_limit(ledger, monkeypatch, name, value):
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(budget.Blocked):
        runner.run("qualify", True)
    assert not ledger.exists()


def test_first_investigation_blocked(ledger, capsys):
    assert main(["investigate", "--authorize-live"]) == 1
    assert "qualification_required" in capsys.readouterr().out


def test_qualified_same_profile_and_day_only(ledger, monkeypatch):
    key = budget.reserve(ledger, "qualify", NOW)
    report = {"state": "qualified", "estimated_nanos": 900}
    budget.settle(ledger, key, "qualify", report)
    with pytest.raises(budget.Blocked):
        budget.settle(ledger, key, "qualify", report)
    with pytest.raises(budget.Blocked, match="qualification_required"):
        budget.reserve(ledger, "investigate", NOW + timedelta(days=1))
    with monkeypatch.context() as m:
        m.setenv("AWS_PROFILE", "different")
        with pytest.raises(budget.Blocked, match="qualification_required"):
            budget.reserve(ledger, "investigate", NOW)
    key = budget.reserve(ledger, "investigate", NOW)
    budget.settle(ledger, key, "investigate", runner.unknown("deadline"))
    retry = budget.reserve(ledger, "qualify", NOW)
    budget.settle(ledger, retry, "qualify", {"state": "needs_review", "estimated_nanos": 100})
    with pytest.raises(budget.Blocked, match="qualification_required"):
        budget.reserve(ledger, "investigate", NOW)


def test_hold_precedes_worker_and_unknown_debit_survives_restart(ledger, monkeypatch, capsys):
    def crash(*args):
        with closing(sqlite3.connect(ledger)) as db:
            assert db.execute("SELECT state, debit FROM runs").fetchone() == ("pending", HOLDS["qualify"])
        raise RuntimeError("canary")

    monkeypatch.setattr(runner, "bounded", crash)
    monkeypatch.setenv(DAY, str(2 * HOLDS["qualify"] - 1))
    assert main(["qualify", "--authorize-live"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["reason"] == "worker_unavailable"
    assert report["debit_nanos"] == HOLDS["qualify"] and report["estimated_nanos"] is None
    assert "canary" not in repr(report)
    with pytest.raises(budget.Blocked, match="budget_exhausted"):
        budget.reserve(ledger, "qualify", NOW)


def test_single_concurrent_owner_and_unsettled_crash_locks_day(ledger):
    def race(_):
        try:
            return budget.reserve(ledger, "qualify", NOW)
        except budget.Blocked as exc:
            assert str(exc) == "day_locked"
            return None
    with ThreadPoolExecutor(4) as pool:
        assert sum(bool(key) for key in pool.map(race, range(4))) == 1
    with pytest.raises(budget.Blocked, match="day_locked"):
        budget.reserve(ledger, "qualify", NOW)
    assert budget.reserve(ledger, "qualify", NOW + timedelta(days=1))


def test_bound_overrun_locks_further_calls(ledger):
    key = budget.reserve(ledger, "qualify", NOW)
    report = {"state": "needs_review", "estimated_nanos": 720300,
              "measurements": [{"usage": {"input_tokens": 12001, "output_tokens": 1}}]}
    assert budget.settle(ledger, key, "qualify", report)["state"] == "overrun"
    with pytest.raises(budget.Blocked, match="day_locked"):
        budget.reserve(ledger, "qualify", NOW)


def test_no_crossover_to_another_database_or_day(ledger):
    with closing(sqlite3.connect(ledger)) as db:
        db.execute("PRAGMA application_id = 0x44424336")
    with pytest.raises(budget.Blocked, match="wrong_ledger"):
        budget.reserve(ledger, "qualify", NOW)
    with pytest.raises(budget.Blocked, match="utc_day_closing"):
        budget.reserve(ledger, "qualify", NOW.replace(hour=23, minute=59))


def _fake_worker(sender, action, deadline, pilot):
    if action == "hang":
        time.sleep(60)
    sender.send({"state": "offline", "pinned": pilot[2].allowed_path})


def test_watchdog_transfers_scoped_pilot_and_bounds_a_stalled_child(monkeypatch):
    monkeypatch.setattr(runner, "_worker", _fake_worker)
    clock = SystemClock()
    pilot = runner.prepare()
    result = runner.bounded("offline", clock, clock.monotonic() + 20, pilot)
    assert result == {"state": "offline", "pinned": pilot[2].allowed_path}
    start = clock.monotonic()
    result = runner.bounded("hang", clock, start + 0.3, None)
    assert result["reason"] == "deadline" and result["estimated_nanos"] is None
    assert clock.monotonic() - start < 10
