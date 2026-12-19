"""Streamlit AppTest checks for all Track D dashboard pages."""

import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from deploybrain.agent.ports import Usage
from deploybrain.contracts import AttemptKey
from deploybrain.observability.events import LedgerEvents
from deploybrain.observability.schema import create_schema
from deploybrain.observability.seed import seed_demo
from deploybrain.observability.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]
DASH = REPO_ROOT / "dashboard"

ALL_PAGES = [
    DASH / "app.py",
    DASH / "pages" / "1_Incidents.py",
    DASH / "pages" / "2_Incident_detail.py",
    DASH / "pages" / "3_Triage.py",
    DASH / "pages" / "4_Telemetry.py",
    DASH / "pages" / "5_Replay.py",
]


def _make_db(tmp_path: Path, *, seed: bool) -> str:
    db_path = tmp_path / ("seeded.db" if seed else "empty.db")
    url = f"sqlite+pysqlite:///{db_path}"
    store = Store.from_env(url)
    create_schema(store.engine)
    if seed:
        seed_demo(store)
    store.engine.dispose()
    return url


def _run_page(page: Path, url: str, monkeypatch: pytest.MonkeyPatch, *, query_id: str | None = None) -> AppTest:
    monkeypatch.setenv("DATABASE_URL", url)
    at = AppTest.from_file(str(page), default_timeout=15)
    if query_id is not None:
        at.query_params["id"] = query_id
    at.run()
    assert not at.exception, f"{page.name} raised: {at.exception}"
    return at


def test_all_pages_render_on_empty_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = _make_db(tmp_path, seed=False)
    for page in ALL_PAGES:
        at = _run_page(page, url, monkeypatch)
        if page.name in ("app.py", "1_Incidents.py", "2_Incident_detail.py"):
            assert any("No incidents yet" in el.value for el in at.info)


def test_all_pages_render_on_seeded_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = _make_db(tmp_path, seed=True)
    for page in ALL_PAGES:
        _run_page(page, url, monkeypatch)


def test_incidents_page_shows_four_seeded_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = _make_db(tmp_path, seed=True)
    at = _run_page(DASH / "pages" / "1_Incidents.py", url, monkeypatch)
    df = at.dataframe[0].value
    assert len(df) == 4
    states = dict(zip(df["Incident ID"], df["State"]))
    assert states == {
        "replay-pilot-preview": "preview_ready",
        "replay-unread-target": "needs_review",
        "replay-low-confidence": "needs_review",
        "replay-review-closed": "needs_review",
    }
    assert all("REPLAY" in badge for badge in df["Badges"])


def test_detail_page_preview_and_unread_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = _make_db(tmp_path, seed=True)

    # Grounded preview shows 9 checks and safe diff
    at_ok = _run_page(DASH / "pages" / "2_Incident_detail.py", url, monkeypatch, query_id="replay-pilot-preview")
    checks_df = at_ok.dataframe[1].value
    assert len(checks_df) == 9
    assert list(checks_df["Result"]) == ["PASS"] * 9
    assert len(at_ok.code) == 1
    assert "return requested <= available" in at_ok.code[0].value
    texts_ok = "\n".join(t.value for t in at_ok.text)
    assert "REPLAY" in texts_ok
    assert "CI unknown" in texts_ok

    # Unread target shows V3 fail, V4-V9 skipped, and hides diff
    at_ref = _run_page(DASH / "pages" / "2_Incident_detail.py", url, monkeypatch, query_id="replay-unread-target")
    ref_checks = at_ref.dataframe[1].value
    assert len(ref_checks) == 9
    results = dict(zip(ref_checks["Code"], ref_checks["Result"]))
    assert results["V3"] == "FAIL"
    assert all(results[f"V{i}"] == "SKIPPED" for i in range(4, 10))
    assert len(at_ref.code) == 0
    assert any("Diff withheld" in t.value for t in at_ref.text)


def test_triage_page_shows_three_needs_review_items(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = _make_db(tmp_path, seed=True)
    at = _run_page(DASH / "pages" / "3_Triage.py", url, monkeypatch)
    df = at.dataframe[0].value
    assert len(df) == 3
    assert set(df["Reason"]) == {"policy_rejected", "low_confidence", "review_closed"}


def test_live_trace_picks_up_new_event_on_rerun(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = _make_db(tmp_path, seed=True)
    at = _run_page(DASH / "pages" / "2_Incident_detail.py", url, monkeypatch, query_id="replay-pilot-preview")
    before_len = len(at.dataframe[0].value)

    store = Store.from_env(url)
    LedgerEvents(store).emit_step(
        "replay-pilot-preview",
        "sess-live",
        "tool_observed",
        "read_diff",
        "Live follow-up event",
        ("E1",),
        42,
        Usage(4, 10, 5),
    )
    store.engine.dispose()

    at.run()
    assert not at.exception
    after_df = at.dataframe[0].value
    assert len(after_df) == before_len + 1
    assert "Live follow-up event" in list(after_df["Summary"])


@pytest.mark.perf
def test_b5_incidents_page_render_500_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "b5.db"
    url = f"sqlite+pysqlite:///{db_path}"
    store = Store.from_env(url)
    create_schema(store.engine)
    for idx in range(500):
        store.open_incident(
            AttemptKey("100", str(1000 + idx), 1),
            repo="org/demo",
            head_sha="a" * 40,
            namespace="replay",
        )
    store.engine.dispose()

    monkeypatch.setenv("DATABASE_URL", url)
    # Warm import cache once before measuring render budget.
    at = AppTest.from_file(str(DASH / "pages" / "1_Incidents.py"), default_timeout=15)
    t0 = time.perf_counter()
    at.run()
    elapsed_s = time.perf_counter() - t0
    assert not at.exception
    assert len(at.dataframe[0].value) == 500
    print(f"\nB5 (AppTest Incidents, 500 rows): {elapsed_s:.3f}s (<=1.500s)")
    assert elapsed_s <= 1.5, f"B5 render {elapsed_s:.3f}s exceeded 1.5s"
