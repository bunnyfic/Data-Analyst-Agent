import base64
import io
import json
import zipfile
from dataclasses import replace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from data_analyst_agent import planning
from data_analyst_agent.analysis import VerificationError, build_insights, verify_insights
from data_analyst_agent.models import (
    AnalysisPlan,
    AnalysisRequest,
    AnalysisResult,
    ChartSpec,
    KPIRequest,
)
from data_analyst_agent.planning import (
    WorkflowConfigurationError,
    _plan_response_format,
    get_default_planner,
    plan_from_profile,
    plan_with_smart_fallback,
    validate_plan,
)
from data_analyst_agent.powerbi_export import build_powerbi_project_zip
from data_analyst_agent.profiling import profile_data
from data_analyst_agent.reporting import render_html_report
from data_analyst_agent.storage import recent_runs, save_run
from data_analyst_agent.workflow import build_workflow, run_workflow
from data_analyst_agent.visualization import (
    apply_dashboard_filters,
    apply_radial_chart_preference,
    build_figures,
    group_chart_specs,
    requested_soil_nutrient_radial_chart,
    split_dashboard_chart_specs,
)

import app as api


@pytest.fixture
def sales_data():
    return pd.DataFrame(
        {
            "order_id": [f"O-{index}" for index in range(1, 9)],
            "order_date": [
                "2025-01-02",
                "2025-01-19",
                "2025-02-04",
                "2025-02-20",
                "2025-03-03",
                "2025-03-18",
                "2025-04-07",
                "2025-04-22",
            ],
            "region": ["North", "South", "North", "South", "North", "South", "North", "South"],
            "quantity": [1, 2, 1, 3, 2, 4, 3, 5],
            "sales": [100, 120, 80, 150, 200, 220, 180, 280],
        }
    )


def sales_plan():
    return AnalysisPlan(
        summary="Measure sales performance by region and over time.",
        kpis=[
            KPIRequest("Total sales", "sales", "sum"),
            KPIRequest("Average sales", "sales", "mean"),
            KPIRequest("Average quantity", "quantity", "mean"),
        ],
        questions=["Which region has the highest sales?", "How did sales change by month?"],
        analyses=[
            AnalysisRequest("segment", "sales", group_by="region", aggregation="sum"),
            AnalysisRequest("trend", "sales", date_column="order_date", aggregation="sum"),
            AnalysisRequest("correlation", "sales", second_metric="quantity"),
            AnalysisRequest("distribution", "sales"),
        ],
    )


def test_langgraph_runs_all_stages_and_verifies_only_supported_findings(sales_data):
    result = run_workflow(
        sales_data,
        "Understand sales by region and over time.",
        planner=lambda goal, profile, cleaned: sales_plan(),
    )

    assert result["profile"].row_count == 8
    assert len(result["cleaned"].data) == 8
    assert result["plan"].summary.startswith("Measure sales")
    assert result["charts"]
    assert {insight.title for insight in result["verified_insights"]} == {
        "Highest Sales for Region=South",
        "Sales increased over time",
    }
    assert all(insight.verified for insight in result["verified_insights"])
    assert result["results"][0].value == 1330


def test_categorical_only_environmental_data_gets_frequency_analysis():
    observations = pd.DataFrame(
        {
            "habitat": ["forest", "shore", "forest", "wetland", "forest", "shore"],
            "species": ["owl", "seal", "fox", "heron", "deer", "owl"],
        }
    )
    plan = validate_plan(
        {
            "summary": "Describe the habitat categories and observation coverage.",
            "kpis": [
                {"label": "Observation count", "column": None, "aggregation": "count_rows"}
            ],
            "questions": ["Which habitat is most frequently observed?"],
            "analyses": [{"kind": "frequency", "metric": "habitat"}],
        },
        profile_data(observations),
    )

    result = run_workflow(
        observations,
        "Explore the distribution of wildlife observations.",
        planner=lambda goal, profile, cleaned: plan,
    )

    frequency = next(item for item in result["results"] if item.kind == "frequency")
    assert result["results"][0].value == len(observations)
    assert frequency.rows[0] == {"group": "forest", "value": 3, "percent": 50.0}
    assert result["charts"][0].kind == "frequency"
    assert result["charts"][0].chart_type == "pie"
    assert any(
        insight.title == "Most common value in Habitat" and insight.verified
        for insight in result["verified_insights"]
    )
    figures = build_figures(
        result["cleaned"].data,
        result["results"],
        result["charts"],
    )
    assert len(figures) == 1

    numeric_data = pd.DataFrame({"measurement": [1, 2, 3]})
    with pytest.raises(WorkflowConfigurationError, match="categorical"):
        validate_plan(
            {
                "summary": "Count each numeric value.",
                "kpis": [
                    {"label": "Record count", "column": None, "aggregation": "count_rows"}
                ],
                "questions": ["How many records are there?"],
                "analyses": [{"kind": "frequency", "metric": "measurement"}],
            },
            profile_data(numeric_data),
        )


def test_dashboard_filters_change_calculated_kpis_and_charts(sales_data):
    result = run_workflow(
        sales_data,
        "",
        planner=lambda goal, profile, cleaned: sales_plan(),
    )
    north_only = apply_dashboard_filters(
        result["cleaned"].data,
        {"region": ["North"]},
        {},
    )
    filtered_results = run_workflow(
        north_only,
        "",
        planner=lambda goal, profile, cleaned: sales_plan(),
    )

    assert filtered_results["results"][0].value == 560
    figures = build_figures(
        north_only,
        filtered_results["results"],
        filtered_results["charts"],
    )
    assert all("order_id" not in spec.title for spec, _ in figures)
    assert len(figures) >= 2


