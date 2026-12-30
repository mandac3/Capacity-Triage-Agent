import json
from pathlib import Path

import pandas as pd
import streamlit as st

from agent_scratch import run_triage

DATA_DIR = Path(__file__).parent / "data"

st.set_page_config(page_title="CapTriage AI", page_icon="⚡", layout="wide")

st.title("⚡ CapTriage AI")
st.caption("Three-layer capacity & incident triage (Layer 1: Rules → Layer 2: Gemini ReAct → Layer 3: Human Fallback)")

# ── Sidebar: Live Capacity Snapshot ────────────────────────────────────
with st.sidebar:
    st.header("Capacity Snapshot")
    dashboard_path = DATA_DIR / "capacity_dashboard.json"
    if dashboard_path.exists():
        with open(dashboard_path, "r", encoding="utf-8") as f:
            dash = json.load(f)
        st.caption(f"Last updated: `{dash.get('last_updated', 'N/A')}`")

        st.subheader("Compute Pools")
        df_compute = pd.DataFrame(dash.get("compute_pools", []))
        if not df_compute.empty:
            st.dataframe(
                df_compute[["vm_family", "generation", "region", "current_utilization_pct", "status"]],
                use_container_width=True,
                hide_index=True,
            )

        st.subheader("Flex Services")
        df_flex = pd.DataFrame(dash.get("flex_services", []))
        if not df_flex.empty:
            st.dataframe(
                df_flex[["service", "region", "current_utilization_pct", "status"]],
                use_container_width=True,
                hide_index=True,
            )
    else:
        st.warning("data/capacity_dashboard.json not found.")

# ── Main Area: Triage Input ────────────────────────────────────────────
st.markdown("Try one of these sample prompts or type your own:")
col1, col2, col3 = st.columns(3)
sample_prompt = None
if col1.button("Layer 1: K1 Routing"):
    sample_prompt = "Provisioning failing for K1 in us-east."
if col2.button("Layer 2: K1 Remediation"):
    sample_prompt = "K1 is out of capacity in us-east. What should we do?"
if col3.button("Layer 3: Vague Prompt"):
    sample_prompt = "Need help with something urgent."

user_prompt = st.text_area(
    "Describe the capacity or incident issue:",
    value=sample_prompt or "",
    placeholder="e.g., PulseMetrics is throwing quota errors in us-east. What is the escalation path?",
    height=100,
)

if st.button("Run Triage", type="primary") or sample_prompt:
    if not user_prompt.strip():
        st.warning("Please enter an incident description.")
    else:
        with st.spinner("Running 3-layer triage waterfall..."):
            result = run_triage(user_prompt.strip())

        # KPI Row
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Decision Layer", result["layer"].split(":")[0])
        m2.metric("Severity", result["severity"])
        m3.metric("Confidence", f"{result['confidence']:.2f}")
        m4.metric("Owner", result["owner"])

        st.info(f"**Route:** {result['route']}  |  **Mode:** {result['layer']}")

        # Triage Brief
        st.subheader("Triage Brief")
        st.markdown(result["brief"])

        # Expandable Thought Trace
        with st.expander("View Thought Trace & Tool Calls", expanded=True):
            for step in result["trace"]:
                st.code(step, language="text")