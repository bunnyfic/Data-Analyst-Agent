from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from data_analyst_agent.models import AnalysisPlan, AnalysisResult, ChartSpec
from data_analyst_agent.profiling import DataProfile, display_column_name

_PALETTE = ["#2468a2", "#16a6a1", "#8b67b8", "#dc8e42", "#cf5d79"]
_DASHBOARD_THEMES = (
    (
        "agriculture_environment",
        "Agriculture & environment",
        "Explore crop, soil, weather, and growing-condition patterns.",
        {
            "agriculture", "crop", "soil", "yield", "harvest", "farm", "field",
            "rainfall", "rain", "fertilizer", "irrigation", "temperature",
            "humidity", "nutrient", "pesticide",
        },
    ),
    (
        "health_outcomes",
        "Health & outcomes",
        "Explore clinical measures, conditions, and health outcomes.",
        {
            "health", "medical", "patient", "diagnosis", "disease", "clinical",
            "treatment", "symptom", "pcos", "bmi", "blood", "glucose",
            "hospital", "mortality", "survival", "testosterone", "outcome",
        },
    ),
    (
        "sales_revenue",
        "Sales & revenue",
        "Explore revenue, costs, orders, and transaction performance.",
        {
            "sales", "sale", "revenue", "profit", "price", "cost", "amount",
            "payment", "invoice", "order", "transaction", "discount", "margin",
            "quantity", "salary", "expense", "balance", "retail",
        },
    ),
    (
        "people_customers",
        "People & customers",
        "Explore customer, patient, employee, and demographic patterns.",
        {
            "customer", "customerid", "client", "patient", "user", "employee",
            "staff", "age", "gender", "sex", "person", "student", "member",
            "demographic", "household",
        },
    ),
    (
        "products_inventory",
        "Products & inventory",
        "Explore products, items, stock, and inventory patterns.",
        {
            "product", "item", "stock", "stockcode", "inventory", "sku",
            "brand", "model", "description",
        },
    ),
    (
        "geography",
        "Geography",
        "Explore how measures vary by place or region.",
        {
            "region", "country", "state", "province", "city", "location",
            "district", "county", "latitude", "longitude", "postal", "postcode",
            "zip", "territory", "address", "geography",
        },
    ),
    (
        "education_services",
        "Education & services",
        "Explore schools, education, and public-service measures.",
        {
            "school", "college", "kindergarten", "education", "classroom",
            "student", "pupil", "tuition", "attendance",
        },
    ),
)
_FALLBACK_DASHBOARD_THEME = (
    "dataset_insights",
    "Dataset insights",
    "Explore patterns across the available measures and categories.",
)
_SOIL_NUTRIENT_FIELD_TERMS = {
    "b", "boron", "c", "carbon", "ca", "calcium", "cl", "chlorine",
    "co", "cobalt", "cu", "copper", "fe", "iron", "k", "potassium",
    "mg", "magnesium", "mn", "manganese", "mo", "molybdenum", "n",
    "nitrogen", "na", "sodium", "ni", "nickel", "p", "phosphorus",
    "phosphate", "s", "sulfur", "sulphur", "zn", "zinc",
}


def _matching_dashboard_themes(value: str) -> set[str]:
    camel_split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)
    tokens = set(re.findall(r"[a-z0-9]+", camel_split.casefold()))
    return {
        page_id
        for page_id, _, _, keywords in _DASHBOARD_THEMES
        if tokens & keywords
    }


