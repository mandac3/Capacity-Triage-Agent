import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from agent_scratch import run_triage

DATA_DIR = Path(__file__).parent / "data"

st.set_page_config(
    page_title="CapTriage AI",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Initialize session history
if "history" not in st.session_state:
    st.session_state.history = []


def format_status_badge(status: str) -> str:
    s = status.lower()
    if "critical" in s or "stockout" in s:
        return f"🔴 {status}"
    if "warning" in s:
        return f"🟡 {status}"
    return f"🟢 {status}"


def format_trace_line(line: str) -> str:
    if line.startswith("Layer 1:"):
        return f"⚡ {line}"
    if "ACT:" in line:
        return f"🔧 {line}"
    if "OBSERVE:" in line:
        return f"👁️ {line}"
    if line.startswith("Layer 3:"):
        return f"🛑 {line}"
    return f"• {line}"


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
            df_compute["status_badge"] = df_compute["status"].apply(format_status_badge)
            st.dataframe(
                df_compute[
                    ["vm_family", "region", "current_utilization_pct", "status_badge"]
                ],
                column_config={
                    "vm_family": "VM",
                    "region": "Region",
                    "current_utilization_pct": st.column_config.ProgressColumn(
                        "Utilization",
                        format="%d%%",
                        min_value=0,
                        max_value=100,
                    ),
                    "status_badge": "Status",
                },
                use_container_width=True,
                hide_index=True,
            )

        st.subheader("Flex Services")
        df_flex = pd.DataFrame(dash.get("flex_services", []))
        if not df_flex.empty:
            df_flex["status_badge"] = df_flex["status"].apply(format_status_badge)
            st.dataframe(
                df_flex[["service", "region", "current_utilization_pct", "status_badge"]],
                column_config={
                    "service": "Service",
                    "region": "Region",
                    "current_utilization_pct": st.column_config.ProgressColumn(
                        "Utilization",
                        format="%d%%",
                        min_value=0,
                        max_value=100,
                    ),
                    "status_badge": "Status",
                },
                use_container_width=True,
                hide_index=True,
            )
    else:
        st.warning("`data/capacity_dashboard.json` not found.")

    st.divider()
    if st.button("Clear Triage History", use_container_width=True):
        st.session_state.history = []
        st.rerun()

# ── Main Area: Header & Quick Tests ────────────────────────────────────
st.title("⚡ CapTriage AI")
st.caption(
    "Three-layer autonomous capacity & incident triage · "
    "Layer 1 (Rules) → Layer 2 (Gemini ReAct) → Layer 3 (Human Fallback)"
)

st.markdown("**Quick Test Scenarios:**")
col1, col2, col3, col4 = st.columns(4)
sample_prompt = None
if col1.button("Layer 1: K1 Routing", use_container_width=True):
    sample_prompt = "Provisioning failing for K1 in us-east."
if col2.button("Layer 2: K1 Remediation", use_container_width=True):
    sample_prompt = "K1 is out of capacity in us-east. What should we do?"
if col3.button("Layer 2: Flex Quota", use_container_width=True):
    sample_prompt = "PulseMetrics is hitting quota errors in us-east. What should we do?"
if col4.button("Layer 3: Vague Prompt", use_container_width=True):
    sample_prompt = "Need help with something urgent."

with st.container(border=True):
    user_prompt = st.text_area(
        "Describe the capacity or incident issue:",
        value=sample_prompt or "",
        placeholder="e.g., VaultDB latency spiked in eu-west. What is the escalation path?",
        height=90,
    )
    run_clicked = st.button("Run Triage", type="primary")

# ── Execution & Result Rendering ───────────────────────────────────────
if run_clicked or sample_prompt:
    prompt_to_run = (sample_prompt or user_prompt).strip()
    if not prompt_to_run:
        st.warning("Please enter an incident description.")
    else:
        with st.status("Running 3-layer triage waterfall...", expanded=True) as status_box:
            result = run_triage(prompt_to_run)
            for line in result["trace"]:
                st.write(format_trace_line(line))
            status_box.update(
                label=f"Completed via {result['layer']} · Confidence {result['confidence']:.2f}",
                state="complete",
                expanded=False,
            )

        st.session_state.history.insert(
            0,
            {
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "prompt": prompt_to_run,
                "result": result,
            },
        )

# ── Render History (Most Recent First) ─────────────────────────────────
for idx, entry in enumerate(st.session_state.history):
    res = entry["result"]
    layer = res["layer"]

    with st.container(border=True):
        st.caption(f"🕒 `{entry['timestamp']}` · **Prompt:** {entry['prompt']}")

        # Color-coded layer banner
        if "Layer 1" in layer:
            st.success(f"**{layer}** — Fast Path · 0 API Calls · **Route:** {res['route']}")
        elif "Layer 2" in layer:
            st.info(f"**{layer}** — Tool-Verified Reasoning · **Route:** {res['route']}")
        else:
            st.warning(f"**{layer}** — Low Confidence Gate · **Route:** {res['route']}")

        # KPI Row
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Layer", layer.split(":")[0])
        m2.metric("Severity", res["severity"])
        m3.metric("Confidence", f"{res['confidence']:.2f}")
        m4.metric("Owner", res["owner"])

        st.markdown("#### Triage Brief")
        st.markdown(res["brief"])

        with st.expander("View Thought Trace & Tool Calls", expanded=(idx == 0)):
            for line in res["trace"]:
                st.markdown(f"`{format_trace_line(line)}`")