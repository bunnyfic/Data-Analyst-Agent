from __future__ import annotations

import math
from collections.abc import Sequence
from contextlib import closing
from typing import Any

import duckdb
import pandas as pd

from data_analyst_agent.models import AnalysisPlan, AnalysisResult, ChartSpec, Insight
from data_analyst_agent.profiling import DataProfile, display_column_name


class VerificationError(RuntimeError):
    """An insight references a value not found in its computed evidence."""


def _as_number(value: Any) -> float | int | None:
    if pd.isna(value):
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _sql_aggregation(aggregation: str) -> str:
    functions = {
        "sum": "SUM",
        "mean": "AVG",
        "median": "MEDIAN",
        "min": "MIN",
        "max": "MAX",
    }
    try:
        return functions[aggregation]
    except KeyError as error:
        raise ValueError(f"Unsupported numeric aggregation: {aggregation!r}.") from error


def compute_results(
    data: pd.DataFrame,
    profile: DataProfile,
    plan: AnalysisPlan,
) -> list[AnalysisResult]:
    """Execute only validated, predefined aggregations selected in the plan."""
    with closing(duckdb.connect(database=":memory:")) as connection:
        connection.register("_analysis_data", data)
        return _compute_results(data, profile, plan, connection)


def _compute_results(
    data: pd.DataFrame,
    profile: DataProfile,
    plan: AnalysisPlan,
    connection: duckdb.DuckDBPyConnection,
) -> list[AnalysisResult]:
    results: list[AnalysisResult] = []
    profile_by_name = {column.name: column for column in profile.columns}

    for index, request in enumerate(plan.kpis, start=1):
        if request.aggregation == "count_rows":
            value: float | int | None = int(
                connection.execute("SELECT COUNT(*) FROM _analysis_data").fetchone()[0]
            )
            non_null_count = int(len(data))
        else:
            if request.column is None or request.column not in data.columns:
                raise ValueError(
                    f"Summary measure references unavailable column {request.column!r}."
                )
            function = _sql_aggregation(request.aggregation)
            column = _quote_identifier(request.column)
            value = _as_number(
                connection.execute(
                    f"SELECT {function}({column}) FROM _analysis_data"
                ).fetchone()[0]
            )
            non_null_count = int(data[request.column].notna().sum())
        results.append(
            AnalysisResult(
                result_id=f"kpi_{index}",
                kind="kpi",
                title=request.label,
                value=value,
                facts={
                    "value": value,
                    "column": request.column or "rows",
                    "aggregation": request.aggregation,
                    "non_null_count": non_null_count,
                },
                metric=request.column,
            )
        )

    for index, request in enumerate(plan.analyses, start=1):
        metric = request.metric
        if metric not in data.columns:
            raise ValueError(f"Analysis references unavailable column {metric!r}.")

        if request.kind == "segment":
            if request.group_by not in data.columns:
                raise ValueError(f"Segment analysis references unavailable column {request.group_by!r}.")
            function = _sql_aggregation(request.aggregation)
            metric_column = _quote_identifier(metric)
            group_column = _quote_identifier(request.group_by)
            grouped = connection.execute(
                f"""
                SELECT CAST({group_column} AS VARCHAR), {function}({metric_column})
                FROM _analysis_data
                GROUP BY 1
                ORDER BY 2 DESC NULLS LAST, 1 ASC
                LIMIT 20
                """
            ).fetchall()
            rows = [
                {
                    "group": str(group) if group is not None else "(missing)",
                    "value": _as_number(value),
                }
                for group, value in grouped
                if value is not None
            ]
            group_profile = profile_by_name[request.group_by]
            facts: dict[str, Any] = {
                "group_count": len(rows),
                "encoded_group": (
                    group_profile.semantic_type == "categorical"
                    and pd.api.types.is_numeric_dtype(data[request.group_by].dtype)
                ),
            }
            if rows:
                facts.update(
                    {
                        "top_label": rows[0]["group"],
                        "top_value": rows[0]["value"],
                        "bottom_label": rows[-1]["group"],
                        "bottom_value": rows[-1]["value"],
                    }
                )
            results.append(
                AnalysisResult(
                    result_id=f"analysis_{index}",
                    kind="segment",
                    title=(
                        f"{request.aggregation.title()} {display_column_name(metric)} "
                        f"by {display_column_name(request.group_by or 'group')}"
                    ),
                    value=rows[0]["value"] if rows else None,
                    facts=facts,
                    rows=rows,
                    metric=metric,
                    group_by=request.group_by,
                )
            )
        elif request.kind == "trend":
            date_column = request.date_column
            if date_column not in data.columns:
                raise ValueError(f"Trend analysis references unavailable column {date_column!r}.")
            if request.time_grain not in {"hour", "day", "week", "month", "quarter", "year"}:
                raise ValueError(f"Unsupported trend time grain: {request.time_grain!r}.")
            function = _sql_aggregation(request.aggregation)
            metric_column = _quote_identifier(metric)
            date_identifier = _quote_identifier(date_column)
            grouped_trend = connection.execute(
                f"""
                SELECT date_trunc('{request.time_grain}', {date_identifier}), {function}({metric_column})
                FROM _analysis_data
                WHERE {date_identifier} IS NOT NULL AND {metric_column} IS NOT NULL
                GROUP BY 1
                ORDER BY 1
                """
            ).fetchall()
            rows = [
                {"period": period.isoformat(), "value": _as_number(value)}
                for period, value in grouped_trend
                if period is not None and value is not None
            ]
            facts = {"period_count": len(rows)}
            if rows:
                first_value = rows[0]["value"]
                last_value = rows[-1]["value"]
                change = (
                    float(last_value) - float(first_value)
                    if first_value is not None and last_value is not None
                    else None
                )
                change_percent = (
                    change / abs(float(first_value)) * 100
                    if change is not None and first_value not in (None, 0)
                    else None
                )
                facts.update(
                    {
                        "first_value": first_value,
                        "last_value": last_value,
                        "change": change,
                        "change_percent": change_percent,
                    }
                )
            results.append(
                AnalysisResult(
                    result_id=f"analysis_{index}",
                    kind="trend",
                    title=(
                        f"{request.aggregation.title()} "
                        f"{display_column_name(metric)} over time"
                    ),
                    value=rows[-1]["value"] if rows else None,
                    facts=facts,
                    rows=rows,
                    metric=metric,
                    date_column=date_column,
                )
            )
        elif request.kind == "correlation":
            second_metric = request.second_metric
            if second_metric not in data.columns:
                raise ValueError(
                    f"Correlation references unavailable column {second_metric!r}."
                )
            metric_column = _quote_identifier(metric)
            second_column = _quote_identifier(second_metric)
            correlation, pair_count = connection.execute(
                f"""
                SELECT corr({metric_column}, {second_column}), COUNT(*)
                FROM _analysis_data
                WHERE {metric_column} IS NOT NULL AND {second_column} IS NOT NULL
                """
            ).fetchone()
            correlation = (
                correlation
                if pair_count >= 2
                else None
            )
            results.append(
                AnalysisResult(
                    result_id=f"analysis_{index}",
                    kind="correlation",
                    title=(
                        f"Association: {display_column_name(metric)} and "
                        f"{display_column_name(second_metric or 'measure')}"
                    ),
                    value=_as_number(correlation),
                    facts={
                        "correlation": _as_number(correlation),
                        "pair_count": int(pair_count),
                        "interpretation": "Association only; this does not establish causation.",
                    },
                    rows=[],
                    metric=metric,
                    second_metric=second_metric,
                )
            )
        elif request.kind == "distribution":
            metric_column = _quote_identifier(metric)
            count, mean, median, minimum, maximum = connection.execute(
                f"""
                SELECT COUNT({metric_column}), AVG({metric_column}), MEDIAN({metric_column}),
                       MIN({metric_column}), MAX({metric_column})
                FROM _analysis_data
                """
            ).fetchone()
            facts = {
                "count": int(count),
                "mean": _as_number(mean),
                "median": _as_number(median),
                "minimum": _as_number(minimum),
                "maximum": _as_number(maximum),
            }
            results.append(
                AnalysisResult(
                    result_id=f"analysis_{index}",
                    kind="distribution",
                    title=f"Distribution of {display_column_name(metric)}",
                    value=facts["mean"],
                    facts=facts,
                    metric=metric,
                )
            )
        elif request.kind == "frequency":
            metric_column = _quote_identifier(metric)
            grouped = connection.execute(
                f"""
                SELECT CAST({metric_column} AS VARCHAR), COUNT(*)
                FROM _analysis_data
                GROUP BY 1
                ORDER BY 2 DESC, 1 ASC NULLS LAST
                LIMIT 20
                """
            ).fetchall()
            record_count = int(len(data))
            rows = [
                {
                    "group": str(group) if group is not None else "(missing)",
                    "value": int(count),
                    "percent": count / record_count * 100 if record_count else 0.0,
                }
                for group, count in grouped
            ]
            facts = {
                "category_count": int(data[metric].nunique(dropna=False)),
                "record_count": record_count,
                "encoded_values": (
                    profile_by_name[metric].semantic_type == "categorical"
                    and pd.api.types.is_numeric_dtype(data[metric].dtype)
                ),
            }
            if rows:
                facts.update(
                    {
                        "top_label": rows[0]["group"],
                        "top_count": rows[0]["value"],
                        "top_percent": rows[0]["percent"],
                    }
                )
            results.append(
                AnalysisResult(
                    result_id=f"analysis_{index}",
                    kind="frequency",
                    title=f"Frequency of {display_column_name(metric)}",
                    value=rows[0]["value"] if rows else None,
                    facts=facts,
                    rows=rows,
                    metric=metric,
                )
            )
        else:
            raise ValueError(f"Unsupported analysis type: {request.kind!r}.")

    outliers = sum(column.outlier_count for column in profile.columns)
    outlier_fields = {
        column.name: column.outlier_count
        for column in profile.columns
        if column.outlier_count
    }
    measured_values = sum(
        profile.row_count - column.missing_count
        for column in profile.columns
        if column.semantic_type == "numeric"
    )
    results.append(
        AnalysisResult(
            result_id="quality_summary",
            kind="quality",
            title="Data quality summary",
            value=profile.missing_cells,
            facts={
                "row_count": profile.row_count,
                "column_count": profile.column_count,
                "missing_cells": profile.missing_cells,
                "duplicate_rows": profile.duplicate_rows,
                "outlier_count": outliers,
                "outlier_fields": outlier_fields,
                "outlier_percent": (
                    outliers / measured_values * 100 if measured_values else 0.0
                ),
            },
        )
    )
    return results


