from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import plotly.graph_objects as go
import plotly.io as pio
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from data_analyst_agent.cleaning import CleanResult
from data_analyst_agent.models import AnalysisResult, Insight
from data_analyst_agent.profiling import DataProfile
from data_analyst_agent.visualization import ChartSpec

_TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"


def _format_number(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:,.2f}" if isinstance(value, float) else f"{value:,}"
    return str(value)


def render_html_report(
    file_name: str,
    business_goal: str,
    profile: DataProfile,
    cleaned: CleanResult,
    results: list[AnalysisResult],
    insights: list[Insight],
    figures: list[tuple[ChartSpec, go.Figure]],
    data_scope: str,
) -> str:
    verified_insights = [insight for insight in insights if insight.verified]
    chart_html: list[Markup] = []
    for index, (_, figure) in enumerate(figures):
        fragment = pio.to_html(
            figure,
            full_html=False,
            include_plotlyjs=(index == 0),
            config={"responsive": True, "displaylogo": False},
        )
        chart_html.append(Markup(fragment))

    environment = Environment(
        loader=FileSystemLoader(_TEMPLATE_DIR),
        autoescape=select_autoescape(("html", "xml")),
    )
    template = environment.get_template("report.html")
    return template.render(
        file_name=file_name,
        business_goal=business_goal or "General data exploration",
        data_scope=data_scope,
        profile=profile,
        kpis=[result for result in results if result.kind == "kpi"],
        insights=verified_insights,
        cleaning_log=[asdict(entry) for entry in cleaned.change_log],
        charts=chart_html,
        format_number=_format_number,
    )
