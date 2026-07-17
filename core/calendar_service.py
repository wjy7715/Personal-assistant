"""Confirmation-gated, provider-neutral ICS calendar adapter."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .adapters.calendar_ics import calendar_event_uid, create_calendar_ics_draft
from .database import (
    activate_calendar_download,
    calendar_event_by_code,
    calendar_event_by_id,
    calendar_event_by_task,
    calendar_events_in_range,
    cancel_calendar_event,
    cancel_calendar_event_confirmed,
    create_calendar_event_draft,
    create_confirmation_request,
    create_task,
    recent_calendar_events,
    record_task_event,
)
from .reminders import parse_reminder_request
from .service_health import latest_service_snapshot

CALENDAR_CREATE_ACTION = "calendar_ics_create"
CALENDAR_CANCEL_ACTION = "calendar_ics_cancel"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def is_calendar_creation_request(text: str) -> bool:
    normalized = text.strip()
    if normalized.startswith(("查看日程", "日程状态", "我的日程", "取消日程")):
        return False
    command = re.sub(r"^(?:请|麻烦)?(?:帮我)?\s*", "", normalized)
    return command.startswith(
        ("创建日程", "新建日程", "添加日程", "安排日程", "创建日历", "新建日历", "添加日历", "添加到日历")
    )


def parse_calendar_request(text: str, now: datetime | None = None) -> dict:
    duration_match = re.search(r"(?:持续|时长)\s*(\d{1,3})(?:个)?\s*(分钟|小时)", text)
    duration_minutes = 60
    cleaned = text
    if duration_match:
        amount = int(duration_match.group(1))
        duration_minutes = amount * 60 if duration_match.group(2) == "小时" else amount
        cleaned = cleaned[: duration_match.start()] + " " + cleaned[duration_match.end() :]
    if not 5 <= duration_minutes <= 24 * 60:
        raise ValueError("日程时长必须在 5 分钟到 24 小时之间。")
    parsed = parse_reminder_request(cleaned, now)
    title = re.sub(r"^(?:请|帮我|请帮我)?(?:创建|新建|添加|安排)(?:一个)?(?:日程|日历)\s*", "", parsed.content).strip()
    title = re.sub(r"^到日历\s*", "", title).strip()
    if not title:
        raise ValueError("请提供日程标题。")
    return {"title": title[:200], "starts_at": parsed.remind_at, "ends_at": parsed.remind_at + timedelta(minutes=duration_minutes), "duration_minutes": duration_minutes}


def format_calendar_time(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")


def prepare_calendar_event(text: str, sender_id: str, now: datetime | None = None) -> dict:
    parsed = parse_calendar_request(text, now)
    task_id = create_task("calendar_event", text, "external", "awaiting_confirmation")
    event = create_calendar_event_draft(
        sender_id, task_id, parsed["title"], parsed["starts_at"].astimezone(timezone.utc).isoformat(),
        parsed["ends_at"].astimezone(timezone.utc).isoformat(), "由私人助手生成的 ICS 日程。",
    )
    plan = {"action_kind": CALENDAR_CREATE_ACTION, "calendar_code": event["short_code"], "title": event["title"], "starts_at": event["starts_at"], "ends_at": event["ends_at"], "steps": ["核对标题、北京时间和时长。", "等待精确确认码。", "确认后生成一次性 ICS 文件；不会直接写入外部账户。"]}
    code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(task_id, CALENDAR_CREATE_ACTION, json.dumps(plan, ensure_ascii=False), code)
    record_task_event(task_id, "plan", json.dumps(plan, ensure_ascii=False))
    record_task_event(task_id, "awaiting_confirmation", f"日程 {event['short_code']} 等待确认请求 #{request_id}。")
    conflicts = [
        row for row in calendar_events_in_range(sender_id, event["ends_at"], event["starts_at"])
        if row["short_code"] != event["short_code"] and row["status"] != "draft"
    ]
    conflict_note = ""
    if conflicts:
        conflict_note = "\n\n⚠️ 本系统记录中存在时间冲突：\n" + "\n".join(
            f"- {row['short_code']}｜{format_calendar_time(row['starts_at'])} 至 {format_calendar_time(row['ends_at'])}｜{row['title']}"
            for row in conflicts[:5]
        )
    response = (
        f"日程草稿 {event['short_code']}（尚未创建）\n标题：{event['title']}\n"
        f"开始：{format_calendar_time(event['starts_at'])}（北京时间）\n结束：{format_calendar_time(event['ends_at'])}（北京时间）\n\n"
        f"确认生成日历文件请发送：\n确认 {code}\n\n确认后返回 10 分钟有效的一次性 ICS 下载链接；导入外部日历后无法由本系统撤销。"
        f"{conflict_note}"
    )
    return {"task_id": task_id, "response": response, "event": event, "confirmation_code": code}


def activate_calendar_event(task_id: int) -> dict:
    event = calendar_event_by_task(task_id)
    if not event:
        raise ValueError("Calendar event draft not found")
    uid = str(event.get("calendar_uid") or "")
    sequence = int(event.get("sequence") or 0)
    if event.get("replaces_event_id"):
        original = calendar_event_by_id(int(event["replaces_event_id"]))
        if original:
            uid = str(original.get("calendar_uid") or "") or calendar_event_uid(
                str(original["title"]), datetime.fromisoformat(original["starts_at"]), datetime.fromisoformat(original["ends_at"])
            )
            sequence = int(original.get("sequence") or 0) + 1
    uid = uid or calendar_event_uid(
        str(event["title"]), datetime.fromisoformat(event["starts_at"]), datetime.fromisoformat(event["ends_at"])
    )
    draft = create_calendar_ics_draft(
        event["title"], datetime.fromisoformat(event["starts_at"]), datetime.fromisoformat(event["ends_at"]),
        event["description"], uid=uid, sequence=sequence,
    )
    base_url = str((latest_service_snapshot().get("tunnel") or {}).get("current_url") or "").rstrip("/")
    if not base_url:
        raise ValueError("Public HTTPS URL is unavailable")
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    activated = activate_calendar_download(
        task_id, hashlib.sha256(token.encode()).hexdigest(), expires.isoformat(), draft.content, uid, sequence
    )
    return {"event": activated, "url": f"{base_url}/wechat/calendar/{quote(token, safe='')}", "filename": draft.filename}


def calendar_status(code: str, sender_id: str) -> str:
    event = calendar_event_by_code(code, sender_id)
    if not event:
        return f"没有找到日程 {code.upper()}。"
    labels = {"draft": "等待确认", "created": "ICS 待下载", "downloaded": "ICS 已下载", "cancelled": "已取消", "superseded": "已被新版本替换"}
    status = labels.get(event["status"], event["status"])
    if event["status"] == "created" and event.get("download_expires_at"):
        try:
            if datetime.fromisoformat(event["download_expires_at"]) <= datetime.now(timezone.utc):
                status = "下载链接已过期"
        except ValueError:
            pass
    return f"日程 {event['short_code']}\n状态：{status}\n标题：{event['title']}\n时间：{format_calendar_time(event['starts_at'])} 至 {format_calendar_time(event['ends_at'])}（北京时间）"


def calendar_list(sender_id: str) -> str:
    rows = recent_calendar_events(sender_id, 10)
    if not rows:
        return "目前没有日程草稿。"
    labels = {"draft": "等待确认", "created": "ICS 待下载", "downloaded": "ICS 已下载", "cancelled": "已取消"}
    lines = ["最近日程："]
    for row in rows:
        lines.append(f"{row['short_code']}｜{labels.get(row['status'], row['status'])}｜{format_calendar_time(row['starts_at'])}｜{row['title']}")
    return "\n".join(lines)


def calendar_agenda(sender_id: str, mode: str = "today", now: datetime | None = None) -> str:
    current = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    if mode == "week":
        start = datetime.combine(current.date(), datetime.min.time(), SHANGHAI)
        end = start + timedelta(days=7)
        heading = "未来 7 天日程"
    else:
        start = datetime.combine(current.date(), datetime.min.time(), SHANGHAI)
        end = start + timedelta(days=1)
        heading = "今日日程"
    rows = calendar_events_in_range(
        sender_id, end.astimezone(timezone.utc).isoformat(), start.astimezone(timezone.utc).isoformat()
    )
    rows = [row for row in rows if row["status"] != "draft"]
    if not rows:
        return f"{heading}：暂无本系统已确认的日程。\n注意：尚未连接外部日历账户，无法看到你在其他应用中创建的事件。"
    lines = [f"{heading}（仅本系统记录）："]
    lines.extend(
        f"{row['short_code']}｜{format_calendar_time(row['starts_at'])} 至 {format_calendar_time(row['ends_at'])}｜{row['title']}"
        for row in rows
    )
    lines.append("\n未连接外部日历账户，冲突判断不包含其他应用中的事件。")
    return "\n".join(lines)


def calendar_conflicts(sender_id: str, mode: str = "week", now: datetime | None = None) -> str:
    current = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    start = datetime.combine(current.date(), datetime.min.time(), SHANGHAI)
    end = start + timedelta(days=7 if mode == "week" else 1)
    rows = calendar_events_in_range(
        sender_id, end.astimezone(timezone.utc).isoformat(), start.astimezone(timezone.utc).isoformat()
    )
    rows = [row for row in rows if row["status"] != "draft"]
    conflicts: list[tuple[dict, dict]] = []
    for index, left in enumerate(rows):
        for right in rows[index + 1 :]:
            if datetime.fromisoformat(right["starts_at"]) < datetime.fromisoformat(left["ends_at"]):
                conflicts.append((left, right))
    if not conflicts:
        return "本系统记录中没有发现时间冲突。未连接外部日历账户，结论不包含其他应用中的事件。"
    lines = ["发现以下本系统日程冲突："]
    for left, right in conflicts[:10]:
        lines.append(f"- {left['short_code']}《{left['title']}》 ↔ {right['short_code']}《{right['title']}》")
    return "\n".join(lines)


def suggest_free_slots(sender_id: str, text: str, now: datetime | None = None) -> str:
    current = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    if "后天" in text:
        target_date = current.date() + timedelta(days=2)
    elif "明天" in text:
        target_date = current.date() + timedelta(days=1)
    else:
        match = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", text)
        target_date = datetime(int(match.group(1)), int(match.group(2)), int(match.group(3))).date() if match else current.date()
    duration_match = re.search(r"(\d{1,3})\s*(分钟|小时)", text)
    duration = timedelta(minutes=60)
    if duration_match:
        amount = int(duration_match.group(1))
        duration = timedelta(hours=amount) if duration_match.group(2) == "小时" else timedelta(minutes=amount)
    day_start = datetime.combine(target_date, datetime.min.time(), SHANGHAI).replace(hour=9)
    day_end = day_start.replace(hour=18)
    rows = calendar_events_in_range(
        sender_id, day_end.astimezone(timezone.utc).isoformat(), day_start.astimezone(timezone.utc).isoformat()
    )
    busy = sorted(
        (max(day_start, datetime.fromisoformat(row["starts_at"]).astimezone(SHANGHAI)),
         min(day_end, datetime.fromisoformat(row["ends_at"]).astimezone(SHANGHAI)))
        for row in rows if row["status"] != "draft"
    )
    slots: list[tuple[datetime, datetime]] = []
    cursor = day_start
    for busy_start, busy_end in busy:
        if busy_start - cursor >= duration:
            slots.append((cursor, busy_start))
        cursor = max(cursor, busy_end)
    if day_end - cursor >= duration:
        slots.append((cursor, day_end))
    if not slots:
        return f"{target_date.isoformat()} 09:00–18:00 内没有满足时长的本地空闲窗口。"
    lines = [f"{target_date.isoformat()} 可选空闲时间（仅依据本系统日程）："]
    lines.extend(f"- {start.strftime('%H:%M')}–{end.strftime('%H:%M')}" for start, end in slots[:5])
    lines.append("\n未连接外部日历账户，请在最终安排前核对其他日历。")
    return "\n".join(lines)


def calendar_day_brief(sender_id: str, target_date: object) -> str:
    start = datetime.combine(target_date, datetime.min.time(), SHANGHAI)
    end = start + timedelta(days=1)
    rows = calendar_events_in_range(
        sender_id, end.astimezone(timezone.utc).isoformat(), start.astimezone(timezone.utc).isoformat()
    )
    rows = [row for row in rows if row["status"] != "draft"]
    if not rows:
        return "明日日程：暂无本系统已确认的日程。"
    lines = [f"明日日程（{len(rows)}）："]
    lines.extend(
        f"- {datetime.fromisoformat(row['starts_at']).astimezone(SHANGHAI).strftime('%H:%M')}–"
        f"{datetime.fromisoformat(row['ends_at']).astimezone(SHANGHAI).strftime('%H:%M')}｜{row['title']}"
        for row in rows[:20]
    )
    return "\n".join(lines)


def cancel_calendar(code: str, sender_id: str) -> tuple[str, int | None, str]:
    existing = calendar_event_by_code(code, sender_id)
    if not existing:
        return f"没有找到日程 {code.upper()}。", None, "not_found"
    if existing["status"] == "downloaded":
        return "ICS 已下载，可能已经导入外部日历，本系统无法撤销；请在对应日历应用中删除。", int(existing["task_id"]), "downloaded"
    if existing["status"] == "cancelled":
        return f"日程 {code.upper()} 已取消。", int(existing["task_id"]), "cancelled"
    cancelled = cancel_calendar_event(code, sender_id)
    if not cancelled:
        return f"日程 {code.upper()} 当前无法取消。", int(existing["task_id"]), str(existing["status"])
    record_task_event(int(existing["task_id"]), "calendar_cancelled", f"日程 {existing['short_code']} 已取消；未使用的下载能力已撤销。")
    return f"日程 {code.upper()} 已取消，确认码或下载链接不再有效。", int(existing["task_id"]), "cancelled"


def prepare_calendar_update(code: str, replacement_text: str, sender_id: str, now: datetime | None = None) -> dict:
    original = calendar_event_by_code(code, sender_id)
    if not original or original["status"] in {"cancelled", "superseded"}:
        raise ValueError(f"没有找到可修改的日程 {code.upper()}。")
    parsed = parse_calendar_request(f"创建日程 {replacement_text.strip()}", now)
    task_id = create_task("calendar_event", f"修改日程 {code.upper()}", "external", "awaiting_confirmation")
    uid = str(original.get("calendar_uid") or "") or calendar_event_uid(
        str(original["title"]), datetime.fromisoformat(original["starts_at"]), datetime.fromisoformat(original["ends_at"])
    )
    replacement = create_calendar_event_draft(
        sender_id, task_id, parsed["title"], parsed["starts_at"].astimezone(timezone.utc).isoformat(),
        parsed["ends_at"].astimezone(timezone.utc).isoformat(), f"替换日程：{original['short_code']}",
        uid, int(original["id"]), int(original.get("sequence") or 0) + 1,
    )
    plan = {
        "action_kind": CALENDAR_CREATE_ACTION,
        "calendar_code": replacement["short_code"],
        "replaces": original["short_code"],
        "steps": ["核对新标题、时间和时长。", "等待精确确认码。", "确认后生成使用同一 UID 的替换 ICS；不会直接修改外部日历账户。"],
    }
    confirmation_code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    create_confirmation_request(task_id, CALENDAR_CREATE_ACTION, json.dumps(plan, ensure_ascii=False), confirmation_code)
    record_task_event(task_id, "plan", json.dumps(plan, ensure_ascii=False))
    response = (
        f"日程修改草稿 {replacement['short_code']}（替换 {original['short_code']}，尚未生效）\n"
        f"标题：{replacement['title']}\n开始：{format_calendar_time(replacement['starts_at'])}（北京时间）\n"
        f"结束：{format_calendar_time(replacement['ends_at'])}（北京时间）\n\n"
        f"确认生成替换日历文件请发送：\n确认 {confirmation_code}\n\n"
        "确认后本地旧记录会标记为已替换；已导入的外部日历是否自动更新取决于日历应用，请核对后再删除旧事件。"
    )
    return {"task_id": task_id, "response": response, "event": replacement, "confirmation_code": confirmation_code}


def prepare_calendar_cancel(code: str, sender_id: str) -> dict:
    event = calendar_event_by_code(code, sender_id)
    if not event or event["status"] in {"cancelled", "superseded"}:
        raise ValueError(f"没有找到可取消的日程 {code.upper()}。")
    task_id = create_task("calendar_cancel", f"取消日程 {code.upper()}", "external", "awaiting_confirmation")
    plan = {
        "action_kind": CALENDAR_CANCEL_ACTION,
        "calendar_code": event["short_code"],
        "previous_status": event["status"],
        "steps": ["核对要取消的本地日程。", "等待精确确认码。", "确认后撤销未使用下载并隐藏本地记录；无法删除已导入外部日历的事件。"],
    }
    confirmation_code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    create_confirmation_request(task_id, CALENDAR_CANCEL_ACTION, json.dumps(plan, ensure_ascii=False), confirmation_code)
    record_task_event(task_id, "plan", json.dumps(plan, ensure_ascii=False))
    return {
        "task_id": task_id,
        "confirmation_code": confirmation_code,
        "response": (
            f"取消日程草稿（尚未执行）\n日程：{event['short_code']}｜{event['title']}\n"
            f"时间：{format_calendar_time(event['starts_at'])} 至 {format_calendar_time(event['ends_at'])}（北京时间）\n\n"
            f"确认取消请发送：\n确认 {confirmation_code}\n\n"
            "若 ICS 已导入外部日历，本系统无法替你删除外部事件，确认后只取消本地记录。"
        ),
    }
