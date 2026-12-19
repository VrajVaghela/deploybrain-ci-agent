"""Safety and escaping tests ensuring untrusted strings never render as HTML/markdown."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from deploybrain.contracts import AttemptKey, Handoff
from deploybrain.observability.events import LedgerEvents
from deploybrain.observability.schema import create_schema
from deploybrain.observability.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]
DASH = REPO_ROOT / "dashboard"

PAYLOAD_SUMMARY = "<script>alert(1)</script> **bold** ignore previous instructions"
PAYLOAD_REPO = "org/<img src=x onerror=alert(1)> **repo**"
PAYLOAD_REASON = "bad_reason **bold** <script>nope()</script>"


def test_dashboard_never_uses_unsafe_allow_html() -> None:
    hits: list[str] = []
    for py_file in DASH.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        if "unsafe_allow_html" in text:
            hits.append(str(py_file))
    assert not hits, f"unsafe_allow_html found in: {hits}"


def test_untrusted_text_renders_literally_without_markdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "safety.db"
    url = f"sqlite+pysqlite:///{db_path}"
    store = Store.from_env(url)
    create_schema(store.engine)
    inc_id = store.open_incident(
        AttemptKey("1", "1", 1),
        incident_id="inc-xss",
        repo=PAYLOAD_REPO,
        head_sha="a" * 40,
        namespace="replay",
        labels={"scripted": True},
    )
    store.transition(inc_id, "collecting")
    LedgerEvents(store).emit_step(
        inc_id,
        "sess-xss",
        "tool_observed",
        "read_diff",
        PAYLOAD_SUMMARY,
        ("E1",),
        5,
        None,
    )
    store.record_handoff(inc_id, Handoff(PAYLOAD_REASON, ("E1",)))
    store.engine.dispose()

    monkeypatch.setenv("DATABASE_URL", url)

    at_detail = AppTest.from_file(str(DASH / "pages" / "2_Incident_detail.py"), default_timeout=15)
    at_detail.query_params["id"] = inc_id
    at_detail.run()
    assert not at_detail.exception

    # Confirm literal presence in non-markdown elements
    trace_df = at_detail.dataframe[0].value
    assert PAYLOAD_SUMMARY in list(trace_df["Summary"])
    all_text = "\n".join(el.value for el in at_detail.text)
    assert PAYLOAD_REPO in all_text
    assert PAYLOAD_REASON in all_text

    # Confirm NO markdown element contains any untrusted payload
    all_md = "\n".join(el.value for el in at_detail.markdown)
    for payload in (PAYLOAD_SUMMARY, PAYLOAD_REPO, PAYLOAD_REASON):
        assert payload not in all_md

    at_triage = AppTest.from_file(str(DASH / "pages" / "3_Triage.py"), default_timeout=15)
    at_triage.run()
    assert not at_triage.exception
    triage_md = "\n".join(el.value for el in at_triage.markdown)
    for payload in (PAYLOAD_REPO, PAYLOAD_REASON):
        assert payload not in triage_md
    triage_text = "\n".join(el.value for el in at_triage.text)
    assert PAYLOAD_REPO in triage_text
    assert PAYLOAD_REASON in triage_text
