"""Byte-safe text sizing for WeChat message limits."""

from __future__ import annotations

MAX_WECHAT_TEXT_BYTES = 1_800


def split_utf8_text(text: str, limit: int = MAX_WECHAT_TEXT_BYTES) -> list[str]:
    """Split without breaking a UTF-8 code point, leaving protocol headroom."""
    if limit < 4:
        raise ValueError("limit must allow at least one UTF-8 character")
    chunks: list[str] = []
    current: list[str] = []
    current_size = 0
    for character in text:
        size = len(character.encode("utf-8"))
        if current and current_size + size > limit:
            chunks.append("".join(current))
            current = []
            current_size = 0
        current.append(character)
        current_size += size
    if current:
        chunks.append("".join(current))
    return chunks or [""]


def truncate_utf8_text(text: str, limit: int = MAX_WECHAT_TEXT_BYTES) -> str:
    chunks = split_utf8_text(text, limit)
    return chunks[0]
