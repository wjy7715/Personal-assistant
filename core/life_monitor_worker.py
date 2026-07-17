"""Bounded polling and change-only WeChat delivery for life monitors."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from .adapters.life_sources import read_life_source
from .database import (
    claim_due_life_monitors,
    fail_life_monitor_check,
    finish_life_monitor_check,
    publish_event,
    record_task_event,
)
from .wechat_official.config import WeChatOfficialSettings
from .wechat_official.outbound import WeChatCustomerServiceNotifier


def run_life_monitor_once(notifier: WeChatCustomerServiceNotifier | None = None, now: datetime | None = None) -> dict[str, int]:
    current = now or datetime.now(timezone.utc)
    current_notifier = notifier or WeChatCustomerServiceNotifier(WeChatOfficialSettings.from_environment())
    due = claim_due_life_monitors(current.isoformat())
    checked = changed_count = failed = 0
    open_id = None
    if due:
        try:
            open_id = current_notifier.authorized_open_id()
        except Exception:
            open_id = None
    for monitor in due:
        try:
            if not open_id or hashlib.sha256(open_id.encode("utf-8")).hexdigest() != monitor["sender_hash"]:
                raise RuntimeError("监控接收者与当前已绑定微信用户不匹配")
            observation = read_life_source(str(monitor["kind"]), str(monitor["config_json"]), open_id)
            previous = str(monitor["last_fingerprint"])
            changed = bool(previous and previous != observation.fingerprint)
            if changed:
                message = f"🔔 生活监控 {monitor['short_code']} 发现变化\n\n{observation.summary}\n\n来源：{observation.source}"
                if not current_notifier.send_text(open_id, message):
                    raise RuntimeError("微信主动推送未配置")
                publish_event(
                    "life_monitor", "changed", "info", f"{monitor['short_code']} 发现变化",
                    observation.summary, f"life-monitor:{monitor['short_code']}:{observation.fingerprint}", observation.source,
                )
                changed_count += 1
            finish_life_monitor_check(int(monitor["id"]), observation.fingerprint, observation.summary, changed, current)
            record_task_event(int(monitor["task_id"]), "life_monitor_checked", f"{monitor['short_code']} changed={changed}")
            checked += 1
        except Exception as exc:
            updated = fail_life_monitor_check(int(monitor["id"]), f"{type(exc).__name__}: {exc}", current)
            record_task_event(int(monitor["task_id"]), "life_monitor_failed", f"{updated['status']}: {type(exc).__name__}: {exc}")
            if updated["status"] == "failed":
                publish_event(
                    "life_monitor", "failed", "warning", f"{monitor['short_code']} 已暂停",
                    "连续 5 次检查失败；请查看监控状态后重新创建。",
                    f"life-monitor:failed:{monitor['short_code']}:{updated['consecutive_failures']}",
                )
            failed += 1
    return {"claimed": len(due), "checked": checked, "changed": changed_count, "failed": failed}