def test_dashboard_filters_match_binary_categories_as_displayed_strings():
    data = pd.DataFrame({"PCOS_Diagnosis": [0, 1, 1, 0]})

    filtered = apply_dashboard_filters(data, {"PCOS_Diagnosis": ["1"]}, {})

    assert filtered["PCOS_Diagnosis"].tolist() == [1, 1]


def test_dashboard_applies_the_selected_chart_palette(sales_data):
    result = run_workflow(
        sales_data,
        "",
        planner=lambda goal, profile, cleaned: sales_plan(),
    )
    palette = ("#13579b", "#13a579")

    figures = build_figures(
        result["cleaned"].data,
        result["results"],
        result["charts"],
        palette=palette,
    )

    assert figures[0][1].data[0].marker.color == palette[0]


def test_chart_specs_group_into_distinct_dashboard_categories():
    specs = [
        ChartSpec("analysis_1", "distribution", "Revenue spread", "revenue", "histogram"),
        ChartSpec(
            "analysis_2",
            "segment",
            "Revenue by region",
            "revenue",
            "bar",
            group_by="region",
        ),
        ChartSpec("analysis_3", "trend", "Revenue over time", "revenue", "line", date_column="order_date"),
        ChartSpec(
            "analysis_4",
            "correlation",
            "Revenue relationship",
            "revenue",
            "scatter",
            second_metric="quantity",
        ),
        ChartSpec("analysis_5", "frequency", "Records by product", "product", "pie"),
    ]

    groups = group_chart_specs(specs, context="sales.csv")

    assert [page_id for page_id, _, _, _ in groups] == [
        "sales_revenue",
        "products_inventory",
        "geography",
    ]
    assert [spec.result_id for spec in groups[0][3]] == [
        "analysis_1",
        "analysis_3",
        "analysis_4",
    ]
    assert [spec.result_id for spec in groups[1][3]] == ["analysis_5"]
    assert [spec.result_id for spec in groups[2][3]] == ["analysis_2"]
    overview, remaining_groups = split_dashboard_chart_specs(
        specs,
        context="sales.csv",
    )
    assert [spec.result_id for spec in overview] == ["analysis_1", "analysis_3"]
    theme_chart_ids = {
        spec.result_id
        for _, _, _, group_specs in remaining_groups
        for spec in group_specs
    }
    assert theme_chart_ids.isdisjoint(spec.result_id for spec in overview)
    assert theme_chart_ids | {spec.result_id for spec in overview} == {
        spec.result_id for spec in specs
    }


def test_dashboard_overview_prioritizes_first_planned_chart():
    specs = [
        ChartSpec(
            "analysis_1",
            "segment",
            "Sales by region",
            "sales",
            "bar",
            group_by="region",
        ),
        ChartSpec("analysis_2", "distribution", "Sales spread", "sales", "histogram"),
        ChartSpec(
            "analysis_3",
            "trend",
            "Sales over time",
            "sales",
            "line",
            date_column="order_date",
        ),
    ]

    overview, remaining_groups = split_dashboard_chart_specs(
        specs,
        context="sales.csv",
    )

    assert overview == [specs[0]]
    remaining_chart_ids = {
        spec.result_id
        for _, _, _, group_specs in remaining_groups
        for spec in group_specs
    }
    assert remaining_chart_ids == {"analysis_2", "analysis_3"}


@pytest.mark.parametrize(
    ("metric", "group_by", "context", "expected_page"),
    [
        ("BMI", "PCOS_Diagnosis", "pcos_dataset.csv", "health_outcomes"),
        ("rainfall", "label", "Crop_recommendation.csv", "agriculture_environment"),
    ],
)
def test_dashboard_theme_inference_supports_medical_and_agriculture(
    metric,
    group_by,
    context,
    expected_page,
):
    chart = ChartSpec(
        "analysis_1",
        "segment",
        "Measure by group",
        metric,
        "bar",
        group_by=group_by,
    )

    groups = group_chart_specs([chart], context=context)

    assert expected_page in {page_id for page_id, _, _, _ in groups}


