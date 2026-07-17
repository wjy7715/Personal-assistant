"""Adapter registry.  Real adapters are opt-in and absent by default."""

from __future__ import annotations

from typing import Protocol

from .contracts import AdapterExecutionRequest, AdapterExecutionResult
from ..database import (
    claim_email_draft_for_send,
    complete_email_send,
    email_draft_by_task,
    fail_email_send,
    activate_personal_task_drafts,
    cancel_calendar_event_confirmed,
    schedule_reminder_for_task,
    update_scheduled_reminder,
)
from ..reminders import format_reminder_time
from ..calendar_service import CALENDAR_CANCEL_ACTION, activate_calendar_event
from .qq_email import QQEmailSettings, safe_smtp_error, send_qq_email


class ActionAdapter(Protocol):
    adapter_id: str

    def supports(self, action_kind: str) -> bool: ...

    def execute(self, request: AdapterExecutionRequest) -> AdapterExecutionResult: ...


class LocalDryRunAdapter:
    """Safe test adapter; it never contacts a network or mutates user files."""

    adapter_id = "local_dry_run"

    def supports(self, action_kind: str) -> bool:
        return action_kind == "local_dry_run"

    def execute(self, request: AdapterExecutionRequest) -> AdapterExecutionResult:
        return AdapterExecutionResult(
            adapter_id=self.adapter_id,
            status="executed",
            summary="本地演示适配器已完成模拟执行；未连接网络、外部账户或文件系统。",
            evidence={"simulation": "true", "task_id": str(request.task_id)},
        )


class LocalReminderAdapter:
    """Persist an already-confirmed reminder; delivery is handled by the worker."""

    adapter_id = "local_reminder_queue"

    def supports(self, action_kind: str) -> bool:
        return action_kind in {"reminder_create", "reminder_update"}

    def execute(self, request: AdapterExecutionRequest) -> AdapterExecutionResult:
        try:
            if request.action_kind == "reminder_update":
                reminder = update_scheduled_reminder(
                    str(request.plan["reminder_code"]),
                    str(request.plan["content"]),
                    str(request.plan["remind_at"]),
                )
                verb = "已修改"
            else:
                reminder = schedule_reminder_for_task(request.task_id)
                verb = "已创建"
        except ValueError as exc:
            return AdapterExecutionResult(
                adapter_id=self.adapter_id,
                status="failed",
                summary=f"提醒未创建：{exc}",
                evidence={"reason": "draft_not_schedulable", "task_id": str(request.task_id)},
            )
        return AdapterExecutionResult(
            adapter_id=self.adapter_id,
            status="executed",
            summary=(
                f"提醒 {reminder['short_code']} {verb}，将在 "
                f"{format_reminder_time(reminder['remind_at'])}（北京时间）通过微信通知。"
            ),
            evidence={
                "reminder_code": str(reminder["short_code"]),
                "remind_at": str(reminder["remind_at"]),
                "timezone": str(reminder["timezone"]),
            },
        )


class AdapterRegistry:
    def __init__(self, adapters: tuple[ActionAdapter, ...] = ()) -> None:
        self._adapters = adapters

    def find(self, action_kind: str) -> ActionAdapter | None:
        return next((adapter for adapter in self._adapters if adapter.supports(action_kind)), None)


class CalendarIcsAdapter:
    adapter_id = "calendar_ics_download"

    def supports(self, action_kind: str) -> bool:
        return action_kind in {"calendar_ics_create", CALENDAR_CANCEL_ACTION}

    def execute(self, request: AdapterExecutionRequest) -> AdapterExecutionResult:
        if request.action_kind == CALENDAR_CANCEL_ACTION:
            cancelled = cancel_calendar_event_confirmed(str(request.plan.get("calendar_code") or ""))
            if not cancelled or cancelled["status"] != "cancelled":
                return AdapterExecutionResult(
                    self.adapter_id, "failed", "日程未取消：记录不存在或状态不允许。", {"reason": "calendar_cancel_failed"}
                )
            warning = "；已导入外部日历的事件仍需你在对应应用中删除" if cancelled.get("previous_status") == "downloaded" else ""
            return AdapterExecutionResult(
                self.adapter_id,
                "executed",
                f"日程 {cancelled['short_code']} 的本地记录已取消{warning}。",
                {"calendar_code": cancelled["short_code"], "external_account_contacted": "false"},
            )
        try:
            created = activate_calendar_event(request.task_id)
        except ValueError as exc:
            return AdapterExecutionResult(self.adapter_id, "failed", f"日历文件未创建：{exc}", {"reason": "calendar_creation_failed"})
        event = created["event"]
        return AdapterExecutionResult(
            self.adapter_id,
            "executed",
            f"日程 {event['short_code']} 的 ICS 文件已创建。10 分钟内下载：\n{created['url']}\n下载后请导入你的日历应用；尚未直接写入任何外部日历账户。",
            {"calendar_code": event["short_code"], "provider": "ics", "external_account_contacted": "false"},
        )


