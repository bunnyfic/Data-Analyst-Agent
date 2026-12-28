from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pandas as pd
import httpx
from dotenv import load_dotenv

from data_analyst_agent.models import (
    AnalysisPlan,
    AnalysisRequest,
    KPIRequest,
    TimeGrain,
)
from data_analyst_agent.profiling import DataProfile, display_column_name

ALLOWED_AGGREGATIONS = {"sum", "mean", "median", "min", "max", "count_rows"}
ALLOWED_ANALYSES = {"segment", "trend", "correlation", "distribution", "frequency"}


class WorkflowConfigurationError(RuntimeError):
    """An actionable issue with the configured analysis planner or its response."""


Planner = Callable[[str, DataProfile, pd.DataFrame], AnalysisPlan]
_TIME_GRAINS = {"hour", "day", "week", "month", "quarter", "year"}
_FINANCIAL_MEASURE_TERMS = {"revenue", "sales", "amount", "profit"}
_VOLUME_MEASURE_TERMS = {"quantity", "qty", "units", "volume"}
_HEALTH_MEASURE_TERMS = {
    "antral",
    "bmi",
    "cholesterol",
    "follicle",
    "glucose",
    "hormone",
    "insulin",
    "pressure",
    "testosterone",
}
_OTHER_MEASURE_TERMS = {
    "age",
    "bmi",
    "cost",
    "count",
    "humidity",
    "level",
    "price",
    "rainfall",
    "rate",
    "ratio",
    "score",
    "temperature",
    "testosterone",
    "value",
}
_OUTCOME_FIELD_TERMS = {"class", "diagnosis", "label", "outcome", "status", "target"}
_INTENT_TERMS = {
    "trend": {"trend", "time", "change", "growth", "decline", "seasonal", "daily", "weekly", "monthly", "yearly"},
    "segment": {"compare", "comparison", "versus", "vs", "group", "groups", "segment", "across", "between", "difference", "by"},
    "correlation": {"relationship", "relation", "correlation", "correlate", "associated", "association", "related", "together"},
    "distribution": {"distribution", "spread", "range", "shape", "outlier", "outliers", "variability", "variance", "skew"},
    "frequency": {"frequency", "frequent", "common", "count", "counts", "share", "proportion", "composition", "category", "categories", "breakdown"},
}


def _field_words(name: str) -> set[str]:
    spaced_name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return set(re.findall(r"[a-z0-9]+", spaced_name.casefold().replace("_", " ")))


def _plan_response_format(profile: DataProfile) -> dict[str, Any]:
    columns = {column.name: column for column in profile.columns}
    numeric = [
        name
        for name, column in columns.items()
        if column.semantic_type == "numeric"
        and column.distinct_count > 1
        and not _field_words(name) & {"lat", "latitude", "lon", "lng", "longitude"}
    ]
    categorical = [
        name
        for name, column in columns.items()
        if column.semantic_type == "categorical" and column.distinct_count > 1
    ]
    dates = [
        name
        for name, column in columns.items()
        if column.semantic_type == "date" and column.distinct_count > 1
    ]

    def field_enum(names: list[str]) -> dict[str, Any]:
        return {"type": "string", "enum": names}

    def analysis_variant(kind: str, fields: dict[str, Any], required: list[str]) -> dict[str, Any]:
        properties = {"kind": {"enum": [kind]}, **fields}
        return {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }

    numeric_aggregations = sorted(ALLOWED_AGGREGATIONS - {"count_rows"})
    kpi_variants = [
        {
            "type": "object",
            "properties": {
                "label": {"type": "string", "minLength": 1},
                "column": {"type": "null"},
                "aggregation": {"enum": ["count_rows"]},
            },
            "required": ["label", "column", "aggregation"],
            "additionalProperties": False,
        }
    ]
    if numeric:
        kpi_variants.append(
            {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "minLength": 1},
                    "column": field_enum(numeric),
                    "aggregation": {"enum": numeric_aggregations},
                },
                "required": ["label", "column", "aggregation"],
                "additionalProperties": False,
            }
        )

    analysis_variants = []
    if numeric and categorical:
        analysis_variants.append(
            analysis_variant(
                "segment",
                {
                    "metric": field_enum(numeric),
                    "group_by": field_enum(categorical),
                    "aggregation": {"enum": numeric_aggregations},
                },
                ["kind", "metric", "group_by", "aggregation"],
            )
        )
    if numeric and dates:
        analysis_variants.append(
            analysis_variant(
                "trend",
                {
                    "metric": field_enum(numeric),
                    "date_column": field_enum(dates),
                    "aggregation": {"enum": numeric_aggregations},
                    "time_grain": {"enum": sorted(_TIME_GRAINS)},
                },
                ["kind", "metric", "date_column", "aggregation", "time_grain"],
            )
        )
    if len(numeric) > 1:
        analysis_variants.append(
            analysis_variant(
                "correlation",
                {"metric": field_enum(numeric), "second_metric": field_enum(numeric)},
                ["kind", "metric", "second_metric"],
            )
        )
    if numeric:
        analysis_variants.append(
            analysis_variant(
                "distribution",
                {"metric": field_enum(numeric)},
                ["kind", "metric"],
            )
        )
    if categorical:
        analysis_variants.append(
            analysis_variant(
                "frequency",
                {"metric": field_enum(categorical)},
                ["kind", "metric"],
            )
        )

    analyses_schema: dict[str, Any] = {
        "type": "array",
        "maxItems": 3,
    }
    if analysis_variants:
        analyses_schema["items"] = {"oneOf": analysis_variants}
    else:
        analyses_schema["maxItems"] = 0

    return {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "minLength": 1, "maxLength": 250},
            "kpis": {
                "type": "array",
                "minItems": 1,
                "maxItems": 3,
                "items": {"oneOf": kpi_variants},
            },
            "questions": {
                "type": "array",
                "minItems": 1,
                "maxItems": 3,
                "items": {"type": "string"},
            },
            "analyses": analyses_schema,
        },
        "required": ["summary", "kpis", "questions", "analyses"],
        "additionalProperties": False,
    }


