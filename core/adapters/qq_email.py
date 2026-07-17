"""Small, confirmation-only QQ SMTP adapter for individual messages."""

from __future__ import annotations

import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid


@dataclass(frozen=True)
class QQEmailSettings:
    address: str
    authorization_code: str
    sender_name: str = "私人助手"

    @classmethod
    def from_environment(cls) -> "QQEmailSettings":
        return cls(
            address=os.getenv("ASSISTANT_EMAIL_ADDRESS", "").strip(),
            authorization_code=os.getenv("ASSISTANT_EMAIL_AUTH_CODE", "").strip(),
            sender_name=os.getenv("ASSISTANT_EMAIL_SENDER_NAME", "私人助手").strip()[:60] or "私人助手",
        )

    @property
    def configured(self) -> bool:
        return (
            os.getenv("ASSISTANT_EMAIL_ADAPTER", "disabled").strip().casefold() == "configured"
            and self.address.casefold().endswith("@qq.com")
            and bool(self.authorization_code)
        )


def send_qq_email(recipient: str, subject: str, body: str, settings: QQEmailSettings | None = None) -> str:
    """Submit one plain-text message over TLS; returns the locally generated Message-ID."""
    current = settings or QQEmailSettings.from_environment()
    if not current.configured:
        raise RuntimeError("QQ email adapter is not configured")

    message_id = make_msgid(domain="qq.com")
    message = EmailMessage()
    message["From"] = formataddr((current.sender_name, current.address))
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = message_id
    message.set_content(body, subtype="plain", charset="utf-8")

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=20, context=context) as client:
        client.login(current.address, current.authorization_code)
        refused = client.send_message(message, from_addr=current.address, to_addrs=[recipient])
    if refused:
        raise RuntimeError("SMTP server refused the recipient")
    return message_id


def safe_smtp_error(exc: Exception) -> str:
    """Keep actionable error class/code without persisting server text or credentials."""
    code = getattr(exc, "smtp_code", "")
    suffix = f" (SMTP {code})" if code else ""
    return f"{type(exc).__name__}{suffix}"