def test_powerbi_export_keeps_histograms_and_extra_charts_filterable():
    data = pd.DataFrame(
        {
            "measurement": list(range(1, 21)),
            "group": ["A", "B"] * 10,
            "day": pd.date_range("2025-01-01", periods=20, freq="D"),
            "comparison": list(range(20, 40)),
        }
    )
    plan = AnalysisPlan(
        summary="Compare measurements over groups and time.",
        kpis=[KPIRequest("Total measurements", "measurement", "sum")],
        questions=[],
        analyses=[
            AnalysisRequest("distribution", "measurement"),
            AnalysisRequest("segment", "measurement", group_by="group", aggregation="sum"),
            AnalysisRequest("trend", "measurement", date_column="day", aggregation="sum"),
            AnalysisRequest("correlation", "measurement", second_metric="comparison"),
            AnalysisRequest("frequency", "group"),
        ],
    )
    chart_specs = [
        ChartSpec(
            "analysis_1", "distribution", "Measurement spread", "measurement", "histogram"
        ),
        ChartSpec(
            "analysis_2",
            "segment",
            "Measurements by group",
            "measurement",
            "bar",
            group_by="group",
        ),
        ChartSpec(
            "analysis_3",
            "trend",
            "Measurements over time",
            "measurement",
            "line",
            date_column="day",
        ),
        ChartSpec(
            "analysis_4",
            "correlation",
            "Measurements association",
            "measurement",
            "scatter",
            second_metric="comparison",
        ),
        ChartSpec("analysis_5", "frequency", "Records by group", "group", "pie"),
    ]

    archive = build_powerbi_project_zip(
        data=data,
        plan=plan,
        chart_specs=chart_specs,
        filter_columns=["group", "day"],
        file_name="measurements.csv",
        chart_colors=("#13579b", "#13a579", "#8b67b8", "#dc8e42", "#cf5d79"),
    )

    with zipfile.ZipFile(io.BytesIO(archive)) as project:
        paths = project.namelist()
        project_name = next(
            path.removesuffix(".pbip")
            for path in paths
            if path.endswith(".pbip")
        )
        page_list = json.loads(
            project.read(f"{project_name}.Report/definition/pages/pages.json")
        )
        assert page_list["pageOrder"] == ["overview", "dataset_insights"]

        model = json.loads(project.read(f"{project_name}.SemanticModel/model.bim"))
        table = next(item for item in model["model"]["tables"] if item["name"] == "DashboardData")
        bin_column = next(column for column in table["columns"] if column["name"] == "__DAA_Bin_01")
        assert bin_column["isHidden"] is True
        histogram_measure = next(
            measure for measure in table["measures"]
            if measure["name"] == "__DAA_Chart_01"
        )
        assert "__DAA_Bin_01" in histogram_measure["expression"]

        for page_name in page_list["pageOrder"]:
            page_visuals = [
                path for path in paths
                if f"/pages/{page_name}/visuals/" in path and path.endswith("/visual.json")
            ]
            assert sum("/visuals/slicer_" in path for path in page_visuals) == 2
            for path in page_visuals:
                visual = json.loads(project.read(path))["visual"]
                assert "DashboardData" in json.dumps(
                    visual.get("query", {}).get("queryState", {})
                )