def group_chart_specs(
    chart_specs: Sequence[ChartSpec],
    context: str = "",
) -> list[tuple[str, str, str, list[ChartSpec]]]:
    context_themes = _matching_dashboard_themes(context)
    context_theme = next(iter(context_themes)) if len(context_themes) == 1 else None
    grouped: dict[str, list[ChartSpec]] = {
        page_id: [] for page_id, _, _, _ in _DASHBOARD_THEMES
    }
    grouped[_FALLBACK_DASHBOARD_THEME[0]] = []
    for spec in chart_specs:
        primary_columns = (
            (spec.group_by, spec.metric)
            if spec.kind == "segment"
            else (spec.metric,)
            if spec.kind == "frequency"
            else (spec.metric, spec.second_metric)
        )
        page_id = next(
            (
                theme_id
                for column in primary_columns
                if column
                for theme_id, _, _, _ in _DASHBOARD_THEMES
                if theme_id in _matching_dashboard_themes(column)
            ),
            context_theme or _FALLBACK_DASHBOARD_THEME[0],
        )
        grouped[page_id].append(spec)
    return [
        (page_id, title, description, grouped[page_id])
        for page_id, title, description, _ in _DASHBOARD_THEMES
        if grouped[page_id]
    ] + (
        [_FALLBACK_DASHBOARD_THEME + (grouped[_FALLBACK_DASHBOARD_THEME[0]],)]
        if grouped[_FALLBACK_DASHBOARD_THEME[0]]
        else []
    )


def split_dashboard_chart_specs(
    chart_specs: Sequence[ChartSpec],
    context: str = "",
) -> tuple[list[ChartSpec], list[tuple[str, str, str, list[ChartSpec]]]]:
    groups = group_chart_specs(chart_specs, context)
    if not groups:
        return [], []

    primary_chart = chart_specs[0]
    primary_group = next(
        group
        for group in groups
        if any(spec.result_id == primary_chart.result_id for spec in group[3])
    )
    overview_specs = featured_chart_specs(
        primary_group[3],
        limit=min(2, len(primary_group[3])),
    )
    if not overview_specs:
        return [], groups

    overview_ids = {spec.result_id for spec in overview_specs}
    remaining_groups = [
        (page_id, title, description, [
            spec
            for spec in specs
            if spec.result_id not in overview_ids or spec.metrics
        ])
        for page_id, title, description, specs in groups
    ]
    return overview_specs, [
        group for group in remaining_groups if group[3]
    ]


def featured_chart_specs(
    chart_specs: Sequence[ChartSpec],
    limit: int = 4,
) -> list[ChartSpec]:
    if limit <= 0:
        return []
    featured: list[ChartSpec] = []
    selected_kinds: set[str] = set()
    for spec in chart_specs:
        if spec.kind not in selected_kinds:
            featured.append(spec)
            selected_kinds.add(spec.kind)
            if len(featured) == limit:
                return featured
    for spec in chart_specs:
        if spec not in featured:
            featured.append(spec)
            if len(featured) == limit:
                break
    return featured


def make_chart_specs(
    profile: DataProfile,
    plan: AnalysisPlan,
    results: list[AnalysisResult],
) -> list[ChartSpec]:
    column_types = {column.name: column.semantic_type for column in profile.columns}
    columns = {column.name: column for column in profile.columns}
    result_by_id = {result.result_id: result for result in results}
    chart_specs: list[ChartSpec] = []

    for index, request in enumerate(plan.analyses, start=1):
        result_id = f"analysis_{index}"
        result = result_by_id.get(result_id)
        if result is None or result.kind not in {
            "segment",
            "trend",
            "correlation",
            "distribution",
            "frequency",
        }:
            continue
        expected_metric_type = "categorical" if request.kind == "frequency" else "numeric"
        if column_types.get(request.metric) != expected_metric_type:
            continue
        if request.kind == "segment" and column_types.get(request.group_by) != "categorical":
            continue
        if request.kind == "trend" and column_types.get(request.date_column) != "date":
            continue
        if request.kind == "correlation" and column_types.get(request.second_metric) != "numeric":
            continue
        column = columns[request.metric]
        if request.kind == "distribution":
            chart_type = "bar" if column.distinct_count <= 12 else "histogram"
        elif request.kind == "frequency":
            category_count = column.distinct_count + int(column.missing_count > 0)
            chart_type = (
                "pie"
                if category_count <= 5
                else "radial"
                if category_count <= 10
                else "bar"
            )
        else:
            chart_type = {
                "segment": "bar",
                "trend": "line",
                "correlation": "scatter",
            }[request.kind]
        chart_specs.append(
            ChartSpec(
                result_id=result_id,
                kind=request.kind,
                title=result.title,
                metric=request.metric,
                chart_type=chart_type,
                group_by=request.group_by,
                date_column=request.date_column,
                second_metric=request.second_metric,
                time_grain=request.time_grain,
            )
        )

    return chart_specs[:6]


