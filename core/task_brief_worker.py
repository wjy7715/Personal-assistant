"""Nightly personal-task brief delivery with daily deduplication and bounded retries."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .database import (
    claim_personal_task_brief,
    complete_personal_task_brief,
    fail_personal_task_brief,
    personal_task_brief_delivery_due,
    publish_event,
)
from .task_center import task_center_daily_brief
from .wechat_official.config import WeChatOfficialSettings
from .wechat_official.outbound import WeChatCustomerServiceNotifier

SHANGHAI = ZoneInfo("Asia/Shanghai")


def run_personal_task_brief_once(
    notifier: WeChatCustomerServiceNotifier | None = None,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, int | str]:
    current = (now or datetime.now(timezone.utc)).astimezone(SHANGHAI)
    if not force and current.hour < 20:
        return {"claimed": 0, "delivered": 0, "failed": 0, "reason": "before_delivery_window"}
    if not personal_task_brief_delivery_due(
        current.date().isoformat(), current.astimezone(timezone.utc).isoformat()
    ):
        return {"claimed": 0, "delivered": 0, "failed": 0, "reason": "already_delivered_or_retry_not_due"}

    current_notifier = notifier or WeChatCustomerServiceNotifier(WeChatOfficialSettings.from_environment())
    try:
        open_id = current_notifier.authorized_open_id()
    except Exception as exc:
        return {"claimed": 0, "delivered": 0, "failed": 1, "reason": f"owner_lookup_failed:{type(exc).__name__}"}
    if not open_id:
        return {"claimed": 0, "delivered": 0, "failed": 0, "reason": "no_authorized_owner"}

    brief = claim_personal_task_brief(open_id, current.date().isoformat())
    if brief is None:
        return {"claimed": 0, "delivered": 0, "failed": 0, "reason": "already_delivered_or_retry_exhausted"}
    try:
        content = task_center_daily_brief(open_id, current)
        if not current_notifier.send_text(open_id, content):
            raise RuntimeError("微信主动推送未配置")
        complete_personal_task_brief(int(brief["id"]))
        publish_event(
            "personal_task_brief",
            "delivered",
            "info",
            f"{current.date().isoformat()} 任务晚报已送达",
            "今日完成与明日计划已汇总；未自动改变任务状态。",
            f"personal-task-brief:{brief['sender_hash']}:{current.date().isoformat()}",
        )
        return {"claimed": 1, "delivered": 1, "failed": 0, "reason": "delivered"}
    except Exception as exc:
        fail_personal_task_brief(int(brief["id"]), f"{type(exc).__name__}: {exc}")
        return {"claimed": 1, "delivered": 0, "failed": 1, "reason": type(exc).__name__}
