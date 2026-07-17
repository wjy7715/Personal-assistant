"""Persistent reminder delivery worker, independent from the web and callback processes."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from .database import (
    claim_due_reminders,
    complete_reminder_delivery,
    fail_reminder_delivery,
    publish_event,
    record_task_event,
    recover_stale_reminder_deliveries,
)
from .wechat_official.config import WeChatOfficialSettings
from .wechat_official.outbound import WeChatCustomerServiceNotifier


def run_reminder_delivery_once(
    notifier: WeChatCustomerServiceNotifier | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    current = now or datetime.now(timezone.utc)
    current_notifier = notifier or WeChatCustomerServiceNotifier(WeChatOfficialSettings.from_environment())
    recovered = recover_stale_reminder_deliveries((current - timedelta(minutes=5)).isoformat())
    due = claim_due_reminders(current.isoformat())
    delivered = 0
    failed = 0

    open_id = None
    lookup_error = ""
    if due:
        try:
            open_id = current_notifier.authorized_open_id()
            if not open_id:
                lookup_error = "没有找到可主动推送的已绑定微信用户"
        except Exception as exc:
            lookup_error = f"{type(exc).__name__}: {exc}"

    for reminder in due:
        try:
            if lookup_error:
                raise RuntimeError(lookup_error)
            if not open_id or hashlib.sha256(open_id.encode("utf-8")).hexdigest() != reminder["sender_hash"]:
                raise RuntimeError("提醒接收者与当前已绑定微信用户不匹配")
            content = f"⏰ 提醒 {reminder['short_code']}\n\n{reminder['content']}"
            if not current_notifier.send_text(open_id, content):
                raise RuntimeError("微信主动推送未配置")
            complete_reminder_delivery(int(reminder["id"]))
            record_task_event(int(reminder["task_id"]), "reminder_delivered", str(reminder["short_code"]))
            publish_event(
                "reminder", "delivered", "info", f"提醒 {reminder['short_code']} 已送达",
                str(reminder["content"]), f"reminder:delivered:{reminder['short_code']}",
            )
            delivered += 1
        except Exception as exc:
            updated = fail_reminder_delivery(int(reminder["id"]), f"{type(exc).__name__}: {exc}")
            status = updated["status"] if updated else "unknown"
            record_task_event(
                int(reminder["task_id"]), "reminder_delivery_failed", f"{status}: {type(exc).__name__}: {exc}"
            )
            if status == "failed":
                publish_event(
                    "reminder", "failed", "warning", f"提醒 {reminder['short_code']} 推送失败",
                    "自动重试已耗尽；可在微信发送重试提醒命令。", f"reminder:failed:{reminder['short_code']}",
                )
            failed += 1
    return {"claimed": len(due), "delivered": delivered, "failed": failed, "recovered": recovered}