def plan_from_profile(
    analysis_goal: str,
    profile: DataProfile,
    data: pd.DataFrame,
) -> AnalysisPlan:
    """Choose analyses from the user's objective and the dataset's observed schema."""
    goal_words = set(re.findall(r"[a-z0-9]+", analysis_goal.casefold()))
    columns = {column.name: column for column in profile.columns if column.name in data.columns}
    intent_terms = {
        kind: terms & goal_words
        for kind, terms in _INTENT_TERMS.items()
    }

    def field_rank(name: str) -> tuple[float, ...]:
        column = columns[name]
        name_words = _field_words(name)
        goal_match = len(name_words & goal_words)
        completeness = 100.0 - column.missing_percent
        if column.semantic_type == "categorical":
            outcome_match = int(bool(name_words & _OUTCOME_FIELD_TERMS))
            dimension_match = int(
                bool(name_words & {"country", "department", "product", "province", "region"})
            )
            readable_cardinality = int(2 <= column.distinct_count <= 12)
            return (
                goal_match,
                outcome_match,
                dimension_match,
                readable_cardinality,
                completeness,
                -column.distinct_count,
            )
        measure_priority = (
            3
            if name_words & _FINANCIAL_MEASURE_TERMS
            else 2
            if name_words & _VOLUME_MEASURE_TERMS
            else 2
            if name_words & _HEALTH_MEASURE_TERMS
            else 1
            if name_words & _OTHER_MEASURE_TERMS
            else 0
        )
        return (
            goal_match,
            measure_priority,
            completeness,
        )

    numeric = sorted(
        (
            column.name
            for column in columns.values()
            if column.semantic_type == "numeric" and column.distinct_count > 1
            and not _field_words(column.name) & {"lat", "latitude", "lon", "lng", "longitude"}
        ),
        key=field_rank,
        reverse=True,
    )
    categorical = sorted(
        (
            column.name
            for column in columns.values()
            if column.semantic_type == "categorical" and column.distinct_count > 1
        ),
        key=field_rank,
        reverse=True,
    )
    dates = sorted(
        (
            column.name
            for column in columns.values()
            if column.semantic_type == "date" and column.distinct_count > 1
        ),
        key=field_rank,
        reverse=True,
    )

    requested_aggregation = next(
        (
            aggregation
            for word, aggregation in (
                ("sum", "sum"),
                ("total", "sum"),
                ("average", "mean"),
                ("avg", "mean"),
                ("mean", "mean"),
                ("median", "median"),
                ("minimum", "min"),
                ("min", "min"),
                ("maximum", "max"),
                ("max", "max"),
            )
            if word in goal_words
        ),
        None,
    )
    measures = [KPIRequest("Record count", None, "count_rows")]
    for column in numeric[:3]:
        aggregation = requested_aggregation or (
            "sum"
            if _field_words(column) & (_FINANCIAL_MEASURE_TERMS | _VOLUME_MEASURE_TERMS)
            else "median"
        )
        measures.append(
            KPIRequest(
                f"{_aggregation_label(aggregation)} {display_column_name(column)}",
                column,
                aggregation,
            )
        )

    def aggregation_for_metric(metric: str) -> str:
        if requested_aggregation:
            return requested_aggregation
        if _field_words(metric) & (_FINANCIAL_MEASURE_TERMS | _VOLUME_MEASURE_TERMS):
            return "sum"
        return "mean"

    analyses: list[AnalysisRequest] = []
    matched_numeric = sum(bool(_field_words(column) & goal_words) for column in numeric)
    matched_categorical = sum(bool(_field_words(column) & goal_words) for column in categorical)
    distribution_limit = (
        2
        if intent_terms["distribution"] and (matched_numeric >= 2 or not matched_numeric)
        else 1
    )
    frequency_limit = (
        2
        if (intent_terms["frequency"] and (matched_categorical >= 2 or not matched_categorical))
        or not numeric
        else 1
    )
    segment_limit = 2 if intent_terms["segment"] and matched_categorical >= 2 else 1
    analyses.extend(
        AnalysisRequest("distribution", column)
        for column in numeric[:distribution_limit]
    )
    analyses.extend(
        AnalysisRequest("frequency", column, aggregation="count_rows")
        for column in categorical[:frequency_limit]
    )
    if numeric and dates:
        time_grain = _choose_time_grain(data[dates[0]])
        if time_grain is not None:
            analyses.append(
                AnalysisRequest(
                    "trend",
                    numeric[0],
                    date_column=dates[0],
                    aggregation=aggregation_for_metric(numeric[0]),
                    time_grain=time_grain,
                )
            )
    if numeric and categorical:
        analyses.extend(
            AnalysisRequest(
                "segment",
                numeric[0],
                group_by=column,
                aggregation=aggregation_for_metric(numeric[0]),
            )
            for column in categorical[:segment_limit]
        )
    correlation_pair = _best_correlation_pair(numeric, data, goal_words)
    if correlation_pair is not None:
        analyses.append(
            AnalysisRequest(
                "correlation",
                correlation_pair[0],
                second_metric=correlation_pair[1],
            )
        )

    fallback_priority = {
        "trend": 5,
        "segment": 4,
        "correlation": 3,
        "distribution": 2,
        "frequency": 1,
    }

    def analysis_rank(request: AnalysisRequest) -> tuple[int, int, int]:
        selected_terms = intent_terms.get(request.kind, set())
        fields = {
            request.metric,
            request.group_by,
            request.date_column,
            request.second_metric,
        }
        field_matches = sum(
            len(_field_words(name) & goal_words)
            for name in fields
            if name is not None
        )
        return (
            len(selected_terms),
            field_matches,
            fallback_priority[request.kind],
        )

    analyses.sort(key=analysis_rank, reverse=True)
    analyses = analyses[:6]
    questions = [_analysis_question(request) for request in analyses]
    quality_terms = {"quality", "missing", "duplicate", "duplicates", "incomplete", "outlier", "outliers"}
    quality_issue = (
        profile.missing_cells > 0
        or profile.duplicate_rows > 0
        or any(column.outlier_count > 0 for column in profile.columns)
    )
    if goal_words & quality_terms or quality_issue:
        questions.insert(
            0 if goal_words & quality_terms else len(questions),
            "Could missing, duplicate, or unusual values affect the reliability of these results?",
        )
    if not questions:
        questions.append("How many records are available, and which fields contain useful variation?")

    objective = analysis_goal.strip()
    summary = (
        f"Automatic schema-aware analysis plan based on {len(numeric)} numeric, "
        f"{len(categorical)} categorical, and {len(dates)} date field(s)."
    )
    if objective:
        summary += f" Objective: {objective}"
    return AnalysisPlan(
        summary=summary,
        kpis=measures,
        questions=questions[:5],
        analyses=analyses[:8],
    )


