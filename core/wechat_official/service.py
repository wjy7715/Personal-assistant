"""Authorization and task routing for inbound official-account messages."""

from __future__ import annotations

import hashlib
import hmac
import inspect
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from ..database import (
    authorize_channel_sender,
    count_recent_channel_events,
    create_wechat_job,
    is_channel_sender_authorized,
    record_channel_audit,
    reserve_channel_message,
)
from ..orchestrator import run_personal_task
from .config import WeChatOfficialSettings
from .commands import parse_task_command
from .text import MAX_WECHAT_TEXT_BYTES

CHANNEL = "wechat_official_test"
MAX_MESSAGE_LENGTH = 2_000


@dataclass(frozen=True)
class InboundResult:
    reply: str | None
    task_id: int | None = None
    active_delivery: bool = False
    deferred_request: str = ""
    job_code: str = ""


def sender_fingerprint(sender_id: str) -> str:
    return hashlib.sha256(sender_id.encode("utf-8")).hexdigest()[:12]


def inbound_message_key(sender_id: str, message_id: str, created_at: str, content: str) -> str:
    """Build a non-reversible stable key for WeChat delivery retry protection."""
    material = message_id or f"{sender_id}\x00{created_at}\x00{content}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _is_pair_request(settings: WeChatOfficialSettings, content: str) -> bool:
    if not settings.bootstrap_code:
        return False
    prefix = "绑定 "
    if not content.startswith(prefix):
        return False
    submitted_code = content[len(prefix) :].strip()
    return bool(submitted_code) and hmac.compare_digest(submitted_code, settings.bootstrap_code)


def handle_inbound_text(
    settings: WeChatOfficialSettings,
    sender_id: str,
    content: str,
    task_runner: Callable[..., dict] = run_personal_task,
    message_key: str = "",
    defer_tasks: bool = False,
) -> InboundResult:
    """Process only a paired owner; never save raw messages to channel audit."""
    fingerprint = sender_fingerprint(sender_id)
    text = content.strip()
    if not text or len(text) > MAX_MESSAGE_LENGTH:
        record_channel_audit(CHANNEL, fingerprint, "incoming", "rejected_content")
        return InboundResult(None)

    if not is_channel_sender_authorized(CHANNEL, sender_id):
        if _is_pair_request(settings, text):
            authorize_channel_sender(CHANNEL, sender_id)
            record_channel_audit(CHANNEL, fingerprint, "pairing", "authorized")
            return InboundResult("绑定成功。自动回复仍默认关闭；在本机 .env 启用后即可开始对话。")
        record_channel_audit(CHANNEL, fingerprint, "incoming", "rejected_sender")
        return InboundResult(None)

    if not settings.auto_reply_enabled:
        record_channel_audit(CHANNEL, fingerprint, "incoming", "auto_reply_disabled")
        return InboundResult(None)

    if message_key and not reserve_channel_message(CHANNEL, message_key):
        record_channel_audit(CHANNEL, fingerprint, "incoming", "duplicate")
        return InboundResult(None)

    recent_events = count_recent_channel_events(CHANNEL, fingerprint, datetime.now(timezone.utc) - timedelta(minutes=1))
    if recent_events >= settings.max_messages_per_minute:
        record_channel_audit(CHANNEL, fingerprint, "incoming", "rate_limited")
        return InboundResult("请求过于频繁，请稍后再试。")

    command = parse_task_command(text, sender_id)
    if command.handled:
        record_channel_audit(CHANNEL, fingerprint, "command", "handled", command.task_id)
        return InboundResult(
            command.reply,
            command.task_id,
            command.active_delivery,
            command.deferred_request,
            command.job_code,
        )

    if defer_tasks:
        job = create_wechat_job(CHANNEL, sender_id, message_key, text)
        record_channel_audit(CHANNEL, fingerprint, "incoming", "queued")
        code = str(job["short_code"])
        return InboundResult(
            f"已收到你的请求。\n任务编号：{code}\n当前状态：等待处理。稍后会发送“处理中”和最终结果。",
            deferred_request=text,
            job_code=code,
        )

    try:
        kwargs = {"entrypoint": CHANNEL}
        if "sender_id" in inspect.signature(task_runner).parameters:
            kwargs["sender_id"] = sender_id
        task = task_runner(text, **kwargs)
        task_id = task.get("task_id")
        record_channel_audit(CHANNEL, fingerprint, "incoming", "accepted", task_id)
        response = str(task.get("response") or "任务已记录，请到网页任务中心查看结果。")
        requires_active_delivery = len(response.encode("utf-8")) > MAX_WECHAT_TEXT_BYTES
        return InboundResult(response, task_id, requires_active_delivery)
    except Exception:
        record_channel_audit(CHANNEL, fingerprint, "incoming", "task_failed")
        return InboundResult("处理失败，未执行任何外部操作。请稍后重试。")