def test_fastapi_upload_dashboard_filter_and_color_validation(
    sales_data, monkeypatch
):
    monkeypatch.setattr(
        api,
        "build_workflow",
        lambda: build_workflow(planner=lambda goal, profile, cleaned: sales_plan()),
    )
    monkeypatch.setattr(api, "save_run", lambda **kwargs: None)

    with TestClient(api.app) as client:
        plotly_bundle = client.get("/assets/plotly.min.js")
        assert plotly_bundle.status_code == 200
        assert "javascript" in plotly_bundle.headers["content-type"]

        upload = client.post(
            "/api/runs",
            files={"file": ("sales.csv", sales_data.to_csv(index=False), "text/csv")},
            data={"business_goal": "Compare sales by region."},
        )
        assert upload.status_code == 201
        run = upload.json()
        assert len(run["stages"]) == 7
        assert all(stage["status"] == "complete" for stage in run["stages"])

        custom_colors = ["#103050", "#206090", "#3090b0", "#40b080", "#d09040"]
        dashboard = client.post(
            f"/api/runs/{run['run_id']}/dashboard",
            json={
                "category_filters": {"region": ["North"]},
                "color_scheme": "Ocean",
                "chart_colors": custom_colors,
            },
        )
        assert dashboard.status_code == 200
        assert dashboard.json()["row_count"] == 4
        assert dashboard.json()["results"][0]["value"] == 560
        assert dashboard.json()["analysis_context"]
        assert dashboard.json()["color_scheme"] == "Ocean"
        assert dashboard.json()["charts"][0]["figure"]["data"][0]["marker"]["color"] == custom_colors[0]
        dashboard_pages = dashboard.json()["dashboard_pages"]
        assert dashboard_pages[0]["id"] == "overview"
        assert len(dashboard_pages[0]["chart_ids"]) <= 4
        dashboard_chart_ids = [
            chart_id for page in dashboard_pages for chart_id in page["chart_ids"]
        ]
        assert set(dashboard_pages[0]["chart_ids"]) <= {
            chart["spec"]["result_id"] for chart in dashboard.json()["charts"]
        }
        assert len(dashboard_chart_ids) == len(set(dashboard_chart_ids))
        assert set(dashboard_chart_ids) == {
            chart["spec"]["result_id"] for chart in dashboard.json()["charts"]
        }
        assert all(page["kpis"] for page in dashboard_pages[1:])
        assert len(
            {
                tuple(card["label"] for card in page["kpis"])
                for page in dashboard_pages
            }
        ) == len(dashboard_pages)

        radial_dashboard = client.post(
            f"/api/runs/{run['run_id']}/dashboard",
            json={"include_radial_charts": True},
        )
        assert radial_dashboard.status_code == 200
        assert radial_dashboard.json()["include_radial_charts"] is True
        radial_segment = next(
            chart
            for chart in radial_dashboard.json()["charts"]
            if chart["spec"]["kind"] == "segment"
        )
        assert radial_segment["spec"]["chart_type"] == "radial"
        assert radial_segment["figure"]["data"][0]["type"] == "barpolar"

        powerbi = client.post(
            f"/api/runs/{run['run_id']}/powerbi",
            json={
                "category_filters": {"region": ["North"]},
                "color_scheme": "Ocean",
                "chart_colors": custom_colors,
            },
        )
        assert powerbi.status_code == 200
        assert powerbi.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(powerbi.content)) as project:
            paths = project.namelist()
            pbip_path = next(path for path in paths if path.endswith(".pbip"))
            project_name = pbip_path.removesuffix(".pbip")
            assert f"{project_name}.Report/definition.pbir" in paths
            assert f"{project_name}.SemanticModel/model.bim" in paths

            report = json.loads(
                project.read(f"{project_name}.Report/definition/report.json")
            )
            assert report["themeCollection"]["customTheme"]["name"] == "Data Analyst Agent"
            model = json.loads(project.read(f"{project_name}.SemanticModel/model.bim"))
            data_table = next(
                table for table in model["model"]["tables"]
                if table["name"] == "DashboardData"
            )
            expression = data_table["partitions"][0]["source"]["expression"]
            encoded_rows = expression.split('Binary.FromText("', 1)[1].split('"', 1)[0]
            rows = json.loads(base64.b64decode(encoded_rows))
            assert len(rows) == len(sales_data)
            assert {row["region"] for row in rows} == {"North", "South"}
            assert {"order_date", "region"} <= set(
                column["name"] for column in data_table["columns"]
            )

            measures = data_table["measures"]
            assert any("SUM('DashboardData'[sales])" in item["expression"] for item in measures)
            assert any("AVERAGE('DashboardData'[sales])" in item["expression"] for item in measures)

            page_list = json.loads(
                project.read(f"{project_name}.Report/definition/pages/pages.json")
            )
            page_order = page_list["pageOrder"]
            chart_specs = [
                ChartSpec(**chart["spec"])
                for chart in run["charts"]
            ]
            overview_specs, grouped_specs = split_dashboard_chart_specs(
                chart_specs,
                context=(
                    f"{run['file_name']} {run['business_goal']} "
                    f"{run['plan']['summary']}"
                ),
            )
            assert page_order == [
                "overview",
                *(page_id for page_id, _, _, _ in grouped_specs),
            ]
            visuals = [
                path for path in paths
                if path.endswith("/visual.json")
                and f"{project_name}.Report/definition/pages/" in path
            ]
            slicers = [
                path for path in visuals
                if "/visuals/slicer_" in path
            ]
            slicer_count = (
                len(run["filters"]["category_options"])
                + len(run["filters"]["date_ranges"])
            )
            expected_chart_count = len(overview_specs) + sum(
                len(specs) for _, _, _, specs in grouped_specs
            )
            expected_page_kpis = len(run["plan"]["kpis"]) + sum(
                min(4, len(specs)) for _, _, _, specs in grouped_specs
            )
            assert len(slicers) == slicer_count * len(page_order)
            assert len(visuals) == (
                expected_chart_count
                + expected_page_kpis
                + slicer_count * len(page_order)
            )
            for page_name in page_order:
                page_visuals = [
                    path for path in visuals
                    if f"/pages/{page_name}/visuals/" in path
                ]
                assert sum("/visuals/slicer_" in path for path in page_visuals) == slicer_count
                for path in page_visuals:
                    visual = json.loads(project.read(path))
                    query_state = json.dumps(visual["visual"].get("query", {}).get("queryState", {}))
                    assert "DashboardData" in query_state

        invalid_scheme = client.post(
            f"/api/runs/{run['run_id']}/dashboard",
            json={"color_scheme": "unknown"},
        )
        assert invalid_scheme.status_code == 422
        invalid_custom_colors = client.post(
            f"/api/runs/{run['run_id']}/dashboard",
            json={"chart_colors": ["#fff"]},
        )
        assert invalid_custom_colors.status_code == 422

        def categorical_planner(goal, profile, cleaned):
            return validate_plan(
                {
                    "summary": "Describe habitat frequencies.",
                    "kpis": [
                        {
                            "label": "Observation count",
                            "column": None,
                            "aggregation": "count_rows",
                        }
                    ],
                    "questions": ["Which habitat is most frequently observed?"],
                    "analyses": [{"kind": "frequency", "metric": "habitat"}],
                },
                profile,
            )

        monkeypatch.setattr(
            api,
            "build_workflow",
            lambda: build_workflow(planner=categorical_planner),
        )
        categorical_upload = client.post(
            "/api/runs",
            files={
                "file": (
                    "observations.csv",
                    "habitat,species\nforest,owl\nshore,seal\nforest,fox\nwetland,heron\nforest,deer\nshore,owl\n",
                    "text/csv",
                )
            },
        )
        assert categorical_upload.status_code == 201
        categorical_run = categorical_upload.json()
        frequency = next(
            result
            for result in categorical_run["results"]
            if result["kind"] == "frequency"
        )
        assert frequency["rows"][0]["group"] == "forest"
        assert categorical_run["charts"][0]["spec"]["kind"] == "frequency"

        categorical_export = client.post(
            f"/api/runs/{categorical_run['run_id']}/powerbi",
            json={},
        )
        assert categorical_export.status_code == 200
        with zipfile.ZipFile(io.BytesIO(categorical_export.content)) as project:
            categorical_name = next(
                path.removesuffix(".pbip")
                for path in project.namelist()
                if path.endswith(".pbip")
            )
            model = json.loads(
                project.read(f"{categorical_name}.SemanticModel/model.bim")
            )
            dashboard_data = next(
                table for table in model["model"]["tables"]
                if table["name"] == "DashboardData"
            )
            assert {
                column["name"]: column["dataType"]
                for column in dashboard_data["columns"]
            }["habitat"] == "string"
            assert {
                column["name"]: column["dataType"]
                for column in dashboard_data["columns"]
            }["species"] == "string"
            page_list = json.loads(
                project.read(f"{categorical_name}.Report/definition/pages/pages.json")
            )
            assert page_list["pageOrder"] == ["overview"]
            visual_path = (
                f"{categorical_name}.Report/definition/pages/overview/"
                "visuals/chart_01/visual.json"
            )
            visual = json.loads(project.read(visual_path))
            assert visual["visual"]["visualType"] == "donutChart"
            slicer_paths = [
                path for path in project.namelist()
                if "/visuals/slicer_" in path
            ]
            assert len(slicer_paths) == 2 * len(page_list["pageOrder"])
            assert all(
                sum(
                    f"/pages/{page_name}/visuals/slicer_" in path
                    for path in slicer_paths
                ) == 2
                for page_name in page_list["pageOrder"]
            )


