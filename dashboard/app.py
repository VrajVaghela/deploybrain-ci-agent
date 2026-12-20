"""Streamlit entry point for DeployBrain Track D observability dashboard."""

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from components import (  # noqa: E402
    EMPTY_STATE, SERIES_1, format_ist, get_store, sidebar_status,
)
from deploybrain.observability.projections import list_incidents, triage_queue  # noqa: E402

st.set_page_config(page_title="DeployBrain Observability", layout="wide")
sidebar_status()

st.title("DeployBrain · Observability")
st.caption(
    "A failed CI attempt, traced to its exact commit, classified, investigated "
    "under policy, and ended as a reviewed preview or a handoff to a person."
)

store = get_store()
rows = list_incidents(store, limit=1000)
queue = triage_queue(store, limit=1000)
preview_count = sum(1 for r in rows if r.state == "preview_ready")
replay_count = sum(1 for r in rows if r.namespace == "replay")
live_count = sum(1 for r in rows if r.namespace == "live")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Incidents", len(rows), help="Every delivery that passed signature verification.")
c2.metric("Needs review", len(queue), help="Ended with a person, not a draft.")
c3.metric(
    "Preview ready", preview_count, help="A grounded candidate that passed all nine checks."
)
c4.metric(
    "Replay / live", f"{replay_count} / {live_count}",
    help="Replay incidents come from sealed scripted bundles, not a live model.",
)

st.divider()

if not rows:
    st.info(EMPTY_STATE)
else:
    left, right = st.columns([3, 2], gap="large")

    with left:
        st.subheader("How incidents ended")
        outcomes: dict[str, int] = {}
        for row in rows:
            label = row.reason or row.state
            outcomes[label] = outcomes.get(label, 0) + 1
        ordered = sorted(outcomes.items(), key=lambda kv: kv[1], reverse=True)
        chart = pd.DataFrame(
            {"Outcome": [k for k, _ in ordered], "Incidents": [v for _, v in ordered]}
        ).set_index("Outcome")
        # One series, so one hue and no legend. The table beside it carries the
        # exact counts, which a bar length cannot.
        st.bar_chart(chart, horizontal=True, color=SERIES_1, height=260)
        st.dataframe(
            pd.DataFrame({"Outcome": list(outcomes), "Incidents": list(outcomes.values())}),
            hide_index=True,
            width="stretch",
        )

    with right:
        st.subheader("Most recent")
        recent = sorted(rows, key=lambda r: r.received_at, reverse=True)[:8]
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Incident": r.incident_id,
                        "State": r.state,
                        "Category": r.category or "—",
                        "Received": format_ist(r.received_at),
                    }
                    for r in recent
                ]
            ),
            hide_index=True,
            width="stretch",
        )

    st.caption(
        "Open Incidents, Incident detail, Triage, Telemetry or Replay from the sidebar. "
        "Rows marked REPLAY ran on scripted input with a simulated clock."
    )
