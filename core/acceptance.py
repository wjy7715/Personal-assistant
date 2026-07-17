"""Readiness checks separating automatic evidence from user-performed verification."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .adapter_config import adapter_configuration_status
from .database import acceptance_checks, connection
from .orchestrator import WORKERS

EXPECTED_SPECIALISTS = {
    "meeting_minutes",
    "group_message_summary",
    "document_summary",
    "task_planner",
    "schedule_draft",
    "knowledge_capture",
    "decision_support",
    "file_organization",
    "wellness_habits",
    "learning_plan",
}
REQUIRED_TABLES = {"tasks", "task_events", "user_memories", "confirmation_requests", "adapter_executions"}
MANUAL_CHECKS = (
    ("manual_local_specialists", "本地专员体验", "分别试用会议纪要、群摘要、文档摘要，确认结果符合输入且不虚构来源。"),
    ("manual_confirmation", "确认链体验", "创建一次外部操作草稿，核对确认码与“未配置适配器不执行”的提示。"),
    ("manual_document_import", "文档导入体验", "上传一个非敏感测试文件，确认任务历史保留摘要与审计而非原始文件字节。"),
)


@dataclass(frozen=True)
class AcceptanceItem:
    key: str
    category: str
    title: str
    kind: str
    status: str
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


def build_acceptance_report() -> list[AcceptanceItem]:
    worker_names = {getattr(worker, "name") for worker in WORKERS}
    missing_workers = sorted(EXPECTED_SPECIALISTS - worker_names)
    with connection() as conn:
        tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    unsafe_configurations = [item.label for item in adapter_configuration_status() if item.status == "invalid"]
    automatic = [
        AcceptanceItem(
            "automatic_specialists", "自动检查", "基础专员注册", "automatic",
            "passed" if not missing_workers else "failed",
            "全部基础专员已注册。" if not missing_workers else f"缺少：{', '.join(missing_workers)}",
        ),
        AcceptanceItem(
            "automatic_audit", "自动检查", "任务、确认与适配器审计表", "automatic",
            "passed" if REQUIRED_TABLES <= tables else "failed",
            "审计数据表完整。" if REQUIRED_TABLES <= tables else f"缺少：{', '.join(sorted(REQUIRED_TABLES - tables))}",
        ),
        AcceptanceItem(
            "automatic_config", "自动检查", "外部适配器安全配置", "automatic",
            "passed" if not unsafe_configurations else "failed",
            "未发现无效适配器配置。" if not unsafe_configurations else f"无效配置：{', '.join(unsafe_configurations)}",
        ),
    ]
    saved = acceptance_checks()
    manual = [
        AcceptanceItem(
            key, "人工验收", title, "manual", saved.get(key, {}).get("status", "pending"), detail
        )
        for key, title, detail in MANUAL_CHECKS
    ]
    return automatic + manual