def test_default_rules_planner_runs_without_openrouter(monkeypatch, sales_data):
    monkeypatch.setenv("ANALYSIS_PLANNER", "rules")

    result = run_workflow(sales_data, "Explore the dataset.")

    analysis_kinds = {analysis.kind for analysis in result["plan"].analyses}
    assert result["plan"].summary.startswith("Automatic schema-aware analysis plan")
    assert {"distribution", "frequency", "trend", "segment", "correlation"} <= analysis_kinds
    assert result["charts"]
    assert all(insight.verified for insight in result["verified_insights"])


def test_smart_planner_is_the_default(monkeypatch):
    monkeypatch.setenv("ANALYSIS_PLANNER", "smart")

    assert get_default_planner() is plan_with_smart_fallback


def test_openrouter_can_be_selected_without_fallback(monkeypatch):
    monkeypatch.setenv("ANALYSIS_PLANNER", "openrouter")

    assert get_default_planner() is planning.plan_with_openrouter


def test_openrouter_requires_an_api_key(monkeypatch, sales_data):
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setattr(
        planning.httpx,
        "post",
        lambda *args, **kwargs: pytest.fail("OpenRouter must not be called without a key."),
    )

    with pytest.raises(WorkflowConfigurationError, match="OPENROUTER_API_KEY"):
        planning.plan_with_openrouter(
            "Compare sales by region.",
            profile_data(sales_data),
            sales_data,
        )


def test_openrouter_uses_structured_output_without_sending_cell_values(
    monkeypatch,
    sales_data,
):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    monkeypatch.setenv("OPENROUTER_MODEL", "anthropic/claude-opus-5.6")
    raw_plan = {
        "summary": "Compare sales across regions.",
        "kpis": [
            {"label": "Record count", "column": None, "aggregation": "count_rows"}
        ],
        "questions": ["Which region has the highest sales?"],
        "analyses": [
            {
                "kind": "segment",
                "metric": "sales",
                "group_by": "region",
                "aggregation": "sum",
            }
        ],
    }
    plan_content = json.dumps(raw_plan)
    captured = {}

    def fake_post(url, *, headers, json, timeout):
        captured.update(
            {
                "url": url,
                "headers": headers,
                "request": json,
                "timeout": timeout,
            }
        )
        return planning.httpx.Response(
            200,
            json={"choices": [{"message": {"content": plan_content}}]},
            request=planning.httpx.Request("POST", url),
        )

    monkeypatch.setattr(planning.httpx, "post", fake_post)
    plan = planning.plan_with_openrouter(
        "Compare sales by region.",
        profile_data(sales_data),
        sales_data,
    )

    request_text = json.dumps(captured["request"])
    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer test-openrouter-key"
    assert captured["request"]["model"] == "anthropic/claude-opus-5.6"
    assert captured["request"]["provider"]["require_parameters"] is True
    assert captured["request"]["response_format"]["json_schema"]["strict"] is True
    assert "O-1" not in request_text
    assert "North" not in request_text
    assert "sample_rows" not in request_text
    assert "test-openrouter-key" not in request_text
    assert plan.analyses[0].group_by == "region"


def test_smart_planner_discloses_schema_fallback(monkeypatch, sales_data):
    def unavailable(goal, profile, data):
        raise WorkflowConfigurationError("OpenRouter is not responding.")

    monkeypatch.setattr(planning, "plan_with_openrouter", unavailable)
    profile = profile_data(sales_data)

    plan = plan_with_smart_fallback("Compare sales by region.", profile, sales_data)

    assert plan.summary.startswith("Automatic schema-aware analysis plan")
    assert "OpenRouter planning was unavailable" in plan.summary
    assert "OpenRouter is not responding." in plan.summary


def test_smart_planner_adds_comparison_for_detected_outcome(monkeypatch):
    health = pd.DataFrame(
        {
            "Age": [24, 37, 32, 29, 35, 41],
            "BMI": [34.7, 26.4, 23.6, 30.1, 25.8, 28.2],
            "Testosterone_Level": [25.2, 57.1, 92.7, 43.8, 68.0, 83.2],
            "Menstrual_Irregularity": [1, 0, 0, 1, 0, 1],
            "PCOS_Diagnosis": [0, 0, 1, 1, 0, 1],
        }
    )
    ai_plan = AnalysisPlan(
        summary="Likely health data with patient measurements.",
        kpis=[
            KPIRequest("Record count", None, "count_rows"),
            KPIRequest("Average BMI", "BMI", "mean"),
        ],
        questions=["How does BMI vary?"],
        analyses=[AnalysisRequest(kind="distribution", metric="BMI")],
    )
    monkeypatch.setattr(planning, "plan_with_openrouter", lambda *args: ai_plan)

    plan = plan_with_smart_fallback("", profile_data(health), health)

    assert plan.analyses[0].kind == "segment"
    assert plan.analyses[0].group_by == "PCOS_Diagnosis"
    assert plan.kpis[1] == KPIRequest("Median BMI", "BMI", "median")
    assert len(plan.kpis) == 3
    assert any(item.column == "Testosterone_Level" for item in plan.kpis)
    assert "Added a comparison of BMI by PCOS Diagnosis" in plan.summary