def apply_radial_chart_preference(
    chart_specs: Sequence[ChartSpec],
    include_radial_charts: bool,
) -> list[ChartSpec]:
    if not include_radial_charts:
        return list(chart_specs)
    return [
        replace(spec, chart_type="radial")
        if spec.kind in {"frequency", "segment"}
        else spec
        for spec in chart_specs
    ]


def requested_soil_nutrient_radial_chart(
    profile: DataProfile,
    business_goal: str,
) -> ChartSpec | None:
    radial_request = re.search(
        r"\b(?:radial(?:\s+bar)?\s*charts?|radar(?:\s+chart)?|spider\s+chart)\b",
        business_goal,
        re.IGNORECASE,
    )
    soil_nutrient_request = (
        re.search(r"\bsoil\b", business_goal, re.IGNORECASE)
        and re.search(r"\bnutrients?\b", business_goal, re.IGNORECASE)
    )
    if not radial_request or not soil_nutrient_request:
        return None

    categorical = [
        column
        for column in profile.columns
        if column.semantic_type == "categorical" and column.distinct_count > 1
    ]
    crop_columns = [
        column
        for column in categorical
        if "crop" in _column_words(column.name)
    ]
    if len(crop_columns) == 1:
        group_column = crop_columns[0]
    elif len(categorical) == 1:
        group_column = categorical[0]
    else:
        label_columns = [
            column
            for column in categorical
            if _column_words(column.name) & {"class", "label", "species", "variety"}
        ]
        if len(label_columns) != 1:
            return None
        group_column = label_columns[0]

    metrics = tuple(
        column.name
        for column in profile.columns
        if column.semantic_type == "numeric"
        and _column_words(column.name) & _SOIL_NUTRIENT_FIELD_TERMS
    )
    if len(metrics) < 2:
        return None

    return ChartSpec(
        result_id="soil_nutrient_profile",
        kind="segment",
        title="Soil nutrient profile by crop",
        metric=metrics[0],
        chart_type="radial",
        group_by=group_column.name,
        metrics=metrics,
    )


def _column_words(name: str) -> set[str]:
    spaced_name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return set(re.findall(r"[a-z0-9]+", spaced_name.casefold().replace("_", " ")))


def apply_dashboard_filters(
    data: pd.DataFrame,
    category_filters: dict[str, list[Any]],
    date_filters: dict[str, tuple[date, date]],
) -> pd.DataFrame:
    mask = pd.Series(True, index=data.index)
    for column, selected in category_filters.items():
        if selected and column in data.columns:
            mask &= data[column].astype("string").isin(map(str, selected))
    for column, (start, end) in date_filters.items():
        if column not in data.columns:
            continue
        values = pd.to_datetime(data[column], errors="coerce").dt.date
        mask &= values.between(start, end)
    return data.loc[mask].copy()


