"""Incident detail page: outcome first, live agent trace, V1-V9 checks, safe diff."""

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

_DASH_DIR = str(Path(__file__).resolve().parents[1])
if _DASH_DIR not in sys.path:
    sys.path.insert(0, _DASH_DIR)

from components import (  # noqa: E402
    EMPTY_STATE,
    MAX_TRACE_EVENTS,
    badges,
    checks_table,
    cutoff_countdown,
    format_ist,
    format_utc,
    get_store,
    sidebar_status,
    state_chip,
    trace_rows,
)
from deploybrain.observability.projections import (  # noqa: E402
    events_after,
    incident_detail,
    list_incidents,
)

st.set_page_config(page_title="Incident detail · DeployBrain", layout="wide")
sidebar_status()
st.title("Incident detail")

store = get_store()
all_rows = list_incidents(store, limit=500)
if not all_rows:
    st.info(EMPTY_STATE)
    st.stop()

ids = [r.incident_id for r in all_rows]
requested = st.query_params.get("id")
default_idx = ids.index(requested) if requested in ids else 0
selected_id = st.selectbox("Select incident", ids, index=default_idx)

detail = incident_detail(store, selected_id)
if detail is None:
    st.warning("Incident not found.")
    st.stop()

ci_status = detail.validation.ci if detail.validation is not None else "unknown"
state_chip(detail.state, detail.reason)
badges(detail.labels, namespace=detail.namespace, ci=ci_status)

# Where the incident got to. Stage names are the lifecycle's own vocabulary,
# never anything a log or a model supplied.
LIFECYCLE = ("queued", "collecting", "routing", "investigating", "validating")
TERMINAL = ("preview_ready", "draft_opened", "needs_review")
reached = {t.to_state for t in detail.transitions}
stages_done = sum(1 for stage in LIFECYCLE if stage in reached)
if detail.state in TERMINAL:
    st.progress(1.0, text=f"Stopped at {detail.state} after {stages_done} of 5 stages")
else:
    st.progress(stages_done / len(LIFECYCLE), text=f"In progress at {detail.state}")

# Header metadata (all untrusted strings rendered with st.text)
h1, h2 = st.columns(2)
with h1:
    st.subheader("Incident")
    st.text(f"ID: {detail.incident_id}")
    st.text(f"Repo: {detail.repo} (attempt {detail.run_attempt})")
    st.text(f"Commit: {detail.head_sha_short}")
    st.text(f"Failing path hint: {detail.failing_path or 'None'}")
    st.text(f"Received: {format_ist(detail.received_at)} ({format_utc(detail.received_at)})")
    st.text(cutoff_countdown(detail.received_at))
with h2:
    st.subheader("Route")
    if detail.route is None:
        st.text("No route recorded.")
    else:
        conf_str = f"{detail.route.confidence:.3f}" if detail.route.confidence is not None else "N/A"
        thr_str = f"{detail.route.threshold:.2f}" if detail.route.threshold is not None else "N/A"
        st.text(f"Mode: {detail.route.mode}  |  Model: {detail.route.model_version or 'N/A'}")
        st.text(f"Category: {detail.route.category}  |  Eligible: {detail.route.eligible}")
        st.text(f"Confidence: {conf_str} vs threshold {thr_str}")
        if detail.route.reason:
            st.text(f"Route reason: {detail.route.reason}")
        if detail.route.evidence_ids:
            st.text(f"Evidence: {', '.join(detail.route.evidence_ids)}")

if detail.next_action:
    st.subheader("Next action")
    st.text(detail.next_action)

st.subheader("Live agent trace")
trace_key = f"trace_{detail.incident_id}"
cursor_key = f"cursor_{detail.incident_id}"
if trace_key not in st.session_state:
    st.session_state[trace_key] = []
    st.session_state[cursor_key] = 0


@st.fragment(run_every=1)
def _live_trace(inc_id: str) -> None:
    last_seq = st.session_state.get(cursor_key, 0)
    new_events = events_after(store, inc_id, after=last_seq, limit=MAX_TRACE_EVENTS)
    buf = st.session_state.get(trace_key, [])
    if new_events:
        buf.extend(new_events)
        if len(buf) > MAX_TRACE_EVENTS:
            buf = buf[-MAX_TRACE_EVENTS:]
        st.session_state[trace_key] = buf
        st.session_state[cursor_key] = buf[-1].seq
    trace_rows(buf)
    st.text(f"Events loaded: {len(buf)} (cap {MAX_TRACE_EVENTS}, cursor={st.session_state.get(cursor_key, 0)})")


_live_trace(detail.incident_id)

st.subheader("Validation checks (V1-V9)")
if detail.validation is None:
    st.text("No validation recorded for this incident.")
else:
    st.text(f"Policy: {detail.validation.policy_version}  |  Reason: {detail.validation.reason}")
    checks_table(detail.validation.checks)
    st.subheader("Safe diff")
    if detail.validation.reason == "preview_only" and detail.validation.safe_diff:
        st.code(detail.validation.safe_diff, language="diff")
    else:
        st.text("Diff withheld (not a preview).")

st.subheader("Lifecycle timeline")
if not detail.transitions:
    st.text("No transitions recorded.")
else:
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Seq": t.seq,
                    "From": t.from_state or "—",
                    "To": t.to_state,
                    "Reason": t.reason or "—",
                    "At (IST)": format_ist(t.at),
                }
                for t in detail.transitions
            ]
        ),
        hide_index=True,
        width="stretch",
    )
