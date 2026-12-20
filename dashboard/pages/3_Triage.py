"""Human triage queue: every incident currently in needs_review."""

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

_DASH_DIR = str(Path(__file__).resolve().parents[1])
if _DASH_DIR not in sys.path:
    sys.path.insert(0, _DASH_DIR)

from streamlit.errors import StreamlitPageNotFoundError

from components import badge_list, format_ist, get_store, sidebar_status  # noqa: E402
from deploybrain.observability.projections import triage_queue  # noqa: E402

st.set_page_config(page_title="Triage · DeployBrain", layout="wide")
sidebar_status()
st.title("Human triage queue")
st.text("Incidents where DeployBrain stopped and handed off to a maintainer or coordinator.")

store = get_store()
items = triage_queue(store, limit=200)

if not items:
    st.info("Triage queue is empty.")
else:
    table_rows = [
        {
            "Incident ID": item.incident_id,
            "Badges": ", ".join(badge_list(item.labels, namespace=item.namespace)),
            "Repo": item.repo,
            "Attempt": item.run_attempt,
            "Reason": item.reason or "unknown",
            "First failed check": item.first_failed_check or "—",
            "Evidence": ", ".join(item.evidence_ids) if item.evidence_ids else "—",
            "Next action": item.next_action or "Human triage.",
            "Updated (IST)": format_ist(item.updated_at),
        }
        for item in items
    ]
    st.dataframe(pd.DataFrame(table_rows), hide_index=True, width="stretch")

    st.subheader("Details")
    for item in items:
        with st.container(border=True):
            st.text(f"{item.incident_id}  |  {item.repo} (attempt {item.run_attempt})")
            st.text(f"Reason: {item.reason or 'unknown'}")
            if item.first_failed_check:
                st.text(f"First failed check: {item.first_failed_check}")
            st.text(f"Next action: {item.next_action or 'Human triage.'}")
            try:
                st.page_link(
                    "pages/2_Incident_detail.py",
                    label="Open incident detail",
                    query_params={"id": item.incident_id},
                )
            except StreamlitPageNotFoundError:
                st.text(f"Open Incident detail and select: {item.incident_id}")
