from __future__ import annotations

import base64
import io
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd

from data_analyst_agent.models import AnalysisPlan, ChartSpec
from data_analyst_agent.visualization import split_dashboard_chart_specs

_PBIP_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/pbip/pbipProperties/1.0.0/schema.json"
_REPORT_PROPERTIES_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json"
_SEMANTIC_MODEL_PROPERTIES_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/semanticModel/definitionProperties/1.0.0/schema.json"
_REPORT_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/2.1.0/schema.json"
_PAGE_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.0.0/schema.json"
_PAGES_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.1.0/schema.json"
_VERSION_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json"
_VISUAL_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/1.4.0/schema.json"


@dataclass(frozen=True)
class _Table:
    name: str
    frame: pd.DataFrame
    types: dict[str, str]
    hidden_columns: frozenset[str] = frozenset()


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def _m_string(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _m_type(data_type: str) -> str:
    return {
        "string": "type text",
        "double": "type number",
        "dateTime": "type datetime",
        "boolean": "type logical",
        "int64": "Int64.Type",
    }[data_type]


def _m_expression(frame: pd.DataFrame, types: dict[str, str]) -> str:
    records = frame.to_json(
        orient="records",
        date_format="iso",
        date_unit="ms",
        default_handler=str,
    ).encode("utf-8")
    encoded = base64.b64encode(records).decode("ascii")
    columns = list(frame.columns)
    names = ", ".join(_m_string(str(column)) for column in columns)
    transformations = ", ".join(
        "{" + _m_string(str(column)) + ", " + _m_type(types[str(column)]) + "}"
        for column in columns
    )
    return (
        "let\n"
        f"    Source = Json.Document(Binary.FromText({_m_string(encoded)}, BinaryEncoding.Base64)),\n"
        f"    Records = Table.FromRecords(Source, {{{names}}}, MissingField.UseNull),\n"
        f"    Typed = Table.TransformColumnTypes(Records, {{{transformations}}}, \"en-US\")\n"
        "in\n"
        "    Typed"
    )


def _lineage_tag() -> str:
    return str(uuid4())


def _model_table(
    table: _Table,
    measures: Sequence[dict[str, object]] = (),
) -> dict[str, object]:
    columns = []
    for name in table.frame.columns:
        data_type = table.types[str(name)]
        columns.append(
            {
                "name": str(name),
                "dataType": data_type,
                "sourceColumn": str(name),
                "summarizeBy": "sum" if data_type in {"double", "int64"} else "none",
                "lineageTag": _lineage_tag(),
                "isHidden": str(name) in table.hidden_columns,
            }
        )
    definition: dict[str, object] = {
        "name": table.name,
        "lineageTag": _lineage_tag(),
        "columns": columns,
        "partitions": [
            {
                "name": table.name,
                "mode": "import",
                "source": {
                    "type": "m",
                    "expression": _m_expression(table.frame, table.types),
                },
            }
        ],
    }
    if measures:
        definition["measures"] = list(measures)
    return definition


def _source_column(table: str, column: str) -> dict[str, object]:
    return {
        "Column": {
            "Expression": {"SourceRef": {"Entity": table}},
            "Property": column,
        }
    }


def _projection(
    table: str,
    column: str,
    *,
    display_name: str | None = None,
) -> dict[str, object]:
    return {
        "field": _source_column(table, column),
        "queryRef": f"{table}.{column}",
        "nativeQueryRef": column,
        "displayName": display_name or column,
    }


def _visual(
    visual_name: str,
    visual_type: str,
    title: str,
    position: dict[str, int],
    query_state: dict[str, object] | None = None,
) -> dict[str, object]:
    visual: dict[str, object] = {"visualType": visual_type}
    if query_state is not None:
        visual["query"] = {"queryState": query_state}
    visual["objects"] = {
        "title": [
            {
                "properties": {
                    "show": {"expr": {"Literal": {"Value": "true"}}},
                    "text": {"expr": {"Literal": {"Value": f"'{title.replace(chr(39), chr(39) * 2)}'"}}},
                }
            }
        ]
    }
    return {
        "$schema": _VISUAL_SCHEMA,
        "name": visual_name,
        "position": position,
        "visual": visual,
    }


def _measure_projection(
    table: str,
    measure: str,
    *,
    display_name: str,
) -> dict[str, object]:
    return {
        "field": {
            "Measure": {
                "Expression": {"SourceRef": {"Entity": table}},
                "Property": measure,
            }
        },
        "queryRef": f"{table}.{measure}",
        "nativeQueryRef": measure,
        "displayName": display_name,
    }


def _dax_column(table: str, column: str) -> str:
    escaped_column = column.replace("]", "]]")
    escaped_table = table.replace("'", "''")
    return f"'{escaped_table}'[{escaped_column}]"


def _aggregate_expression(table: str, column: str, aggregation: str) -> str:
    functions = {
        "sum": "SUM",
        "mean": "AVERAGE",
        "median": "MEDIAN",
        "min": "MIN",
        "max": "MAX",
    }
    try:
        function = functions[aggregation]
    except KeyError as error:
        raise ValueError(f"Unsupported Power BI aggregation: {aggregation!r}.") from error
    return f"{function}({_dax_column(table, column)})"


def _measure_definition(
    name: str,
    expression: str,
    *,
    format_string: str = "#,0.00",
) -> dict[str, object]:
    return {
        "name": name,
        "expression": expression,
        "formatString": format_string,
        "lineageTag": _lineage_tag(),
    }


def _unique_column_name(frame: pd.DataFrame, desired: str) -> str:
    name = desired
    suffix = 1
    while name in frame.columns:
        name = f"{desired}_{suffix}"
        suffix += 1
    return name


def _period_values(series: pd.Series, grain: str) -> pd.Series:
    dates = pd.to_datetime(series, errors="coerce")
    if grain == "hour":
        return dates.dt.floor("h")
    if grain == "day":
        return dates.dt.normalize()
    periods = {
        "week": "W-SUN",
        "month": "M",
        "quarter": "Q",
        "year": "Y",
    }
    try:
        return dates.dt.to_period(periods[grain]).dt.start_time
    except KeyError as error:
        raise ValueError(f"Unsupported Power BI trend grain: {grain!r}.") from error


def _visual_for_chart(
    table_name: str,
    spec: ChartSpec,
    category_column: str | None,
    measure_name: str | None,
    row_key: str,
    position: dict[str, int],
    visual_name: str,
) -> dict[str, object]:
    if spec.kind == "correlation":
        if spec.second_metric is None:
            raise ValueError("A correlation chart is missing its second metric.")
        query_state = {
            "X": {"projections": [_projection(table_name, spec.metric)]},
            "Y": {"projections": [_projection(table_name, spec.second_metric)]},
            "Details": {"projections": [_projection(table_name, row_key)]},
        }
        return _visual(visual_name, "scatterChart", spec.title, position, query_state)

    if category_column is None or measure_name is None:
        raise ValueError(f"Chart {spec.result_id!r} is missing an axis or measure.")
    if spec.kind == "trend":
        visual_type = "lineChart"
        category_label = f"{spec.time_grain.title()} · {spec.date_column or 'Period'}"
    elif spec.kind == "frequency" and spec.chart_type == "pie":
        visual_type = "donutChart"
        category_label = spec.metric
    elif spec.kind == "frequency":
        visual_type = "clusteredBarChart"
        category_label = spec.metric
    elif spec.kind == "segment":
        visual_type = "clusteredBarChart"
        category_label = spec.group_by or "Category"
    else:
        visual_type = "clusteredColumnChart"
        category_label = spec.metric

    query_state = {
        "Category": {
            "projections": [
                _projection(table_name, category_column, display_name=category_label)
            ]
        },
        "Y": {
            "projections": [
                _measure_projection(
                    table_name,
                    measure_name,
                    display_name=spec.metric if spec.kind != "frequency" else "Records",
                )
            ]
        },
    }
    return _visual(visual_name, visual_type, spec.title, position, query_state)


def _slicer_visual(
    table_name: str,
    column: str,
    position: dict[str, int],
    visual_name: str,
) -> dict[str, object]:
    return _visual(
        visual_name,
        "slicer",
        column,
        position,
        {
            "Values": {
                "projections": [
                    _projection(table_name, column, display_name=column)
                ]
            }
        },
    )


def _report_page(
    page_name: str,
    display_name: str,
    height: int,
) -> dict[str, object]:
    return {
        "$schema": _PAGE_SCHEMA,
        "name": page_name,
        "displayName": display_name,
        "displayOption": "FitToPage",
        "width": 1280,
        "height": height,
    }


def _chart_position(index: int, top: int, tab_order: int) -> dict[str, int]:
    column = index % 2
    row = index // 2
    width = 608
    height = 230
    return {
        "x": 24 + column * 624,
        "y": top + row * 246,
        "z": 0,
        "width": width,
        "height": height,
        "tabOrder": tab_order,
    }


def _safe_project_name(file_name: str) -> str:
    stem = Path(file_name).stem
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_-")[:48]
    return cleaned or "Dashboard"


def build_powerbi_project_zip(
    data: pd.DataFrame,
    plan: AnalysisPlan,
    chart_specs: list[ChartSpec],
    filter_columns: Sequence[str],
    file_name: str,
    chart_colors: Sequence[str],
    context: str = "",
) -> bytes:
    """Build a Power BI report with shared data, dynamic measures, and native slicers."""
    project_name = _safe_project_name(file_name)
    report_folder = f"{project_name}.Report"
    model_folder = f"{project_name}.SemanticModel"
    table_name = "DashboardData"
    frame = data.copy().reset_index(drop=True)
    row_key = _unique_column_name(frame, "__DAA_Row")
    frame[row_key] = [str(index + 1) for index in range(len(frame))]
    hidden_columns = {row_key}

    measures: list[dict[str, object]] = []
    kpi_measures: list[tuple[str, str]] = []
    for index, kpi in enumerate(plan.kpis, start=1):
        measure_name = f"__DAA_KPI_{index:02d}"
        expression = (
            f"COUNTROWS('{table_name}')"
            if kpi.aggregation == "count_rows"
            else _aggregate_expression(table_name, kpi.column or "", kpi.aggregation)
        )
        measures.append(
            _measure_definition(
                measure_name,
                expression,
                format_string="#,0" if kpi.aggregation == "count_rows" else "#,0.00",
            )
        )
        kpi_measures.append((kpi.label, measure_name))

    analyses_by_id = {
        f"analysis_{index}": analysis
        for index, analysis in enumerate(plan.analyses, start=1)
    }
    chart_fields: dict[str, str] = {}
    chart_measures: dict[str, str] = {}
    for index, spec in enumerate(chart_specs, start=1):
        if spec.kind == "trend":
            if spec.date_column is None:
                raise ValueError("A trend chart is missing its date column.")
            period_column = _unique_column_name(frame, f"__DAA_Period_{index:02d}")
            frame[period_column] = _period_values(frame[spec.date_column], spec.time_grain)
            hidden_columns.add(period_column)
            chart_fields[spec.result_id] = period_column

        if spec.kind == "distribution" and spec.chart_type == "histogram":
            numeric_values = pd.to_numeric(frame[spec.metric], errors="coerce")
            bin_count = min(10, max(1, int(numeric_values.nunique())))
            bin_column = _unique_column_name(frame, f"__DAA_Bin_{index:02d}")
            frame[bin_column] = pd.cut(numeric_values, bins=bin_count).astype("string").astype(object)
            hidden_columns.add(bin_column)
            chart_fields[spec.result_id] = bin_column

        measure_name = f"__DAA_Chart_{index:02d}"
        if spec.kind in {"segment", "trend"}:
            analysis = analyses_by_id.get(spec.result_id)
            if analysis is None:
                raise ValueError(f"Chart {spec.result_id!r} has no analysis plan entry.")
            expression = _aggregate_expression(table_name, spec.metric, analysis.aggregation)
        elif spec.kind == "frequency":
            expression = (
                f"COUNTROWS(FILTER('{table_name}', "
                f"NOT ISBLANK({_dax_column(table_name, spec.metric)})))"
            )
        elif spec.kind == "distribution" and spec.chart_type == "histogram":
            expression = (
                f"COUNTROWS(FILTER('{table_name}', "
                f"NOT ISBLANK({_dax_column(table_name, chart_fields[spec.result_id])})))"
            )
        elif spec.kind == "distribution":
            expression = f"COUNT({_dax_column(table_name, spec.metric)})"
        elif spec.kind == "correlation":
            if spec.second_metric is None:
                raise ValueError("A correlation chart is missing its second measure.")
            expression = (
                f"COUNTROWS(FILTER('{table_name}', "
                f"NOT ISBLANK({_dax_column(table_name, spec.metric)}) && "
                f"NOT ISBLANK({_dax_column(table_name, spec.second_metric)})))"
            )
        else:
            raise ValueError(f"Unsupported Power BI chart kind: {spec.kind!r}.")
        measures.append(_measure_definition(measure_name, expression))
        chart_measures[spec.result_id] = measure_name

    data_types: dict[str, str] = {}
    for column in frame.columns:
        series = frame[column]
        if pd.api.types.is_bool_dtype(series.dtype):
            data_types[str(column)] = "boolean"
        elif pd.api.types.is_datetime64_any_dtype(series.dtype):
            data_types[str(column)] = "dateTime"
        elif pd.api.types.is_integer_dtype(series.dtype):
            data_types[str(column)] = "int64"
        elif pd.api.types.is_numeric_dtype(series.dtype):
            data_types[str(column)] = "double"
        else:
            data_types[str(column)] = "string"

    table = _Table(
        table_name,
        frame,
        data_types,
        frozenset(hidden_columns),
    )
    model = {
        "name": project_name,
        "compatibilityLevel": 1600,
        "model": {
            "culture": "en-US",
            "tables": [_model_table(table, measures)],
        },
    }

    report_definition = {
        "$schema": _REPORT_SCHEMA,
        "themeCollection": {
            "baseTheme": {
                "name": "CY24SU06",
                "reportVersionAtImport": "5.55",
                "type": "SharedResources",
            },
            "customTheme": {
                "name": "Data Analyst Agent",
                "reportVersionAtImport": "5.55",
                "type": "RegisteredResources",
            },
        },
        "resourcePackages": [
            {
                "name": "RegisteredResources",
                "type": "RegisteredResources",
                "items": [
                    {
                        "name": "Data Analyst Agent.json",
                        "path": "RegisteredResources/Data Analyst Agent.json",
                        "type": "CustomTheme",
                    }
                ],
            }
        ],
        "settings": {
            "exportDataMode": "AllowSummarizedAndUnderlying",
            "defaultFilterActionIsDataFilter": True,
        },
    }

    valid_filter_columns = list(dict.fromkeys(filter_columns))
    unknown_filters = set(valid_filter_columns) - set(frame.columns)
    if unknown_filters:
        raise ValueError(
            "Power BI slicers reference missing columns: "
            + ", ".join(sorted(unknown_filters))
        )

    overview_specs, theme_groups = split_dashboard_chart_specs(
        chart_specs,
        context=f"{file_name} {context} {plan.summary}",
    )
    dashboard_pages = [("overview", "Overview", overview_specs)]
    dashboard_pages.extend(
        (page_id, title, specs)
        for page_id, title, _, specs in theme_groups
    )
    pages: list[tuple[str, str, list[dict[str, object]], int]] = []
    for page_name, display_name, chart_batch in dashboard_pages:
        visuals: list[dict[str, object]] = []

        slicer_columns = min(4, len(valid_filter_columns))
        slicer_width = (
            (1232 - max(0, slicer_columns - 1) * 12) // slicer_columns
            if slicer_columns
            else 0
        )
        slicer_height = 60
        slicer_gap = 8
        slicer_rows = math.ceil(len(valid_filter_columns) / 4)
        for index, column in enumerate(valid_filter_columns):
            row, col = divmod(index, 4)
            visuals.append(
                _slicer_visual(
                    table_name,
                    column,
                    {
                        "x": 24 + col * (slicer_width + 12),
                        "y": 16 + row * (slicer_height + slicer_gap),
                        "z": 0,
                        "width": slicer_width,
                        "height": slicer_height,
                        "tabOrder": len(visuals) + 1,
                    },
                    f"slicer_{index + 1:02d}",
                )
            )

        filters_bottom = (
            16 + slicer_rows * (slicer_height + slicer_gap)
            if slicer_rows
            else 20
        )
        kpi_top = filters_bottom + (10 if slicer_rows else 0)
        page_kpi_measures = (
            kpi_measures
            if page_name == "overview"
            else [
                (spec.title, chart_measures[spec.result_id])
                for spec in chart_batch
                if spec.result_id in chart_measures
            ][:4]
        )
        kpi_columns = min(6, len(page_kpi_measures))
        kpi_rows = math.ceil(len(page_kpi_measures) / kpi_columns) if kpi_columns else 0
        kpi_height = 68
        kpi_gap = 8
        kpi_width = (
            (1232 - max(0, kpi_columns - 1) * 12) // kpi_columns
            if kpi_columns
            else 0
        )
        for index, (label, measure_name) in enumerate(page_kpi_measures):
            row, col = divmod(index, 6)
            query_state = {
                "Values": {
                    "projections": [
                        _measure_projection(
                            table_name,
                            measure_name,
                            display_name=label,
                        )
                    ]
                }
            }
            visuals.append(
                _visual(
                    f"kpi_{index + 1:02d}",
                    "card",
                    label,
                    {
                        "x": 24 + col * (kpi_width + 12),
                        "y": kpi_top + row * (kpi_height + kpi_gap),
                        "z": 0,
                        "width": kpi_width,
                        "height": kpi_height,
                        "tabOrder": len(visuals) + 1,
                    },
                    query_state,
                )
            )

        charts_top = (
            kpi_top + kpi_rows * (kpi_height + kpi_gap) + 8
            if kpi_rows
            else kpi_top
        )
        for index, spec in enumerate(chart_batch):
            category_column = chart_fields.get(spec.result_id)
            if spec.kind == "segment":
                category_column = spec.group_by
            elif spec.kind == "frequency":
                category_column = spec.metric
            elif spec.kind == "distribution" and spec.chart_type != "histogram":
                category_column = spec.metric
            visuals.append(
                _visual_for_chart(
                    table_name,
                    spec,
                    category_column,
                    chart_measures.get(spec.result_id),
                    row_key,
                    _chart_position(index, charts_top, len(visuals) + 1),
                    f"chart_{index + 1:02d}",
                )
            )

        chart_rows = math.ceil(len(chart_batch) / 2)
        page_height = max(
            720,
            charts_top + chart_rows * 230 + max(0, chart_rows - 1) * 16 + 24,
        )
        pages.append((page_name, display_name, visuals, page_height))

    archive = io.BytesIO()
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as project:
        project.writestr(
            f"{project_name}.pbip",
            _json_bytes(
                {
                    "$schema": _PBIP_SCHEMA,
                    "version": "1.0",
                    "artifacts": [{"report": {"path": report_folder}}],
                }
            ),
        )
        project.writestr(
            f"{report_folder}/definition.pbir",
            _json_bytes(
                {
                    "$schema": _REPORT_PROPERTIES_SCHEMA,
                    "version": "4.0",
                    "datasetReference": {"byPath": {"path": f"../{model_folder}"}},
                }
            ),
        )
        project.writestr(
            f"{report_folder}/definition/report.json",
            _json_bytes(report_definition),
        )
        project.writestr(
            f"{report_folder}/definition/version.json",
            _json_bytes({"$schema": _VERSION_SCHEMA, "version": "1.0.0"}),
        )
        project.writestr(
            f"{report_folder}/definition/pages/pages.json",
            _json_bytes(
                {
                    "$schema": _PAGES_SCHEMA,
                    "pageOrder": [page_name for page_name, _, _, _ in pages],
                    "activePageName": pages[0][0],
                }
            ),
        )

        for page_name, display_name, visuals, page_height in pages:
            page_directory = f"{report_folder}/definition/pages/{page_name}"
            project.writestr(
                f"{page_directory}/page.json",
                _json_bytes(_report_page(page_name, display_name, page_height)),
            )
            for visual in visuals:
                project.writestr(
                    f"{page_directory}/visuals/{visual['name']}/visual.json",
                    _json_bytes(visual),
                )

        project.writestr(
            f"{report_folder}/StaticResources/RegisteredResources/Data Analyst Agent.json",
            _json_bytes(
                {
                    "name": "Data Analyst Agent",
                    "dataColors": list(chart_colors),
                    "background": "#ffffff",
                    "foreground": "#173f5f",
                    "tableAccent": "#087f8c",
                }
            ),
        )
        project.writestr(
            f"{model_folder}/definition.pbism",
            _json_bytes(
                {
                    "$schema": _SEMANTIC_MODEL_PROPERTIES_SCHEMA,
                    "version": "4.0",
                }
            ),
        )
        project.writestr(
            f"{model_folder}/model.bim",
            _json_bytes(model),
        )
        project.writestr(
            "README.txt",
            (
                "Power BI Desktop project export\n"
                "1. Extract this ZIP file to a folder with a short path.\n"
                f"2. Open {project_name}.pbip in Power BI Desktop.\n"
                "3. To create a single .pbix file, use File > Save as in Power BI Desktop.\n"
                "The semantic model contains the full cleaned dataset and measures.\n"
                "Native categorical and date slicers filter every visual on their report page.\n"
                "Slicer selections start cleared in Power BI; web-app filter selections are not copied.\n"
            ),
        )

    return archive.getvalue()
