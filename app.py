from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import pandas as pd
import plotly.io as pio
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from plotly.offline import get_plotlyjs

from data_analyst_agent.analysis import (
    build_insights,
    build_theme_dashboard_kpis,
    compute_results,
    verify_insights,
)
from data_analyst_agent.cleaning import CleanResult
from data_analyst_agent.ingestion import SUPPORTED_UPLOAD_TYPES, read_uploaded_data
from data_analyst_agent.models import AnalysisResult, ChartSpec, Insight
from data_analyst_agent.planning import WorkflowConfigurationError
from data_analyst_agent.powerbi_export import build_powerbi_project_zip
from data_analyst_agent.profiling import DataProfile, profile_data
from data_analyst_agent.reporting import render_html_report
from data_analyst_agent.storage import recent_runs, save_run
from data_analyst_agent.themes import (
    DASHBOARD_COLOR_SCHEMES,
    DEFAULT_COLOR_SCHEME,
)
from data_analyst_agent.visualization import (
    apply_dashboard_filters,
    apply_radial_chart_preference,
    build_figures,
    requested_soil_nutrient_radial_chart,
    split_dashboard_chart_specs,
)
from data_analyst_agent.workflow import WorkflowState, build_workflow

logger = logging.getLogger(__name__)
FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_ACTIVE_RUNS = 10
STAGE_ORDER = (
    ("profile", "Profile data"),
    ("clean", "Clean and validate"),
    ("plan", "Plan analysis"),
    ("analyze", "Compute analysis"),
    ("visualize", "Build visualizations"),
    ("insights", "Generate insights"),
    ("verify", "Verify evidence"),
)


@dataclass
class AnalysisSession:
    file_name: str
    business_goal: str
    workflow: WorkflowState
    stage_durations_ms: dict[str, int]
    history_warning: str | None = None


class DashboardRequest(BaseModel):
    category_filters: dict[str, list[Any]] = Field(default_factory=dict)
    date_filters: dict[str, list[date]] = Field(default_factory=dict)
    color_scheme: str = DEFAULT_COLOR_SCHEME
    chart_colors: list[str] | None = None
    include_radial_charts: bool = False

    @field_validator("chart_colors")
    @classmethod
    def validate_chart_colors(cls, colors: list[str] | None) -> list[str] | None:
        if colors is not None and (
            len(colors) != 5
            or any(re.fullmatch(r"#[0-9a-fA-F]{6}", color) is None for color in colors)
        ):
            raise ValueError("Provide exactly five chart colors as six-digit hex values.")
        return colors


_sessions: OrderedDict[str, AnalysisSession] = OrderedDict()
_sessions_lock = threading.Lock()

app = FastAPI(
    title="Data Analyst Agent",
    description="Local-first, auditable data analysis and visualization.",
    version="2.0.0",
)


def _read_file(upload: UploadFile, limit: int = MAX_UPLOAD_BYTES) -> bytes:
    content = upload.file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"{upload.filename or 'File'} exceeds the {limit // (1024 * 1024)} MB upload limit.",
        )
    return content


def _execute_workflow(data: pd.DataFrame, business_goal: str) -> tuple[WorkflowState, dict[str, int]]:
    state: WorkflowState = {"raw_data": data, "business_goal": business_goal}
    durations: dict[str, int] = {}
    previous = perf_counter()
    for update in build_workflow().stream(state, stream_mode="updates"):
        for stage_name, values in update.items():
            now = perf_counter()
            durations[stage_name] = round((now - previous) * 1000)
            previous = now
            state.update(values)

    missing_stages = {stage for stage, _ in STAGE_ORDER} - durations.keys()
    if missing_stages:
        raise RuntimeError(
            "Workflow ended before completing stages: " + ", ".join(sorted(missing_stages))
        )
    return state, durations


def _store_session(run_id: str, session: AnalysisSession) -> None:
    with _sessions_lock:
        _sessions[run_id] = session
        _sessions.move_to_end(run_id)
        while len(_sessions) > MAX_ACTIVE_RUNS:
            _sessions.popitem(last=False)


