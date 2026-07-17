"""Deterministic, confirmation-gated WeChat reminder domain service."""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .database import (
    attach_reminder_confirmation,
    cancel_reminder,
    create_confirmation_request,
    create_reminder_draft,
    create_task,
    publish_event,
    recent_reminders,
    record_task_event,
    reminder_by_code,
    retry_reminder,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
REMINDER_ACTION = "reminder_create"
REMINDER_UPDATE_ACTION = "reminder_update"

_PERIOD_HOURS = {"凌晨": 0, "早上": 0, "上午": 0, "中午": 12, "下午": 12, "晚上": 12}
_WEEKDAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


@dataclass(frozen=True)
class ParsedReminder:
    content: str
    remind_at: datetime


def is_reminder_creation_request(text: str) -> bool:
    normalized = text.strip()
    if any(normalized.startswith(prefix) for prefix in ("查看提醒", "提醒列表", "取消提醒", "修改提醒", "重试提醒")):
        return False
    return "提醒我" in normalized or bool(re.search(r"(?:设置|创建|新增|定时).{0,4}提醒", normalized))


def _clock(text: str) -> tuple[int, int, tuple[int, int]] | None:
    colon = re.search(r"(?:(凌晨|早上|上午|中午|下午|晚上)\s*)?([01]?\d|2[0-3])[:：]([0-5]\d)", text)
    point = re.search(r"(?:(凌晨|早上|上午|中午|下午|晚上)\s*)?([01]?\d|2[0-3])\s*[点时](半|[0-5]?\d分?)?", text)
    match = colon or point
    if not match:
        return None
    period = match.group(1) or ""
    hour = int(match.group(2))
    minute_text = match.group(3) or "0"
    minute = 30 if minute_text == "半" else int(minute_text.rstrip("分"))
    if period in _PERIOD_HOURS:
        if period == "中午" and hour < 11:
            hour += 12
        elif _PERIOD_HOURS[period] == 12 and hour < 12:
            hour += 12
        elif period in {"凌晨", "早上", "上午"} and hour == 12:
            hour = 0
    return hour, minute, match.span()


def parse_reminder_request(text: str, now: datetime | None = None) -> ParsedReminder:
    """Parse a deliberately small, auditable set of Chinese date/time forms."""
    raw = text.strip()
    if not raw:
        raise ValueError("请提供提醒时间和内容。")
    local_now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)

    relative = re.search(r"(\d{1,4})\s*(分钟|小时|天)后", raw)
    spans: list[tuple[int, int]] = []
    if relative:
        amount = int(relative.group(1))
        if amount <= 0:
            raise ValueError("提醒间隔必须大于零。")
        delta = {"分钟": timedelta(minutes=amount), "小时": timedelta(hours=amount), "天": timedelta(days=amount)}[
            relative.group(2)
        ]
        remind_at = local_now + delta
        spans.append(relative.span())
    else:
        clock = _clock(raw)
        if clock is None:
            raise ValueError("没有识别到明确时间，请使用“明天下午3点”或“20分钟后”等表达。")
        hour, minute, clock_span = clock
        spans.append(clock_span)

        date_value = None
        full_date = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", raw)
        month_date = re.search(r"(?<!\d)(\d{1,2})月(\d{1,2})日?", raw)
        relative_day = re.search(r"今天|明天|后天", raw)
        weekday = re.search(r"(?:周|星期)([一二三四五六日天])", raw)
        try:
            if full_date:
                date_value = datetime(
                    int(full_date.group(1)), int(full_date.group(2)), int(full_date.group(3)), tzinfo=SHANGHAI
                ).date()
                spans.append(full_date.span())
            elif month_date:
                candidate = datetime(local_now.year, int(month_date.group(1)), int(month_date.group(2)), tzinfo=SHANGHAI).date()
                if candidate < local_now.date():
                    candidate = candidate.replace(year=local_now.year + 1)
                date_value = candidate
                spans.append(month_date.span())
            elif relative_day:
                offset = {"今天": 0, "明天": 1, "后天": 2}[relative_day.group(0)]
                date_value = (local_now + timedelta(days=offset)).date()
                spans.append(relative_day.span())
            elif weekday:
                offset = (_WEEKDAYS[weekday.group(1)] - local_now.weekday()) % 7
                date_value = (local_now + timedelta(days=offset)).date()
                spans.append(weekday.span())
            else:
                date_value = local_now.date()
        except ValueError as exc:
            raise ValueError("提醒日期无效，请检查年月日。") from exc

        remind_at = datetime.combine(date_value, datetime.min.time(), SHANGHAI).replace(hour=hour, minute=minute)
        if remind_at <= local_now:
            if weekday and date_value == local_now.date():
                remind_at += timedelta(days=7)
            elif not any((full_date, month_date, relative_day, weekday)):
                raise ValueError("这个时间今天已经过去，请补充未来日期。")
            else:
                raise ValueError("提醒时间必须晚于当前时间。")

    cleaned = raw
    for start, end in sorted(spans, reverse=True):
        cleaned = cleaned[:start] + " " + cleaned[end:]
    cleaned = re.sub(r"^(?:请|麻烦)?(?:帮我)?", "", cleaned).strip()
    # Remove only the leading command phrase. A global replacement corrupts
    # legitimate content such as “这是提醒功能测试”.
    cleaned = re.sub(
        r"^\s*(?:(?:设置|创建|新增|定时)\s*(?:一个|一条)?\s*提醒(?:我|一下)?|提醒(?:一下)?我)\s*",
        "",
        cleaned,
        count=1,
    )
    cleaned = re.sub(r"[，,。；;：:]", " ", cleaned)
    content = re.sub(r"\s+", " ", cleaned).strip(" -")
    if not content:
        raise ValueError("没有识别到提醒内容，请说明到时需要提醒什么。")
    return ParsedReminder(content=content[:500], remind_at=remind_at)