def _aggregation_label(aggregation: str) -> str:
    return {
        "sum": "Total",
        "mean": "Average",
        "median": "Median",
        "min": "Minimum",
        "max": "Maximum",
    }.get(aggregation, aggregation.title())


def _choose_time_grain(values: pd.Series) -> TimeGrain | None:
    dates = pd.to_datetime(values, errors="coerce").dropna()
    if dates.nunique() < 2:
        return None
    span_days = (dates.max() - dates.min()).total_seconds() / 86_400
    has_time = bool(
        (dates.dt.hour.ne(0) | dates.dt.minute.ne(0) | dates.dt.second.ne(0)).any()
    )
    if span_days <= 2 and has_time:
        return "hour"
    if span_days <= 45:
        return "day"
    if span_days <= 730:
        return "week"
    if span_days <= 3_650:
        return "month"
    if span_days <= 10_950:
        return "quarter"
    return "year"


def _best_correlation_pair(
    numeric: list[str],
    data: pd.DataFrame,
    goal_words: set[str],
) -> tuple[str, str] | None:
    candidates = numeric[:8]
    if len(candidates) < 2:
        return None
    values = data[candidates].apply(pd.to_numeric, errors="coerce")
    if len(values) > 5_000:
        values = values.sample(n=5_000, random_state=0)
    correlations = values.corr(min_periods=4)
    pairs: list[tuple[int, float, str, str]] = []
    for first_index, first in enumerate(candidates):
        for second in candidates[first_index + 1:]:
            paired_values = values[[first, second]].dropna()
            correlation = correlations.loc[first, second]
            if len(paired_values) < 4 or pd.isna(correlation):
                continue
            field_tokens = set(
                re.findall(
                    r"[a-z0-9]+",
                    f"{first} {second}".casefold().replace("_", " "),
                )
            )
            matches = len(field_tokens & goal_words)
            pairs.append((matches, abs(float(correlation)), first, second))
    if not pairs:
        return None
    _, _, first, second = max(pairs)
    return first, second


