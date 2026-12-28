from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Aggregation = Literal["sum", "mean", "median", "min", "max", "count_rows"]
AnalysisKind = Literal["segment", "trend", "correlation", "distribution", "frequency"]
TimeGrain = Literal["hour", "day", "week", "month", "quarter", "year"]
ChartType = Literal["bar", "pie", "radial", "histogram", "line", "scatter"]


@dataclass(frozen=True)
class KPIRequest:
    label: str
    column: str | None
    aggregation: Aggregation


@dataclass(frozen=True)
class AnalysisRequest:
    kind: AnalysisKind
    metric: str
    group_by: str | None = None
    date_column: str | None = None
    second_metric: str | None = None
    aggregation: Aggregation = "sum"
    time_grain: TimeGrain = "month"


@dataclass(frozen=True)
class AnalysisPlan:
    summary: str
    kpis: list[KPIRequest]
    questions: list[str]
    analyses: list[AnalysisRequest]


@dataclass(frozen=True)
class AnalysisResult:
    result_id: str
    kind: str
    title: str
    value: float | int | None
    facts: dict[str, Any] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    metric: str | None = None
    group_by: str | None = None
    date_column: str | None = None
    second_metric: str | None = None


@dataclass(frozen=True)
class Insight:
    title: str
    why_it_matters: str
    recommended_action: str
    evidence_label: str
    result_id: str
    evidence_key: str
    value: float | int
    data_scope: str
    verified: bool = False


@dataclass(frozen=True)
class ChartSpec:
    result_id: str
    kind: AnalysisKind
    title: str
    metric: str
    chart_type: ChartType
    group_by: str | None = None
    date_column: str | None = None
    second_metric: str | None = None
    time_grain: TimeGrain = "month"
    metrics: tuple[str, ...] = ()
