"""Restricted public-page reader with SSRF and resource-consumption guards."""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

import httpx


MAX_PAGE_BYTES = 1_000_000
MAX_EXTRACTED_CHARS = 12_000
MAX_REDIRECTS = 3
ALLOWED_CONTENT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")


class PublicPageUnavailable(RuntimeError):
    """Raised when a page cannot be read within the public, bounded policy."""


@dataclass(frozen=True)
class PublicPage:
    requested_url: str
    final_url: str
    title: str
    text: str
    content_type: str
    links: tuple["PublicPageLink", ...] = ()
    forms: tuple["PublicPageForm", ...] = ()


@dataclass(frozen=True)
class PublicPageLink:
    text: str
    url: str


@dataclass(frozen=True)
class PublicPageFormField:
    name: str
    field_type: str
    required: bool


@dataclass(frozen=True)
class PublicPageForm:
    action: str
    method: str
    fields: tuple[PublicPageFormField, ...]


class _ReadableHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._blocked_depth = 0
        self._title_depth = 0
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.forms: list[tuple[str, str, tuple[PublicPageFormField, ...]]] = []
        self._link_href = ""
        self._link_text: list[str] = []
        self._form: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        normalized = tag.casefold()
        attributes = {key.casefold(): value or "" for key, value in attrs}
        if normalized in {"script", "style", "noscript", "svg", "template"}:
            self._blocked_depth += 1
        if normalized == "title":
            self._title_depth += 1
        if not self._blocked_depth and normalized == "a":
            self._link_href = attributes.get("href", "").strip()
            self._link_text = []
        if not self._blocked_depth and normalized == "form":
            self._form = {
                "action": attributes.get("action", "").strip(),
                "method": (attributes.get("method", "get") or "get").strip().upper(),
                "fields": [],
            }
        if not self._blocked_depth and self._form is not None and normalized in {"input", "select", "textarea"}:
            field_type = attributes.get("type", normalized if normalized != "input" else "text").casefold()
            self._form["fields"].append(
                PublicPageFormField(
                    name=attributes.get("name", "").strip(),
                    field_type=field_type,
                    required="required" in attributes,
                )
            )

    def handle_endtag(self, tag: str) -> None:
        normalized = tag.casefold()
        if normalized in {"script", "style", "noscript", "svg", "template"} and self._blocked_depth:
            self._blocked_depth -= 1
        if normalized == "title" and self._title_depth:
            self._title_depth -= 1
        if normalized == "a" and self._link_href:
            label = " ".join(self._link_text).strip()[:200]
            self.links.append((label, self._link_href))
            self._link_href = ""
            self._link_text = []
        if normalized == "form" and self._form is not None:
            self.forms.append(
                (
                    str(self._form["action"]),
                    str(self._form["method"]),
                    tuple(self._form["fields"]),
                )
            )
            self._form = None

    def handle_data(self, data: str) -> None:
        if self._blocked_depth:
            return
        cleaned = " ".join(data.split())
        if not cleaned:
            return
        if self._title_depth:
            self.title_parts.append(cleaned)
        if self._link_href:
            self._link_text.append(cleaned)
        self.text_parts.append(cleaned)


def _is_public_url(url: str, resolver: Callable[..., Any]) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise PublicPageUnavailable("只允许无账号信息的 HTTP/HTTPS 公开网址")
    try:
        addresses = resolver(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise PublicPageUnavailable("网址域名无法解析") from exc
    resolved = {entry[4][0].split("%", 1)[0] for entry in addresses if entry and len(entry) > 4}
    if not resolved:
        raise PublicPageUnavailable("网址没有可验证的公网地址")
    for value in resolved:
        try:
            address = ipaddress.ip_address(value)
        except ValueError as exc:
            raise PublicPageUnavailable("网址解析结果无效") from exc
        if not address.is_global:
            raise PublicPageUnavailable("禁止读取本机、内网、保留或非公网地址")


def _extract_text(
    content: bytes, content_type: str, encoding: str | None, base_url: str
) -> tuple[str, str, tuple[PublicPageLink, ...], tuple[PublicPageForm, ...]]:
    decoded = content.decode(encoding or "utf-8", errors="replace")
    if content_type.startswith("text/plain"):
        return "", " ".join(decoded.split())[:MAX_EXTRACTED_CHARS], (), ()
    parser = _ReadableHTMLParser()
    parser.feed(decoded)
    title = " ".join(parser.title_parts)[:300]
    text = "\n".join(parser.text_parts)[:MAX_EXTRACTED_CHARS]
    links = tuple(
        PublicPageLink(label, urljoin(base_url, href))
        for label, href in parser.links[:100]
        if urlparse(urljoin(base_url, href)).scheme in {"http", "https"}
    )
    forms = tuple(
        PublicPageForm(urljoin(base_url, action or base_url), method, fields)
        for action, method, fields in parser.forms[:20]
    )
    return title, text, links, forms


def read_public_page(
    url: str,
    *,
    client: httpx.Client | None = None,
    resolver: Callable[..., Any] = socket.getaddrinfo,
) -> PublicPage:
    """Read one public text page, validating every redirect and bounding bytes."""
    requested_url = url.strip()
    current_url = requested_url
    owned_client = client is None
    current_client = client or httpx.Client(timeout=8, follow_redirects=False)
    try:
        for redirect_count in range(MAX_REDIRECTS + 1):
            _is_public_url(current_url, resolver)
            with current_client.stream(
                "GET",
                current_url,
                headers={"User-Agent": "PersonalAssistantPrototype/1.0", "Accept": "text/html,text/plain;q=0.9"},
            ) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    if redirect_count >= MAX_REDIRECTS:
                        raise PublicPageUnavailable("网页重定向次数过多")
                    location = response.headers.get("location", "")
                    if not location:
                        raise PublicPageUnavailable("网页重定向缺少目标地址")
                    current_url = urljoin(current_url, location)
                    continue
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
                if not any(content_type.startswith(allowed) for allowed in ALLOWED_CONTENT_TYPES):
                    raise PublicPageUnavailable(f"不支持的网页内容类型：{content_type or 'unknown'}")
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > MAX_PAGE_BYTES:
                    raise PublicPageUnavailable("网页响应超过 1 MB 安全限制")
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_PAGE_BYTES:
                        raise PublicPageUnavailable("网页响应超过 1 MB 安全限制")
                title, text, links, forms = _extract_text(
                    bytes(body), content_type, response.encoding, current_url
                )
                if not text:
                    raise PublicPageUnavailable("网页没有可提取的正文")
                return PublicPage(requested_url, current_url, title, text, content_type, links, forms)
        raise PublicPageUnavailable("网页读取未完成")
    except PublicPageUnavailable:
        raise
    except Exception as exc:
        raise PublicPageUnavailable(f"网页暂时无法读取（{type(exc).__name__}）") from exc
    finally:
        if owned_client:
            current_client.close()
