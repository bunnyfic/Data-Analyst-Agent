from __future__ import annotations

import hashlib
from html import escape
import sqlite3
from pathlib import Path
from uuid import uuid4

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from data_analyst_agent.analysis import build_insights, compute_results, verify_insights
from data_analyst_agent.ingestion import SUPPORTED_UPLOAD_TYPES, read_uploaded_data
from data_analyst_agent.planning import WorkflowConfigurationError
from data_analyst_agent.profiling import DataProfile, profile_data
from data_analyst_agent.reporting import render_html_report
from data_analyst_agent.storage import recent_runs, save_run
from data_analyst_agent.themes import (
    DASHBOARD_COLOR_SCHEMES,
    DEFAULT_COLOR_SCHEME,
)
from data_analyst_agent.visualization import apply_dashboard_filters, build_figures
from data_analyst_agent.workflow import run_workflow

load_dotenv()
st.set_page_config(
    page_title="Data Analyst Agent",
    page_icon="DA",
    layout="wide",
    initial_sidebar_state="expanded",
)

color_scheme_names = list(DASHBOARD_COLOR_SCHEMES)
selected_color_scheme_name = st.session_state.get(
    "dashboard_color_scheme",
    DEFAULT_COLOR_SCHEME,
)
if selected_color_scheme_name not in DASHBOARD_COLOR_SCHEMES:
    selected_color_scheme_name = DEFAULT_COLOR_SCHEME
selected_color_scheme = DASHBOARD_COLOR_SCHEMES[selected_color_scheme_name]

