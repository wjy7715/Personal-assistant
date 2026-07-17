"""Long-running workflow definitions. Keep graph orchestration separate from business tools."""

from __future__ import annotations

import json
import operator
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from .monitoring import check_watched_repositories
from .portable_memory import export_memory
from .recommendations import get_daily_recommendations
from .database import save_workflow_checkpoint, workflow_checkpoints


class DailyIntelligenceState(TypedDict, total=False):
    recommendations: list[dict]
    events: list[dict]
    summary: str
    errors: Annotated[list[str], operator.add]


def _generate_recommendations(_: DailyIntelligenceState) -> dict:
    try:
        return {"recommendations": get_daily_recommendations(), "errors": []}
    except Exception as exc:
        return {"recommendations": [], "errors": [f"生成每日推荐失败：{type(exc).__name__}: {exc}"]}


def _check_monitoring(_: DailyIntelligenceState) -> dict:
    try:
        return {"events": check_watched_repositories(), "errors": []}
    except Exception as exc:
        return {"events": [], "errors": [f"检查关注仓库失败：{type(exc).__name__}: {exc}"]}


def _export_portable_memory(_: DailyIntelligenceState) -> dict:
    try:
        export_memory()
        return {"errors": []}
    except Exception as exc:
        return {"errors": [f"导出便携记忆失败：{type(exc).__name__}: {exc}"]}


def _summarize(state: DailyIntelligenceState) -> dict:
    summary = f"已准备 {len(state.get('recommendations', []))} 条每日推荐，发现 {len(state.get('events', []))} 条监控事件。"
    return {"summary": summary}


def build_daily_intelligence_workflow():
    graph = StateGraph(DailyIntelligenceState)
    graph.add_node("generate_recommendations", _generate_recommendations)
    graph.add_node("check_monitoring", _check_monitoring)
    graph.add_node("export_portable_memory", _export_portable_memory)
    graph.add_node("summarize", _summarize)
    graph.add_edge(START, "generate_recommendations")
    graph.add_edge("generate_recommendations", "check_monitoring")
    graph.add_edge("check_monitoring", "export_portable_memory")
    graph.add_edge("export_portable_memory", "summarize")
    graph.add_edge("summarize", END)
    return graph.compile()


DAILY_INTELLIGENCE_WORKFLOW = build_daily_intelligence_workflow()


def run_daily_intelligence_workflow(run_id: int | None = None) -> DailyIntelligenceState:
    """Run normally, or persist step checkpoints when invoked by the daily scheduler."""
    if run_id is None:
        state = DAILY_INTELLIGENCE_WORKFLOW.invoke({"errors": []})
        if state.get("errors"):
            raise RuntimeError("；".join(state["errors"]))
        return state

    steps = [
        ("generate_recommendations", _generate_recommendations),
        ("check_monitoring", _check_monitoring),
        ("export_portable_memory", _export_portable_memory),
        ("summarize", _summarize),
    ]
    checkpoints = {item["step_name"]: item for item in workflow_checkpoints(run_id)}
    state: DailyIntelligenceState = {"errors": []}
    for step_name, handler in steps:
        checkpoint = checkpoints.get(step_name)
        if checkpoint and checkpoint["status"] == "completed":
            state = json.loads(checkpoint["state_json"])
            continue
        save_workflow_checkpoint(run_id, step_name, "running", json.dumps(state, ensure_ascii=False))
        state.update(handler(state))
        if state.get("errors"):
            save_workflow_checkpoint(run_id, step_name, "failed", json.dumps(state, ensure_ascii=False))
            raise RuntimeError("；".join(state["errors"]))
        save_workflow_checkpoint(run_id, step_name, "completed", json.dumps(state, ensure_ascii=False))

    return state
