"""Confirmation-gated personal task center shared by WeChat and future sources."""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .database import (
    create_confirmation_request,
    create_personal_task_drafts,
    create_task,
    latest_completed_task,
    latest_completed_wechat_task,
    inbox_item_by_code,
    personal_task_by_code,
    recent_personal_tasks,
    record_task_event,
    set_personal_task_status,
)
from .reminders import parse_reminder_request

PERSONAL_TASKS_CREATE_ACTION = "personal_tasks_create"
SHANGHAI = ZoneInfo("Asia/Shanghai")
_ACTION_PATTERN = re.compile(r"^- 事项：(.+?)｜负责人：(.+?)｜截止：(.+?)\s*$", re.MULTILINE)


def is_task_capture_request(text: str) -> bool:
    normalized = text.strip()
    return normalized.startswith(("添加任务", "新增任务", "创建任务", "加入任务中心")) or (
        "行动项" in normalized and "任务中心" in normalized
    ) or ("刚才邮件" in normalized and "任务中心" in normalized) or bool(
        re.search(r"邮件\s*[Ii][0-9A-Za-z]{4,8}.*任务中心", normalized)
    ) or ("任务中心" in normalized and any(source in normalized for source in ("刚才文件", "刚才文档", "刚才聊天", "刚才对话", "刚才结果")))


def _email_due_text(text: str) -> str:
    english = re.search(
        r"\bby\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
        r"(\d{1,2})(?:st|nd|rd|th)?,\s*(20\d{2})(?:\s+at\s+(\d{1,2}):(\d{2})\s*\(?(UTC)\)?)?",
        text,
        re.I,
    )
    if english:
        month = datetime.strptime(english.group(1)[:3], "%b").month
        hour = int(english.group(4) or 23)
        minute = int(english.group(5) or 59)
        zone = timezone.utc if english.group(6) else SHANGHAI
        value = datetime(int(english.group(3)), month, int(english.group(2)), hour, minute, tzinfo=zone)
        return value.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    chinese = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", text)
    if chinese:
        return f"{chinese.group(1)}-{int(chinese.group(2)):02d}-{int(chinese.group(3)):02d}"
    relative = re.search(r"今天|明天|后天", text)
    return relative.group(0) if relative else ""


def _parse_due(value: str, now: datetime | None = None) -> str | None:
    due_text = value.strip()
    if not due_text or due_text in {"未明确", "无", "没有"}:
        return None
    local_now = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    has_clock = bool(re.search(r"(?:\d{1,2}[:：]\d{2}|(?:上午|下午|晚上|中午|凌晨)?\s*\d{1,2}[点时])", due_text))
    if has_clock:
        return parse_reminder_request(f"{due_text} 提醒我任务截止", local_now).remind_at.astimezone(timezone.utc).isoformat()
    relative = re.search(r"今天|明天|后天", due_text)
    full_date = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", due_text)
    month_date = re.search(r"(?<!\d)(\d{1,2})月(\d{1,2})日?", due_text)
    if relative:
        offset = {"今天": 0, "明天": 1, "后天": 2}[relative.group(0)]
        due_date = (local_now + timedelta(days=offset)).date()
    elif full_date:
        due_date = datetime(int(full_date.group(1)), int(full_date.group(2)), int(full_date.group(3))).date()
    elif month_date:
        due_date = datetime(local_now.year, int(month_date.group(1)), int(month_date.group(2))).date()
        if due_date < local_now.date():
            due_date = due_date.replace(year=local_now.year + 1)
    else:
        return None
    return datetime.combine(due_date, time(23, 59), SHANGHAI).astimezone(timezone.utc).isoformat()


def _priority(title: str, explicit: str = "") -> str:
    value = f"{title} {explicit}".casefold()
    if any(word in value for word in ("紧急", "高优先级", "重要")) or "高" in explicit:
        return "high"
    if any(word in value for word in ("低优先级", "不急", "低")):
        return "low"
    return "normal"


def _items_from_result(result: str, now: datetime | None = None) -> list[dict]:
    items = []
    for title, owner, due_text in _ACTION_PATTERN.findall(result):
        items.append(
            {
                "title": title.strip().rstrip("。"),
                "owner": "" if owner.strip() == "未明确" else owner.strip(),
                "due_text": "" if due_text.strip() == "未明确" else due_text.strip(),
                "due_at": _parse_due(due_text, now),
                "priority": _priority(title),
                "dependencies": "[]",
            }
        )
    return items


