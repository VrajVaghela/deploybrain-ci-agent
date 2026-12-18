"""Replay page placeholder (full bundle replay and S3 re-analysis land in P5)."""

import streamlit as st

st.set_page_config(page_title="Replay · DeployBrain", layout="wide")
st.title("Replay")
st.text("Deterministic offline bundle replay and S3 recorded-input preview land in Phase P5.")
st.code("python -m deploybrain.observability.store --seed-demo", language="powershell")
