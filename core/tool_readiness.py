"""Local-only readiness assessment for future authorized tool adapters.

This module deliberately does not read secrets or contact providers.  It makes
the remaining safety, cost, and reliability work visible before an external
adapter can be considered for implementation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .adapter_config import AdapterConfigurationStatus, adapter_configuration_status


EXTERNAL_TOOL_IDS = ("email", "calendar", "file_write", "payment")


@dataclass(frozen=True)
class ToolReadinessItem:
    adapter_id: str
    label: str
    status: str
    summary: str
    safety: str
    cost: str
    reliability: str


def build_tool_readiness_report(
    statuses: Iterable[AdapterConfigurationStatus] | None = None,
) -> list[ToolReadinessItem]:
    """Return a conservative, secret-free assessment for supported future tools."""
    configured_statuses = {
        item.adapter_id: item for item in (adapter_configuration_status() if statuses is None else statuses)
    }
    report: list[ToolReadinessItem] = []
    for adapter_id in EXTERNAL_TOOL_IDS:
        item = configured_statuses[adapter_id]
        if item.status == "disabled":
            status = "blocked"
            summary = "尚未由用户选择并授权此工具；保持禁用。"
        elif item.status == "invalid":
            status = "blocked"
            summary = "配置模式无效；不会尝试连接外部服务。"
        elif item.status == "incomplete":
            status = "blocked"
            summary = "工具尚缺本机凭据；不会尝试连接外部服务。"
        elif item.status == "ready":
            status = "ready"
            summary = "适配器已实现并配置；每次外部写操作仍须明确确认。"
        else:
            status = "not_ready"
            summary = "配置存在，但真实适配器尚未实现或通过验证。"
        report.append(
            ToolReadinessItem(
                adapter_id=adapter_id,
                label=item.label,
                status=status,
                summary=summary,
                safety="需保留逐次确认、撤销、审计和最小权限边界。",
                cost="待用户选定服务商后，按其公开定价与配额评估。",
                reliability="待适配器实现后，以本地模拟和用户授权的端到端验收验证。",
            )
        )
    return report