def _items_from_any_result(result: str, now: datetime | None = None) -> list[dict]:
    structured = _items_from_result(result, now)
    if structured:
        return structured
    lines = result.splitlines()
    in_action_section = False
    candidates: list[str] = []
    plan_like_result = bool(re.search(r"建议计划|按步骤执行|建议按顺序|建议步骤|行动项|待办", result, re.I))
    for line in lines:
        stripped = line.strip()
        if re.match(r"^#{1,6}\s*(?:行动项|待办|行动项候选|待办事项|建议步骤)", stripped, re.I):
            in_action_section = True
            continue
        if in_action_section and stripped.startswith("#"):
            in_action_section = False
        if not in_action_section and not plan_like_result:
            continue
        bullet = re.match(r"^(?:[-*]|\d+[.)、])\s*(.+)", stripped)
        if not bullet:
            continue
        title = re.sub(r"[*_`]+", "", bullet.group(1)).strip().rstrip("。")
        if not title or any(marker in title for marker in ("未识别到", "没有识别到", "无明确")):
            continue
        candidates.append(title)
    return [
        {
            "title": title[:300], "owner": "", "due_text": _email_due_text(title),
            "due_at": _parse_due(_email_due_text(title), now), "priority": _priority(title), "dependencies": "[]",
        }
        for title in list(dict.fromkeys(candidates))[:20]
    ]


def _direct_item(text: str, now: datetime | None = None) -> dict:
    title_match = re.search(r"(?:事项|任务|标题)\s*[：:]\s*([^\r\n；;]+)", text)
    owner_match = re.search(r"负责人\s*[：:]\s*([^\r\n；;]+)", text)
    due_match = re.search(r"(?:截止|到期)\s*[：:]\s*([^\r\n；;]+)", text)
    priority_match = re.search(r"优先级\s*[：:]\s*([^\r\n；;]+)", text)
    if title_match:
        title = title_match.group(1).strip()
    else:
        title = re.sub(r"^(?:请|帮我|请帮我)?(?:添加|新增|创建)(?:一个)?任务(?:到任务中心)?\s*[：:]?\s*", "", text.strip())
        title = title.splitlines()[0].strip()
    if not title or len(title) > 300:
        raise ValueError("请提供 1 到 300 字的任务事项。")
    due_text = due_match.group(1).strip() if due_match else ""
    dependencies = list(dict.fromkeys(code.upper() for code in re.findall(r"[Tt][0-9A-Za-z]{4,8}", text)))
    return {
        "title": title,
        "owner": owner_match.group(1).strip() if owner_match else "",
        "due_text": due_text,
        "due_at": _parse_due(due_text, now),
        "priority": _priority(title, priority_match.group(1) if priority_match else ""),
        "dependencies": json.dumps(dependencies, ensure_ascii=False),
    }


