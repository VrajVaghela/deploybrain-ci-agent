"""Telemetry summary page: latency percentiles, stage chart, cost, and CloudWatch status."""

import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

_DASH_DIR = str(Path(__file__).resolve().parents[1])
if _DASH_DIR not in sys.path:
    sys.path.insert(0, _DASH_DIR)

from components import (  # noqa: E402
    SERIES_1, SERIES_2, format_cost, format_ist, format_ms, get_store, sidebar_status,
)
from deploybrain.observability.projections import telemetry_summary  # noqa: E402
from deploybrain.observability.telemetry import cloudwatch_console_url  # noqa: E402

st.set_page_config(page_title="Telemetry · DeployBrain", layout="wide")
sidebar_status()
st.title("Telemetry")

store = get_store()
namespace = st.selectbox("Namespace", ["replay", "live"], index=0)
summary = telemetry_summary(store, namespace=namespace)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Incidents (n)", summary.n)
c2.metric("E2E p50", summary.e2e_p50_ms if isinstance(summary.e2e_p50_ms, str) else format_ms(summary.e2e_p50_ms))
c3.metric("E2E p95", summary.e2e_p95_ms if isinstance(summary.e2e_p95_ms, str) else format_ms(summary.e2e_p95_ms))
cost_label = (
    f"${summary.mean_cost_nanos / 1_000_000_000:.6f} per investigation ({summary.n_cost_known}/{summary.n} known)"
    if summary.mean_cost_nanos is not None
    else f"unknown ({summary.n_cost_known}/{summary.n} known)"
)
c4.metric("Mean cost", cost_label)

st.text(f"Total cost: {format_cost(summary.total_cost_nanos)}  |  Unknown cost incidents: {summary.unknown_cost_count} of {summary.n}")
st.text(f"Mean tokens: {summary.mean_input_tokens} in / {summary.mean_output_tokens} out")

st.subheader("Stage latency")
st.caption("Milliseconds per lifecycle stage. Two series, so both are named in the legend.")
if summary.stage_p50_ms:
    chart_df = pd.DataFrame(
        {
            "p50": {k: float(v) for k, v in summary.stage_p50_ms.items() if not isinstance(v, str)},
            "p95": {k: float(v) for k, v in summary.stage_p95_ms.items() if not isinstance(v, str)},
        }
    )
    if not chart_df.empty:
        # Categorical slots 1 and 2, in order. One y-axis: both series are
        # milliseconds, so they belong on the same scale.
        st.bar_chart(
            chart_df, color=[SERIES_1, SERIES_2], stack=False, height=300,
            x_label="Stage", y_label="Milliseconds",
        )
        st.dataframe(
            chart_df.rename_axis("Stage").reset_index(), hide_index=True, width="stretch",
        )
    else:
        st.text("Stage latency data unavailable.")
else:
    st.text("No stage transitions recorded yet.")

st.subheader("CloudWatch")
enabled = os.environ.get("CLOUDWATCH_ENABLED") == "1"
region = os.environ.get("AWS_REGION", "us-east-1")
st.text(f"CloudWatch enabled: {'yes' if enabled else 'no'}  |  Region: {region}")
st.text(f"Last published: {format_ist(summary.last_published_at)}")
st.text(f"Console URL: {cloudwatch_console_url(region)}")