def build_theme_dashboard_kpis(
    chart_specs: Sequence[ChartSpec],
    results: Sequence[AnalysisResult],
    limit: int = 4,
) -> list[dict[str, Any]]:
    result_by_id = {result.result_id: result for result in results}
    cards: list[dict[str, Any]] = []

    def add(label: str, value: Any, detail: str, format_type: str | None = None) -> None:
        if value is None or len(cards) >= limit:
            return
        card: dict[str, Any] = {"label": label, "value": value, "detail": detail}
        if format_type:
            card["format"] = format_type
        cards.append(card)

    def number_text(value: Any) -> str:
        if value is None:
            return "N/A"
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f"{value:,.2f}" if not float(value).is_integer() else f"{value:,.0f}"
        return str(value)

    for spec in chart_specs:
        result = result_by_id.get(spec.result_id)
        if result is None:
            continue
        metric_name = display_column_name(spec.metric)
        if spec.kind == "segment" and result.rows:
            top = result.rows[0]
            bottom = result.rows[-1]
            group_name = display_column_name(spec.group_by or "group")
            add(
                f"Leading {group_name}",
                top["group"],
                f"{metric_name}: {number_text(top['value'])}",
            )
            if (
                len(result.rows) > 1
                and isinstance(top["value"], (int, float))
                and isinstance(bottom["value"], (int, float))
            ):
                add(
                    f"{metric_name} range",
                    top["value"] - bottom["value"],
                    f"Difference between the highest and lowest {group_name}.",
                )
        elif spec.kind == "frequency" and result.rows:
            top = result.rows[0]
            add(
                f"Leading {metric_name}",
                top["group"],
                f"{number_text(top['value'])} records",
            )
            add(
                "Leading category share",
                top.get("percent"),
                f"{top['group']} of {result.facts.get('record_count', 0)} records.",
                "percent",
            )
        elif spec.kind == "trend":
            latest = result.facts.get("last_value")
            if latest is not None:
                add(
                    f"Latest {metric_name}",
                    latest,
                    f"{result.facts.get('period_count', 0)} periods analyzed.",
                )
            change = result.facts.get("change_percent")
            if change is not None:
                add(
                    f"Change in {metric_name}",
                    change,
                    "Percent change from the first to the last period.",
                    "percent",
                )
        elif spec.kind == "distribution":
            count = result.facts.get("count", 0)
            add(
                f"Mean {metric_name}",
                result.facts.get("mean"),
                f"Across {number_text(count)} non-missing values.",
            )
            add(
                f"Median {metric_name}",
                result.facts.get("median"),
                f"Across {number_text(count)} non-missing values.",
            )
        elif spec.kind == "correlation":
            correlation = result.facts.get("correlation")
            second_metric = display_column_name(spec.second_metric or "measure")
            add(
                f"{metric_name} / {second_metric} correlation",
                correlation,
                "Association only; this does not establish causation.",
            )
            add(
                "Complete pairs",
                result.facts.get("pair_count"),
                "Records with both measures available.",
            )
        if len(cards) >= limit:
            break
    return cards