def test_smart_planner_adds_date_and_category_views_from_data_shape(
    monkeypatch,
    sales_data,
):
    ai_plan = AnalysisPlan(
        summary="Sales data with a date field.",
        kpis=[KPIRequest("Record count", None, "count_rows")],
        questions=["How does sales change?"],
        analyses=[AnalysisRequest(kind="distribution", metric="sales")],
    )
    monkeypatch.setattr(planning, "plan_with_openrouter", lambda *args: ai_plan)

    plan = plan_with_smart_fallback(
        "Explore the data.",
        profile_data(sales_data),
        sales_data,
    )

    assert any(
        item.kind == "segment" and item.group_by == "region"
        for item in plan.analyses
    )
    assert any(
        item.kind == "trend" and item.date_column == "order_date"
        for item in plan.analyses
    )
    assert len(plan.analyses) <= 4


def test_smart_planner_keeps_explicit_analysis_objective_focused(
    monkeypatch,
    sales_data,
):
    ai_plan = AnalysisPlan(
        summary="Sales data analysis.",
        kpis=[KPIRequest("Record count", None, "count_rows")],
        questions=["What does sales look like?"],
        analyses=[AnalysisRequest(kind="distribution", metric="quantity")],
    )
    monkeypatch.setattr(planning, "plan_with_openrouter", lambda *args: ai_plan)

    plan = plan_with_smart_fallback(
        "Show the distribution of sales.",
        profile_data(sales_data),
        sales_data,
    )

    assert plan.analyses == [AnalysisRequest(kind="distribution", metric="sales")]


def test_smart_planner_adds_the_requested_comparison_first(
    monkeypatch,
    sales_data,
):
    ai_plan = AnalysisPlan(
        summary="Sales data analysis.",
        kpis=[KPIRequest("Record count", None, "count_rows")],
        questions=["How are sales distributed?"],
        analyses=[AnalysisRequest(kind="distribution", metric="sales")],
    )
    monkeypatch.setattr(planning, "plan_with_openrouter", lambda *args: ai_plan)

    plan = plan_with_smart_fallback(
        "Compare quantity across region.",
        profile_data(sales_data),
        sales_data,
    )

    assert plan.analyses[0] == AnalysisRequest(
        "segment",
        "quantity",
        group_by="region",
        aggregation="sum",
    )
    assert all(item.kind != "trend" for item in plan.analyses)


def test_default_rules_planner_handles_categorical_only_data(monkeypatch):
    monkeypatch.setenv("ANALYSIS_PLANNER", "rules")
    observations = pd.DataFrame(
        {
            "habitat": ["forest", "shore", "forest", "wetland"],
            "species": ["owl", "seal", "fox", "heron"],
        }
    )

    result = run_workflow(observations, "Explore wildlife observations.")

    frequency_results = [item for item in result["results"] if item.kind == "frequency"]
    assert result["results"][0].value == len(observations)
    assert {item.metric for item in frequency_results} == {"habitat"}
    assert all(insight.verified for insight in result["verified_insights"])


def test_planner_uses_objective_to_choose_fields_and_answerable_questions(sales_data):
    plan = plan_from_profile(
        "Compare quantity across region.",
        profile_data(sales_data),
        sales_data,
    )

    segment = next(request for request in plan.analyses if request.kind == "segment")
    trend = next(request for request in plan.analyses if request.kind == "trend")
    assert plan.analyses[0].kind == "segment"
    assert segment.metric == "quantity"
    assert segment.group_by == "region"
    assert trend.time_grain == "week"
    assert "region" in plan.questions[0].casefold()
    assert "total quantity" in plan.questions[0].casefold()


def test_profile_detects_numeric_identifiers_and_binary_categories():
    data = pd.DataFrame(
        {
            "InvoiceNo": [1001, 1001, 1002, 1002],
            "StockCode": [10, 11, 10, 12],
            "CustomerID": [21, 21, 22, 22],
            "code": [101, 102, 103, 104],
            "Unnamed: 0": [0, 1, 2, 3],
            "PCOS_Diagnosis": [0, 1, 0, 1],
            "Menstrual_Irregularity": [0, 1, 1, 0],
            "latitude": [37.1, 37.2, 37.3, 37.4],
        }
    )

    types = {column.name: column.semantic_type for column in profile_data(data).columns}

    assert {name for name, semantic_type in types.items() if semantic_type == "id"} == {
        "InvoiceNo",
        "StockCode",
        "CustomerID",
        "code",
        "Unnamed: 0",
    }
    assert types["PCOS_Diagnosis"] == "categorical"
    assert types["Menstrual_Irregularity"] == "categorical"
    assert types["latitude"] == "numeric"


def test_planner_uses_sales_measures_and_never_treats_codes_as_metrics():
    retail = pd.DataFrame(
        {
            "InvoiceNo": [536365, 536365, 536366, 536366],
            "StockCode": [85123, 71053, 84406, 71053],
            "Quantity": [6, 8, -1, 4],
            "UnitPrice": [2.55, 3.39, 2.75, 3.39],
            "CustomerID": [17850, 17850, 17851, 17850],
            "InvoiceDate": [
                "2010-12-01 08:26",
                "2010-12-01 08:26",
                "2010-12-02 08:26",
                "2010-12-03 08:26",
            ],
            "Country": ["UK", "UK", "France", "UK"],
        }
    )

    plan = plan_from_profile("", profile_data(retail), retail)
    trend = next(request for request in plan.analyses if request.kind == "trend")
    segment = next(request for request in plan.analyses if request.kind == "segment")

    assert plan.kpis[1] == KPIRequest("Total Quantity", "Quantity", "sum")
    assert all(kpi.column not in {"InvoiceNo", "StockCode", "CustomerID"} for kpi in plan.kpis)
    assert trend.metric == "Quantity"
    assert trend.aggregation == "sum"
    assert segment.metric == "Quantity"
    assert segment.group_by == "Country"


