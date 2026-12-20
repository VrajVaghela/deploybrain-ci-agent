"""Incidents overview page (newest first, filterable by namespace and state)."""

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

_DASH_DIR = str(Path(__file__).resolve().parents[1])
if _DASH_DIR not in sys.path:
    sys.path.insert(0, _DASH_DIR)

from components import (  # noqa: E402
    EMPTY_STATE,
    badge_list,
    format_cost,
    format_ist,
    format_ms,
    get_store,
    sidebar_status,
)
from deploybrain.observability.projections import list_incidents  # noqa: E402
from deploybrain.observability.states import ALL_STATES  # noqa: E402

st.set_page_config(page_title="Incidents · DeployBrain", layout="wide")
sidebar_status()
st.title("Incidents")

store = get_store()
col1, col2 = st.columns(2)
ns_choice = col1.selectbox("Namespace", ["all", "live", "replay"], index=0)
state_choice = col2.selectbox("State", ["all", *sorted(ALL_STATES)], index=0)

rows = list_incidents(
    store,
    namespace=None if ns_choice == "all" else ns_choice,
    state=None if state_choice == "all" else state_choice,
    limit=500,
)

if not rows:
    st.info(EMPTY_STATE)
else:
    data = []
    for row in rows:
        conf = f"{row.confidence:.3f}" if row.confidence is not None else "N/A"
        tags = ", ".join(badge_list(row.labels, namespace=row.namespace))
        data.append(
            {
                "Incident ID": row.incident_id,
                "Namespace": row.namespace,
                "Badges": tags,
                "State": row.state,
                "Repo": row.repo,
                "Attempt": row.run_attempt,
                "Category": row.category or "unknown",
                "Confidence": conf,
                "Reason": row.reason or "—",
                "E2E": format_ms(row.e2e_ms),
                "Cost": format_cost(row.cost_nanos),
                "Received (IST)": format_ist(row.received_at),
            }
        )
    eligible = sum(1 for r in rows if r.category in ("test_failure", "compilation_error"))
    handed_off = sum(1 for r in rows if r.state == "needs_review")
    m1, m2, m3 = st.columns(3)
    m1.metric("Shown", len(rows), help="Matching the filters above, newest first.")
    m2.metric(
        "Agent-eligible class", eligible,
        help="Classified test_failure or compilation_error, the only two the agent may attempt.",
    )
    m3.metric("Handed to a person", handed_off)
    st.dataframe(pd.DataFrame(data), hide_index=True, width="stretch")
    st.text(f"Showing {len(rows)} incident(s), newest first.")