st.markdown(
    """
    <style>
    :root {
        --ink: #16324b;
        --muted: #61788b;
        --paper: #ffffff;
        --canvas: #edf5f8;
        --line: #d3e0e8;
        --sidebar: #15324d;
        --accent: #087f8c;
    }
    .stApp {
        background: var(--canvas);
        color: var(--ink);
        font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }
    [data-testid="stHeader"] {
        background: transparent;
    }
    .main .block-container {
        max-width: 1580px;
        padding: 1.15rem 2rem 3rem;
    }
    section[data-testid="stSidebar"] {
        background: var(--sidebar);
        border-right: 1px solid #284964;
    }
    section[data-testid="stSidebar"] > div {
        padding: 1.5rem 1rem 2rem;
    }
    [data-testid="stSidebar"] * {
        color: #f1f1f1;
    }
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"] * {
        color: #a7a7a7;
    }
    .brand-mark {
        align-items: center;
        background: #087f8c;
        border: 1px solid #20a3ad;
        border-radius: 5px;
        color: #ffffff;
        display: inline-flex;
        font-size: 0.72rem;
        font-weight: 800;
        height: 2rem;
        justify-content: center;
        letter-spacing: 0.08em;
        margin-bottom: 1rem;
        width: 2.4rem;
    }
    .sidebar-title {
        color: #ffffff;
        font-size: 1.1rem;
        font-weight: 720;
        letter-spacing: -0.035em;
        margin: 0 0 0.25rem;
    }
    .sidebar-copy {
        color: #a7a7a7;
        font-size: 0.82rem;
        line-height: 1.5;
        margin: 0 0 1.4rem;
    }
    .sidebar-label {
        color: #9fb0c5;
        font-size: 0.65rem;
        font-weight: 750;
        letter-spacing: 0.14em;
        margin: 1.35rem 0 0.45rem;
        text-transform: uppercase;
    }
    [data-testid="stSidebar"] [data-testid="stRadio"] label {
        border-radius: 7px;
        color: #d4d4d4;
        padding: 0.16rem 0.35rem;
    }
    [data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) {
        background: #087f8c;
        color: #ffffff;
    }
    [data-testid="stSidebar"] [data-testid="stRadio"] input {
        accent-color: #ffffff;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] {
        background: #1b3b57;
        border: 1px solid #345874;
        border-radius: 5px;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] summary {
        color: #ffffff;
    }
    [data-testid="stSidebar"] input,
    [data-testid="stSidebar"] textarea,
    [data-testid="stSidebar"] [data-baseweb="select"] > div {
        background: #1b3b57;
        border-color: #43637d;
        color: #ffffff;
    }
    .app-topline {
        align-items: center;
        background: #ffffff;
        border: 1px solid var(--line);
        border-bottom: 2px solid #16a6a1;
        border-radius: 4px;
        color: #52657c;
        display: flex;
        font-size: 0.68rem;
        font-weight: 750;
        justify-content: space-between;
        letter-spacing: 0.14em;
        margin: 0 0 0.8rem;
        padding: 0.55rem 0.8rem;
        text-transform: uppercase;
    }
    .page-banner {
        background: #ffffff;
        border: 1px solid var(--line);
        border-left: 4px solid #16a6a1;
        border-radius: 5px;
        overflow: hidden;
        position: relative;
        box-shadow: 0 2px 6px rgba(27, 45, 69, 0.045);
        color: var(--ink);
        margin-bottom: 1.15rem;
        padding: 1.05rem 1.4rem;
    }
    .page-banner::after {
        background: #d8f0f1;
        clip-path: polygon(35% 0, 100% 0, 100% 100%, 0 100%);
        content: "";
        height: 100%;
        opacity: 0.9;
        position: absolute;
        right: 0;
        top: 0;
        width: 160px;
    }
    .page-eyebrow {
        color: #087f8c;
        font-size: 0.68rem;
        font-weight: 750;
        letter-spacing: 0.16em;
        margin-bottom: 0.4rem;
        position: relative;
        text-transform: uppercase;
        z-index: 1;
    }
    .page-title {
        color: var(--ink);
        font-size: clamp(1.55rem, 2.6vw, 2.15rem);
        font-weight: 740;
        letter-spacing: -0.055em;
        line-height: 1.08;
        margin: 0;
        position: relative;
        z-index: 1;
    }
    .page-title a {
        display: none;
    }
    .page-description {
        color: #61788b;
        font-size: 0.9rem;
        line-height: 1.5;
        margin: 0.55rem 0 0;
        max-width: 760px;
        position: relative;
        z-index: 1;
    }
    .section-heading {
        color: var(--ink);
        font-size: 1.12rem;
        font-weight: 720;
        letter-spacing: -0.025em;
        margin: 1rem 0 0.35rem;
    }
    .section-copy {
        color: var(--muted);
        font-size: 0.86rem;
        margin: 0 0 0.9rem;
    }
    .bi-dashboard-header {
        align-items: center;
        background: #173f5f;
        border: 1px solid #173f5f;
        border-radius: 8px;
        box-shadow: 0 12px 28px rgba(27, 62, 111, 0.16);
        color: #ffffff;
        display: flex;
        justify-content: space-between;
        margin: 0.5rem 0 1rem;
        overflow: hidden;
        padding: 1.25rem 1.5rem;
        position: relative;
    }
    .bi-dashboard-header::after {
        background: #087f8c;
        clip-path: polygon(38% 0, 100% 0, 100% 100%, 0 100%);
        content: "";
        height: 100%;
        opacity: 0.55;
        position: absolute;
        right: 0;
        top: 0;
        width: 210px;
    }
    .bi-dashboard-header::before {
        background: #2c7da0;
        clip-path: polygon(100% 0, 100% 100%, 0 100%);
        content: "";
        height: 100%;
        opacity: 0.55;
        position: absolute;
        right: 135px;
        top: 0;
        width: 110px;
    }
    .bi-dashboard-header > div {
        position: relative;
        z-index: 1;
    }
    .bi-dashboard-eyebrow {
        color: #a9e5e4;
        font-size: 0.66rem;
        font-weight: 750;
        letter-spacing: 0.14em;
        text-transform: uppercase;
    }
    .bi-dashboard-title {
        color: #ffffff;
        font-size: 1.35rem;
        font-weight: 740;
        letter-spacing: -0.035em;
        margin: 0.25rem 0 0;
    }
    .bi-dashboard-scope {
        color: #d6e8ef;
        font-size: 0.8rem;
        margin: 0.35rem 0 0;
    }
    .bi-live-badge {
        background: rgba(255, 255, 255, 0.12);
        border: 1px solid rgba(255, 255, 255, 0.23);
        border-radius: 999px;
        color: #e8f7ff;
        font-size: 0.7rem;
        font-weight: 700;
        padding: 0.45rem 0.7rem;
        white-space: nowrap;
    }
    .bi-kpi-grid {
        display: grid;
        gap: 0.8rem;
        grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
        margin: 0.8rem 0 1rem;
    }
    .bi-kpi-card {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 7px;
        border-top: 3px solid var(--kpi-accent);
        box-shadow: 0 3px 9px rgba(15, 23, 42, 0.05);
        min-width: 0;
        padding: 0.9rem 1rem 1rem;
    }
    .bi-kpi-label {
        color: #61788b;
        font-size: 0.74rem;
        font-weight: 650;
        overflow-wrap: anywhere;
    }
    .bi-kpi-value {
        color: #16324b;
        font-size: 1.7rem;
        font-weight: 760;
        letter-spacing: -0.045em;
        line-height: 1.25;
        margin-top: 0.45rem;
        overflow-wrap: anywhere;
    }
    .bi-section-title {
        color: #16324b;
        font-size: 1rem;
        font-weight: 730;
        letter-spacing: -0.02em;
        margin: 1.1rem 0 0.6rem;
    }
    .bi-insight-card {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-left: 3px solid #16a6a1;
        border-radius: 6px;
        box-shadow: 0 3px 12px rgba(15, 23, 42, 0.04);
        height: 100%;
        padding: 0.85rem 1rem;
    }
    .bi-insight-title {
        color: #173f5f;
        font-size: 0.86rem;
        font-weight: 720;
        margin: 0 0 0.4rem;
    }
    .bi-insight-copy {
        color: #61788b;
        font-size: 0.77rem;
        line-height: 1.5;
        margin: 0;
    }
    [data-testid="stTextInput"] input,
    [data-testid="stTextArea"] textarea,
    [data-testid="stSelectbox"] [data-baseweb="select"] > div,
    [data-testid="stMultiSelect"] [data-baseweb="select"] > div,
    [data-testid="stDateInput"] input {
        background: #ffffff;
        border-color: #cbd5e1;
        border-radius: 4px;
        color: #16324b;
    }
    [data-testid="stTextInput"] input:focus,
    [data-testid="stTextArea"] textarea:focus,
    [data-testid="stDateInput"] input:focus {
        border-color: var(--accent);
        box-shadow: 0 0 0 1px var(--accent);
    }
    [data-testid="stWidgetLabel"] {
        color: #43556b;
        font-weight: 620;
    }
    [data-testid="stDownloadButton"] button {
        background: #e4f3f4;
        border: 1px solid #acd9db;
        border-radius: 5px;
        color: #086d79;
        font-weight: 650;
    }
    [data-testid="stDownloadButton"] button:hover {
        background: #d3eeee;
        border-color: #79c7c9;
        color: #064e58;
    }
    [data-testid="stVerticalBlockBorderWrapper"] {
        background: #ffffff;
        border-color: #e2e8f0;
        border-radius: 7px;
        box-shadow: 0 3px 9px rgba(15, 23, 42, 0.04);
    }
    [data-testid="stPlotlyChart"] {
        border-color: #e2e8f0;
        border-radius: 7px;
    }
    [data-testid="stMetric"] {
        background: var(--paper);
        border: 1px solid var(--line);
        border-left: 3px solid var(--accent);
        border-radius: 6px;
        box-shadow: 0 2px 7px rgba(27, 45, 69, 0.04);
        padding: 0.8rem 0.9rem;
    }
    [data-testid="stMetricLabel"] {
        color: #707070;
        font-size: 0.78rem;
        font-weight: 650;
    }
    [data-testid="stMetricValue"] {
        color: #16324b;
        font-size: 1.55rem;
        font-weight: 740;
    }
    [data-testid="stFileUploader"] {
        background: var(--paper);
        border: 1px solid var(--line);
        border-radius: 6px;
        padding: 0.7rem 0.9rem;
    }
    [data-testid="stFileUploader"] p,
    [data-testid="stFileUploader"] label {
        color: #555555 !important;
        opacity: 1 !important;
    }
    [data-testid="stFileUploaderDropzone"] {
        background: #ffffff !important;
        border: 1px dashed #a8a8a8;
        border-radius: 5px;
        color: #333333 !important;
    }
    [data-testid="stFileUploaderDropzone"] * {
        color: #333333;
    }
    [data-testid="stFileUploaderDropzone"] button {
        background: #087f8c !important;
        border: 1px solid #087f8c !important;
        color: #ffffff !important;
    }
    [data-testid="stFileUploaderDropzone"] button * {
        color: #ffffff !important;
    }
    [data-testid="stDataFrame"],
    [data-testid="stTable"],
    [data-testid="stPlotlyChart"] {
        border: 1px solid var(--line);
        border-radius: 6px;
        overflow: hidden;
    }
    div[data-testid="stTabs"] button[role="tab"] {
        color: #596b80;
        font-size: 0.85rem;
        font-weight: 650;
    }
    div[data-testid="stTabs"] button[role="tab"][aria-selected="true"] {
        color: #16a6a1;
    }
    div[data-testid="stTabs"] [data-baseweb="tab-highlight"] {
        background: var(--accent);
        height: 3px;
    }
    [data-testid="stTabs"] [role="tabpanel"] {
        padding-top: 1rem;
    }
    [data-testid="stButton"] button[kind="primary"],
    [data-testid="stFormSubmitButton"] button[kind="primary"] {
        background: var(--accent);
        border: 1px solid var(--accent);
        border-radius: 5px;
        color: #ffffff;
        font-weight: 650;
    }
    [data-testid="stButton"] button[kind="primary"]:hover,
    [data-testid="stFormSubmitButton"] button[kind="primary"]:hover {
        background: #086d79;
        border-color: #086d79;
    }
    [data-testid="stAlert"] {
        border-radius: 5px;
    }
    .empty-state {
        background: #ffffff;
        border: 1px solid var(--line);
        border-left: 3px solid var(--accent);
        border-radius: 6px;
        color: var(--muted);
        line-height: 1.65;
        margin-top: 1rem;
        padding: 1.15rem 1.3rem;
    }
    .empty-state strong {
        color: var(--ink);
    }
    .stage-list {
        display: grid;
        gap: 0.55rem;
        grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
        margin: 0.8rem 0 1rem;
    }
    .stage-item {
        background: #ffffff;
        border: 1px solid var(--line);
        border-radius: 5px;
        color: #353535;
        font-size: 0.78rem;
        padding: 0.7rem 0.8rem;
    }
    .stage-item b {
        color: var(--accent);
        display: block;
        font-size: 0.65rem;
        letter-spacing: 0.1em;
        margin-bottom: 0.2rem;
    }
    @media (max-width: 900px) {
        .main .block-container {
            padding: 1.2rem 1rem 2.5rem;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    f"""
    <style>
    :root {{
        --accent: {selected_color_scheme.accent};
        --accent-secondary: {selected_color_scheme.secondary};
        --accent-soft: {selected_color_scheme.soft};
        --accent-border: {selected_color_scheme.border};
        --primary-color: {selected_color_scheme.accent};
    }}
    .brand-mark {{
        background: var(--accent);
        border-color: var(--accent-border);
    }}
    [data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) {{
        background: var(--accent);
    }}
    .app-topline {{
        border-bottom-color: var(--accent-secondary);
    }}
    .page-banner {{
        border-left-color: var(--accent-secondary);
    }}
    .page-banner::after {{
        background: var(--accent-soft);
    }}
    .page-eyebrow {{
        color: var(--accent);
    }}
    .bi-dashboard-header::after {{
        background: var(--accent);
    }}
    .bi-dashboard-header::before {{
        background: var(--accent-secondary);
    }}
    .bi-insight-card {{
        border-left-color: var(--accent-secondary);
    }}
    [data-testid="stTextInput"] input:focus,
    [data-testid="stTextArea"] textarea:focus,
    [data-testid="stDateInput"] input:focus {{
        border-color: var(--accent);
        box-shadow: 0 0 0 1px var(--accent);
    }}
    [data-testid="stDownloadButton"] button {{
        border-color: var(--accent-border);
        color: var(--accent);
    }}
    [data-testid="stDownloadButton"] button:hover {{
        background: var(--accent-soft);
        border-color: var(--accent-secondary);
        color: var(--accent);
    }}
    div[data-testid="stTabs"] button[role="tab"][aria-selected="true"],
    div[data-testid="stTabs"] [data-baseweb="tab-highlight"] {{
        background: var(--accent);
        color: var(--accent);
    }}
    [data-testid="stButton"] button[kind="primary"],
    [data-testid="stFormSubmitButton"] button[kind="primary"],
    [data-testid="stFileUploaderDropzone"] button {{
        background: var(--accent) !important;
        border-color: var(--accent) !important;
    }}
    [data-testid="stButton"] button[kind="primary"]:hover,
    [data-testid="stFormSubmitButton"] button[kind="primary"]:hover {{
        background: var(--accent-secondary);
        border-color: var(--accent-secondary);
    }}
    .empty-state {{
        border-left-color: var(--accent-secondary);
    }}
    .stage-item b {{
        color: var(--accent);
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

PAGES = [
    "Overview",
    "Dashboard",
    "Profile",
    "Cleaning",
    "Plan",
    "Analysis",
    "Visualize",
    "Insights",
    "Verify & Report",
]
PAGE_DETAILS = {
    "Overview": ("WORKSPACE", "Data Analyst Agent", "A controlled path from raw file to evidence-backed analysis."),
    "Dashboard": ("LIVE VIEW", "Dataset dashboard", "Filter the cleaned data and inspect recalculated measures and interactive charts."),
    "Profile": ("STAGE 01", "Profile the data", "Understand the schema, completeness, duplicates, and unusual observations."),
    "Cleaning": ("STAGE 02", "Clean and validate", "Review each preparation decision before using the data for analysis."),
    "Plan": ("STAGE 03", "Analysis plan", "Inspect the questions and predefined functions selected for your analysis objective."),
    "Analysis": ("STAGE 04", "Computed analysis", "Explore reproducible metrics and calculations produced by Python and DuckDB."),
    "Visualize": ("STAGE 05", "Visualize results", "Explore interactive charts selected to fit the available data."),
    "Insights": ("STAGE 06", "Evidence-based findings", "Review findings and next steps with their verified supporting evidence."),
    "Verify & Report": ("STAGE 07", "Verify and export", "Confirm evidence checks and prepare a standalone HTML report."),
}
FILTER_PAGES = {"Overview", "Dashboard", "Analysis", "Visualize", "Insights", "Verify & Report"}


def read_upload(uploaded_file) -> pd.DataFrame:
    return read_uploaded_data(uploaded_file.name, uploaded_file.getvalue())


def _upload_signature(uploaded_file) -> str:
    return hashlib.sha256(uploaded_file.getvalue()).hexdigest()


def _dashboard_filter_controls(
    data: pd.DataFrame,
    profile: DataProfile,
    filter_prefix: str,
) -> tuple[dict[str, list[object]], dict[str, tuple[object, object]]]:
    category_filters: dict[str, list[object]] = {}
    date_filters: dict[str, tuple[object, object]] = {}
    with st.expander("FILTER DATA", expanded=False):
        categories = [
            column
            for column in profile.columns
            if column.semantic_type == "categorical"
            and 1 < data[column.name].nunique(dropna=True) <= 30
        ]
        dates = [column for column in profile.columns if column.semantic_type == "date"]
        if not categories and not dates:
            st.caption("No category or date filters are available.")
        for column in categories:
            options = sorted(data[column.name].dropna().unique().tolist(), key=str)
            category_filters[column.name] = st.multiselect(
                column.name,
                options,
                format_func=str,
                key=f"filter_category_{filter_prefix}_{column.name}",
            )
        for column in dates:
            values = pd.to_datetime(data[column.name], errors="coerce").dropna()
            if values.empty:
                continue
            minimum, maximum = values.min().date(), values.max().date()
            selected = st.date_input(
                column.name,
                value=(minimum, maximum),
                min_value=minimum,
                max_value=maximum,
                key=f"filter_date_{filter_prefix}_{column.name}",
            )
            if isinstance(selected, tuple) and len(selected) == 2:
                date_filters[column.name] = selected
        st.caption("Leave a category blank to include every value.")
    return category_filters, date_filters


def _format_value(value: float | int | None) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, int):
        return f"{value:,}"
    return f"{value:,.2f}"


def _filtered_context(
    workflow: dict[str, object],
    category_filters: dict[str, list[object]],
    date_filters: dict[str, tuple[object, object]],
    palette: tuple[str, ...],
) -> dict[str, object]:
    data = apply_dashboard_filters(
        workflow["cleaned"].data,
        category_filters,
        date_filters,
    )
    filtered_profile = profile_data(data)
    results = compute_results(data, filtered_profile, workflow["plan"])
    scope = f"{len(data):,} filtered cleaned rows from {workflow['file_name']}"
    insights = (
        verify_insights(build_insights(results, scope), results)
        if not data.empty
        else []
    )
    charts = build_figures(data, results, workflow["charts"], palette=palette)
    return {
        "data": data,
        "profile": filtered_profile,
        "results": results,
        "insights": insights,
        "charts": charts,
        "scope": scope,
        "category_filters": category_filters,
        "date_filters": date_filters,
    }


def _render_stage_strip() -> None:
    labels = [
        ("01", "Profile"),
        ("02", "Clean"),
        ("03", "Plan"),
        ("04", "Analyze"),
        ("05", "Visualize"),
        ("06", "Insights"),
        ("07", "Verify"),
    ]
    items = "".join(
        f'<div class="stage-item"><b>{number}</b>{label}</div>'
        for number, label in labels
    )
    st.markdown(f'<div class="stage-list">{items}</div>', unsafe_allow_html=True)


def _render_overview(workflow: dict[str, object] | None, view: dict[str, object] | None) -> None:
    st.markdown('<div class="section-heading">Start a new analysis</div>', unsafe_allow_html=True)
    st.markdown(
        '<p class="section-copy">The model plans locally. Python computes all numbers and verifies the findings.</p>',
        unsafe_allow_html=True,
    )
    with st.form("analysis_upload_form"):
        uploaded_file = st.file_uploader(
            "Table, text file, or document",
            type=[suffix.lstrip(".") for suffix in sorted(SUPPORTED_UPLOAD_TYPES)],
            help="Tables: CSV, TSV, Excel, JSON, JSONL, and Parquet. Text: TXT, Markdown, PDF, and DOCX.",
        )
        business_goal = st.text_area(
            "Analysis objective (optional)",
            placeholder="Describe a question, hypothesis, comparison, or pattern you want to investigate.",
            max_chars=1000,
        )
        run_clicked = st.form_submit_button(
            "Run full analysis",
            type="primary",
            use_container_width=True,
        )

    if run_clicked:
        if uploaded_file is None:
            st.error("Choose a supported table or text document before starting the analysis.")
        else:
            st.session_state.pop("workflow_result", None)
            try:
                raw_data = read_upload(uploaded_file)
                with st.spinner("Running profile, clean, plan, analyze, visualize, insight, and verification stages..."):
                    result = run_workflow(raw_data, business_goal.strip())
                run_id = str(uuid4())
                workflow = {
                    **result,
                    "business_goal": business_goal.strip(),
                    "run_id": run_id,
                    "upload_signature": _upload_signature(uploaded_file),
                    "file_name": uploaded_file.name,
                }
                st.session_state["workflow_result"] = workflow
                try:
                    save_run(
                        run_id=run_id,
                        file_name=uploaded_file.name,
                        business_goal=business_goal.strip(),
                        profile=result["profile"],
                        plan=result["plan"],
                    )
                except sqlite3.Error as error:
                    st.warning(f"Analysis completed, but run history could not be saved: {error}")
                else:
                    st.success("All seven workflow stages completed.")
                st.rerun()
            except (ValueError, WorkflowConfigurationError) as error:
                st.error(f"Analysis could not be completed: {error}")

    if workflow is None:
        st.markdown(
            """
            <div class="empty-state">
                <strong>One workspace. Seven controlled stages.</strong><br>
                Upload a file and set an optional goal. The local model can choose
                analyses, but cannot run code or calculate results.
            </div>
            """,
            unsafe_allow_html=True,
        )
        _render_stage_strip()
        st.caption("Install Ollama and pull the model in the README before running the local planning stage.")
        return

    st.markdown('<div class="section-heading">Current analysis</div>', unsafe_allow_html=True)
    st.caption(f"{workflow['file_name']} · {view['scope'] if view else 'full cleaned dataset'}")
    columns = st.columns(4)
    columns[0].metric("Input rows", workflow["profile"].row_count)
    columns[1].metric("Input columns", workflow["profile"].column_count)
    columns[2].metric("Verified insights", len(view["insights"]) if view else 0)
    columns[3].metric("Cleaning changes", len(workflow["cleaned"].change_log))
    _render_stage_strip()
    st.info("Use the workspace navigation to inspect each stage, its outputs, and its audit trail.")


def _render_dashboard(view: dict[str, object], palette: tuple[str, ...]) -> None:
    profile = view["profile"]
    data = view["data"]
    kpis = [result for result in view["results"] if result.kind == "kpi"]
    scope = escape(str(view["scope"]))
    st.markdown(
        f"""
        <div class="bi-dashboard-header">
          <div>
            <div class="bi-dashboard-eyebrow">Performance overview</div>
            <div class="bi-dashboard-title">Your data, at a glance</div>
            <p class="bi-dashboard-scope">{scope} · filters recalculate metrics and charts</p>
          </div>
          <div class="bi-live-badge">● &nbsp; LIVE FILTERS</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    accents = palette
    if kpis:
        cards = "".join(
            (
                f'<div class="bi-kpi-card" style="--kpi-accent:{accents[index % len(accents)]}">'
                f'<div class="bi-kpi-label">{escape(result.title)}</div>'
                f'<div class="bi-kpi-value">{escape(_format_value(result.value))}</div>'
                "</div>"
            )
            for index, result in enumerate(kpis)
        )
        st.markdown(f'<div class="bi-kpi-grid">{cards}</div>', unsafe_allow_html=True)

    summary_columns = st.columns(3)
    summary_columns[0].metric("Filtered records", f"{profile.row_count:,}")
    summary_columns[1].metric("Data fields", f"{profile.column_count:,}")
    summary_columns[2].metric("Verified insights", f"{len(view['insights']):,}")

    st.markdown('<div class="bi-section-title">Explore the metrics</div>', unsafe_allow_html=True)
    if data.empty:
        st.warning("These filters return no records. Broaden or clear the current filters.")
    elif view["charts"]:
        chart_columns = st.columns(2)
        for index, (spec, figure) in enumerate(view["charts"]):
            with chart_columns[index % 2]:
                with st.container(border=True):
                    st.plotly_chart(
                        figure,
                        use_container_width=True,
                        config={"displaylogo": False, "scrollZoom": True},
                    )
    else:
        st.info("The selected data does not support a meaningful chart.")

    insights = view["insights"]
    if insights:
        st.markdown('<div class="bi-section-title">Verified highlights</div>', unsafe_allow_html=True)
        insight_columns = st.columns(min(2, len(insights)))
        for index, insight in enumerate(insights[:4]):
            with insight_columns[index % len(insight_columns)]:
                st.markdown(
                    (
                        '<div class="bi-insight-card">'
                        f'<p class="bi-insight-title">{escape(insight.title)} · '
                        f'{escape(_format_value(insight.value))}</p>'
                        f'<p class="bi-insight-copy">{escape(insight.why_it_matters)}</p>'
                        "</div>"
                    ),
                    unsafe_allow_html=True,
                )

    with st.expander("Explore and export filtered data", expanded=False):
        st.caption(f"Showing up to 500 of {len(data):,} filtered rows.")
        st.dataframe(data.head(500), use_container_width=True)
        st.download_button(
            "Download filtered CSV",
            data.to_csv(index=False).encode("utf-8"),
            file_name="filtered_analysis_data.csv",
            mime="text/csv",
            key="download_filtered_dashboard_data",
        )


def _render_profile(workflow: dict[str, object]) -> None:
    profile: DataProfile = workflow["profile"]
    overview_tab, schema_tab, detail_tab = st.tabs(
        ["Quality overview", "Column schema", "Automated EDA"]
    )
    with overview_tab:
        columns = st.columns(4)
        columns[0].metric("Rows", profile.row_count)
        columns[1].metric("Columns", profile.column_count)
        columns[2].metric("Missing cells", profile.missing_cells)
        columns[3].metric("Duplicate rows", profile.duplicate_rows)
        st.caption("Outliers use the 1.5 x IQR rule and are flagged for review, never deleted.")
    with schema_tab:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Column": column.name,
                        "Detected type": column.semantic_type,
                        "Pandas dtype": column.dtype,
                        "Missing": column.missing_count,
                        "Missing %": round(column.missing_percent, 2),
                        "Distinct": column.distinct_count,
                        "Outliers": column.outlier_count,
                    }
                    for column in profile.columns
                ]
            ),
            use_container_width=True,
        )
    with detail_tab:
        st.write("Generate a deeper, downloadable ydata-profiling report for the original upload.")
        profile_key = f"detailed_profile_{workflow['upload_signature']}"
        if st.button("Generate detailed profile", key="generate_detailed_profile"):
            try:
                from ydata_profiling import ProfileReport

                with st.spinner("Building the detailed data-quality report..."):
                    report = ProfileReport(
                        workflow["raw_data"],
                        title=f"Data quality profile - {workflow['file_name']}",
                        minimal=True,
                        progress_bar=False,
                    )
                    st.session_state[profile_key] = report.to_html()
            except (ImportError, MemoryError, TypeError, ValueError) as error:
                st.error(f"Could not generate the detailed profile: {error}")
        if profile_key in st.session_state:
            st.download_button(
                "Download detailed profile",
                st.session_state[profile_key],
                file_name="data_quality_profile.html",
                mime="text/html",
                key="download_detailed_profile",
            )


def _render_cleaning(workflow: dict[str, object]) -> None:
    cleaned = workflow["cleaned"]
    data_tab, audit_tab, validation_tab = st.tabs(
        ["Cleaned dataset", "Change log", "Validation"]
    )
    with data_tab:
        st.caption(f"{len(cleaned.data):,} rows x {len(cleaned.data.columns):,} columns after cleaning.")
        st.dataframe(cleaned.data.head(500), use_container_width=True)
        st.download_button(
            "Download cleaned CSV",
            cleaned.data.to_csv(index=False).encode("utf-8"),
            file_name=f"{Path(workflow['file_name']).stem}_cleaned.csv",
            mime="text/csv",
        )
    with audit_tab:
        if cleaned.change_log:
            st.dataframe(
                pd.DataFrame([entry.to_dict() for entry in cleaned.change_log]),
                use_container_width=True,
            )
        else:
            st.info("No cleaning changes were needed.")
    with validation_tab:
        st.success("The cleaned dataset passed Pandera schema validation.")
        st.write(
            "Missing IDs and free-text values remain unchanged. Numeric outliers are retained and flagged in the profile and cleaning log."
        )


def _render_plan(workflow: dict[str, object]) -> None:
    plan = workflow["plan"]
    goal_tab, kpi_tab, question_tab, governance_tab = st.tabs(
        ["Objective & summary", "Summary measures", "Questions", "Model boundaries"]
    )
    with goal_tab:
        st.markdown("#### Analysis objective")
        st.write(workflow["business_goal"] or "General exploration; no specific goal was supplied.")
        st.markdown("#### Planning summary")
        st.write(plan.summary)
    with kpi_tab:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Measure": item.label,
                        "Measure": item.column or "Rows",
                        "Aggregation": item.aggregation,
                    }
                    for item in plan.kpis
                ]
            ),
            use_container_width=True,
        )
    with question_tab:
        for index, question in enumerate(plan.questions, start=1):
            st.markdown(f"**Q{index}**  {question}")
    with governance_tab:
        st.markdown(
            """
            - The local model receives the schema, bounded summary statistics, five sample rows, and the optional analysis objective.
            - It can return only validated summary measure, column, and predefined-function selections.
            - It cannot execute code, submit SQL, or calculate result values.
            - Numeric results are calculated locally by fixed Python/DuckDB functions.
            """
        )
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Function": item.kind,
                        "Measure": item.metric,
                        "Segment / date": item.group_by or item.date_column or "",
                        "Comparison": item.second_metric or "",
                        "Aggregation": item.aggregation,
                    }
                    for item in plan.analyses
                ]
            ),
            use_container_width=True,
        )


def _render_analysis(view: dict[str, object]) -> None:
    results = view["results"]
    kpi_tab, operations_tab, quality_tab = st.tabs(
        ["Summary measures", "Analysis outputs", "Scope & quality"]
    )
    with kpi_tab:
        kpis = [result for result in results if result.kind == "kpi"]
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Summary measure": item.title,
                        "Value": item.value,
                        "Column": item.facts.get("column"),
                        "Aggregation": item.facts.get("aggregation"),
                        "Non-missing observations": item.facts.get("non_null_count"),
                    }
                    for item in kpis
                ]
            ),
            use_container_width=True,
        )
    with operations_tab:
        rows = []
        for result in results:
            if result.kind in {"kpi", "quality"}:
                continue
            rows.append(
                {
                    "Result": result.result_id,
                    "Function": result.kind,
                    "Finding": result.title,
                    "Value": result.value,
                    "Evidence": str(result.facts),
                }
            )
        st.dataframe(pd.DataFrame(rows), use_container_width=True)
        correlation_results = [result for result in results if result.kind == "correlation"]
        if correlation_results:
            st.caption("Correlation measures association only and does not establish causation.")
    with quality_tab:
        st.caption(view["scope"])
        st.dataframe(
            pd.DataFrame([results[-1].facts]),
            use_container_width=True,
        )


def _render_visualizations(view: dict[str, object], workflow: dict[str, object]) -> None:
    charts_tab, rationale_tab = st.tabs(["Interactive charts", "Chart selection"])
    with charts_tab:
        if view["data"].empty:
            st.warning("No records match the current filters.")
        elif not view["charts"]:
            st.info("No meaningful charts were selected for this dataset and plan.")
        else:
            for index in range(0, len(view["charts"]), 2):
                columns = st.columns(2)
                for offset, (spec, figure) in enumerate(view["charts"][index : index + 2]):
                    columns[offset].plotly_chart(
                        figure,
                        use_container_width=True,
                        config={"displaylogo": False, "scrollZoom": True},
                    )
    with rationale_tab:
        st.caption("Chart choices use column types and the validated analysis plan; ID columns are excluded.")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Chart": spec.kind,
                        "Measure": spec.metric,
                        "Grouping / date": spec.group_by or spec.date_column or "",
                        "Comparison": spec.second_metric or "",
                    }
                    for spec in workflow["charts"]
                ]
            ),
            use_container_width=True,
        )


def _render_insights(view: dict[str, object]) -> None:
    findings_tab, evidence_tab = st.tabs(["Verified insights", "Evidence register"])
    with findings_tab:
        if not view["insights"]:
            st.info("There is not enough data under these filters to produce verified insights.")
        else:
            st.success(f"{len(view['insights'])} insight(s) verified against computed results.")
            for insight in view["insights"]:
                with st.container(border=True):
                    st.markdown(f"#### {insight.title}")
                    metric_column, content_column = st.columns([1, 3])
                    metric_column.metric(insight.evidence_label, _format_value(insight.value))
                    content_column.markdown(f"**Why it matters**  \n{insight.why_it_matters}")
                    content_column.markdown(
                        f"**Recommended action**  \n{insight.recommended_action}"
                    )
                    st.caption(
                        f"Verified · {insight.result_id} · Computed on {insight.data_scope}"
                    )
    with evidence_tab:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Insight": insight.title,
                        "Source result": insight.result_id,
                        "Evidence field": insight.evidence_key,
                        "Verified value": insight.value,
                        "Data scope": insight.data_scope,
                        "Status": "Verified" if insight.verified else "Not verified",
                    }
                    for insight in view["insights"]
                ]
            ),
            use_container_width=True,
        )


def _render_verification_report(
    workflow: dict[str, object],
    view: dict[str, object],
) -> None:
    verification_tab, report_tab = st.tabs(["Verification", "HTML report"])
    with verification_tab:
        verified_count = sum(insight.verified for insight in view["insights"])
        st.metric("Verified insight values", f"{verified_count}/{len(view['insights'])}")
        if verified_count == len(view["insights"]) and view["insights"]:
            st.success("Every displayed insight value matches its referenced computed result.")
        elif not view["insights"]:
            st.info("No insight values are available to verify for the current scope.")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Insight": insight.title,
                        "Source": insight.result_id,
                        "Field": insight.evidence_key,
                        "Displayed value": insight.value,
                        "Verified": insight.verified,
                    }
                    for insight in view["insights"]
                ]
            ),
            use_container_width=True,
        )
    with report_tab:
        st.caption("The report includes the current filter scope, verified insights, charts, data quality, and cleaning log.")
        report_key = f"html_report_{workflow['run_id']}"
        signature = repr(
            (
                view["scope"],
                view["category_filters"],
                view["date_filters"],
            )
        )
        signature_key = f"{report_key}_signature"
        if st.session_state.get(signature_key) != signature:
            st.session_state.pop(report_key, None)
        if st.button("Prepare standalone HTML report", key="prepare_html_report"):
            with st.spinner("Building the report with interactive charts..."):
                st.session_state[report_key] = render_html_report(
                    file_name=workflow["file_name"],
                    business_goal=workflow["business_goal"],
                    profile=workflow["profile"],
                    cleaned=workflow["cleaned"],
                    results=view["results"],
                    insights=view["insights"],
                    figures=view["charts"],
                    data_scope=view["scope"],
                )
                st.session_state[signature_key] = signature
        if report_key in st.session_state:
            st.download_button(
                "Download HTML report",
                st.session_state[report_key],
                file_name=f"{Path(workflow['file_name']).stem}_analysis_report.html",
                mime="text/html",
                key="download_html_report",
            )


def _render_recent_runs() -> None:
    st.markdown('<div class="sidebar-label">Recent runs</div>', unsafe_allow_html=True)
    try:
        runs = recent_runs(limit=4)
    except sqlite3.Error as error:
        st.error(f"Run history is unavailable: {error}")
        return
    if not runs:
        st.caption("No completed analyses yet.")
        return
    for run in runs:
        st.text(str(run["file_name"]))
        st.caption(
            f"{run['created_at'][:16]} · {run['row_count']:,} rows · {run['column_count']} columns"
        )


workflow_result = st.session_state.get("workflow_result")
sidebar_filter_state = None
with st.sidebar:
    st.markdown(
        """
        <div class="brand-mark">DA</div>
        <div class="sidebar-title">Data Analyst Agent</div>
        <p class="sidebar-copy">A private, auditable analytics workspace.</p>
        <div class="sidebar-label">Workspace</div>
        """,
        unsafe_allow_html=True,
    )
    current_page = st.radio(
        "Workspace navigation",
        PAGES,
        label_visibility="collapsed",
        key="workspace_page",
    )
    st.markdown('<div class="sidebar-label">Report colors</div>', unsafe_allow_html=True)
    st.selectbox(
        "Choose a dashboard color scheme",
        color_scheme_names,
        index=color_scheme_names.index(selected_color_scheme_name),
        label_visibility="collapsed",
        key="dashboard_color_scheme",
        help="Changes the accent colors and chart palette throughout the workspace.",
    )
    st.markdown('<div class="sidebar-label">Analysis stages</div>', unsafe_allow_html=True)
    st.caption("01 Profile  /  02 Clean  /  03 Plan  /  04 Analyze")
    st.caption("05 Visualize  /  06 Insights  /  07 Verify")
    st.markdown('<div class="sidebar-label">Local AI</div>', unsafe_allow_html=True)
    st.caption("Ollama planner · optional local PyTorch / Transformers models")
    if workflow_result is not None:
        st.markdown('<div class="sidebar-label">Dataset</div>', unsafe_allow_html=True)
        st.text(str(workflow_result["file_name"]))
        if current_page in FILTER_PAGES:
            sidebar_filter_state = _dashboard_filter_controls(
                workflow_result["cleaned"].data,
                workflow_result["profile"],
                workflow_result["run_id"],
            )
    _render_recent_runs()

page_label, page_title, page_description = PAGE_DETAILS[current_page]
st.markdown(
    f"""
    <div class="app-topline"><span>DA / ANALYTICS WORKSPACE</span><span>{page_label}</span></div>
    <div class="page-banner">
      <div class="page-eyebrow">{page_label}</div>
      <h1 class="page-title">{page_title}</h1>
      <p class="page-description">{page_description}</p>
    </div>
    """,
    unsafe_allow_html=True,
)

workflow_result = st.session_state.get("workflow_result")
view_context = None
if workflow_result is not None and current_page in FILTER_PAGES:
    view_context = _filtered_context(
        workflow_result,
        *sidebar_filter_state,
        palette=selected_color_scheme.chart_colors,
    )

if current_page == "Overview":
    _render_overview(workflow_result, view_context)
elif workflow_result is None:
    st.info("Start from Overview to run an analysis.")
elif current_page == "Dashboard":
    _render_dashboard(view_context, selected_color_scheme.chart_colors)
elif current_page == "Profile":
    _render_profile(workflow_result)
elif current_page == "Cleaning":
    _render_cleaning(workflow_result)
elif current_page == "Plan":
    _render_plan(workflow_result)
elif current_page == "Analysis":
    _render_analysis(view_context)
elif current_page == "Visualize":
    _render_visualizations(view_context, workflow_result)
elif current_page == "Insights":
    _render_insights(view_context)
elif current_page == "Verify & Report":
    _render_verification_report(workflow_result, view_context)
