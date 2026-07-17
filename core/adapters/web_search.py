"""Read-only, replaceable web-search adapter for the prototype stage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
from zoneinfo import ZoneInfo

import httpx
from defusedxml.ElementTree import fromstring


MAX_QUERY_LENGTH = 200
MAX_RESULTS = 6
MAX_NEWS_RESPONSE_BYTES = 2_000_000
GOOGLE_NEWS_RSS_URL = "https://news.google.com/rss/search"
BING_NEWS_RSS_URL = "https://www.bing.com/news/search"


class WebSearchUnavailable(RuntimeError):
    """Raised when every configured public search backend is unavailable."""


@dataclass(frozen=True)
class WebSearchResult:
    title: str
    url: str
    snippet: str
    source: str = ""
    published_at: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def _clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _safe_url(value: Any) -> str:
    url = _clean(value, 1200)
    parsed = urlparse(url)
    return url if parsed.scheme in {"http", "https"} and parsed.netloc else ""


def _published_timestamp(value: str) -> float:
    try:
        return parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError, OverflowError):
        try:
            return datetime.fromisoformat(value[:16]).timestamp()
        except (TypeError, ValueError, OverflowError):
            return 0.0


def _normalized_published_at(value: Any) -> str:
    raw = _clean(value, 80)
    if not raw:
        return ""
    try:
        parsed = parsedate_to_datetime(raw)
        return parsed.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M Asia/Shanghai")
    except (TypeError, ValueError, OverflowError):
        return raw


def _google_news(query: str, requested: int) -> list[dict[str, str]]:
    """Read Google News RSS; no account, key, cookie, or write operation is used."""
    response = httpx.get(
        GOOGLE_NEWS_RSS_URL,
        params={"q": query, "hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"},
        headers={"User-Agent": "PersonalAssistantPrototype/1.0"},
        timeout=8,
        follow_redirects=True,
    )
    response.raise_for_status()
    if len(response.content) > MAX_NEWS_RESPONSE_BYTES:
        raise ValueError("新闻索引响应超过安全大小限制")
    root = fromstring(response.content)
    rows: list[dict[str, str]] = []
    for item in root.findall("./channel/item")[:requested]:
        rows.append(
            {
                "title": item.findtext("title") or "",
                "url": item.findtext("link") or "",
                "source": item.findtext("source") or "",
                "date": item.findtext("pubDate") or "",
            }
        )
    return rows


def _plain_description(value: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", value or "")).split())


def _bing_article_url(link: str) -> str:
    parsed = urlparse(link)
    encoded = (parse_qs(parsed.query).get("url") or [""])[0]
    direct = unquote(encoded) if encoded else link
    return direct if _safe_url(direct) else ""


def _bing_news(query: str, requested: int) -> list[dict[str, str]]:
    """Read Bing News RSS and unwrap its links to the original publisher URLs."""
    response = httpx.get(
        BING_NEWS_RSS_URL,
        params={"q": query, "format": "rss", "setlang": "zh-cn"},
        headers={"User-Agent": "PersonalAssistantPrototype/1.0"},
        timeout=8,
        follow_redirects=True,
    )
    response.raise_for_status()
    if len(response.content) > MAX_NEWS_RESPONSE_BYTES:
        raise ValueError("新闻索引响应超过安全大小限制")
    root = fromstring(response.content)
    rows: list[dict[str, str]] = []
    for item in root.findall("./channel/item")[:requested]:
        link = _bing_article_url(item.findtext("link") or "")
        rows.append(
            {
                "title": item.findtext("title") or "",
                "url": link,
                "body": _plain_description(item.findtext("description") or ""),
                "source": urlparse(link).hostname or "",
                "date": item.findtext("pubDate") or "",
            }
        )
    return rows


def search_web(
    query: str,
    *,
    mode: str = "text",
    max_results: int = 5,
    client: Any | None = None,
) -> list[WebSearchResult]:
    """Search public indexes without reading accounts or mutating external state."""
    cleaned_query = _clean(query, MAX_QUERY_LENGTH)
    if not cleaned_query:
        raise ValueError("搜索词不能为空")
    if mode not in {"text", "news"}:
        raise ValueError("搜索模式只允许 text 或 news")
    requested = max(1, min(int(max_results), MAX_RESULTS))

    try:
        if client is None and mode == "news":
            try:
                raw_results = _bing_news(cleaned_query, requested)
            except Exception:
                try:
                    raw_results = _google_news(cleaned_query, requested)
                except Exception:
                    from ddgs import DDGS

                    raw_results = DDGS(timeout=8).news(
                        cleaned_query,
                        region="wt-wt",
                        safesearch="moderate",
                        timelimit="m",
                        max_results=requested,
                        backend="bing",
                    )
        elif client is None:
            from ddgs import DDGS

            client = DDGS(timeout=8)
            raw_results = client.text(
                cleaned_query,
                region="cn-zh",
                safesearch="moderate",
                max_results=requested,
                backend="auto",
            )
        elif mode == "news":
            raw_results = client.news(
                cleaned_query,
                region="cn-zh",
                safesearch="moderate",
                timelimit="m",
                max_results=requested,
                backend="auto",
            )
        else:
            raw_results = client.text(
                cleaned_query,
                region="cn-zh",
                safesearch="moderate",
                max_results=requested,
                backend="auto",
            )
    except Exception as exc:
        raise WebSearchUnavailable(f"公共搜索后端暂时不可用（{type(exc).__name__}）") from exc

    normalized: list[WebSearchResult] = []
    seen_urls: set[str] = set()
    for item in raw_results or []:
        if not isinstance(item, dict):
            continue
        url = _safe_url(item.get("url") or item.get("href"))
        title = _clean(item.get("title"), 240)
        if not url or not title or url in seen_urls:
            continue
        seen_urls.add(url)
        normalized.append(
            WebSearchResult(
                title=title,
                url=url,
                snippet=_clean(item.get("body") or item.get("description"), 600),
                source=_clean(item.get("source"), 120),
                published_at=_normalized_published_at(item.get("date")) if mode == "news" else _clean(item.get("date"), 80),
            )
        )
        if len(normalized) >= requested:
            break
    if not normalized:
        raise WebSearchUnavailable("公共搜索没有返回可验证的来源链接")
    if mode == "news":
        normalized.sort(key=lambda item: _published_timestamp(item.published_at), reverse=True)
    return normalized