def _analysis_question(request: AnalysisRequest) -> str:
    if request.kind == "segment":
        group = display_column_name(request.group_by or "groups")
        return (
            f"Which {group} groups have the highest and lowest "
            f"{_aggregation_label(request.aggregation).lower()} "
            f"{display_column_name(request.metric)}?"
        )
    if request.kind == "trend":
        grain = request.time_grain
        date_column = display_column_name(request.date_column or "date")
        return (
            f"How does {_aggregation_label(request.aggregation).lower()} "
            f"{display_column_name(request.metric)} "
            f"change by {grain} across {date_column}?"
        )
    if request.kind == "correlation":
        return (
            f"How strongly are {display_column_name(request.metric)} and "
            f"{display_column_name(request.second_metric or 'the second measure')} associated, "
            "and what patterns appear across their paired values?"
        )
    if request.kind == "distribution":
        return (
            "What are the shape, spread, and typical value of "
            f"{display_column_name(request.metric)}?"
        )
    if request.kind == "frequency":
        return (
            f"Which values of {display_column_name(request.metric)} are most common, "
            "and how concentrated is that distribution?"
        )
    raise ValueError(f"Unsupported analysis question type: {request.kind!r}.")


def get_default_planner() -> Planner:
    """Prefer OpenRouter contextual planning; clearly fall back to validated rules."""
    load_dotenv()
    planner_name = os.getenv("ANALYSIS_PLANNER", "smart").strip().lower()
    if planner_name == "rules":
        return plan_from_profile
    if planner_name == "openrouter":
        return plan_with_openrouter
    if planner_name == "smart":
        return plan_with_smart_fallback
    raise WorkflowConfigurationError(
        f"Unsupported ANALYSIS_PLANNER {planner_name!r}; choose 'smart', 'rules', or 'openrouter'."
    )


def plan_with_smart_fallback(
    business_goal: str,
    profile: DataProfile,
    data: pd.DataFrame,
) -> AnalysisPlan:
    """Use OpenRouter when available; otherwise disclose the rules fallback."""
    try:
        plan = plan_with_openrouter(business_goal, profile, data)
    except WorkflowConfigurationError as error:
        plan = plan_from_profile(business_goal, profile, data)
        return replace(
            plan,
            summary=(
                f"{plan.summary} OpenRouter planning was unavailable; used the "
                f"validated schema-based planner instead. Reason: {error}"
            ),
        )
    return _enrich_contextual_plan(plan, business_goal, profile, data)


