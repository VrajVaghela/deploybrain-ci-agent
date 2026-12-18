"""Telemetry summary page (populated with full percentiles and CloudWatch in P4)."""

import sys
from pathlib import Path

import streamlit as st

_DASH_DIR = str(Path(__file__).resolve().parents[1])
if _DASH_DIR not in sys.path:
    sys.path.insert(0, _DASH_DIR)

from components import format_cost, get_store  # noqa: E402
from deploybrain.observability.projections import telemetry_summary  # noqa: E402

st.set_page_config(page_title="Telemetry · DeployBrain", layout="wide")
st.title("Telemetry")

store = get_store()
namespace = st.selectbox("Namespace", ["replay", "live"], index=0)
summary = telemetry_summary(store, namespace=namespace)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Incidents (n)", summary.n)
c2.metric("E2E p50", f"{summary.e2e_p50_ms}" if isinstance(summary.e2e_p50_ms, str) else f"{summary.e2e_p50_ms:.0f} ms")
c3.metric("E2E p95", f"{summary.e2e_p95_ms}" if isinstance(summary.e2e_p95_ms, str) else f"{summary.e2e_p95_ms:.0f} ms")
c4.metric("Total cost", format_cost(summary.total_cost_nanos))

st.text(f"Mean input tokens: {summary.mean_input_tokens}  |  Mean output tokens: {summary.mean_output_tokens}")
st.text(f"Unknown-cost incidents: {summary.unknown_cost_count} of {summary.n}")
st.text("Full percentile breakdowns and CloudWatch status are wired in Phase P4.")