def _get_session(run_id: str) -> AnalysisSession:
    with _sessions_lock:
        session = _sessions.get(run_id)
        if session is not None:
            _sessions.move_to_end(run_id)
    if session is None:
        raise HTTPException(
            status_code=404,
            detail="This analysis is no longer available in memory. Upload the file and run it again.",
        )
    return session


def _records(data: pd.DataFrame, limit: int = 500) -> list[dict[str, Any]]:
    serialized = data.head(limit).to_json(
        orient="records",
        date_format="iso",
        date_unit="ms",
        default_handler=str,
    )
    return json.loads(serialized)


def _analysis_results(results: list[AnalysisResult]) -> list[dict[str, Any]]:
    return [asdict(result) for result in results]


def _insights(insights: list[Insight]) -> list[dict[str, Any]]:
    return [asdict(insight) for insight in insights]


def _figure_payload(figures: list[tuple[Any, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "spec": asdict(spec),
            "figure": json.loads(pio.to_json(figure, validate=True)),
        }
        for spec, figure in figures
    ]


def _filter_metadata(data: pd.DataFrame, profile: DataProfile) -> dict[str, Any]:
    category_options: dict[str, list[str]] = {}
    date_ranges: dict[str, list[str]] = {}
    for column in profile.columns:
        series = data[column.name]
        if column.semantic_type == "categorical":
            category_options[column.name] = [
                str(value) for value in series.value_counts(dropna=True).head(100).index
            ]
        elif column.semantic_type == "date":
            dates = pd.to_datetime(series, errors="coerce").dropna()
            if not dates.empty:
                date_ranges[column.name] = [
                    dates.min().date().isoformat(),
                    dates.max().date().isoformat(),
                ]
    return {"category_options": category_options, "date_ranges": date_ranges}


def _session_payload(run_id: str, session: AnalysisSession) -> dict[str, Any]:
    state = session.workflow
    cleaned: CleanResult = state["cleaned"]
    profile: DataProfile = state["profile"]
    return {
        "run_id": run_id,
        "file_name": session.file_name,
        "business_goal": session.business_goal,
        "profile": profile.to_dict(),
        "cleaning": {
            "row_count": len(cleaned.data),
            "column_count": len(cleaned.data.columns),
            "change_log": [entry.to_dict() for entry in cleaned.change_log],
            "validation": "passed",
            "preview": _records(cleaned.data),
        },
        "plan": asdict(state["plan"]),
        "results": _analysis_results(state["results"]),
        "charts": _figure_payload(
            build_figures(
                cleaned.data,
                state["results"],
                state["charts"],
                palette=DASHBOARD_COLOR_SCHEMES[DEFAULT_COLOR_SCHEME].chart_colors,
            )
        ),
        "insights": _insights(state["verified_insights"]),
        "stages": [
            {
                "id": stage,
                "label": label,
                "status": "complete",
                "duration_ms": session.stage_durations_ms[stage],
            }
            for stage, label in STAGE_ORDER
        ],
        "total_duration_ms": sum(session.stage_durations_ms.values()),
        "history_warning": session.history_warning,
        "filters": _filter_metadata(cleaned.data, profile),
    }


def _validate_dashboard_request(
    session: AnalysisSession,
    request: DashboardRequest,
) -> None:
    if request.color_scheme not in DASHBOARD_COLOR_SCHEMES:
        raise HTTPException(status_code=422, detail="Choose a supported color scheme.")
    schema = {
        column.name: column.semantic_type
        for column in session.workflow["profile"].columns
    }
    for column in request.category_filters:
        if schema.get(column) != "categorical":
            raise HTTPException(
                status_code=422,
                detail=f"{column!r} is not a categorical filter in this dataset.",
            )
    for column, bounds in request.date_filters.items():
        if schema.get(column) != "date" or len(bounds) != 2:
            raise HTTPException(
                status_code=422,
                detail=f"{column!r} needs a valid date-column range.",
            )
        if bounds[0] > bounds[1]:
            raise HTTPException(status_code=422, detail=f"Date range for {column!r} is reversed.")


def _filtered_dashboard(
    session: AnalysisSession,
    request: DashboardRequest,
) -> dict[str, Any]:
    _validate_dashboard_request(session, request)
    color_scheme = DASHBOARD_COLOR_SCHEMES[request.color_scheme]
    state = session.workflow
    cleaned = state["cleaned"].data
    category_filters = {
        column: values for column, values in request.category_filters.items()
    }
    date_filters = {
        column: (bounds[0], bounds[1])
        for column, bounds in request.date_filters.items()
    }
    filtered = apply_dashboard_filters(cleaned, category_filters, date_filters)
    profile = profile_data(filtered)
    results = compute_results(filtered, profile, state["plan"])
    scope = f"{len(filtered):,} filtered cleaned rows from {session.file_name}"
    insights = (
        verify_insights(build_insights(results, scope), results)
        if not filtered.empty
        else []
    )
    chart_specs = _dashboard_chart_specs(
        session,
        request.include_radial_charts,
    )
    figures = build_figures(
        filtered,
        results,
        chart_specs,
        palette=tuple(request.chart_colors or color_scheme.chart_colors),
        reference_data=cleaned,
    )
    chart_payload = _figure_payload(figures)
    rendered_chart_specs = [spec for spec, _ in figures]
    theme_context = " ".join(
        (session.file_name, session.business_goal, state["plan"].summary)
    )
    overview_specs, theme_groups = split_dashboard_chart_specs(
        rendered_chart_specs,
        context=theme_context,
    )
    dashboard_pages = [
        {
            "id": "overview",
            "title": "Overview",
            "description": "Key measures, record coverage, and verified insights.",
            "chart_ids": [spec.result_id for spec in overview_specs],
            "kpis": [
                {
                    "label": result.title,
                    "value": result.value,
                    "detail": (
                        f"{result.facts.get('aggregation', 'count')} · "
                        f"{result.facts.get('non_null_count', 0)} observations"
                    ),
                }
                for result in results
                if result.kind == "kpi"
            ][:4],
        }
    ]
    dashboard_pages.extend(
        {
            "id": page_id,
            "title": title,
            "description": description,
            "chart_ids": [spec.result_id for spec in specs],
            "kpis": build_theme_dashboard_kpis(specs, results),
        }
        for page_id, title, description, specs in theme_groups
    )
    return {
        "row_count": len(filtered),
        "scope": scope,
        "analysis_context": state["plan"].summary,
        "profile": profile.to_dict(),
        "results": _analysis_results(results),
        "insights": _insights(insights),
        "charts": chart_payload,
        "dashboard_pages": dashboard_pages,
        "preview": _records(filtered),
        "color_scheme": request.color_scheme,
        "include_radial_charts": request.include_radial_charts,
    }


def _dashboard_chart_specs(
    session: AnalysisSession,
    include_radial_charts: bool,
) -> list[ChartSpec]:
    state = session.workflow
    chart_specs = apply_radial_chart_preference(
        state["charts"],
        include_radial_charts,
    )
    requested_chart = requested_soil_nutrient_radial_chart(
        state["profile"],
        session.business_goal,
    )
    if requested_chart is not None:
        chart_specs.insert(0, requested_chart)
    return chart_specs


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/assets/plotly.min.js")
def plotly_bundle() -> Response:
    return Response(get_plotlyjs(), media_type="application/javascript")


app.mount("/assets", StaticFiles(directory=FRONTEND_DIR), name="assets")


@app.get("/api/color-schemes")
def color_schemes() -> dict[str, Any]:
    return {
        "default": DEFAULT_COLOR_SCHEME,
        "schemes": {
            name: {
                "accent": scheme.accent,
                "secondary": scheme.secondary,
                "soft": scheme.soft,
                "border": scheme.border,
                "chart_colors": list(scheme.chart_colors),
            }
            for name, scheme in DASHBOARD_COLOR_SCHEMES.items()
        },
    }


@app.get("/api/history")
def history() -> list[dict[str, object]]:
    return recent_runs(limit=20)


@app.post("/api/runs", status_code=201)
def create_analysis(
    file: UploadFile = File(...),
    business_goal: str = Form(default="", max_length=1000),
) -> dict[str, Any]:
    file_name = file.filename or "upload"
    if Path(file_name).suffix.lower() not in SUPPORTED_UPLOAD_TYPES:
        supported = ", ".join(sorted(SUPPORTED_UPLOAD_TYPES))
        raise HTTPException(status_code=422, detail=f"Supported file types: {supported}.")
    content = _read_file(file)
    try:
        raw_data = read_uploaded_data(file_name, content)
        workflow, durations = _execute_workflow(raw_data, business_goal.strip())
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except WorkflowConfigurationError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    run_id = str(uuid4())
    session = AnalysisSession(
        file_name=file_name,
        business_goal=business_goal.strip(),
        workflow=workflow,
        stage_durations_ms=durations,
    )
    try:
        save_run(
            run_id=run_id,
            file_name=file_name,
            business_goal=business_goal.strip(),
            profile=workflow["profile"],
            plan=workflow["plan"],
        )
    except sqlite3.Error as error:
        logger.exception("Analysis completed but history could not be saved.")
        session.history_warning = str(error)
    _store_session(run_id, session)
    return _session_payload(run_id, session)


@app.get("/api/runs/{run_id}")
def get_analysis(run_id: str) -> dict[str, Any]:
    return _session_payload(run_id, _get_session(run_id))


@app.post("/api/runs/{run_id}/dashboard")
def get_dashboard(
    run_id: str,
    request: DashboardRequest,
) -> dict[str, Any]:
    return _filtered_dashboard(_get_session(run_id), request)


@app.get("/api/runs/{run_id}/cleaned.csv")
def download_cleaned_csv(run_id: str) -> Response:
    session = _get_session(run_id)
    file_name = Path(session.file_name).stem + "_cleaned.csv"
    content = session.workflow["cleaned"].data.to_csv(index=False)
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


@app.post("/api/runs/{run_id}/report", response_class=HTMLResponse)
def download_report(run_id: str, request: DashboardRequest) -> HTMLResponse:
    session = _get_session(run_id)
    dashboard = _filtered_dashboard(session, request)
    filtered_data = apply_dashboard_filters(
        session.workflow["cleaned"].data,
        request.category_filters,
        {
            column: (bounds[0], bounds[1])
            for column, bounds in request.date_filters.items()
        },
    )
    color_scheme = DASHBOARD_COLOR_SCHEMES[request.color_scheme]
    chart_palette = tuple(request.chart_colors or color_scheme.chart_colors)
    figures = build_figures(
        filtered_data,
        session.workflow["results"],
        _dashboard_chart_specs(session, request.include_radial_charts),
        palette=chart_palette,
        reference_data=session.workflow["cleaned"].data,
    )
    html = render_html_report(
        file_name=session.file_name,
        business_goal=session.business_goal,
        profile=session.workflow["profile"],
        cleaned=session.workflow["cleaned"],
        results=[
            AnalysisResult(**result)
            for result in dashboard["results"]
        ],
        insights=[Insight(**insight) for insight in dashboard["insights"]],
        figures=figures,
        data_scope=dashboard["scope"],
    )
    return HTMLResponse(html)


@app.post("/api/runs/{run_id}/powerbi")
def download_powerbi_project(run_id: str, request: DashboardRequest) -> Response:
    session = _get_session(run_id)
    _validate_dashboard_request(session, request)
    cleaned_data = session.workflow["cleaned"].data
    filter_metadata = _filter_metadata(cleaned_data, session.workflow["profile"])
    filter_columns = [
        *filter_metadata["category_options"],
        *filter_metadata["date_ranges"],
    ]
    color_scheme = DASHBOARD_COLOR_SCHEMES[request.color_scheme]
    project = build_powerbi_project_zip(
        data=cleaned_data,
        plan=session.workflow["plan"],
        chart_specs=apply_radial_chart_preference(
            session.workflow["charts"],
            request.include_radial_charts,
        ),
        filter_columns=filter_columns,
        file_name=session.file_name,
        chart_colors=tuple(request.chart_colors or color_scheme.chart_colors),
        context=session.business_goal,
    )
    export_name = re.sub(
        r"[^A-Za-z0-9_-]+",
        "_",
        Path(session.file_name).stem,
    ).strip("_-")[:48] or "dashboard"
    return Response(
        project,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{export_name}_powerbi_project.zip"'
        },
    )


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