def test_numeric_diagnosis_fields_are_analyzed_as_groups():
    health = pd.DataFrame(
        {
            "Age": [24, 37, 32, 29, 35, 41],
            "BMI": [34.7, 26.4, 23.6, 30.1, 25.8, 28.2],
            "Testosterone_Level": [25.2, 57.1, 92.7, 43.8, 68.0, 83.2],
            "Menstrual_Irregularity": [1, 0, 0, 1, 0, 1],
            "PCOS_Diagnosis": [0, 0, 1, 1, 0, 1],
        }
    )

    profile = profile_data(health)
    plan = plan_from_profile("", profile, health)

    assert {column.name for column in profile.columns if column.semantic_type == "categorical"} == {
        "Menstrual_Irregularity",
        "PCOS_Diagnosis",
    }
    assert any(
        request.kind == "segment" and request.group_by == "PCOS_Diagnosis"
        for request in plan.analyses
    )
    assert any(
        request.kind == "frequency" and request.metric == "PCOS_Diagnosis"
        for request in plan.analyses
    )


def test_ai_plan_schema_respects_field_roles_and_excludes_coordinates():
    data = pd.DataFrame(
        {
            "Age": [24, 37, 32],
            "PCOS_Diagnosis": [0, 1, 0],
            "latitude": [37.1, 37.2, 37.3],
        }
    )

    schema = _plan_response_format(profile_data(data))
    variants = schema["properties"]["analyses"]["items"]["oneOf"]
    distribution = next(
        item for item in variants if item["properties"]["kind"]["enum"] == ["distribution"]
    )
    segment = next(
        item for item in variants if item["properties"]["kind"]["enum"] == ["segment"]
    )

    assert distribution["properties"]["metric"]["enum"] == ["Age"]
    assert segment["properties"]["group_by"]["enum"] == ["PCOS_Diagnosis"]


def test_insights_prioritize_patterns_and_skip_zero_quality_counts():
    results = [
        AnalysisResult(
            result_id="kpi_1",
            kind="kpi",
            title="Record count",
            value=10,
            facts={"value": 10},
        ),
        AnalysisResult(
            result_id="analysis_1",
            kind="frequency",
            title="Frequency of crop",
            value=6,
            facts={
                "category_count": 2,
                "record_count": 10,
                "top_label": "rice",
                "top_count": 6,
                "top_percent": 60.0,
            },
            rows=[{"group": "rice", "value": 6, "percent": 60.0}],
            metric="crop",
        ),
        AnalysisResult(
            result_id="quality_summary",
            kind="quality",
            title="Data quality summary",
            value=0,
            facts={
                "missing_cells": 0,
                "duplicate_rows": 0,
                "outlier_count": 0,
                "row_count": 10,
                "column_count": 2,
            },
        ),
    ]

    insights = build_insights(results, "10 cleaned rows")

    assert len(insights) == 1
    assert insights[0].title == "Most common value in Crop"
    assert insights[0].value == 6
    assert "rice accounts for 60.0%" in insights[0].why_it_matters
    assert verify_insights(insights, results)[0].verified


def test_encoded_group_insight_title_uses_readable_code_label():
    result = AnalysisResult(
        result_id="diagnosis_segment",
        kind="segment",
        title="BMI by PCOS Diagnosis",
        value=35,
        facts={
            "group_count": 2,
            "top_label": 1,
            "bottom_label": 0,
            "top_value": 35,
            "encoded_group": True,
        },
        metric="BMI",
        group_by="PCOS_Diagnosis",
    )

    insights = build_insights([result], "6 cleaned rows")

    assert insights[0].title == "Highest BMI for PCOS Diagnosis code=1"


def test_numeric_distribution_uses_bars_for_discrete_values_and_histogram_for_continuous():
    datasets = [
        (pd.DataFrame({"rating": [1, 1, 2, 2, 3, 3, 4, 4]}), "bar"),
        (pd.DataFrame({"measurement": list(range(1, 21))}), "histogram"),
    ]

    for data, expected_trace in datasets:
        profile = profile_data(data)
        plan = plan_from_profile("", profile, data)
        result = run_workflow(
            data,
            "",
            planner=lambda goal, current_profile, cleaned, selected_plan=plan: selected_plan,
        )
        figures = build_figures(
            result["cleaned"].data,
            result["results"],
            result["charts"],
        )
        assert figures[0][1].data[0].type == expected_trace


@pytest.mark.parametrize(
    ("category_count", "expected_chart", "expected_trace"),
    [
        (3, "pie", "pie"),
        (8, "radial", "barpolar"),
        (15, "bar", "bar"),
    ],
)
def test_frequency_chart_adapts_to_category_cardinality(
    category_count,
    expected_chart,
    expected_trace,
):
    categories = [f"group_{index % category_count}" for index in range(category_count * 2)]
    data = pd.DataFrame({"category": categories})
    profile = profile_data(data)
    plan = plan_from_profile("", profile, data)
    result = run_workflow(
        data,
        "",
        planner=lambda goal, current_profile, cleaned: plan,
    )

    assert result["charts"][0].chart_type == expected_chart
    figures = build_figures(
        result["cleaned"].data,
        result["results"],
        result["charts"],
    )
    assert figures[0][1].data[0].type == expected_trace


