"""Escaped Streamlit renderers for Track D. Never allows raw HTML."""

import os
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pandas as pd
import streamlit as st

from deploybrain.observability.projections import CheckRow, EventRow
from deploybrain.observability.schema import create_schema
from deploybrain.observability.store import DEFAULT_DATABASE_URL, Store

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
MAX_TRACE_EVENTS = 500
EMPTY_STATE = "No incidents yet. Run a replay from the Replay page."

# Categorical slots 1-3, stepped for the dark surface and validated against it
# for lightness, chroma, CVD separation and contrast. Assign in this order and
# never cycle: a fourth series folds into "other" instead.
SERIES_1 = "#338ced"  # blue
SERIES_2 = "#e76624"  # orange
SERIES_3 = "#00a888"  # aqua

# Reserved for state, never for a series.
STATUS_GOOD = "#0aac23"
STATUS_WARNING = "#fbb315"
STATUS_CRITICAL = "#dc3c3d"


@st.cache_resource
def _cached_store(database_url: str) -> Store:
    store = Store.from_env(database_url)
    create_schema(store.engine)
    return store


def get_store() -> Store:
    """Return the cached Store keyed by DATABASE_URL."""
    url = os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL
    return _cached_store(url)


def _ledger_kind() -> str:
    """Name the backend without ever revealing the URL, which carries a password."""
    url = os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL
    scheme = url.split("://", 1)[0].split("+", 1)[0]
    return {"sqlite": "SQLite (file)", "postgresql": "PostgreSQL"}.get(scheme, scheme or "unknown")


def sidebar_status() -> None:
    """What this instance is actually wired to, so a demo can be narrated honestly.

    Reads configuration only. Never prints a connection string, token or secret.
    """
    with st.sidebar:
        st.subheader("Environment")
        st.text(f"Ledger: {_ledger_kind()}")
        region = os.environ.get("AWS_REGION", "us-east-1")
        st.text(f"Region: {region}")
        st.text(
            "CloudWatch: " + ("publishing" if os.environ.get("CLOUDWATCH_ENABLED") == "1" else "off")
        )
        st.text(
            "Live model: "
            + ("configured" if os.environ.get("BEDROCK_MODEL_ID", "").strip() else "not configured")
        )
        st.text(
            "Pilot repository: "
            + ("configured" if os.environ.get("PILOT_REPO", "").strip() else "not configured")
        )
        st.caption(
            "Rows tagged replay ran on sealed scripted input with a simulated clock. "
            "Anything not tagged came from a signed delivery."
        )


def format_ist(dt: datetime | None) -> str:
    if dt is None:
        return "N/A"
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return aware.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")


def format_utc(dt: datetime | None) -> str:
    if dt is None:
        return "N/A"
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return aware.strftime("%Y-%m-%d %H:%M:%S UTC")


def format_ms(ms: int | float | None) -> str:
    if ms is None:
        return "N/A"
    return f"{ms:.0f} ms" if isinstance(ms, float) else f"{ms} ms"


def format_cost(cost_nanos: int | None) -> str:
    if cost_nanos is None:
        return "unknown"
    return f"${cost_nanos / 1_000_000_000:.6f}"


def badge_list(
    labels: dict[str, Any] | None,
    *,
    namespace: str = "live",
    ci: str = "unknown",
) -> list[str]:
    tags: list[str] = []
    if namespace == "replay":
        tags.append("REPLAY")
    if labels:
        if labels.get("scripted"):
            tags.append("scripted")
        if labels.get("simulated_clock"):
            tags.append("simulated clock")
        if labels.get("recorded_input_preview"):
            tags.append("recorded_input_preview")
    tags.append(f"CI {ci}")
    return tags


def badges(
    labels: dict[str, Any] | None,
    *,
    namespace: str = "live",
    ci: str = "unknown",
) -> None:
    """Render honesty badges as plain escaped text."""
    st.text("  |  ".join(badge_list(labels, namespace=namespace, ci=ci)))


def state_chip(state: str, reason: str | None = None) -> None:
    """Render state with static status styling and untrusted reason as plain text."""
    static_labels = {
        "preview_ready": "STATE: preview_ready",
        "draft_opened": "STATE: draft_opened",
        "needs_review": "STATE: needs_review",
    }
    label = static_labels.get(state, "STATE: in_progress")
    if state in ("preview_ready", "draft_opened"):
        st.success(label)
    elif state == "needs_review":
        st.warning(label)
    else:
        st.info(label)
    if state not in static_labels:
        st.text(f"Stage: {state}")
    if reason:
        st.text(f"Reason: {reason}")


def checks_table(checks: tuple[CheckRow, ...]) -> None:
    """Render V1–V9 check rows as a dataframe and emphasize the first failure."""
    if not checks:
        st.text("No validation checks recorded.")
        return

    first_fail = next((c for c in checks if c.result == "fail"), None)
    if first_fail is not None:
        st.error("First failed check")
        st.text(f"{first_fail.code} fail · {first_fail.summary}")

    df = pd.DataFrame(
        [
            {
                "Code": c.code,
                "Result": c.result.upper(),
                "Summary": c.summary,
            }
            for c in checks
        ]
    )
    st.dataframe(df, hide_index=True, width="stretch")


def trace_rows(events: list[EventRow]) -> None:
    """Render ordered trace events safely inside a dataframe."""
    if not events:
        st.text("No trace events yet.")
        return
    rows = []
    for ev in events:
        if ev.input_tokens is None and ev.output_tokens is None:
            tokens = "N/A"
        else:
            tin = ev.input_tokens if ev.input_tokens is not None else "unknown"
            tout = ev.output_tokens if ev.output_tokens is not None else "unknown"
            tokens = f"{tin} in / {tout} out"
        rows.append(
            {
                "Seq": ev.seq,
                "Time (IST)": format_ist(ev.server_time),
                "Time (UTC)": format_utc(ev.server_time),
                "Kind": ev.kind,
                "Tool": ev.tool or "—",
                "Summary": ev.summary,
                "Evidence": ", ".join(ev.evidence_ids) if ev.evidence_ids else "—",
                "Duration": format_ms(ev.duration_ms),
                "Tokens": tokens,
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def cutoff_countdown(received_at: datetime, cutoff_hour_ist: int = 17, cutoff_minute_ist: int = 45) -> str:
    """Show the 17:45 IST pilot review cutoff relative to incident receipt time."""
    ist_recv = received_at.astimezone(IST) if received_at.tzinfo else received_at.replace(tzinfo=UTC).astimezone(IST)
    cutoff = ist_recv.replace(hour=cutoff_hour_ist, minute=cutoff_minute_ist, second=0, microsecond=0)
    delta_min = int((cutoff - ist_recv).total_seconds() // 60)
    if delta_min > 0:
        return f"Cutoff {cutoff_hour_ist:02d}:{cutoff_minute_ist:02d} IST ({delta_min} min left at receipt)"
    if delta_min == 0:
        return f"Cutoff {cutoff_hour_ist:02d}:{cutoff_minute_ist:02d} IST (at cutoff)"
    return f"Cutoff {cutoff_hour_ist:02d}:{cutoff_minute_ist:02d} IST ({abs(delta_min)} min past cutoff)"
