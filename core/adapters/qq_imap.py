"""Read-only QQ IMAP adapter that never changes message flags."""

from __future__ import annotations

import html
import imaplib
import os
import re
import ssl
from dataclasses import dataclass
from email import policy
from email.header import decode_header
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import PurePath

from .local_text_import import SUPPORTED_DOCUMENT_SUFFIXES, read_uploaded_document

MAX_MESSAGE_BYTES = 2_000_000


@dataclass(frozen=True)
class InboxMessage:
    uid: str
    sender: str
    subject: str
    sent_at: str
    snippet: str
    attachments: tuple[str, ...]
    attachment_summaries: tuple[str, ...] = ()


def _decode_header(value: str) -> str:
    parts = []
    for fragment, encoding in decode_header(value or ""):
        if isinstance(fragment, bytes):
            parts.append(fragment.decode(encoding or "utf-8", errors="replace"))
        else:
            parts.append(fragment)
    return "".join(parts).strip()


def _plain_text(message: object) -> str:
    candidates: list[str] = []
    for part in message.walk():
        if part.get_content_disposition() == "attachment":
            continue
        content_type = part.get_content_type()
        if content_type not in {"text/plain", "text/html"}:
            continue
        try:
            content = part.get_content()
        except (LookupError, UnicodeError):
            payload = part.get_payload(decode=True) or b""
            content = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if content_type == "text/html":
            content = re.sub(r"<(?:style|script|head)[^>]*>[\s\S]*?</(?:style|script|head)>", " ", str(content), flags=re.I)
            content = re.sub(r"<!--([\s\S]*?)-->", " ", content)
            content = html.unescape(re.sub(r"<[^>]+>", " ", content))
        cleaned = re.sub(r"\s+", " ", str(content)).strip()
        cleaned = re.sub(r"^(?:@media|\.[\w-]+\s*\{)[\s\S]{0,800}?\}\s*", "", cleaned, flags=re.I)
        if cleaned:
            candidates.append(cleaned)
            if content_type == "text/plain":
                break
    return (candidates[0] if candidates else "")[:1200]


def fetch_qq_inbox(mode: str = "unread", limit: int = 5) -> list[InboxMessage]:
    if os.getenv("ASSISTANT_EMAIL_ADAPTER", "disabled").strip().casefold() != "configured":
        raise RuntimeError("QQ 邮箱适配器尚未配置")
    address = os.getenv("ASSISTANT_EMAIL_ADDRESS", "").strip()
    authorization_code = os.getenv("ASSISTANT_EMAIL_AUTH_CODE", "").strip()
    if not address or not authorization_code:
        raise RuntimeError("QQ 邮箱地址或授权码缺失")
    criterion = "UNSEEN" if mode == "unread" else "FLAGGED"
    messages: list[InboxMessage] = []
    context = ssl.create_default_context()
    with imaplib.IMAP4_SSL("imap.qq.com", 993, ssl_context=context, timeout=20) as client:
        client.login(address, authorization_code)
        status, _ = client.select("INBOX", readonly=True)
        if status != "OK":
            raise RuntimeError("无法以只读方式打开收件箱")
        status, payload = client.uid("search", None, criterion)
        if status != "OK":
            raise RuntimeError("QQ IMAP 查询失败")
        uids = (payload[0] or b"").split()[-max(1, min(limit, 10)) :]
        for raw_uid in reversed(uids):
            status, fetched = client.uid("fetch", raw_uid, "(BODY.PEEK[])")
            if status != "OK":
                continue
            raw = next((item[1] for item in fetched if isinstance(item, tuple) and isinstance(item[1], bytes)), b"")
            if not raw or len(raw) > MAX_MESSAGE_BYTES:
                continue
            parsed = BytesParser(policy=policy.default).parsebytes(raw)
            attachments = tuple(
                _decode_header(part.get_filename() or "")
                for part in parsed.iter_attachments()
                if part.get_filename()
            )
            attachment_summaries: list[str] = []
            for part in parsed.iter_attachments():
                filename = _decode_header(part.get_filename() or "")
                if not filename or PurePath(filename).suffix.casefold() not in SUPPORTED_DOCUMENT_SUFFIXES:
                    continue
                payload_bytes = part.get_payload(decode=True) or b""
                try:
                    imported = read_uploaded_document(PurePath(filename).name, payload_bytes)
                    excerpt = re.sub(r"\s+", " ", imported.text).strip()[:400]
                    attachment_summaries.append(f"{filename}：{excerpt}")
                except (ValueError, OSError):
                    attachment_summaries.append(f"{filename}：无法安全提取文本")
            try:
                sent_at = parsedate_to_datetime(str(parsed.get("Date") or "")).isoformat()
            except (TypeError, ValueError, OverflowError):
                sent_at = "时间未提供"
            messages.append(
                InboxMessage(
                    uid=raw_uid.decode("ascii", errors="ignore"),
                    sender=_decode_header(str(parsed.get("From") or "发件人未提供"))[:200],
                    subject=_decode_header(str(parsed.get("Subject") or "（无主题）"))[:300],
                    sent_at=sent_at,
                    snippet=_plain_text(parsed),
                    attachments=attachments[:20],
                    attachment_summaries=tuple(attachment_summaries[:10]),
                )
            )
    return messages
