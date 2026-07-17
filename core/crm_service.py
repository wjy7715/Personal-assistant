"""Confirmed lightweight personal CRM with draft-only outreach."""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone

from .database import (
    complete_task,
    contact_by_code,
    contacts_for_sender,
    create_confirmation_request,
    create_contact,
    create_task,
    delete_contact,
    inbox_item_by_code,
    record_task_event,
    sender_storage_hash,
    update_contact,
)
from .reminders import parse_reminder_request

CONTACT_CREATE_ACTION = "contact_create"
CONTACT_UPDATE_ACTION = "contact_update"
CONTACT_DELETE_ACTION = "contact_delete"

FIELD_LABELS = {"姓名": "name", "关系": "relationship", "邮箱": "email", "备注": "notes", "最近沟通": "last_contact_at", "跟进": "follow_up_at"}


def _parse_fields(text: str) -> dict:
    item = {}
    for label, key in FIELD_LABELS.items():
        match = re.search(rf"(?:^|\n){label}\s*[：:]\s*([^\n]+)", text)
        if match:
            item[key] = match.group(1).strip()
    if item.get("email") and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", item["email"]):
        raise ValueError("邮箱格式无效")
    if item.get("follow_up_at"):
        try:
            item["follow_up_at"] = parse_reminder_request(
                f"{item['follow_up_at']} 提醒我跟进联系人"
            ).remind_at.astimezone(timezone.utc).isoformat()
        except ValueError as exc:
            raise ValueError("跟进时间无法识别") from exc
    return item


def _confirmation(task_id: int, action: str, plan: dict) -> str:
    code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(task_id, action, json.dumps(plan, ensure_ascii=False), code)
    record_task_event(task_id, "awaiting_confirmation", f"联系人确认请求 #{request_id} 已创建。")
    return code


def prepare_contacts(items: list[dict], sender_id: str, source_type: str, source_ref: str = "") -> dict:
    cleaned = [item for item in items if str(item.get("name") or "").strip()]
    if not cleaned:
        raise ValueError("没有识别到联系人姓名")
    task_id = create_task("contact_create", f"确认后保存 {len(cleaned)} 位联系人", "external", "awaiting_confirmation")
    plan = {
        "sender_hash": sender_storage_hash(sender_id), "items": cleaned,
        "source_type": source_type, "source_ref": source_ref,
    }
    code = _confirmation(task_id, CONTACT_CREATE_ACTION, plan)
    lines = [f"联系人候选（共 {len(cleaned)} 位，尚未保存）"]
    for item in cleaned:
        lines.append(
            f"- {item['name']}｜关系：{item.get('relationship') or '未明确'}｜邮箱：{item.get('email') or '未提供'}"
        )
    lines.extend(["", "确认保存请发送：", f"确认 {code}", "", "确认前不会写入联系人；不会自动发送消息。"])
    return {"task_id": task_id, "response": "\n".join(lines)}


def prepare_contact_from_text(text: str, sender_id: str) -> dict:
    item = _parse_fields(text)
    return prepare_contacts([item], sender_id, "manual")


def prepare_contact_from_email(short_code: str, sender_id: str) -> dict:
    item = inbox_item_by_code(short_code, sender_id)
    if not item:
        raise ValueError(f"没有找到属于你的邮件 {short_code.upper()}")
    name = str(item.get("sender_name") or "").strip() or str(item["sender_address"]).split("@", 1)[0]
    candidate = {
        "name": name, "email": item["sender_address"], "relationship": "邮件联系人",
        "notes": f"来自邮件《{item['subject']}》", "last_contact_at": item.get("sent_at") or None,
    }
    return prepare_contacts([candidate], sender_id, "email_inbox", short_code.upper())


def prepare_contacts_from_meeting(text: str, sender_id: str) -> dict:
    names = []
    for name in re.findall(r"(?:^|\n)\s*([^：:\n]{1,20})\s*[：:]", text):
        cleaned = name.strip()
        if cleaned not in names and cleaned not in {"主题", "时间", "地点", "会议"}:
            names.append(cleaned)
    return prepare_contacts(
        [{"name": name, "relationship": "会议联系人", "notes": "由用户提供的会议文本提取候选"} for name in names[:10]],
        sender_id, "meeting_text",
    )


