from __future__ import annotations

from typing import NotRequired, TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph

from data_analyst_agent.analysis import build_insights, compute_results, verify_insights
from data_analyst_agent.cleaning import CleanResult, clean_data
from data_analyst_agent.models import AnalysisPlan, AnalysisResult, ChartSpec, Insight
from data_analyst_agent.planning import Planner, get_default_planner
from data_analyst_agent.profiling import DataProfile, profile_data
from data_analyst_agent.validation import validate_cleaned_data
from data_analyst_agent.visualization import make_chart_specs


class WorkflowState(TypedDict):
    raw_data: pd.DataFrame
    business_goal: str
    profile: NotRequired[DataProfile]
    cleaned: NotRequired[CleanResult]
    plan: NotRequired[AnalysisPlan]
    results: NotRequired[list[AnalysisResult]]
    charts: NotRequired[list[ChartSpec]]
    insights: NotRequired[list[Insight]]
    verified_insights: NotRequired[list[Insight]]


def build_workflow(planner: Planner | None = None):
    """Build the ordered profile-to-verification LangGraph pipeline."""
    choose_plan = planner or get_default_planner()

    def profile_node(state: WorkflowState) -> dict[str, DataProfile]:
        return {"profile": profile_data(state["raw_data"])}

    def clean_node(state: WorkflowState) -> dict[str, CleanResult]:
        cleaned = clean_data(state["raw_data"], state["profile"])
        failures = validate_cleaned_data(cleaned.data, state["profile"])
        if failures:
            raise ValueError("Cleaned data failed schema validation: " + "; ".join(failures))
        return {"cleaned": cleaned}

    def plan_node(state: WorkflowState) -> dict[str, AnalysisPlan]:
        return {
            "plan": choose_plan(
                state["business_goal"],
                state["profile"],
                state["cleaned"].data,
            )
        }

    def analyze_node(state: WorkflowState) -> dict[str, list[AnalysisResult]]:
        return {
            "results": compute_results(
                state["cleaned"].data,
                state["profile"],
                state["plan"],
            )
        }

    def visualize_node(state: WorkflowState) -> dict[str, list[ChartSpec]]:
        return {
            "charts": make_chart_specs(
                state["profile"],
                state["plan"],
                state["results"],
            )
        }

    def insights_node(state: WorkflowState) -> dict[str, list[Insight]]:
        scope = f"{len(state['cleaned'].data):,} cleaned rows before dashboard filters"
        return {"insights": build_insights(state["results"], scope)}

    def verify_node(state: WorkflowState) -> dict[str, list[Insight]]:
        return {
            "verified_insights": verify_insights(
                state["insights"],
                state["results"],
            )
        }

    graph = StateGraph(WorkflowState)
    graph.add_node("profile", profile_node)
    graph.add_node("clean", clean_node)
    graph.add_node("plan", plan_node)
    graph.add_node("analyze", analyze_node)
    graph.add_node("visualize", visualize_node)
    graph.add_node("insights", insights_node)
    graph.add_node("verify", verify_node)
    graph.add_edge(START, "profile")
    graph.add_edge("profile", "clean")
    graph.add_edge("clean", "plan")
    graph.add_edge("plan", "analyze")
    graph.add_edge("analyze", "visualize")
    graph.add_edge("visualize", "insights")
    graph.add_edge("insights", "verify")
    graph.add_edge("verify", END)
    return graph.compile()


def run_workflow(
    data: pd.DataFrame,
    business_goal: str,
    planner: Planner | None = None,
) -> WorkflowState:
    result = build_workflow(planner).invoke(
        {
            "raw_data": data,
            "business_goal": business_goal,
        }
    )
    return result
