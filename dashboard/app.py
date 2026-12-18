"""Streamlit entry point for DeployBrain Track D observability dashboard."""

import sys
from pathlib import Path

import streamlit as st

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from components import EMPTY_STATE, get_store  # noqa: E402
from deploybrain.observability.projections import list_incidents, triage_queue  # noqa: E402

st.set_page_config(page_title="DeployBrain Observability", layout="wide")

st.title("DeployBrain · Observability")
st.text("Track D read-only dashboard: live agent trace, V1-V9 checks, human triage, and replay.")

store = get_store()
rows = list_incidents(store, limit=1000)
queue = triage_queue(store, limit=1000)
preview_count = sum(1 for r in rows if r.state == "preview_ready")
replay_count = sum(1 for r in rows if r.namespace == "replay")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Incidents", len(rows))
c2.metric("Needs review", len(queue))
c3.metric("Preview ready", preview_count)
c4.metric("Replay incidents", replay_count)

if not rows:
    st.info(EMPTY_STATE)
else:
    st.text("Use the sidebar to open Incidents, Incident detail, Triage, Telemetry, or Replay.")