def _enrich_contextual_plan(
    plan: AnalysisPlan,
    business_goal: str,
    profile: DataProfile,
    data: pd.DataFrame,
) -> AnalysisPlan:
    rules_plan = plan_from_profile(business_goal, profile, data)
    notes: list[str] = []
    rule_kpis = {
        request.column: request
        for request in rules_plan.kpis
        if request.column is not None
    }
    kpis: list[KPIRequest] = []
    seen_columns: set[str | None] = set()
    for request in plan.kpis:
        if request.column in seen_columns:
            continue
        seen_columns.add(request.column)
        recommended = rule_kpis.get(request.column)
        if recommended is not None and request.aggregation != recommended.aggregation:
            request = recommended
            notes.append(
                f"Used a schema-appropriate {request.aggregation} for "
                f"{display_column_name(request.column or 'measure')}."
            )
        kpis.append(request)
    added_kpis: list[str] = []
    for request in rules_plan.kpis:
        if len(kpis) >= 3:
            break
        if request.column is None or request.column in seen_columns:
            continue
        kpis.append(request)
        seen_columns.add(request.column)
        added_kpis.append(request.label)
    if added_kpis:
        notes.append(f"Added schema-ranked measures: {', '.join(added_kpis)}.")

    outcome_segment = next(
        (
            request
            for request in rules_plan.analyses
            if request.kind == "segment"
            and request.group_by is not None
            and _field_words(request.group_by) & _OUTCOME_FIELD_TERMS
        ),
        None,
    )
    analyses = list(plan.analyses)
    goal_words = set(re.findall(r"[a-z0-9]+", business_goal.casefold()))
    requested_kinds = {
        kind
        for kind, terms in _INTENT_TERMS.items()
        if terms & goal_words
    }
    goal_mentions_field = any(
        _field_words(column.name) & goal_words
        for column in profile.columns
    )
    seen_analyses = {
        (
            request.kind,
            request.metric,
            request.group_by,
            request.date_column,
            request.second_metric,
        )
        for request in analyses
    }
    prioritized_analyses: set[tuple[str, str, str | None, str | None, str | None]] = set()
    added_analyses: list[AnalysisRequest] = []
    if requested_kinds:
        required_analyses = [
            request
            for request in rules_plan.analyses
            if request.kind in requested_kinds
        ]
    elif goal_mentions_field:
        required_analyses = []
    else:
        preferred_segment = outcome_segment or next(
            (request for request in rules_plan.analyses if request.kind == "segment"),
            None,
        )
        preferred_trend = next(
            (request for request in rules_plan.analyses if request.kind == "trend"),
            None,
        )
        required_analyses = [
            request
            for request in (preferred_segment, preferred_trend)
            if request is not None
        ]
    if not analyses and rules_plan.analyses and not requested_kinds:
        if not required_analyses:
            required_analyses.append(rules_plan.analyses[0])

    priority_index = 0
    for request in required_analyses:
        key = (
            request.kind,
            request.metric,
            request.group_by,
            request.date_column,
            request.second_metric,
        )
        if requested_kinds:
            existing_index = next(
                (
                    index
                    for index, existing in enumerate(analyses)
                    if (
                        existing.kind,
                        existing.metric,
                        existing.group_by,
                        existing.date_column,
                        existing.second_metric,
                    ) == key
                ),
                None,
            )
            if existing_index is not None:
                existing = analyses.pop(existing_index)
                analyses.insert(priority_index, existing)
                priority_index += 1
                continue
            for index in reversed(
                [
                    index
                    for index, existing in enumerate(analyses)
                    if existing.kind == request.kind
                    and (
                        existing.kind,
                        existing.metric,
                        existing.group_by,
                        existing.date_column,
                        existing.second_metric,
                    ) not in prioritized_analyses
                ]
            ):
                removed = analyses.pop(index)
                seen_analyses.discard(
                    (
                        removed.kind,
                        removed.metric,
                        removed.group_by,
                        removed.date_column,
                        removed.second_metric,
                    )
                )
            already_covered = False
        elif request.kind == "segment":
            already_covered = any(
                existing.kind == "segment"
                and existing.group_by == request.group_by
                for existing in analyses
            )
        elif request.kind == "trend":
            already_covered = any(
                existing.kind == "trend"
                and existing.date_column == request.date_column
                for existing in analyses
            )
        else:
            already_covered = key in seen_analyses
        if already_covered:
            continue
        if len(analyses) >= 4:
            remove_index = next(
                (
                    index
                    for index, existing in enumerate(analyses)
                    if (
                        existing.kind not in requested_kinds
                        if requested_kinds
                        else existing.kind in {"distribution", "frequency"}
                    )
                ),
                len(analyses) - 1,
            )
            removed = analyses.pop(remove_index)
            seen_analyses.discard(
                (
                    removed.kind,
                    removed.metric,
                    removed.group_by,
                    removed.date_column,
                    removed.second_metric,
                )
            )
        if requested_kinds:
            analyses.insert(priority_index, request)
            priority_index += 1
            prioritized_analyses.add(key)
        elif request.kind == "segment":
            analyses.insert(0, request)
        else:
            analyses.append(request)
        seen_analyses.add(key)
        added_analyses.append(request)

    questions = list(plan.questions)
    for request in added_analyses:
        question = _analysis_question(request)
        if question not in questions:
            if len(questions) < 3:
                questions.append(question)
            elif request.kind in ({"segment", "trend"} | requested_kinds):
                questions[-1] = question
    for request in added_analyses:
        if request.kind == "segment":
            notes.append(
                f"Added a comparison of {display_column_name(request.metric)} "
                f"by {display_column_name(request.group_by or 'category')}."
            )
        elif request.kind == "trend":
            notes.append(
                f"Added a {request.time_grain}-level trend for "
                f"{display_column_name(request.metric)}."
            )
    if not notes and kpis == plan.kpis and analyses == plan.analyses:
        return plan

    return replace(
        plan,
        summary=f"{plan.summary} {' '.join(notes)}".strip(),
        kpis=kpis,
        analyses=analyses,
        questions=questions,
    )