def test_radial_preference_converts_frequency_and_group_charts(sales_data):
    plan = AnalysisPlan(
        summary="Compare sales across regions.",
        kpis=[KPIRequest("Record count", None, "count_rows")],
        questions=["How do sales vary by region?"],
        analyses=[
            AnalysisRequest("segment", "sales", group_by="region", aggregation="sum"),
            AnalysisRequest("frequency", "region"),
        ],
    )
    result = run_workflow(
        sales_data,
        "Include radial charts.",
        planner=lambda goal, profile, cleaned: plan,
    )
    radial_specs = apply_radial_chart_preference(result["charts"], True)

    assert [spec.chart_type for spec in result["charts"]] == ["bar", "pie"]
    assert [spec.chart_type for spec in radial_specs] == ["radial", "radial"]
    figures = build_figures(result["cleaned"].data, result["results"], radial_specs)
    assert [figure.data[0].type for _, figure in figures] == ["barpolar", "barpolar"]


def test_dashboard_adds_filter_aware_soil_nutrient_radial_chart(monkeypatch):
    data = pd.DataFrame(
        {
            "N": [10, 20, 80, 100],
            "P": [5, 15, 25, 35],
            "K": [40, 60, 20, 80],
            "Fe": [3, 7, 1, 9],
            "temperature": [20, 22, 23, 21],
            "label": ["rice", "rice", "wheat", "wheat"],
        }
    )
    goal = "Build a radial chart for the selected crop across all soil nutrients."
    plan = AnalysisPlan(summary="Test plan.", kpis=[], questions=[], analyses=[])
    workflow = run_workflow(data, goal, planner=lambda *_: plan)
    session = api.AnalysisSession(
        file_name="soil_data.csv",
        business_goal=goal,
        workflow=workflow,
        stage_durations_ms={},
    )
    monkeypatch.setattr(api, "_get_session", lambda run_id: session)

    with TestClient(api.app) as client:
        response = client.post(
            "/api/runs/test-soil-profile/dashboard",
            json={"category_filters": {"label": ["rice"]}},
        )
    assert response.status_code == 200
    dashboard = response.json()
    chart = next(
        chart
        for chart in dashboard["charts"]
        if chart["spec"]["result_id"] == "soil_nutrient_profile"
    )
    trace = chart["figure"]["data"][0]

    assert chart["spec"]["metrics"] == ["N", "P", "K", "Fe"]
    assert trace["type"] == "barpolar"
    assert trace["name"] == "rice"
    assert trace["customdata"][0] == pytest.approx(15)
    assert dashboard["dashboard_pages"][0]["chart_ids"] == ["soil_nutrient_profile"]
    assert any(
        "soil_nutrient_profile" in page["chart_ids"]
        for page in dashboard["dashboard_pages"][1:]
    )


def test_soil_nutrient_radial_chart_requires_matching_objective(sales_data):
    profile = profile_data(sales_data)

    assert requested_soil_nutrient_radial_chart(
        profile,
        "Show a radial chart of sales across regions.",
    ) is None


def test_plan_rejects_unsupported_trend_time_grain(sales_data):
    raw_plan = {
        "summary": "Track sales over time.",
        "kpis": [{"label": "Record count", "column": None, "aggregation": "count_rows"}],
        "questions": ["How do sales change?"],
        "analyses": [
            {
                "kind": "trend",
                "metric": "sales",
                "date_column": "order_date",
                "time_grain": "invalid",
            }
        ],
    }

    with pytest.raises(WorkflowConfigurationError, match="time_grain"):
        validate_plan(raw_plan, profile_data(sales_data))


def test_plan_rejects_identifier_as_numeric_kpi(sales_data):
    raw_plan = {
        "summary": "Calculate the average identifier.",
        "kpis": [{"label": "Average ID", "column": "order_id", "aggregation": "mean"}],
        "questions": ["What is the average identifier?"],
        "analyses": [],
    }

    with pytest.raises(WorkflowConfigurationError, match="numeric, non-ID"):
        validate_plan(raw_plan, profile_data(sales_data))


def test_verification_rejects_modified_evidence(sales_data):
    result = run_workflow(
        sales_data,
        "",
        planner=lambda goal, profile, cleaned: sales_plan(),
    )
    insights = result["verified_insights"]
    altered = replace(insights[0], value=insights[0].value + 1)

    with pytest.raises(VerificationError, match="does not match"):
        verify_insights([altered], result["results"])


def test_report_escapes_user_content_and_includes_verified_findings(sales_data):
    result = run_workflow(
        sales_data,
        "Find sales patterns.",
        planner=lambda goal, profile, cleaned: sales_plan(),
    )
    figures = build_figures(
        result["cleaned"].data,
        result["results"],
        result["charts"],
    )
    html = render_html_report(
        file_name="<b>sales.csv</b>",
        business_goal="<script>alert(1)</script>",
        profile=result["profile"],
        cleaned=result["cleaned"],
        results=result["results"],
        insights=result["verified_insights"],
        figures=figures,
        data_scope="8 cleaned rows",
    )

    assert "&lt;b&gt;sales.csv&lt;/b&gt;" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "verified report" in html
    assert "plotly.js" in html


def test_sqlite_run_history_persists_metadata_only(sales_data, monkeypatch, tmp_path):
    database_path = tmp_path / "runs.sqlite"
    monkeypatch.setenv("DATA_ANALYST_DB_PATH", str(database_path))
    result = run_workflow(
        sales_data,
        "Compare sales by region.",
        planner=lambda goal, profile, cleaned: sales_plan(),
    )

    save_run(
        run_id="test-run",
        file_name="sales.csv",
        business_goal="Compare sales by region.",
        profile=result["profile"],
        plan=result["plan"],
    )
    history = recent_runs()

    assert len(history) == 1
    assert history[0]["run_id"] == "test-run"
    assert history[0]["row_count"] == len(sales_data)