def build_insights(
    results: list[AnalysisResult],
    data_scope: str,
) -> list[Insight]:
    result_by_id = {result.result_id: result for result in results}
    candidates: list[Insight] = []

    def add(
        result_id: str,
        evidence_key: str,
        title: str,
        why: str,
        action: str,
        evidence_label: str,
    ) -> None:
        result = result_by_id[result_id]
        value = result.facts.get(evidence_key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            candidates.append(
                Insight(
                    title=title,
                    why_it_matters=why,
                    recommended_action=action,
                    evidence_label=evidence_label,
                    result_id=result_id,
                    evidence_key=evidence_key,
                    value=value,
                    data_scope=data_scope,
                )
            )

    for result in results:
        if result.kind == "segment" and result.facts.get("group_count", 0) > 1:
            group_name = display_column_name(result.group_by or "group")
            group_value = (
                f"{group_name} code={result.facts['top_label']}"
                if result.facts.get("encoded_group")
                else f"{group_name}={result.facts['top_label']}"
            )
            add(
                result.result_id,
                "top_value",
                f"Highest {display_column_name(result.metric or 'measure')} for {group_value}",
                (
                    f"{result.facts['top_label']} has the highest observed result; "
                    f"{result.facts['bottom_label']} has the lowest across "
                    f"{result.facts['group_count']} groups."
                ),
                (
                    "Check the codebook before interpreting group codes; compare group sizes "
                    "and relevant conditions. This comparison does not identify a cause."
                    if result.facts.get("encoded_group")
                    else "Compare group sizes and relevant conditions before acting; "
                    "this comparison does not identify a cause."
                ),
                str(result.facts["top_label"]),
            )
        elif result.kind == "trend" and result.facts.get("period_count", 0) > 1:
            change = result.facts.get("change")
            if not isinstance(change, (int, float)) or change == 0:
                continue
            key = "change_percent" if result.facts.get("change_percent") is not None else "change"
            direction = "increased" if change > 0 else "decreased"
            add(
                result.result_id,
                key,
                f"{display_column_name(result.metric or 'measure')} {direction} over time",
                (
                    f"The first-to-last change is {abs(result.facts[key]):,.2f}"
                    f"{'%' if key == 'change_percent' else ''} across "
                    f"{result.facts['period_count']} periods."
                ),
                "Check period coverage and known reporting changes; a trend alone does not explain its cause.",
                "Change (%)" if key == "change_percent" else "Absolute change",
            )
        elif result.kind == "correlation" and result.value is not None:
            if result.facts.get("pair_count", 0) < 30 or abs(result.value) < 0.5:
                continue
            direction = "positive" if result.value > 0 else "negative"
            add(
                result.result_id,
                "correlation",
                (
                    f"{display_column_name(result.metric or 'measure')} and "
                    f"{display_column_name(result.second_metric or 'measure')} are associated"
                ),
                (
                    f"A {direction} association (r = {result.value:.2f}) appears in "
                    f"{result.facts['pair_count']:,} paired records; this does not establish causation."
                ),
                "Review the paired data and domain context before treating this relationship as actionable.",
                "Correlation coefficient",
            )
        elif result.kind == "frequency" and result.rows and result.facts.get("category_count", 0) > 1:
            encoded = bool(result.facts.get("encoded_values"))
            add(
                result.result_id,
                "top_count",
                (
                    f"Most common encoded value in {display_column_name(result.metric or 'category')}"
                    if encoded
                    else f"Most common value in {display_column_name(result.metric or 'category')}"
                ),
                (
                    (
                        f"Code {result.facts['top_label']} represents "
                        f"{result.facts['top_percent']:.1f}% of records; check its meaning "
                        "in the data dictionary."
                        if encoded
                        else f"{result.facts['top_label']} accounts for "
                        f"{result.facts['top_percent']:.1f}% of the analyzed records."
                    )
                ),
                (
                    "Check the data dictionary before interpreting the encoded category."
                    if encoded
                    else "Compare this share with the expected mix for the population being analyzed."
                ),
                f"{result.facts['top_label']} · {result.facts['top_percent']:.1f}%",
            )

    quality_result = result_by_id.get("quality_summary")
    if quality_result is not None:
        for key, title, why, action in (
            (
                "missing_cells",
                "Missing values were detected",
                "These values were missing in the uploaded data; review the cleaning audit to see how they were handled.",
                "Check whether missingness is concentrated in fields that matter to your analysis.",
            ),
            (
                "duplicate_rows",
                "Duplicate rows were removed",
                "Exact duplicate rows were excluded before analysis.",
                "Confirm that repeated rows were not meaningful repeated observations.",
            ),
            (
                "outlier_count",
                "Outlying values retained",
                "Unusual values are flagged for review; they have not been removed.",
                "Review flagged observations against their source and domain context; they were not deleted.",
            ),
        ):
            value = quality_result.facts.get(key)
            if isinstance(value, (int, float)) and value > 0:
                insight_why = why
                evidence_label = title
                if key == "outlier_count":
                    fields = quality_result.facts.get("outlier_fields", {})
                    field_names = ", ".join(display_column_name(name) for name in fields)
                    outlier_percent = quality_result.facts.get("outlier_percent", 0.0)
                    insight_why = (
                        f"IQR screening flagged {value:,} values across "
                        f"{field_names or 'numeric fields'} "
                        f"({outlier_percent:.1f}% of measured values)."
                    )
                    evidence_label = "IQR flags across numeric fields"
                add("quality_summary", key, title, insight_why, action, evidence_label)

    return candidates[:5]


def verify_insights(
    insights: list[Insight],
    results: list[AnalysisResult],
) -> list[Insight]:
    result_by_id = {result.result_id: result for result in results}
    verified: list[Insight] = []
    for insight in insights:
        result = result_by_id.get(insight.result_id)
        if result is None or insight.evidence_key not in result.facts:
            raise VerificationError(
                f"Insight {insight.title!r} references missing computed evidence."
            )
        computed_value = result.facts[insight.evidence_key]
        if not isinstance(computed_value, (int, float)) or isinstance(computed_value, bool):
            raise VerificationError(
                f"Insight {insight.title!r} references non-numeric evidence."
            )
        if not math.isclose(float(insight.value), float(computed_value), rel_tol=1e-12, abs_tol=1e-12):
            raise VerificationError(
                f"Insight {insight.title!r} does not match its computed result."
            )
        verified.append(
            Insight(
                title=insight.title,
                why_it_matters=insight.why_it_matters,
                recommended_action=insight.recommended_action,
                evidence_label=insight.evidence_label,
                result_id=insight.result_id,
                evidence_key=insight.evidence_key,
                value=insight.value,
                data_scope=insight.data_scope,
                verified=True,
            )
        )
    return verified