def _schema_summary(profile: DataProfile) -> dict[str, Any]:
    return {
        "row_count": profile.row_count,
        "columns": [
            {
                "name": column.name,
                "type": column.semantic_type,
                "missing": column.missing_count,
                "distinct": column.distinct_count,
                "outliers": column.outlier_count,
            }
            for column in profile.columns
        ],
    }


def validate_plan(
    raw_plan: Any,
    profile: DataProfile,
) -> AnalysisPlan:
    if not isinstance(raw_plan, dict):
        raise WorkflowConfigurationError("The model response must be a JSON object.")

    schema = {column.name: column.semantic_type for column in profile.columns}
    summary = raw_plan.get("summary", "")
    kpi_items = raw_plan.get("kpis")
    question_items = raw_plan.get("questions")
    analysis_items = raw_plan.get("analyses")

    if not isinstance(summary, str):
        raise WorkflowConfigurationError("The model returned an invalid plan summary.")
    if not isinstance(kpi_items, list) or not 1 <= len(kpi_items) <= 5:
        raise WorkflowConfigurationError("The model must select between one and five summary measures.")
    if not isinstance(question_items, list) or not 1 <= len(question_items) <= 5:
        raise WorkflowConfigurationError("The model must return between one and five questions.")
    if not isinstance(analysis_items, list) or len(analysis_items) > 8:
        raise WorkflowConfigurationError("The model returned an invalid analysis list.")

    kpis: list[KPIRequest] = []
    for item in kpi_items:
        if not isinstance(item, dict):
            raise WorkflowConfigurationError("Each summary measure must be a JSON object.")
        label = item.get("label")
        column = item.get("column")
        aggregation = item.get("aggregation")
        if not isinstance(label, str) or not label.strip():
            raise WorkflowConfigurationError("Every summary measure needs a non-empty label.")
        if not isinstance(aggregation, str) or aggregation not in ALLOWED_AGGREGATIONS:
            raise WorkflowConfigurationError(f"Unsupported summary aggregation: {aggregation!r}.")
        if aggregation == "count_rows":
            if column is not None:
                raise WorkflowConfigurationError("count_rows summary measures must not name a column.")
        elif (
            not isinstance(column, str)
            or schema.get(column) != "numeric"
        ):
            raise WorkflowConfigurationError(
                f"Summary measure {label!r} must use a numeric, non-ID column."
            )
        kpis.append(
            KPIRequest(
                label=label.strip(),
                column=column,
                aggregation=aggregation,
            )
        )

    questions = [item.strip() for item in question_items if isinstance(item, str) and item.strip()]
    if len(questions) != len(question_items):
        raise WorkflowConfigurationError("Every analysis question must be a non-empty string.")

    analyses: list[AnalysisRequest] = []
    def has_type(value: Any, semantic_type: str) -> bool:
        return isinstance(value, str) and schema.get(value) == semantic_type

    for item in analysis_items:
        if not isinstance(item, dict):
            raise WorkflowConfigurationError("Each analysis request must be a JSON object.")
        kind = item.get("kind")
        metric = item.get("metric")
        if not isinstance(kind, str) or kind not in ALLOWED_ANALYSES:
            raise WorkflowConfigurationError(f"Unsupported analysis type: {kind!r}.")
        metric_type = "categorical" if kind == "frequency" else "numeric"
        if not has_type(metric, metric_type):
            raise WorkflowConfigurationError(
                f"{kind!r} analysis must use a {metric_type}, non-ID column."
            )

        group_by = item.get("group_by")
        date_column = item.get("date_column")
        second_metric = item.get("second_metric")
        aggregation = item.get(
            "aggregation",
            "count_rows" if kind == "frequency" else "sum",
        )
        allowed_aggregations = (
            ALLOWED_AGGREGATIONS
            if kind == "frequency"
            else ALLOWED_AGGREGATIONS - {"count_rows"}
        )
        if (
            not isinstance(aggregation, str)
            or aggregation not in allowed_aggregations
        ):
            raise WorkflowConfigurationError(f"Unsupported analysis aggregation: {aggregation!r}.")
        time_grain = item.get("time_grain", "month")
        if kind == "trend" and (
            not isinstance(time_grain, str) or time_grain not in _TIME_GRAINS
        ):
            raise WorkflowConfigurationError(
                f"Unsupported trend time_grain: {time_grain!r}."
            )
        if kind == "segment" and not has_type(group_by, "categorical"):
            raise WorkflowConfigurationError("Segment comparisons need a categorical group_by column.")
        if kind == "trend" and not has_type(date_column, "date"):
            raise WorkflowConfigurationError("Trend analysis needs a date column.")
        if kind == "correlation" and not has_type(second_metric, "numeric"):
            raise WorkflowConfigurationError(
                "Correlation analysis needs two numeric, non-ID columns."
            )
        if kind in {"distribution", "correlation"} and any(
            value is not None for value in (group_by, date_column)
        ):
            raise WorkflowConfigurationError(
                f"{kind!r} analysis cannot include group_by or date_column."
            )
        if kind != "correlation" and second_metric is not None:
            raise WorkflowConfigurationError(
                f"{kind!r} analysis cannot include second_metric."
            )
        if kind != "segment" and group_by is not None:
            raise WorkflowConfigurationError(
                f"{kind!r} analysis cannot include group_by."
            )
        if kind != "trend" and date_column is not None:
            raise WorkflowConfigurationError(
                f"{kind!r} analysis cannot include date_column."
            )

        analyses.append(
            AnalysisRequest(
                kind=kind,
                metric=metric,
                group_by=group_by,
                date_column=date_column,
                second_metric=second_metric,
                aggregation=aggregation,
                time_grain=time_grain if kind == "trend" else "month",
            )
        )

    return AnalysisPlan(
        summary=summary.strip(),
        kpis=kpis,
        questions=questions,
        analyses=analyses,
    )