def format_reminder_time(value: str) -> str:
    try:
        return datetime.fromisoformat(value).astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return "时间未知"


def prepare_wechat_reminder(text: str, sender_id: str, now: datetime | None = None) -> dict:
    parsed = parse_reminder_request(text, now)
    task_id = create_task("wechat_reminder", text, "external", "awaiting_confirmation")
    reminder = create_reminder_draft(
        sender_id,
        task_id,
        parsed.content,
        parsed.remind_at.astimezone(timezone.utc).isoformat(),
        "Asia/Shanghai",
    )
    plan = {
        "action_kind": REMINDER_ACTION,
        "reminder_code": reminder["short_code"],
        "content": parsed.content,
        "remind_at": parsed.remind_at.astimezone(timezone.utc).isoformat(),
        "timezone": "Asia/Shanghai",
        "steps": ["核对提醒内容和北京时间。", "等待精确确认码。", "确认后写入持久提醒队列，到时通过微信推送。"],
    }
    confirmation_code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(task_id, REMINDER_ACTION, json.dumps(plan, ensure_ascii=False), confirmation_code)
    attach_reminder_confirmation(int(reminder["id"]), request_id)
    record_task_event(task_id, "plan", json.dumps(plan, ensure_ascii=False))
    record_task_event(task_id, "awaiting_confirmation", f"提醒 {reminder['short_code']} 等待确认。")
    publish_event(
        "reminder", "awaiting_confirmation", "warning", f"提醒 {reminder['short_code']} 等待确认",
        parsed.content, f"reminder:confirmation:{reminder['short_code']}",
    )
    response = (
        f"提醒草稿 {reminder['short_code']}（尚未创建）\n"
        f"时间：{parsed.remind_at.strftime('%Y-%m-%d %H:%M')}（北京时间）\n"
        f"内容：{parsed.content}\n\n"
        f"确认创建请发送：\n确认 {confirmation_code}\n\n"
        "确认码 30 分钟内有效。免费测试号的主动消息受微信客服消息时限约束；若被拒绝，系统会记录失败并可重试。"
    )
    return {"task_id": task_id, "response": response, "reminder": reminder, "confirmation_code": confirmation_code}