def prepare_task_capture(text: str, sender_id: str, now: datetime | None = None) -> dict:
    normalized = text.strip()
    source_type = "manual"
    source_task_id = None
    items: list[dict]
    if "刚才会议纪要" in normalized or ("行动项" in normalized and "会议" in normalized):
        source = latest_completed_task("meeting_minutes")
        if not source:
            raise ValueError("没有找到已完成的会议纪要任务。")
        source_type = "meeting_minutes"
        source_task_id = int(source["id"])
        items = _items_from_any_result(str(source["result"]), now)
    elif "刚才群消息" in normalized:
        source = latest_completed_task("group_summary")
        if not source:
            raise ValueError("没有找到已完成的群消息摘要任务。")
        source_type = "group_summary"
        source_task_id = int(source["id"])
        items = _items_from_any_result(str(source["result"]), now)
    elif "刚才邮件" in normalized:
        source = latest_completed_task("email_inbox_summary")
        if not source:
            raise ValueError("没有找到已完成的邮箱摘要任务。")
        source_type = "email_inbox_summary"
        source_task_id = int(source["id"])
        items = _items_from_any_result(str(source["result"]), now)
    elif any(source_name in normalized for source_name in ("刚才文件", "刚才文档")):
        source = latest_completed_task("document_import_summary") or latest_completed_task("document_summary")
        if not source:
            raise ValueError("没有找到已完成的文件或文档摘要任务。")
        source_type = "document_summary"
        source_task_id = int(source["id"])
        items = _items_from_any_result(str(source["result"]), now)
    elif any(source_name in normalized for source_name in ("刚才聊天", "刚才对话", "刚才结果")):
        source = latest_completed_wechat_task(sender_id)
        if not source:
            raise ValueError("没有找到属于当前微信用户的已完成 Agent 结果。")
        source_type = "conversation"
        source_task_id = int(source["id"])
        items = _items_from_any_result(str(source["result"]), now)
    elif email_code_match := re.search(r"邮件\s*([Ii][0-9A-Za-z]{4,8})", normalized):
        inbox_item = inbox_item_by_code(email_code_match.group(1), sender_id)
        if not inbox_item:
            raise ValueError(f"没有找到邮件 {email_code_match.group(1).upper()}，或它不属于当前用户。")
        due_text = _email_due_text(f"{inbox_item['subject']} {inbox_item['snippet']}")
        source_type = "email_inbox"
        source_task_id = int(inbox_item["source_task_id"])
        items = [{
            "title": f"处理邮件《{inbox_item['subject']}》",
            "owner": "我",
            "due_text": due_text,
            "due_at": _parse_due(due_text, now),
            "priority": "high" if json.loads(inbox_item["signals"]) else "normal",
            "dependencies": "[]",
        }]
    else:
        items = [_direct_item(normalized, now)]
    if not items:
        raise ValueError("来源中没有识别到结构化行动项；没有创建空任务。")
    for item in items:
        for dependency in json.loads(item.get("dependencies", "[]")):
            if not personal_task_by_code(dependency, sender_id):
                raise ValueError(f"依赖任务 {dependency} 不存在或不属于当前用户。")

    capture_task_id = create_task("personal_task_capture", "确认后写入个人任务中心", "external", "awaiting_confirmation")
    drafts = create_personal_task_drafts(sender_id, capture_task_id, source_type, source_task_id, items)
    plan = {
        "action_kind": PERSONAL_TASKS_CREATE_ACTION,
        "task_codes": [draft["short_code"] for draft in drafts],
        "source_type": source_type,
        "steps": ["核对每个任务的事项、负责人、截止时间和优先级。", "等待精确确认码。", "确认后写入本地任务中心；不会自动发送、建日历或付款。"],
    }
    code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(
        capture_task_id, PERSONAL_TASKS_CREATE_ACTION, json.dumps(plan, ensure_ascii=False), code
    )
    record_task_event(capture_task_id, "plan", json.dumps(plan, ensure_ascii=False))
    record_task_event(capture_task_id, "awaiting_confirmation", f"{len(drafts)} 个个人任务草稿等待确认请求 #{request_id}。")
    lines = [f"个人任务草稿（共 {len(drafts)} 项，尚未加入任务中心）"]
    labels = {"high": "高", "normal": "普通", "low": "低"}
    for draft in drafts:
        lines.append(
            f"{draft['short_code']}｜{draft['title']}｜负责人：{draft['owner'] or '未明确'}｜"
            f"截止：{draft['due_text'] or '未明确'}｜优先级：{labels[draft['priority']]}"
        )
    lines.append(f"\n确认加入请发送：\n确认 {code}\n\n确认前不会写入正式任务列表；确认码 30 分钟内有效。")
    return {"task_id": capture_task_id, "drafts": drafts, "confirmation_code": code, "response": "\n".join(lines)}


def _format_task(item: dict) -> str:
    labels = {"high": "高", "normal": "普通", "low": "低"}
    due = "未明确"
    if item.get("due_at"):
        due = datetime.fromisoformat(item["due_at"]).astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    return f"{item['short_code']}｜{item['title']}｜截止：{due}｜优先级：{labels.get(item['priority'], item['priority'])}"


def task_center_list(sender_id: str, mode: str = "active", now: datetime | None = None) -> str:
    current = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    rows = recent_personal_tasks(sender_id, 100)
    if mode == "today":
        rows = [row for row in rows if row["status"] == "active" and row.get("due_at") and datetime.fromisoformat(row["due_at"]).astimezone(SHANGHAI).date() == current.date()]
        heading = "今日任务"
    elif mode == "overdue":
        rows = [row for row in rows if row["status"] == "active" and row.get("due_at") and datetime.fromisoformat(row["due_at"]) < current.astimezone(timezone.utc)]
        heading = "逾期任务"
    else:
        rows = [row for row in rows if row["status"] == "active"]
        heading = "进行中的任务"
    if not rows:
        return f"{heading}：暂无。"
    return heading + "：\n" + "\n".join(_format_task(row) for row in rows[:30])


def task_center_detail(code: str, sender_id: str) -> str:
    item = personal_task_by_code(code, sender_id)
    if not item:
        return f"没有找到个人任务 {code.upper()}。"
    dependencies = "、".join(json.loads(item["dependencies"])) or "无"
    return (
        f"个人任务 {_format_task(item)}\n状态：{item['status']}\n负责人：{item['owner'] or '未明确'}\n"
        f"原始截止表达：{item['due_text'] or '未明确'}\n依赖：{dependencies}\n来源：{item['source_type']}"
    )