class QQEmailAdapter:
    adapter_id = "qq_smtp_email"

    def supports(self, action_kind: str) -> bool:
        return action_kind == "email_send"

    def execute(self, request: AdapterExecutionRequest) -> AdapterExecutionResult:
        if not email_draft_by_task(request.task_id):
            return AdapterExecutionResult(
                self.adapter_id,
                "not_configured",
                "该任务没有经过邮件专员生成结构化 Exxxx 草稿；没有连接 SMTP，也没有发送邮件。",
                {"reason": "structured_email_draft_required"},
            )
        settings = QQEmailSettings.from_environment()
        if not settings.configured:
            return AdapterExecutionResult(
                self.adapter_id,
                "not_configured",
                "QQ 邮箱适配器尚未启用或缺少本机授权码；没有连接 SMTP，也没有发送邮件。",
                {"reason": "qq_smtp_not_configured"},
            )
        draft = claim_email_draft_for_send(request.task_id)
        if not draft:
            return AdapterExecutionResult(
                self.adapter_id,
                "failed",
                "邮件草稿不存在、已发送或当前状态不允许再次发送。",
                {"reason": "draft_not_sendable"},
            )
        try:
            message_id = send_qq_email(draft["recipient"], draft["subject"], draft["body"], settings)
            sent = complete_email_send(request.task_id, message_id)
        except Exception as exc:
            safe_error = safe_smtp_error(exc)
            fail_email_send(request.task_id, safe_error)
            return AdapterExecutionResult(
                self.adapter_id,
                "failed",
                f"QQ SMTP 未接受邮件：{safe_error}。未伪造发送成功；请检查邮件状态。",
                {"email_code": draft["short_code"], "error_type": safe_error},
            )
        return AdapterExecutionResult(
            self.adapter_id,
            "executed",
            f"邮件 {sent['short_code']} 已由 QQ SMTP 接受，收件人：{sent['recipient']}。这表示服务器已接收投递请求，不保证对方收件箱最终送达。",
            {"email_code": sent["short_code"], "provider": "qq_smtp", "attempts": str(sent["attempts"])},
        )


class PersonalTaskCenterAdapter:
    adapter_id = "local_personal_task_center"

    def supports(self, action_kind: str) -> bool:
        return action_kind == "personal_tasks_create"

    def execute(self, request: AdapterExecutionRequest) -> AdapterExecutionResult:
        try:
            created = activate_personal_task_drafts(request.task_id)
        except ValueError as exc:
            return AdapterExecutionResult(
                self.adapter_id,
                "failed",
                f"个人任务未加入：{exc}",
                {"reason": "task_drafts_not_activatable"},
            )
        codes = [item["short_code"] for item in created]
        return AdapterExecutionResult(
            self.adapter_id,
            "executed",
            f"已将 {len(created)} 项任务加入个人任务中心：{', '.join(codes)}。未自动创建提醒、日历或发送消息。",
            {"task_codes": ",".join(codes), "storage": "local_sqlite"},
        )


DEFAULT_ADAPTER_REGISTRY = AdapterRegistry(
    (
        LocalDryRunAdapter(),
        LocalReminderAdapter(),
        CalendarIcsAdapter(),
        QQEmailAdapter(),
        PersonalTaskCenterAdapter(),
    )
)