def prepare_contact_update(short_code: str, text: str, sender_id: str) -> dict:
    current = contact_by_code(short_code, sender_id)
    if not current:
        raise ValueError(f"没有找到属于你的联系人 {short_code.upper()}")
    changes = _parse_fields(text)
    if not changes:
        raise ValueError("请至少提供一个字段")
    task_id = create_task("contact_update", f"修改联系人 {short_code.upper()}", "external", "awaiting_confirmation")
    code = _confirmation(task_id, CONTACT_UPDATE_ACTION, {
        "sender_hash": sender_storage_hash(sender_id), "contact_code": short_code.upper(), "changes": changes,
    })
    return {"task_id": task_id, "response": f"联系人修改草稿（尚未生效）\n{current['short_code']}｜{current['name']}\n变更：{json.dumps(changes, ensure_ascii=False)}\n\n确认修改请发送：\n确认 {code}"}


def prepare_contact_delete(short_code: str, sender_id: str) -> dict:
    current = contact_by_code(short_code, sender_id)
    if not current:
        raise ValueError(f"没有找到属于你的联系人 {short_code.upper()}")
    task_id = create_task("contact_delete", f"删除联系人 {short_code.upper()}", "irreversible", "awaiting_confirmation")
    code = _confirmation(task_id, CONTACT_DELETE_ACTION, {
        "sender_hash": sender_storage_hash(sender_id), "contact_code": short_code.upper(),
    })
    return {"task_id": task_id, "response": f"联系人删除草稿（尚未执行）\n{current['short_code']}｜{current['name']}\n\n确认删除请发送：\n确认 {code}"}


def authorize_contact_action(task_id: int, action: str, plan: dict, sender_id: str) -> str:
    if action == CONTACT_CREATE_ACTION:
        rows = [create_contact(sender_id, item, plan["source_type"], plan.get("source_ref", "")) for item in plan["items"]]
        response = "已保存联系人：" + "、".join(f"{row['short_code']} {row['name']}" for row in rows)
    elif action == CONTACT_UPDATE_ACTION:
        row = update_contact(plan["contact_code"], sender_id, plan["changes"])
        if not row:
            raise ValueError("联系人不存在或不属于当前用户")
        response = f"联系人 {row['short_code']} 已更新到版本 {row['version']}。"
    elif action == CONTACT_DELETE_ACTION:
        if not delete_contact(plan["contact_code"], sender_id):
            raise ValueError("联系人不存在或不属于当前用户")
        response = f"联系人 {plan['contact_code']} 及本地修改历史已删除。"
    else:
        raise ValueError("Unsupported contact action")
    complete_task(task_id, response)
    record_task_event(task_id, "completed", response)
    return response


def contact_list(sender_id: str) -> str:
    rows = contacts_for_sender(sender_id)
    if not rows:
        return "联系人为空。可发送“保存联系人”并填写姓名、关系和邮箱。"
    return "联系人：\n" + "\n".join(
        f"{row['short_code']}｜{row['name']}｜{row['relationship'] or '关系未明确'}｜跟进：{(row['follow_up_at'] or '未设置')[:16]}"
        for row in rows
    )


def contact_detail(short_code: str, sender_id: str) -> str:
    row = contact_by_code(short_code, sender_id)
    if not row:
        return f"没有找到属于你的联系人 {short_code.upper()}。"
    return (
        f"联系人 {row['short_code']}\n姓名：{row['name']}\n关系：{row['relationship'] or '未明确'}"
        f"\n邮箱：{row['email'] or '未提供'}\n备注：{row['notes'] or '无'}"
        f"\n最近沟通：{row['last_contact_at'] or '未记录'}\n跟进：{row['follow_up_at'] or '未设置'}\n版本：{row['version']}"
    )


def follow_up_draft(short_code: str, sender_id: str) -> str:
    row = contact_by_code(short_code, sender_id)
    if not row:
        return f"没有找到属于你的联系人 {short_code.upper()}。"
    if row["relationship"] in {"会议联系人", "邮件联系人"}:
        relationship = "关于我们之前的沟通，"
    else:
        relationship = f"关于{row['relationship']}，" if row["relationship"] else ""
    return (
        f"## 跟进消息草稿（尚未发送）\n\n收件人：{row['name']}\n\n"
        f"你好，{row['name']}。{relationship}想和你同步一下最近的进展，也想确认是否有我需要继续跟进的事项。方便时请告诉我，谢谢。\n\n"
        "这只是草稿，没有发送；如需邮件发送，必须另行填写并确认邮件内容。"
    )