def task_center_daily_brief(sender_id: str, now: datetime | None = None) -> str:
    current = (now or datetime.now(SHANGHAI)).astimezone(SHANGHAI)
    tomorrow = current.date() + timedelta(days=1)
    rows = recent_personal_tasks(sender_id, 200)
    completed_today = [
        row for row in rows
        if row["status"] == "completed" and row.get("completed_at")
        and datetime.fromisoformat(row["completed_at"]).astimezone(SHANGHAI).date() == current.date()
    ]
    tomorrow_tasks = [
        row for row in rows
        if row["status"] == "active" and row.get("due_at")
        and datetime.fromisoformat(row["due_at"]).astimezone(SHANGHAI).date() == tomorrow
    ]
    overdue = [
        row for row in rows
        if row["status"] == "active" and row.get("due_at")
        and datetime.fromisoformat(row["due_at"]) < current.astimezone(timezone.utc)
    ]
    lines = [f"任务晚报｜{current.date().isoformat()}"]
    lines.append(f"\n今日完成（{len(completed_today)}）")
    lines.extend(f"- {row['short_code']}｜{row['title']}" for row in completed_today[:20])
    if not completed_today:
        lines.append("- 暂无")
    lines.append(f"\n明日计划（{len(tomorrow_tasks)}）")
    lines.extend(f"- {_format_task(row)}" for row in tomorrow_tasks[:20])
    if not tomorrow_tasks:
        lines.append("- 暂无明确到期任务")
    if overdue:
        lines.append(f"\n仍逾期（{len(overdue)}）")
        lines.extend(f"- {_format_task(row)}" for row in overdue[:10])
    from .calendar_service import calendar_day_brief

    lines.extend(["", calendar_day_brief(sender_id, tomorrow)])
    lines.append("\n可发送“查看任务中心”继续管理；晚报只汇总，不自动改变任务状态。")
    return "\n".join(lines)


def change_task_status(code: str, sender_id: str, status: str) -> str:
    updated = set_personal_task_status(code, sender_id, status)
    if not updated:
        return f"任务 {code.upper()} 不存在，或当前状态不允许该操作。"
    labels = {"active": "已重新打开", "completed": "已完成", "cancelled": "已取消"}
    return f"任务 {updated['short_code']} {labels[status]}：{updated['title']}"


def prepare_task_reminder(code: str, sender_id: str, time_override: str = "") -> dict:
    item = personal_task_by_code(code, sender_id)
    if not item or item["status"] != "active":
        raise ValueError(f"没有找到进行中的任务 {code.upper()}。")
    if not item.get("due_at") and not time_override.strip():
        raise ValueError("该任务没有明确截止时间，无法生成提醒草稿。")
    from .reminders import prepare_wechat_reminder

    if time_override.strip():
        reminder_request = f"{time_override.strip()} 提醒我任务 {item['short_code']}：{item['title']}"
    else:
        local_due = datetime.fromisoformat(item["due_at"]).astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
        reminder_request = f"{local_due} 提醒我任务 {item['short_code']}：{item['title']}"
    result = prepare_wechat_reminder(reminder_request, sender_id)
    record_task_event(int(item["capture_task_id"]), "conversion_draft", f"{item['short_code']} → 提醒 {result['reminder']['short_code']}")
    return result


def prepare_task_calendar(code: str, sender_id: str) -> dict:
    item = personal_task_by_code(code, sender_id)
    if not item or item["status"] != "active":
        raise ValueError(f"没有找到进行中的任务 {code.upper()}。")
    if not item.get("due_at"):
        raise ValueError("该任务没有明确截止时间，无法生成日程草稿。")
    local_due = datetime.fromisoformat(item["due_at"]).astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    from .calendar_service import prepare_calendar_event

    result = prepare_calendar_event(
        f"创建日程 {local_due} 处理任务 {item['short_code']}：{item['title']}，持续1小时", sender_id
    )
    record_task_event(int(item["capture_task_id"]), "conversion_draft", f"{item['short_code']} → 日程 {result['event']['short_code']}")
    return result


def prepare_task_email(code: str, email_request: str, sender_id: str) -> dict:
    item = personal_task_by_code(code, sender_id)
    if not item or item["status"] != "active":
        raise ValueError(f"没有找到进行中的任务 {code.upper()}。")
    from .email_service import prepare_email_send

    result = prepare_email_send(email_request, sender_id)
    record_task_event(int(item["capture_task_id"]), "conversion_draft", f"{item['short_code']} → 邮件任务 #{result['task_id']}")
    return result
