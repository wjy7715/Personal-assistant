"""Confirmation-gated email drafts and status commands."""

from __future__ import annotations

import json
import re
import secrets
from email.utils import parseaddr

from .database import (
    cancel_email_draft,
    create_confirmation_request,
    create_email_draft,
    create_task,
    email_draft_by_code,
    recent_email_drafts,
    record_task_event,
)

EMAIL_SEND_ACTION = "email_send"
EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


def _valid_email(value: str) -> bool:
    if len(value) > 254 or any(character in value for character in "\r\n"):
        return False
    _, parsed = parseaddr(value)
    return parsed == value and bool(EMAIL_PATTERN.fullmatch(value))


def is_email_send_request(text: str) -> bool:
    normalized = text.strip()
    if normalized.startswith(("查看邮件", "邮件状态", "取消邮件")):
        return False
    return normalized.startswith(("发送邮件", "发邮件", "发封邮件"))


def parse_email_request(text: str) -> dict[str, str]:
    recipient_match = re.search(r"(?:收件人|收件邮箱)\s*[：:]\s*([^\s，,；;]+)", text)
    subject_match = re.search(r"(?:主题|标题)\s*[：:]\s*([^\r\n]+)", text)
    body_match = re.search(r"(?:正文|内容)\s*[：:]\s*([\s\S]+)$", text)
    if not (recipient_match and subject_match and body_match):
        inline = re.search(
            r"(?:发送邮件|发邮件|发封邮件)(?:给|至)\s*([^\s，,；;]+)\s*[，,；;]?\s*(?:主题|标题)[：:]?\s*(.+?)\s*[，,；;]\s*(?:正文|内容)[：:]?\s*(.+)$",
            text,
            re.S,
        )
        if inline:
            recipient, subject, body = (part.strip() for part in inline.groups())
        else:
            raise ValueError("请按“收件人、主题、正文”三个字段提供邮件内容。")
    else:
        recipient = recipient_match.group(1).strip()
        subject = subject_match.group(1).strip()
        body = body_match.group(1).strip()
    if not _valid_email(recipient):
        raise ValueError("收件人邮箱格式无效。")
    if not subject or len(subject) > 200 or any(character in subject for character in "\r\n"):
        raise ValueError("主题不能为空且最多 200 个字符。")
    if not body or len(body) > 10_000:
        raise ValueError("正文不能为空且最多 10000 个字符。")
    return {"recipient": recipient, "subject": subject, "body": body}


def prepare_email_send(text: str, sender_id: str) -> dict:
    parsed = parse_email_request(text)
    task_id = create_task("email_message", "发送一封已展示内容的邮件", "external", "awaiting_confirmation")
    draft = create_email_draft(sender_id, task_id, parsed["recipient"], parsed["subject"], parsed["body"])
    plan = {
        "action_kind": EMAIL_SEND_ACTION,
        "email_code": draft["short_code"],
        "recipient": draft["recipient"],
        "subject": draft["subject"],
        "steps": ["核对唯一收件人、主题和纯文本正文。", "等待精确确认码。", "确认后通过已配置的 QQ SMTP 账号发送一次。"],
    }
    confirmation_code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(
        task_id, EMAIL_SEND_ACTION, json.dumps(plan, ensure_ascii=False), confirmation_code
    )
    record_task_event(task_id, "plan", json.dumps(plan, ensure_ascii=False))
    record_task_event(task_id, "awaiting_confirmation", f"邮件 {draft['short_code']} 等待确认请求 #{request_id}。")
    response = (
        f"邮件草稿 {draft['short_code']}（尚未发送）\n"
        f"收件人：{draft['recipient']}\n主题：{draft['subject']}\n正文：\n{draft['body']}\n\n"
        f"确认发送请回复：\n确认 {confirmation_code}\n\n"
        "确认码 30 分钟内有效。确认后只发送这一个收件人和当前展示内容；发送结果会记录在邮件状态中。"
    )
    return {"task_id": task_id, "draft": draft, "confirmation_code": confirmation_code, "response": response}


def email_status(code: str, sender_id: str) -> str:
    draft = email_draft_by_code(code, sender_id)
    if not draft:
        return f"没有找到邮件 {code.upper()}。"
    labels = {"draft": "等待确认", "sending": "正在发送", "sent": "SMTP 已接受", "failed": "发送失败", "cancelled": "已取消"}
    reply = (
        f"邮件 {draft['short_code']}\n状态：{labels.get(draft['status'], draft['status'])}\n"
        f"收件人：{draft['recipient']}\n主题：{draft['subject']}\n尝试次数：{draft['attempts']}"
    )
    if draft["last_error"]:
        reply += f"\n失败类型：{draft['last_error']}"
    return reply


def email_list(sender_id: str) -> str:
    rows = recent_email_drafts(sender_id, 10)
    if not rows:
        return "目前没有邮件草稿。"
    labels = {"draft": "等待确认", "sending": "正在发送", "sent": "SMTP 已接受", "failed": "发送失败", "cancelled": "已取消"}
    return "最近邮件：\n" + "\n".join(
        f"{row['short_code']}｜{labels.get(row['status'], row['status'])}｜{row['recipient']}｜{row['subject']}" for row in rows
    )


def cancel_email(code: str, sender_id: str) -> tuple[str, int | None]:
    draft = email_draft_by_code(code, sender_id)
    if not draft:
        return f"没有找到邮件 {code.upper()}。", None
    if draft["status"] == "sent":
        return f"邮件 {code.upper()} 已提交给 SMTP 服务器，无法撤回。", int(draft["task_id"])
    if draft["status"] == "cancelled":
        return f"邮件 {code.upper()} 已取消。", int(draft["task_id"])
    if draft["status"] != "draft":
        return f"邮件 {code.upper()} 当前状态为 {draft['status']}，不能安全取消。", int(draft["task_id"])
    cancelled = cancel_email_draft(code, sender_id)
    if not cancelled:
        return f"邮件 {code.upper()} 当前无法取消。", int(draft["task_id"])
    record_task_event(int(draft["task_id"]), "email_cancelled", f"邮件 {draft['short_code']} 在发送前取消。")
    return f"邮件 {code.upper()} 已取消，确认码不再有效；没有连接 SMTP。", int(draft["task_id"])