def prepare_wechat_reminder_update(
    short_code: str, new_request: str, sender_id: str, now: datetime | None = None
) -> dict:
    existing = reminder_by_code(short_code, sender_id)
    if not existing:
        raise ValueError(f"没有找到提醒 {short_code.upper()}。")
    if existing["status"] not in {"scheduled", "retrying", "failed"}:
        raise ValueError("只有已安排、等待重试或推送失败的提醒可以修改。")
    parsed = parse_reminder_request(new_request, now)
    task_id = create_task("wechat_reminder_update", f"修改 {short_code.upper()}：{new_request}", "external", "awaiting_confirmation")
    plan = {
        "action_kind": REMINDER_UPDATE_ACTION,
        "reminder_code": existing["short_code"],
        "content": parsed.content,
        "remind_at": parsed.remind_at.astimezone(timezone.utc).isoformat(),
        "timezone": "Asia/Shanghai",
        "steps": ["核对原提醒编号。", "核对修改后的内容和北京时间。", "等待精确确认码后覆盖原提醒，不创建重复提醒。"],
    }
    confirmation_code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(
        task_id, REMINDER_UPDATE_ACTION, json.dumps(plan, ensure_ascii=False), confirmation_code
    )
    record_task_event(task_id, "plan", json.dumps(plan, ensure_ascii=False))
    record_task_event(task_id, "awaiting_confirmation", f"提醒 {existing['short_code']} 的修改等待确认。")
    response = (
        f"提醒修改草稿 {existing['short_code']}（尚未生效）\n"
        f"新时间：{parsed.remind_at.strftime('%Y-%m-%d %H:%M')}（北京时间）\n"
        f"新内容：{parsed.content}\n\n"
        f"确认修改请发送：\n确认 {confirmation_code}\n\n"
        "确认后将覆盖原提醒，不会新增重复提醒；确认码 30 分钟内有效。"
    )
    return {"task_id": task_id, "response": response, "confirmation_request_id": request_id}


def reminder_status(short_code: str, sender_id: str) -> str:
    reminder = reminder_by_code(short_code, sender_id)
    if not reminder:
        return f"没有找到提醒 {short_code.upper()}。"
    labels = {
        "draft": "等待确认", "scheduled": "已安排", "delivering": "正在推送", "retrying": "推送失败，等待自动重试",
        "delivered": "已送达", "failed": "推送失败，可重试", "cancelled": "已取消",
    }
    response = (
        f"提醒 {reminder['short_code']}\n状态：{labels.get(reminder['status'], reminder['status'])}\n"
        f"时间：{format_reminder_time(reminder['remind_at'])}（北京时间）\n内容：{reminder['content']}\n"
        f"推送尝试：{reminder['attempts']} 次"
    )
    if reminder["status"] == "failed":
        response += f"\n失败原因：{reminder['last_error'] or '未知'}\n可发送“重试提醒 {reminder['short_code']}”。"
    return response


def reminder_list(sender_id: str) -> str:
    rows = recent_reminders(sender_id, 10)
    if not rows:
        return "目前没有提醒。"
    labels = {"draft": "待确认", "scheduled": "已安排", "delivering": "推送中", "retrying": "重试中", "delivered": "已送达", "failed": "失败", "cancelled": "已取消"}
    lines = ["最近提醒："]
    for row in rows:
        lines.append(f"{row['short_code']}｜{labels.get(row['status'], row['status'])}｜{format_reminder_time(row['remind_at'])}｜{row['content'][:30]}")
    lines.append("\n发送“提醒状态 R0001”查看详情。")
    return "\n".join(lines)


def cancel_wechat_reminder(short_code: str, sender_id: str) -> str:
    outcome = cancel_reminder(short_code, sender_id)
    if outcome == "not_found":
        return f"没有找到提醒 {short_code.upper()}。"
    if outcome == "cancelled":
        return f"提醒 {short_code.upper()} 已取消，不会再推送。"
    labels = {"delivered": "已送达", "delivering": "正在推送", "cancelled": "已取消"}
    return f"提醒 {short_code.upper()} 当前状态为“{labels.get(outcome, outcome)}”，不能取消。"


def retry_wechat_reminder(short_code: str, sender_id: str) -> str:
    reminder = retry_reminder(short_code, sender_id)
    if not reminder:
        return f"提醒 {short_code.upper()} 不存在，或当前状态不允许重试。"
    return f"提醒 {reminder['short_code']} 已进入重试队列，将尽快重新推送。"