def build_figures(
    data: pd.DataFrame,
    results: list[AnalysisResult],
    chart_specs: list[ChartSpec],
    palette: Sequence[str] | None = None,
    reference_data: pd.DataFrame | None = None,
) -> list[tuple[ChartSpec, go.Figure]]:
    result_by_id = {result.result_id: result for result in results}
    colors = list(palette or _PALETTE)
    figures: list[tuple[ChartSpec, go.Figure]] = []

    for spec in chart_specs:
        if spec.metrics:
            figure = _build_radial_profile_figure(
                data,
                reference_data if reference_data is not None else data,
                spec,
                colors,
            )
            if figure is not None:
                figures.append((spec, figure))
            continue
        result = result_by_id.get(spec.result_id)
        if result is None:
            continue
        if spec.kind == "segment":
            values = pd.DataFrame(result.rows)
            if values.empty:
                continue
            if spec.chart_type == "radial":
                figure = px.bar_polar(
                    values,
                    r="value",
                    theta="group",
                    color="group",
                    title=spec.title,
                    color_discrete_sequence=colors,
                )
                figure.update_layout(showlegend=False)
            else:
                figure = px.bar(
                    values,
                    x="group",
                    y="value",
                    color="group",
                    title=spec.title,
                    labels={
                        "group": display_column_name(spec.group_by or "Segment"),
                        "value": display_column_name(spec.metric),
                    },
                    color_discrete_sequence=colors,
                )
                figure.update_layout(showlegend=False)
        elif spec.kind == "trend":
            values = pd.DataFrame(result.rows)
            if values.empty:
                continue
            values["period"] = pd.to_datetime(values["period"])
            figure = px.line(
                values,
                x="period",
                y="value",
                title=spec.title,
                labels={"period": "Period", "value": display_column_name(spec.metric)},
                markers=True,
                color_discrete_sequence=colors,
            )
        elif spec.kind == "correlation":
            second_metric = spec.second_metric
            if second_metric is None or data.empty:
                continue
            figure = px.scatter(
                data,
                x=spec.metric,
                y=second_metric,
                title=spec.title,
                labels={
                    spec.metric: display_column_name(spec.metric),
                    second_metric: display_column_name(second_metric),
                },
                color_discrete_sequence=colors,
                opacity=0.72,
            )
        elif spec.kind == "distribution":
            if data.empty:
                continue
            numeric_values = data[spec.metric].dropna()
            if spec.chart_type == "bar":
                counts = (
                    numeric_values.value_counts(sort=False)
                    .sort_index()
                    .rename_axis("value")
                    .reset_index(name="records")
                )
                figure = px.bar(
                    counts,
                    x="value",
                    y="records",
                    title=f"Observed values of {display_column_name(spec.metric)}",
                    labels={"value": display_column_name(spec.metric), "records": "Records"},
                    color_discrete_sequence=colors,
                )
            else:
                figure = px.histogram(
                    data,
                    x=spec.metric,
                    title=spec.title,
                    labels={spec.metric: display_column_name(spec.metric)},
                    color_discrete_sequence=colors,
                )
        elif spec.kind == "frequency":
            values = pd.DataFrame(result.rows)
            if values.empty:
                continue
            if spec.chart_type == "pie":
                figure = px.pie(
                    values,
                    names="group",
                    values="value",
                    title=spec.title,
                    hole=0.42,
                    hover_data={"percent": ":.1f"},
                    color_discrete_sequence=colors,
                )
                figure.update_traces(textposition="inside", textinfo="label+percent")
            elif spec.chart_type == "radial":
                figure = px.bar_polar(
                    values,
                    r="value",
                    theta="group",
                    color="group",
                    title=spec.title,
                    color_discrete_sequence=colors,
                )
                figure.update_layout(showlegend=False)
            else:
                values = values.iloc[::-1]
                figure = px.bar(
                    values,
                    x="value",
                    y="group",
                    color="group",
                    title=spec.title,
                    labels={"group": display_column_name(spec.metric), "value": "Records"},
                    hover_data={"percent": ":.1f"},
                    color_discrete_sequence=colors,
                    orientation="h",
                )
                figure.update_layout(showlegend=False)
        else:
            continue

        figure.update_layout(
            template="plotly_white",
            margin={"l": 28, "r": 22, "t": 58, "b": 30},
            font={"color": "#61788b", "family": "Inter, Arial, sans-serif", "size": 12},
            title={"x": 0.04, "xanchor": "left", "font": {"size": 17, "color": "#173f5f"}},
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="#ffffff",
            hoverlabel={
                "bgcolor": "#173f5f",
                "bordercolor": "#173f5f",
                "font": {"color": "#ffffff", "family": "Inter, Arial, sans-serif"},
            },
            xaxis={"showgrid": False, "linecolor": "#e2e8f0", "zerolinecolor": "#e2e8f0"},
            yaxis={"gridcolor": "#edf1f7", "linecolor": "#e2e8f0", "zerolinecolor": "#e2e8f0"},
        )
        if spec.chart_type == "radial":
            figure.update_layout(
                polar={
                    "bgcolor": "#ffffff",
                    "radialaxis": {"gridcolor": "#edf1f7"},
                    "angularaxis": {"gridcolor": "#edf1f7"},
                }
            )
        figures.append((spec, figure))
    return figures


