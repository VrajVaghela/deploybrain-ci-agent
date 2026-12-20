"""Replay page: deterministic offline bundle replay and S3 recorded-input preview."""

import sys
from pathlib import Path

import streamlit as st
from streamlit.errors import StreamlitPageNotFoundError

_DASH_DIR = str(Path(__file__).resolve().parents[1])
if _DASH_DIR not in sys.path:
    sys.path.insert(0, _DASH_DIR)

from components import get_store, sidebar_status  # noqa: E402
from deploybrain.observability.replay import ArchiveNotFound, list_bundles, load, reanalyze, replay  # noqa: E402

st.set_page_config(page_title="Replay · DeployBrain", layout="wide")
sidebar_status()
st.title("Replay")
st.info("REPLAY · scripted · simulated clock — offline bundles never contact GitHub, Bedrock, or writers.")

store = get_store()

st.subheader("Offline bundle replay")
available = list_bundles()
if not available:
    st.warning("No replay bundles found.")
else:
    chosen = st.selectbox("Bundle", available, index=0)
    if st.button("Replay bundle", type="primary"):
        bundle = load(chosen)
        inc_id = replay(bundle, store)
        st.success(f"Replay completed: {inc_id}")
        try:
            st.page_link(
                "pages/2_Incident_detail.py",
                label=f"Inspect {inc_id}",
                query_params={"id": inc_id},
            )
        except StreamlitPageNotFoundError:
            st.text(f"Open Incident detail and select: {inc_id}")

st.subheader("S3 recorded-input preview")
st.text("Fetches logs/{incident_id}.txt from S3 and runs A's cleaner + B's router only (no Bedrock call).")
s3_inc = st.text_input("Archived incident_id", value="")
if st.button("Re-analyze from S3") and s3_inc.strip():
    try:
        new_id = reanalyze(s3_inc.strip(), store)
        st.success(f"Recorded-input preview created: {new_id}")
    except ArchiveNotFound as exc:
        st.error(f"Archive not found: {exc}")
    except Exception as exc:
        st.error(f"S3 re-analysis failed: {type(exc).__name__}")
