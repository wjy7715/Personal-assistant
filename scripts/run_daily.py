"""Independent daily job: create today's GitHub digest and check watched repositories."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.database import finish_automation_run, publish_event, start_or_resume_automation_run
from core.github import health_assessment
from core.workflows import run_daily_intelligence_workflow

JOB_NAME = "daily_github_intelligence"


def _project_card(item: dict) -> str:
    """Build a complete, deterministic digest card even when GitHub omits optional fields."""
    repository = item["repository"]
    topics = repository.get("topics") or []
    language = repository.get("language") or "未标注"
    description = repository.get("description") or "GitHub 未提供项目简介，请通过链接查看 README。"
    scenario = (
        f"适合用于 {language} 与 { '、'.join(topics[:3]) } 相关的学习、原型验证或工程调研。"
        if topics
        else f"适合用于 {language} 相关的学习、原型验证或工程调研。"
    )
    health = health_assessment(repository)
    license_name = repository.get("license") or "未标注"
    return (
        f"### {item['rank']}. [{repository['full_name']}]({repository['url']})\n\n"
        f"- **简介**：{description}\n"
        f"- **适用场景**：{scenario}\n"
        f"- **推荐依据**：推荐分 {item['score']}；{item['rationale']}\n"
        f"- **风险提示**：许可证 {license_name}；{health['reason']}；接入前请阅读 README 与许可条款。\n"
        f"- **下一步**：打开项目链接，先查看 README、示例和最近 Issue，再决定是否试用。"
    )


def publish_daily_digest(recommendations: list[dict], events: list[dict]) -> bool:
    """Queue one local notification per day; a future channel may deliver it."""
    projects = [_project_card(item) for item in recommendations]
    details = "### 今日推荐\n\n" + "\n\n".join(projects or ["暂无推荐项目"]) + f"\n\n### 关注更新\n新增事件：{len(events)} 条。"
    return publish_event(
        "daily_intelligence",
        "daily_digest",
        "info",
        "GitHub 每日情报已就绪",
        details,
        f"daily_digest:{date.today().isoformat()}",
        refresh_pending=True,
    )


def main() -> int:
    run_id, resumed = start_or_resume_automation_run(JOB_NAME)
    try:
        workflow_state = run_daily_intelligence_workflow(run_id)
        recommendations = workflow_state["recommendations"]
        events = workflow_state["events"]
        summary = workflow_state["summary"]
        details = json.dumps(
            {
                "recommendations": [item["repository"]["full_name"] for item in recommendations],
                "events": events,
            },
            ensure_ascii=False,
        )
        if resumed:
            summary = f"恢复执行：{summary}"
        finish_automation_run(run_id, "success", summary, details)
        publish_daily_digest(recommendations, events)
        print(summary)
        return 0
    except Exception as exc:
        summary = f"每日任务失败：{type(exc).__name__}"
        finish_automation_run(run_id, "failed", summary, str(exc))
        print(f"{summary}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