def _build_radial_profile_figure(
    data: pd.DataFrame,
    reference_data: pd.DataFrame,
    spec: ChartSpec,
    colors: Sequence[str],
) -> go.Figure | None:
    if data.empty or spec.group_by is None or spec.group_by not in data.columns:
        return None

    metrics: list[str] = []
    raw_means: list[float] = []
    relative_means: list[float] = []
    for metric in spec.metrics:
        if metric not in data.columns or metric not in reference_data.columns:
            continue
        selected_values = pd.to_numeric(data[metric], errors="coerce")
        reference_values = pd.to_numeric(reference_data[metric], errors="coerce")
        mean = selected_values.mean()
        minimum = reference_values.min()
        maximum = reference_values.max()
        if pd.isna(mean) or pd.isna(minimum) or pd.isna(maximum):
            continue

        low = float(minimum)
        high = float(maximum)
        value = float(mean)
        if not all(map(math.isfinite, (low, high, value))):
            continue
        relative = 50.0 if high == low else 100 * (value - low) / (high - low)
        metrics.append(metric)
        raw_means.append(value)
        relative_means.append(max(0.0, min(100.0, relative)))

    if len(metrics) < 2:
        return None

    group_values = data[spec.group_by].dropna().astype(str).unique()
    reference_group_count = (
        reference_data[spec.group_by].dropna().astype(str).nunique()
        if spec.group_by in reference_data.columns
        else 0
    )
    if len(group_values) == 1:
        scope = group_values[0]
    elif len(group_values) < reference_group_count:
        scope = "Selected crops"
    else:
        scope = "All crops"

    figure = go.Figure(
        go.Barpolar(
            r=relative_means,
            theta=[display_column_name(metric) for metric in metrics],
            customdata=raw_means,
            name=scope,
            marker_color=colors[0],
            hovertemplate=(
                "<b>%{theta}</b><br>Relative mean: %{r:.1f}/100"
                "<br>Raw mean: %{customdata:.3g}<extra>%{fullData.name}</extra>"
            ),
        )
    )
    figure.update_layout(
        template="plotly_white",
        title={
            "text": f"{spec.title} · {scope}",
            "x": 0.04,
            "xanchor": "left",
            "font": {"size": 17, "color": "#173f5f"},
        },
        showlegend=False,
        margin={"l": 28, "r": 22, "t": 58, "b": 30},
        font={"color": "#61788b", "family": "Inter, Arial, sans-serif", "size": 12},
        paper_bgcolor="rgba(0,0,0,0)",
        polar={
            "bgcolor": "#ffffff",
            "radialaxis": {"range": [0, 100], "gridcolor": "#edf1f7"},
            "angularaxis": {"gridcolor": "#edf1f7", "direction": "clockwise"},
        },
        hoverlabel={
            "bgcolor": "#173f5f",
            "bordercolor": "#173f5f",
            "font": {"color": "#ffffff", "family": "Inter, Arial, sans-serif"},
        },
    )
    return figure
