"""Safe plaintext XML parsing and rendering for the test-account callback."""

from __future__ import annotations

import time
from dataclasses import dataclass
from xml.sax.saxutils import escape

from defusedxml import ElementTree

from .text import truncate_utf8_text

MAX_CALLBACK_BYTES = 64_000


@dataclass(frozen=True)
class IncomingTextMessage:
    to_user: str
    from_user: str
    content: str
    message_id: str
    created_at: str


def _text(root: ElementTree.Element, name: str) -> str:
    node = root.find(name)
    return node.text.strip() if node is not None and node.text else ""


def parse_text_message(raw_body: bytes) -> IncomingTextMessage | None:
    if not raw_body or len(raw_body) > MAX_CALLBACK_BYTES:
        raise ValueError("Invalid callback body size")
    root = ElementTree.fromstring(raw_body)
    if _text(root, "MsgType") != "text":
        return None
    message = IncomingTextMessage(
        to_user=_text(root, "ToUserName"),
        from_user=_text(root, "FromUserName"),
        content=_text(root, "Content"),
        message_id=_text(root, "MsgId"),
        created_at=_text(root, "CreateTime"),
    )
    if not message.to_user or not message.from_user:
        raise ValueError("Callback message is missing sender fields")
    return message


def render_text_reply(to_user: str, from_user: str, content: str) -> str:
    safe_to_user = escape(to_user)
    safe_from_user = escape(from_user)
    safe_content = escape(truncate_utf8_text(content))
    return (
        "<xml>"
        f"<ToUserName>{safe_to_user}</ToUserName>"
        f"<FromUserName>{safe_from_user}</FromUserName>"
        f"<CreateTime>{int(time.time())}</CreateTime>"
        "<MsgType>text</MsgType>"
        f"<Content>{safe_content}</Content>"
        "</xml>"
    )