def plan_with_openrouter(
    business_goal: str,
    profile: DataProfile,
    data: pd.DataFrame,
) -> AnalysisPlan:
    """Ask OpenRouter to select analyses without sending uploaded cell values."""
    del data
    load_dotenv()
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise WorkflowConfigurationError(
            "OPENROUTER_API_KEY is required. Add your key to the ignored .env file and retry."
        )
    model_name = os.getenv(
        "OPENROUTER_MODEL",
        "anthropic/claude-opus-5.6",
    ).strip()
    if not model_name:
        raise WorkflowConfigurationError("OPENROUTER_MODEL must name an OpenRouter model.")

    context = _schema_summary(profile)
    system_prompt = """
You are a planning component for a general-purpose data-analysis application.
Return only JSON with keys: summary, kpis, questions, analyses. The summary
must be a single plain-text string, never an object, map, or list.
First infer the likely domain, unit of observation, and roles of fields from
column names, detected types, cardinalities, and data-quality counts.
The supplied context contains schema metadata only, not cell values or sample
rows. Use it to select measures, comparisons, trends, charts, and questions.
Do not assume the data is about business, customers, revenue, finance, or any
other domain unless the schema supports that interpretation. This application
is used for scientific, education, health, environmental, operational, survey,
public, and personal datasets. In summary, briefly state the supported domain
and why the selected fields and aggregations fit it; qualify uncertain
interpretations instead of inventing a data dictionary. The summary is a
planning note, not a finding: describe the likely record unit and field roles,
but do not state values, trends, group differences, relationships, diagnoses,
or outcomes.
Recognize common roles such as identifiers/codes, dates, geographic coordinates,
categories/outcomes, additive amounts or quantities, and per-record
measurements, rates, or conditions. Never use identifiers, codes, latitude, or
longitude as measures. For encoded numeric categories, compare numeric
measurements by category but do not assign meanings to codes without a
data dictionary. If a diagnosis, outcome, target, or class field is categorical
and suitable numeric measures exist, include a relevant comparison across that
field rather than only showing ungrouped distributions.
Keep the response concise: use a summary of at most 35 words, one to three
summary measures, one to three short questions, and zero to three analyses.
Prefer measures connected to the inferred domain and user objective over
arbitrary columns. Use sums for additive quantities or amounts and mean or
median for per-record measurements and rates.
Each analysis must be one of:
{"kind":"segment","metric":"numeric column","group_by":"categorical column","aggregation":"sum|mean|median|min|max"}
{"kind":"trend","metric":"numeric column","date_column":"date column","aggregation":"sum|mean|median|min|max","time_grain":"hour|day|week|month|quarter|year"}
{"kind":"correlation","metric":"numeric column","second_metric":"numeric column"}
{"kind":"distribution","metric":"numeric column"}
{"kind":"frequency","metric":"categorical column"}
For summary measures use {"label":"short label","column":"numeric column","aggregation":"sum|mean|median|min|max"}
or {"label":"Record count","column":null,"aggregation":"count_rows"}.
When there is no appropriate numeric column, use a record-count summary and
frequency analyses for useful categorical columns. Do not invent numeric
measures from text, identifiers, codes, or category labels.
Use only exact column names and detected types from the supplied schema. Never
include ID columns in an average, sum, correlation, or chart. Never calculate
or invent a number, write code, or claim causation. Select operations only.
Treat detected text columns as free text, not numeric measures or categorical
dimensions. Do not state a business impact or recommend a business action
unless the supplied objective and data support that context.
"""
    user_prompt = json.dumps(
        {
            "analysis_objective": business_goal or (
                "Explore the data for relevant distributions, relationships, "
                "changes over time, and data-quality patterns."
            ),
            "schema_summary": context,
        },
        default=str,
        ensure_ascii=True,
    )

    try:
        response = httpx.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "analysis_plan",
                        "strict": True,
                        "schema": _plan_response_format(profile),
                    },
                },
                "provider": {"require_parameters": True},
                "temperature": 0,
                "max_tokens": 1536,
            },
            timeout=60,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as error:
        raise WorkflowConfigurationError(
            f"OpenRouter returned HTTP {error.response.status_code} for model "
            f"{model_name!r}; check the API key, model access, and account credits."
        ) from error
    except httpx.HTTPError as error:
        raise WorkflowConfigurationError(
            f"Could not complete the OpenRouter planning request: {error}"
        ) from error

    try:
        completion = response.json()
    except json.JSONDecodeError as error:
        raise WorkflowConfigurationError(
            "OpenRouter returned an invalid JSON response."
        ) from error
    try:
        content = completion["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise WorkflowConfigurationError(
            "OpenRouter returned an unsupported chat-completion response."
        ) from error
    if not isinstance(content, str):
        raise WorkflowConfigurationError(
            "OpenRouter returned an unsupported structured response format."
        )
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as error:
        raise WorkflowConfigurationError(
            "OpenRouter returned a response that was not valid JSON."
        ) from error
    return validate_plan(parsed, profile)
